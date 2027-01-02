"""Owner workspace. Dot is deliberately not authenticated or connected here."""

import copy
import json
from datetime import datetime, timezone
from pydantic import BaseModel, Field
from fastapi import HTTPException
from opportunity_workspace import (
    CONTRACTS,
    VERSION,
    decorate,
    workspace_record,
    essentials,
    invalid_reason,
    value,
)
from opportunity_presentation import opportunity_card, opportunity_detail
from matching_policy import priority
from opportunity_overrides import lock_changes
from evidence_scoring import document_signature
from career_fact_normalisation import normalise as normalise_facts


class WorkspaceSave(BaseModel):
    revision: str
    assessment_revision: str | None = None
    opportunity: dict | None = None
    styles: list[dict] | None = None
    conditions: list[dict] | None = None
    equal_primary_disciplines: bool = False
    completion: str = Field(pattern="^(missing_info|complete)$")
    publish: bool | None = None
    resolve_conflicts: bool = False
    research_note: str = Field(default="", max_length=3000)


def register(app, OwnerUser, Storage, admin_view, imports_dir):
    def load(storage, identifier):
        item = storage.get_opportunity_for_admin(identifier)
        if not item or item["opportunity"].get("stageviva_admin", {}).get("deleted"):
            raise HTTPException(404, "Opportunity not found.")
        assessment = storage.get_evidence_assessment(
            "opportunity", identifier, item["opportunity"]
        )
        record = workspace_record(item, assessment)
        return item, assessment, record

    def response(item, assessment, record, detail=True):
        d = record["opportunity"]
        match_item = {
            "opportunity_id": item["id"],
            "opportunity": d,
            "match": {},
            "listing_url": item.get("listing_url", ""),
        }
        return {
            "opportunity_id": item["id"],
            "title": item.get("title", ""),
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
            "gender": value(d, "requirements", "physical", "gender_requirement")
            or "Not specified",
            "source_method": (
                "Screenshot/post import"
                if d.get("stageviva_review", {}).get("import_id")
                else (
                    "Manual"
                    if d.get("stageviva_admin", {}).get("manual")
                    else "Automatic source"
                )
            ),
            "workspace": {k: v for k, v in record.items() if k != "opportunity"},
            "card": opportunity_card(match_item),
            **(
                {
                    "opportunity": d,
                    "assessment": assessment,
                    "preview": opportunity_detail(match_item),
                    "dot_connected": False,
                }
                if detail
                else {}
            ),
        }

    @app.get("/admin/opportunity-workspace")
    def catalogue(
        owner: OwnerUser, storage: Storage, limit: int = 200, offset: int = 0
    ):
        items = [
            i
            for i in storage.list_all_opportunities()
            if not i["opportunity"].get("stageviva_admin", {}).get("deleted")
        ]
        rows = []
        for item in items[max(0, offset) : max(0, offset) + min(200, max(1, limit))]:
            if item["opportunity"].get("stageviva_admin", {}).get("deleted"):
                continue
            assessment = storage.get_evidence_assessment(
                "opportunity", item["id"], item["opportunity"]
            )
            rows.append(
                response(item, assessment, workspace_record(item, assessment), False)
            )
        return {
            "items": rows,
            "total": len(items),
            "offset": max(0, offset),
            "limit": min(200, max(1, limit)),
            "dot_connected": False,
            "version": VERSION,
        }

    @app.get("/admin/opportunities/{identifier}/workspace")
    def detail(identifier: str, owner: OwnerUser, storage: Storage):
        return response(*load(storage, identifier))

    @app.patch("/admin/opportunities/{identifier}/workspace")
    def save(
        identifier: str, payload: WorkspaceSave, owner: OwnerUser, storage: Storage
    ):
        from career_dna import discipline
        from style_assessment import normalise_assessment

        item, assessment, record = load(storage, identifier)
        if record["revision"] != payload.revision:
            raise HTTPException(
                409, "This opportunity changed. Reload it before saving."
            )
        if (
            payload.styles is not None
            and payload.assessment_revision
            and payload.assessment_revision != assessment["calculation_signature"]
        ):
            raise HTTPException(
                409, "Institution evidence or scores changed. Reload before saving."
            )
        d = copy.deepcopy(
            payload.opportunity
            if payload.opportunity is not None
            else item["opportunity"]
        )
        # Source files, previous evidence and soft-deletion flags are not writable through this endpoint.
        for key in ("stageviva_review", "stageviva_admin"):
            if key in item["opportunity"]:
                d[key] = copy.deepcopy(item["opportunity"][key])
        if any(
            not isinstance(d.get(k, {}), dict)
            for k in (
                "classification",
                "identity",
                "application",
                "location",
                "dates",
                "source",
            )
        ):
            raise HTTPException(422, "Opportunity sections must be objects.")
        types = d.get("classification", {}).get("contract_types", [])
        if not isinstance(types, list):
            raise HTTPException(422, "Choose contract types from the list.")
        if len(types) > 2 or any(t not in CONTRACTS for t in types):
            raise HTTPException(
                422, "Choose one or at most two recognised contract types."
            )
        if d.get("classification", {}).get("payment_status", "not_specified") not in {
            "paid",
            "unpaid",
            "not_specified",
        } or d.get("classification", {}).get("call_type", "unknown") not in {
            "open",
            "private",
            "unknown",
        }:
            raise HTTPException(422, "Choose a valid payment and call type.")
        rows = (
            payload.styles
            if payload.styles is not None
            else assessment.get("styles", [])
        )
        if (
            len(rows) > 10
            or len({discipline(r.get("style")) for r in rows}) != len(rows)
            or any(not discipline(r.get("style")) for r in rows)
        ):
            raise HTTPException(
                422, "Each of the ten disciplines can appear only once."
            )
        primary = [r for r in rows if priority(r) == "primary"]
        secondary = [r for r in rows if priority(r) == "secondary"]
        if (
            len(primary) > 3
            or len(secondary) > 3
            or (len(primary) == 3 and not payload.equal_primary_disciplines)
        ):
            raise HTTPException(
                422,
                "Use up to two primary disciplines, or three only when equally important; at most three secondary.",
            )
        for r in rows:
            if r.get("score") is not None and (
                type(r["score"]) is not int
                or not 1 <= r["score"] <= 100
                or not r.get("reason")
                or not r.get("evidence")
            ):
                raise HTTPException(
                    422,
                    "Each scored discipline needs a 1–100 integer, reason and evidence.",
                )
        conditions = (
            payload.conditions
            if payload.conditions is not None
            else assessment.get("facts", {}).get("conditions", [])
        )
        if len(conditions) > 40:
            raise HTTPException(422, "Too many requirements.")
        for c in conditions:
            if (
                c.get("importance") not in {"mandatory", "preferred", "unknown"}
                or not isinstance(c.get("values", []), list)
                or not all(isinstance(v, str) for v in c.get("values", []))
                or c.get("operator")
                not in {
                    "present",
                    "minimum",
                    "maximum",
                    "range",
                    "one_of",
                    "before",
                    "unknown",
                }
                or not c.get("name")
                or not c.get("evidence")
            ):
                raise HTTPException(
                    422, "Requirements need a name, importance, operator and evidence."
                )
        facts = copy.deepcopy(assessment.get("facts", {}))
        facts.update(
            engine_version="career-dna-v1",
            equal_primary_disciplines=payload.equal_primary_disciplines,
            conditions=conditions,
        )
        workflow = d.setdefault("stageviva_workflow", {})
        workflow.update(
            version=VERSION,
            completion=payload.completion,
            equal_primary_disciplines=payload.equal_primary_disciplines,
        )
        history = workflow.setdefault("history", [])
        history.append(
            {
                "actor": owner["id"],
                "at": datetime.now(timezone.utc).isoformat(),
                "completion": payload.completion,
                "note": payload.research_note,
            }
        )
        workflow["history"] = history[-30:]
        if owner.get("research_publisher"):
            d.setdefault("research_draft", {}).update(status="published", visible=True, published=True,
                                                      source_status="editorially_verified")
        if owner.get("research_editor"):
            from opportunity_overrides import changes
            def path_value(doc, path):
                for key in path.split("."):
                    doc = doc.get(key) if isinstance(doc, dict) else None
                return doc
            changed = changes(item["opportunity"], d)
            audit = d.setdefault("stageviva_admin", {}).setdefault("research_edit_audit", [])
            audit.append({
                "actor": owner["id"], "at": datetime.now(timezone.utc).isoformat(),
                "revision": payload.revision, "note": payload.research_note,
                "fields": {path: {"before": path_value(item["opportunity"], path), "after": path_value(d, path)} for path in changed},
                "styles_before": assessment.get("styles", []), "styles_after": rows,
                "conditions_before": assessment.get("facts", {}).get("conditions", []), "conditions_after": conditions,
            })
            d["stageviva_admin"]["research_edit_audit"] = audit[-30:]
        workflow["styles"] = copy.deepcopy(rows)
        d.pop("private_scoring_facts", None)
        d = decorate(d, assessment={"styles": rows, "facts": facts})
        d = lock_changes(
            item["opportunity"], d, owner["id"], datetime.now(timezone.utc).isoformat()
        )
        missing = [r["label"] for r in essentials(d) if not r["complete"]]
        publish = item["visible"] if payload.publish is None else payload.publish
        publishing = bool(publish and not item["visible"])
        invalid = invalid_reason(d)
        conflicts = d.get("stageviva_review", {}).get("conflicts", [])
        if conflicts and payload.resolve_conflicts:
            d["stageviva_review"]["resolved_conflicts"] = {
                "values": conflicts,
                "actor": owner["id"],
                "at": datetime.now(timezone.utc).isoformat(),
            }
            d["stageviva_review"]["conflicts"] = []
        elif conflicts and publishing:
            raise HTTPException(
                422, "Resolve the conflicting source details before publishing."
            )
        previous_missing = {row["label"] for row in record["essentials"] if not row["complete"]}
        newly_missing = [label for label in missing if label not in previous_missing]
        newly_invalid = invalid if invalid != invalid_reason(record["opportunity"]) else None
        if publish and ((publishing and (missing or invalid)) or newly_missing or newly_invalid):
            raise HTTPException(
                422,
                {
                    "message": "This opportunity cannot go live yet." if publishing else "This edit would remove essential information or make the existing opportunity invalid.",
                    "missing": missing if publishing else newly_missing,
                    "invalid_reason": invalid if publishing else newly_invalid,
                },
            )
        if payload.completion == "complete" and (conflicts or missing or invalid):
            raise HTTPException(422, "This opportunity still has unresolved details. Save as Missing info instead; its Live/Not live state will be kept.")
        # Preserve evidence metadata in the supplied document; only explicit owner changes become overrides.
        # Commit facts, manual score overrides and the public listing together.
        try:
            storage.connection.execute("BEGIN IMMEDIATE")
            latest = storage.get_opportunity_for_admin(identifier)
            if (not latest or latest["opportunity"] != item["opportunity"]
                    or latest["visible"] != item["visible"]
                    or latest.get("hidden_reason") != item.get("hidden_reason")):
                raise HTTPException(
                    409, "This opportunity changed. Reload before saving."
                )
            if owner.get("research_publisher"):
                from research_publication import validate
                validate(storage, owner["id"], latest, storage.get_evidence_assessment("opportunity", identifier, latest["opportunity"], repair=False))
                storage.connection.execute("INSERT INTO app_settings(key,value) VALUES(?,?)",
                    ("research-publication:"+identifier, json.dumps({"actor": owner["id"], "owner_test_by": owner.get("owner_test_by"), "at": datetime.now(timezone.utc).isoformat(), "revision": payload.revision})))
                source_draft_id = latest["opportunity"].get("research_draft", {}).get("source_draft_id")
                draft_key = "research-draft:" + str(source_draft_id)
                draft_row = storage.connection.execute("SELECT value FROM app_settings WHERE key=?", (draft_key,)).fetchone()
                if draft_row:
                    draft_entry = json.loads(draft_row[0])
                    draft_entry.update(status="published", visible=True, published=True, published_at=datetime.now(timezone.utc).isoformat())
                    storage.connection.execute("UPDATE app_settings SET value=? WHERE key=?", (json.dumps(draft_entry), draft_key))
            facts = normalise_facts(facts)
            storage.save_scoring_facts("opportunity", identifier, facts, d)
            saved_record = storage.connection.execute(
                "SELECT overrides_json,history_json FROM evidence_assessments WHERE kind='opportunity' AND entity_id=?",
                (identifier,),
            ).fetchone()
            overrides = json.loads(saved_record[0]) if saved_record else {}
            if payload.styles is not None:
                calculated = {
                    r["style"]: r for r in assessment.get("calculated_styles", [])
                }
                before = {r["style"]: r for r in assessment.get("styles", [])}
                keys = (
                    "score",
                    "confidence",
                    "importance",
                    "primary",
                    "reason",
                    "evidence",
                    "role_group",
                )
                for r in rows:
                    style = discipline(r["style"])
                    if any(r.get(k) != before.get(style, {}).get(k) for k in keys):
                        overrides[style] = {
                            "row": {**r, "style": style},
                            "actor": owner["id"],
                            "source_signature": document_signature(d),
                        }
                for style in before.keys() - {discipline(r["style"]) for r in rows}:
                    overrides[style] = {
                        "row": {
                            **before[style],
                            "score": None,
                            "primary": None,
                            "importance": "not_applicable",
                            "removed": True,
                        },
                        "actor": owner["id"],
                        "source_signature": document_signature(d),
                    }
            # Keep unchanged overrides valid after owner edits to public fields.
            for override in overrides.values():
                override["source_signature"] = document_signature(d)
            history = (json.loads(saved_record[1]) if saved_record else []) + [
                {
                    "actor": owner["id"],
                    "at": datetime.now(timezone.utc).isoformat(),
                    "styles": assessment.get("styles", []),
                }
            ]
            storage.connection.execute(
                "UPDATE evidence_assessments SET overrides_json=?,history_json=? WHERE kind='opportunity' AND entity_id=?",
                (json.dumps(overrides), json.dumps(history[-20:]), identifier),
            )
            from opportunity_workspace import value

            storage.connection.execute(
                "UPDATE opportunities SET opportunity_json=?,title=?,visible=?,hidden_reason=?,updated_at=? WHERE id=?",
                (
                    json.dumps(d, ensure_ascii=False),
                    str(value(d, "identity", "title") or item["title"]),
                    int(publish),
                    None if publish else "needs_information",
                    datetime.now(timezone.utc).isoformat(),
                    identifier,
                ),
            )
            storage.connection.commit()
        except Exception:
            storage.connection.rollback()
            raise
        # Saved numeric matches are recomputed by the shared deterministic read path when enabled.
        return response(*load(storage, identifier))

    @app.post("/admin/opportunity-workspace/clear-invalid")
    def clear_invalid(owner: OwnerUser, storage: Storage):
        from opportunity_imports import ImportQueue

        ImportQueue(storage, imports_dir)
        count = 0
        for item in storage.list_all_opportunities():
            if item["opportunity"].get("stageviva_admin", {}).get("deleted"):
                continue
            if invalid_reason(item["opportunity"]):
                count += int(storage.bin_opportunity(item["id"]))
        return {
            "removed": count,
            "recoverable": True,
            "message": "Removed from catalogue. Records remain recoverable in the existing bin.",
        }

    @app.get("/admin/dot/readiness")
    def dot_readiness(owner: OwnerUser):
        return {
            "connected": False,
            "version": VERSION,
            "workflow": "missing essentials first, then live missing info",
            "required_capabilities": [
                "read sources and screenshots",
                "source-grounded research",
                "shared institution cache",
                "conditional revision writes",
                "respect owner overrides",
                "bounded retries",
                "report unavailable admin tools",
            ],
            "message": "Review the Dot briefing and test the workspace before enabling any integration.",
        }

    return save
