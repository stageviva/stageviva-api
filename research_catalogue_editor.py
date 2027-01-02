"""Revocable catalogue editing, with no publication or member-data permissions."""
import copy
import json
from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from opportunity_overrides import EDITABLE_SECTIONS, changes
from opportunity_presentation import opportunity_detail
from opportunity_quality import valid_application_email
from opportunity_workspace import workspace_record, value
from opportunity_workspace_api import WorkspaceSave
from public_source import public_url


class ResearchEdit(WorkspaceSave):
    model_config = ConfigDict(extra="forbid")
    publish: None = None
    resolve_conflicts: Literal[False] = False
    research_note: str = Field(min_length=10, max_length=3000)


class ResearchPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str
    opportunity: dict


def register(app, CurrentUser, Storage, access, scrub, workspace_save):
    def require_editor(user: CurrentUser, storage: Storage):
        if not access(storage, user["id"])["can_edit_catalogue"]:
            raise HTTPException(403, "Editing existing opportunities has not been granted or has been revoked.")
        return user
    Editor = Annotated[dict, Depends(require_editor)]

    def response(data):
        return JSONResponse(scrub(data), headers={"Cache-Control": "private, no-store"})

    def load(storage, identifier):
        item = storage.get_opportunity_for_admin(identifier)
        if not item or item["opportunity"].get("stageviva_admin", {}).get("deleted"):
            raise HTTPException(404, "Opportunity not found.")
        scores = storage.get_evidence_assessment("opportunity", identifier, item["opportunity"], repair=False)
        record = workspace_record(item, scores)
        return item, scores, record

    def candidate(item, supplied, actor):
        result = copy.deepcopy(item["opportunity"])
        if supplied is not None:
            for key in EDITABLE_SECTIONS:
                if key in supplied:
                    if not isinstance(supplied[key], dict):
                        raise HTTPException(422, "Opportunity sections must be objects.")
                    result[key] = copy.deepcopy(supplied[key])
        altered = changes(item["opportunity"], result)
        locks = item["opportunity"].get("stageviva_admin", {}).get("field_locks", {})
        blocked = [path for path, lock in locks.items() if lock.get("actor") != actor and
                   any(path == change or path.startswith(change + ".") or change.startswith(path + ".") for change in altered)]
        if blocked:
            raise HTTPException(409, {"message": "These fields were explicitly corrected by another editor. Submit a proposal instead.", "fields": blocked})
        for section, key in (("application", "application_url"), ("application", "form_url"), ("source", "official_url")):
            url = value(result, section, key)
            if url and url not in {"unknown", "Not specified", "not specified"} and url != value(item["opportunity"], section, key) and not public_url(str(url)):
                raise HTTPException(422, "Use public HTTP(S) application and company links.")
        email = value(result, "application", "email")
        if email and email not in {"unknown", "Not specified", "not specified"} and email != value(item["opportunity"], "application", "email") and not valid_application_email(str(email)):
            raise HTTPException(422, "Enter a complete application email address.")
        return result

    @app.get("/research/opportunities/{identifier}/workspace")
    def detail(identifier: str, user: Editor, storage: Storage):
        item, assessment, record = load(storage, identifier)
        return response({"opportunity_id": identifier, "title": item["title"],
                         "workspace": {key: val for key, val in record.items() if key != "opportunity"},
                         "opportunity": record["opportunity"], "assessment": assessment,
                         "preview": opportunity_detail({"opportunity_id": identifier, "opportunity": record["opportunity"], "match": {}, "listing_url": item.get("listing_url", "")}),
                         "can_edit": True, "can_publish": False})

    @app.post("/research/opportunities/{identifier}/preview")
    def preview(identifier: str, payload: ResearchPreview, user: Editor, storage: Storage):
        item, assessment, record = load(storage, identifier)
        if payload.revision != record["revision"]:
            raise HTTPException(409, "This opportunity changed. Reload before editing.")
        doc = candidate(item, payload.opportunity, user["id"])
        return response(opportunity_detail({"opportunity_id": identifier, "opportunity": doc, "match": {}, "listing_url": item.get("listing_url", "")}))

    @app.patch("/research/opportunities/{identifier}/workspace")
    def save(identifier: str, payload: ResearchEdit, user: Editor, storage: Storage):
        if workspace_save is None:
            raise HTTPException(503, "The shared opportunity editor is not connected.")
        item, assessment, record = load(storage, identifier)
        if record["revision"] != payload.revision:
            raise HTTPException(409, "This opportunity changed. Reload before saving.")
        if payload.styles is not None:
            if not payload.assessment_revision or payload.assessment_revision != assessment["calculation_signature"]:
                raise HTTPException(409, "Reload the current scoring evidence before saving disciplines.")
            saved = storage.connection.execute("SELECT overrides_json FROM evidence_assessments WHERE kind='opportunity' AND entity_id=?", (identifier,)).fetchone()
            overrides = json.loads(saved[0]) if saved else {}
            proposed = {row.get("style"): row for row in payload.styles}
            keys = ("score", "primary", "importance", "confidence", "reason", "evidence", "role_group")
            for row in assessment.get("styles", []):
                override = overrides.get(row["style"], {})
                if override and override.get("actor") != user["id"] and any(row.get(key) != proposed.get(row["style"], {}).get(key) for key in keys):
                    raise HTTPException(409, "A discipline was explicitly corrected by another editor. Submit a proposal instead.")
        doc = candidate(item, payload.opportunity, user["id"])
        safe = WorkspaceSave(**{**payload.model_dump(), "opportunity": doc, "publish": None})
        result = workspace_save(identifier, safe, {**user, "research_editor": True}, storage)
        return response({**result, "can_edit": True, "can_publish": False})
