"""Restart-safe, serial private-facts migration. Never rewrites public profiles."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone

from openai import OpenAI
from ai_safety import reserve_ai_request, background_allowance_available, AIRequestsDisabledError
from evidence_scoring import FACTS_SCHEMA, ARTIST_FACTS_SCHEMA, ARTIST_EXTRACTION_INSTRUCTIONS, EXTRACTION_INSTRUCTIONS, grounded_facts, document_signature, norm
from source_references import indexed_source

MODEL = os.getenv("STAGEVIVA_CAREER_FACTS_MODEL", "gpt-5.4-mini")
OPERATION = "scoring_backfill"
DAILY_LIMIT = 100


def pause_for_calibration(store):
    """One-time hold while the founder validates the new live test cases."""
    if not store.connection.execute("SELECT 1 FROM app_settings WHERE key='scoring-calibration-hold-v1'").fetchone():
        store.connection.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES ('scoring-backfill-paused','true')")
        store.connection.execute("INSERT INTO app_settings(key,value) VALUES ('scoring-calibration-hold-v1','applied')")
        store.connection.commit()


def setup(store):
    store.connection.execute("""CREATE TABLE IF NOT EXISTS scoring_backfill_jobs (
        kind TEXT NOT NULL, entity_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
        attempts INTEGER NOT NULL DEFAULT 0, not_before REAL NOT NULL DEFAULT 0,
        token TEXT, lease_until REAL, message TEXT NOT NULL DEFAULT '',
        source_kind TEXT, updated_at REAL NOT NULL, PRIMARY KEY(kind,entity_id))""")
    store.connection.commit()
    columns = {r[1] for r in store.connection.execute("PRAGMA table_info(scoring_backfill_jobs)")}
    if "priority" not in columns:
        store._ensure_column("scoring_backfill_jobs", "priority", "INTEGER NOT NULL DEFAULT 0")
        store.connection.commit()


def enqueue_source_repair(store, entity_id, kind="artist", *, priority=1):
    setup(store)
    if kind not in {"artist", "opportunity"}:
        raise ValueError("Unknown evidence type.")
    if priority not in {1, 2}:
        raise ValueError("Unknown evidence priority.")
    document = document_for(store, kind, entity_id)
    if document is None:
        raise ValueError("A saved performer profile is required.")
    store.connection.execute("""INSERT INTO scoring_backfill_jobs(kind,entity_id,priority,updated_at)
        VALUES (?,?,?,?) ON CONFLICT(kind,entity_id) DO UPDATE SET
        priority=MAX(priority,excluded.priority),status=CASE WHEN status='running' THEN status ELSE 'queued' END,
        not_before=0,message='Checking saved source evidence.',updated_at=excluded.updated_at""", (kind, entity_id, priority, time.time()))
    store.connection.commit()


def artist_audit_needed(document):
    """Detect material omissions without inventing CV facts or scores."""
    events = document.get("private_scoring_facts", {}).get("events", [])
    training = {"vocational", "trainee", "short_course"}
    professional = {"professional", "soloist", "principal"}
    return bool((document.get("training") and not any(e.get("kind") in training for e in events))
                or (document.get("career", {}).get("professional_experience")
                    and not any(e.get("kind") in professional for e in events))
                or any(e.get("kind") in professional and e.get("performing") is None for e in events))


def document_for(store, kind, entity_id):
    if kind == "artist":
        artist = store.get_artist_for_user(entity_id)
        return artist["dna"] if artist else None
    row = store.connection.execute("SELECT opportunity_json FROM opportunities WHERE id=?", (entity_id,)).fetchone()
    value = json.loads(row[0]) if row else None
    return None if value and value.get("stageviva_admin", {}).get("deleted") else value


def enqueue_all(store):
    setup(store)
    count = 0
    for kind, query in (("artist", "SELECT u.id FROM users u JOIN artists a ON a.id=u.artist_id"),
                        ("opportunity", "SELECT id FROM opportunities ORDER BY visible DESC")):
        for row in store.connection.execute(query).fetchall():
            document = document_for(store, kind, row[0])
            if document is None:
                continue
            existing = store.connection.execute("SELECT source_signature,facts_json FROM evidence_assessments WHERE kind=? AND entity_id=?", (kind, row[0])).fetchone()
            current = bool(existing and existing[0] == document_signature(document)
                           and json.loads(existing[1]).get("provenance") == "source_checked"
                           and json.loads(existing[1]).get("engine_version") == "career-dna-v1")
            if current and kind == "opportunity":
                from institution_research import research_pairs
                for name, style in research_pairs(json.loads(existing[1])):
                    store.enqueue_institution_research(name, style, require_company_score=True)
            state = "complete" if current else "queued"
            inserted = store.connection.execute("""INSERT OR IGNORE INTO scoring_backfill_jobs
                (kind,entity_id,status,message,updated_at) VALUES (?,?,?,?,?)""",
                (kind, row[0], state, "Existing source assessment is current." if current else "Waiting for private analysis.", time.time()))
            count += inserted.rowcount
            if not current and not inserted.rowcount:
                # A completed v3 migration is not a completed career-v1 audit.
                # Requeue explicitly requested outdated records, never reset AI usage.
                updated = store.connection.execute("UPDATE scoring_backfill_jobs SET status='queued',not_before=0,message='Queued for the career rubric update.',updated_at=? WHERE kind=? AND entity_id=? AND status IN ('complete','needs_source','superseded','skipped')", (time.time(), kind, row[0]))
                count += updated.rowcount
    # Retry only previously blocked research, without touching completed ratings.
    if count:
        store.connection.execute("UPDATE scoring_institution_research SET status='queued',not_before=?,error=NULL WHERE status IN ('failed','paused')", (datetime.now(timezone.utc).isoformat(),))
        store.connection.execute("DELETE FROM app_settings WHERE key='institution-provider-pause'")
    store.connection.commit()
    return {"added": count, **status(store)}


def status(store):
    setup(store)
    counts = dict(store.connection.execute("SELECT status,COUNT(*) FROM scoring_backfill_jobs GROUP BY status").fetchall())
    jobs = [dict(r) for r in store.connection.execute("""SELECT j.kind,j.entity_id,j.status,j.message,j.source_kind,
        COALESCE(a.name,o.title,'Removed record') AS title FROM scoring_backfill_jobs j
        LEFT JOIN users u ON j.kind='artist' AND u.id=j.entity_id
        LEFT JOIN artists a ON a.id=u.artist_id
        LEFT JOIN opportunities o ON j.kind='opportunity' AND o.id=j.entity_id
        ORDER BY j.updated_at DESC LIMIT 100""")]
    paused = bool(store.connection.execute("SELECT 1 FROM app_settings WHERE key='scoring-backfill-paused' AND value='true'").fetchone())
    return {"counts": counts, "total": sum(counts.values()), "jobs": jobs, "paused": paused}


def source_for(store, kind, entity_id, document, cv_path):
    if kind == "artist":
        path = cv_path(entity_id)
        if path:
            from artist_intelligence import extract_cv_text
            try:
                text = extract_cv_text(str(path))
                if len(text.strip()) >= 40:
                    return text, "original_cv"
            except Exception:
                pass
        # Archived profile facts may be incomplete: do not call them original CV evidence.
        return json.dumps({k: document.get(k) for k in ("training", "career", "repertoire", "achievements", "disciplines")}, ensure_ascii=False)[:45000], "saved_profile"
    parts = []
    for source in document.get("stageviva_review", {}).get("sources", []) or []:
        if isinstance(source, dict) and isinstance(source.get("text"), str):
            parts.append(source["text"])
    if store.connection.execute("SELECT 1 FROM sqlite_master WHERE name='opportunity_imports'").fetchone():
        row = store.connection.execute("SELECT source_text,caption FROM opportunity_imports WHERE opportunity_id=? ORDER BY updated_at DESC LIMIT 1", (entity_id,)).fetchone()
        if row:
            parts.extend(str(t) for t in row if t)
    if parts:
        return "\n\n".join(dict.fromkeys(parts))[:60000], "saved_announcement"
    return json.dumps({k: document.get(k) for k in ("identity", "requirements", "classification", "description")}, ensure_ascii=False)[:45000], "saved_listing"


def extract_facts(source, kind, *, operation=OPERATION, operation_limit=DAILY_LIMIT, cv_path=None):
    reserve_ai_request(MODEL, operation, operation_limit=operation_limit)
    indexed = indexed_source(source)
    response = OpenAI(timeout=90, max_retries=0).responses.create(
        model=MODEL, max_output_tokens=7000,
        instructions=(ARTIST_EXTRACTION_INSTRUCTIONS if kind == "artist" else EXTRACTION_INSTRUCTIONS) + "\nReturn only the facts object (not a wrapper). Extract facts for " + kind + ".",
        input=__import__("artist_intelligence").cv_model_input(cv_path, indexed) if cv_path else indexed,
        **({"reasoning": {"effort": "low"}} if MODEL.startswith("gpt-5") else {}),
        text={"format": {"type": "json_schema", "name": "private_scoring_facts", "strict": True, "schema": ARTIST_FACTS_SCHEMA if kind == "artist" else FACTS_SCHEMA}})
    if response.status != "completed":
        raise ValueError("Analysis incomplete")
    return grounded_facts(json.loads(response.output_text), source)


def preserve_confirmations(facts, old):
    """Only transfer explicit user answers for the exact same evidenced credit."""
    result = copy.deepcopy(facts)
    for event in result.get("events", []):
        matches = [e for e in old.get("events", []) if e.get("style") == event.get("style")
                   and norm(e.get("institution")) == norm(event.get("institution"))
                   and {norm(q) for q in e.get("evidence", [])} & {norm(q) for q in event.get("evidence", [])}]
        if len(matches) == 1:
            previous = matches[0]
            fields = [k for k in previous.get("confirmed_fields", []) if k in {"kind", "paid", "performing", "start_date", "end_date", "style", "training_stage", "institution", "programme"}]
            if "kind" in fields:
                fields = list(set(fields) | {"paid", "performing"})
            event.update({k: previous[k] for k in fields if k in previous})
            event["confirmed_fields"] = fields
            event["deferred_fields"] = previous.get("deferred_fields", [])
    # Explicitly confirmed credits are never discarded because a fresh model
    # omitted them or chose a different quotation/id. They remain source-bound
    # to the unchanged public document checked by the worker.
    for previous in old.get("events", []):
        if not (previous.get("confirmed_fields") or previous.get("deferred_fields")):
            continue
        if not any(e.get("confirmed_fields") and e.get("style") == previous.get("style")
                   and norm(e.get("institution")) == norm(previous.get("institution"))
                   and {norm(q) for q in e.get("evidence", [])} & {norm(q) for q in previous.get("evidence", [])}
                   for e in result.get("events", [])):
            result.setdefault("events", []).append(copy.deepcopy(previous))
    return result


def process_next(database_path, cv_path, *, extractor=None):
    from storage import StageVivaStorage
    store = StageVivaStorage(database_path)
    setup(store)
    token = uuid.uuid4().hex
    try:
        db = store.connection
        paused = bool(db.execute("SELECT 1 FROM app_settings WHERE key='scoring-backfill-paused' AND value='true'").fetchone())
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        db.execute("UPDATE scoring_backfill_jobs SET status='queued',token=NULL WHERE status='running' AND lease_until<?", (now,))
        if db.execute("SELECT 1 FROM scoring_backfill_jobs WHERE status='running'").fetchone():
            db.rollback(); return False
        row = db.execute("""SELECT * FROM scoring_backfill_jobs WHERE status IN ('queued','paused') AND not_before<=? AND (priority>0 OR ?=0)
            AND NOT (kind='artist' AND EXISTS (SELECT 1 FROM cv_analysis_jobs c WHERE c.user_id=entity_id AND c.status='processing'))
            ORDER BY priority DESC,CASE kind WHEN 'artist' THEN 0 ELSE 1 END,updated_at LIMIT 1""", (now, int(paused))).fetchone()
        if not row:
            db.rollback(); return False
        priority = row["priority"]
        operation, operation_limit = ("artist_career_facts", 100) if priority == 2 else ("cv_scoring_evidence_repair", 20) if priority else (OPERATION, DAILY_LIMIT)
        if not background_allowance_available(MODEL, operation, operation_limit, reserve_for_users=0 if priority == 2 else 30):
            db.rollback(); return False
        kind, entity_id = row["kind"], row["entity_id"]
        db.execute("UPDATE scoring_backfill_jobs SET status='running',token=?,lease_until=?,attempts=attempts+1,updated_at=? WHERE kind=? AND entity_id=?", (token, now+600, now, kind, entity_id))
        db.commit()
        document = document_for(store, kind, entity_id)
        if document is None:
            db.execute("UPDATE scoring_backfill_jobs SET status='skipped',message='Record removed.',token=NULL WHERE token=?", (token,)); db.commit(); return True
        signature = document_signature(document)
        source, source_kind = source_for(store, kind, entity_id, document, cv_path)
        source_hash = hashlib.sha256(source.encode()).hexdigest()
    finally:
        store.close()
    try:
        facts = extractor(source, kind) if extractor else extract_facts(source, kind, operation=operation, operation_limit=operation_limit,
                     **({"cv_path": cv_path(entity_id)} if kind == "artist" and source_kind == "original_cv" else {}))
        facts["source_kind"] = source_kind
        if source_kind in {"saved_profile", "saved_listing"}:
            facts["provenance"] = "legacy_stored_reanalysis"
        store = StageVivaStorage(database_path)
        try:
            # Read back the source before acquiring the write lock (OCR can be slow).
            current = document_for(store, kind, entity_id)
            refreshed = source_for(store, kind, entity_id, current, cv_path)[0] if current else ""
            store.connection.execute("BEGIN IMMEDIATE")
            current = document_for(store, kind, entity_id)
            active = store.connection.execute("SELECT 1 FROM scoring_backfill_jobs WHERE token=? AND status='running'", (token,)).fetchone()
            if not active:
                store.connection.rollback(); return True
            # Matching can be waiting for this evidence/research. Only an active
            # CV extraction changes the source; blocking matching deadlocks both.
            uploading = kind == "artist" and store.connection.execute("SELECT 1 FROM cv_analysis_jobs WHERE user_id=? AND status='processing'", (entity_id,)).fetchone()
            if current is None or uploading or document_signature(current) != signature or hashlib.sha256(refreshed.encode()).hexdigest() != source_hash:
                state, message = "superseded", "Source changed during analysis; newer data was preserved."
            else:
                old = store.connection.execute("SELECT facts_json FROM evidence_assessments WHERE kind=? AND entity_id=?", (kind, entity_id)).fetchone()
                # A failed evidence check is not a new empty career. Keep the
                # prior source-bound assessment instead of erasing its facts.
                usable = bool(facts.get("events") or facts.get("requirements"))
                rejected = facts.get("grounding_report", {}).get("rejected", [])
                if not usable and rejected:
                    state, message = "needs_source", "Evidence references could not be validated. Previous assessment preserved; saved CV remains available."
                else:
                    facts = preserve_confirmations(facts, json.loads(old[0]) if old else {})
                    store.save_scoring_facts(kind, entity_id, facts, current, research_priority=2 if priority else 1)
                    state = "complete" if facts.get("events") or facts.get("requirements") else "needs_source"
                    message = "Private scores updated." if state == "complete" else "Source did not contain enough style evidence."
            store.connection.execute("UPDATE scoring_backfill_jobs SET status=?,message=?,source_kind=?,token=NULL,updated_at=? WHERE token=?", (state, message, source_kind, time.time(), token))
            store.connection.commit()
        finally:
            store.close()
    except Exception as error:
        store = StageVivaStorage(database_path)
        try:
            paused = isinstance(error, AIRequestsDisabledError)
            store.connection.execute("UPDATE scoring_backfill_jobs SET status=?,message=?,not_before=?,token=NULL,updated_at=? WHERE token=?",
                ("paused" if paused else "failed", "Waiting for AI allowance." if paused else "Analysis could not finish (" + type(error).__name__ + "). Input preserved; no automatic paid retry.", time.time()+3600, time.time(), token))
            store.connection.commit()
        finally:
            store.close()
    return True
