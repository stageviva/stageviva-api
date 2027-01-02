"""Explicit catalogue scope: promote own drafts as hidden, retire with audit."""
import hashlib
import json
from datetime import datetime, timezone
from typing import Annotated, Literal
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from research_drafts import DraftCreate, document, draft_revision


class Promote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(min_length=1, max_length=64)


class Retire(Promote):
    reason: Literal["duplicate", "expired"]
    evidence: str = Field(min_length=15, max_length=2000)
    duplicate_of: str | None = Field(default=None, max_length=200)


def register(app, CurrentUser, Storage, access, imports_dir):
    def require_manager(user: CurrentUser, storage: Storage):
        if not access(storage, user["id"])["can_manage_catalogue"]:
            raise HTTPException(403, "Catalogue management has not been granted.")
        return user
    Manager = Annotated[dict, Depends(require_manager)]

    @app.post("/research/drafts/{identifier}/catalogue")
    def promote(identifier: str, payload: Promote, user: Manager, storage: Storage):
        db = storage.connection
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute("SELECT value FROM app_settings WHERE key=?", ("research-draft:"+identifier,)).fetchone()
            if not row:
                raise HTTPException(404, "Draft not found.")
            entry = json.loads(row[0])
            if entry["actor"] != user["id"]:
                raise HTTPException(403, "Only your own drafts can be added to the catalogue.")
            if draft_revision(entry) != payload.revision:
                raise HTTPException(409, "Draft changed. Reload before continuing.")
            if entry.get("catalogue_opportunity_id"):
                db.rollback()
                return {"opportunity_id": entry["catalogue_opportunity_id"], "published": False, "already_created": True}
            draft = DraftCreate.model_validate(entry["input"])
            doc = document(draft)
            now = datetime.now(timezone.utc).isoformat()
            oid = "research_"+identifier
            # Unique intake identity: never upsert over another opportunity sharing a source homepage.
            url = "https://stageviva.com/research-drafts/"+identifier
            doc["research_draft"]["source_draft_id"] = identifier
            doc["research_draft"]["source_urls"] = draft.source_urls
            doc["research_draft"]["research_notes"] = draft.research_notes
            doc["stageviva_admin"] = {"created_by_researcher": user["id"], "created_at": now}
            db.execute("INSERT INTO opportunities(id,listing_url,title,source_name,source_url,category,opportunity_json,created_at,updated_at,visible,hidden_reason) VALUES(?,?,?,?,?,?,?,?,?,0,'manual')",
                       (oid,url,draft.title,"Dot research",(draft.source_urls or [draft.company_website])[0],"research",json.dumps(doc),now,now))
            # Draft levels are editorial estimates, not AI-derived company scores.
            # Persist them in the same canonical evidence store used by the editor.
            # Do not enqueue research or create a paid analysis merely to promote.
            from evidence_scoring import document_signature
            styles = doc["stageviva_workflow"]["styles"]
            facts = {"engine_version": "career-dna-v1", "company": draft.organisation or "unknown",
                     "equal_primary_disciplines": draft.equal_primary_disciplines,
                     "requirements": [{"style": r["style"], "primary": r["primary"],
                                       "importance": r["importance"], "level_wording": "unknown", "evidence": r["evidence"]} for r in styles],
                     "conditions": [{"name": name, "category": "other", "importance": importance,
                                     "operator": "unknown", "values": [], "evidence": [name], "role_group": "all"}
                                    for importance, names in (("mandatory", draft.mandatory_requirements), ("preferred", draft.preferred_requirements)) for name in names]}
            overrides = {r["style"]: {"row": r, "actor": user["id"], "source_signature": document_signature(doc)} for r in styles}
            db.execute("INSERT INTO evidence_assessments(kind,entity_id,facts_json,source_signature,overrides_json) VALUES('opportunity',?,?,?,?)",
                       (oid, json.dumps(facts), document_signature(doc), json.dumps(overrides)))
            entry["catalogue_opportunity_id"] = oid
            entry["catalogue_created_at"] = now
            db.execute("UPDATE app_settings SET value=? WHERE key=?", (json.dumps(entry),"research-draft:"+identifier))
            db.commit()
            return {"opportunity_id": oid, "published": False, "message": "Added to catalogue as not live. No matching or AI calls started."}
        except BaseException:
            db.rollback()
            raise

    @app.post("/research/opportunities/{identifier}/retire")
    def retire(identifier: str, payload: Retire, user: Manager, storage: Storage):
        item = storage.get_opportunity_for_admin(identifier)
        if not item:
            raise HTTPException(404, "Opportunity not found.")
        if payload.reason == "duplicate":
            kept = storage.get_opportunity_for_admin(payload.duplicate_of or "")
            if not kept or kept["id"] == identifier or kept["opportunity"].get("stageviva_admin",{}).get("deleted"):
                raise HTTPException(422, "Choose a different existing opportunity to keep.")
        from opportunity_imports import ImportQueue
        ImportQueue(storage, imports_dir() if callable(imports_dir) else imports_dir)
        # Storage validates revision under the same lock that hides and cancels jobs.
        try:
            ok = storage.bin_opportunity(identifier, expected_revision=payload.revision,
                research_audit={"actor":user["id"], "reason":payload.reason,"evidence":payload.evidence,
                                "duplicate_of":payload.duplicate_of,"at":datetime.now(timezone.utc).isoformat()})
        except ValueError as error:
            raise HTTPException(409, str(error))
        if not ok:
            raise HTTPException(404, "Opportunity not found.")
        return {"ok":True,"message":"Moved to bin; owner can restore. No permanent deletion."}
