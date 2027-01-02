"""Validated, revocable publication of a researcher's own catalogue drafts."""
from typing import Annotated
from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from opportunity_workspace import workspace_record, value, known
from opportunity_workspace_api import WorkspaceSave


class Publish(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(min_length=1, max_length=64)
    note: str = Field(min_length=10, max_length=3000)


def validate(storage, user_id, item, assessment):
    from research_access import access
    from matching_readiness import inspect
    permission = access(storage, user_id)
    if not permission["can_publish_catalogue"]:
        raise HTTPException(403, "Validated publication has not been granted or has been revoked.")
    admin = item["opportunity"].get("stageviva_admin", {})
    if admin.get("created_by_researcher") != user_id or not item["opportunity"].get("research_draft", {}).get("source_draft_id"):
        raise HTTPException(403, "This permission only publishes your own research drafts.")
    checks = inspect(item, assessment)
    blockers = [b for b in checks["blockers"] if b not in {"Not live", "Hidden: manual", "Hidden: needs_information"}]
    if blockers:
        raise HTTPException(422, {"message": "This opportunity cannot go live yet.", "missing": blockers})
    if storage.duplicate_of(item, exclude_id=item["id"]) or storage.deleted_duplicate_of(item) or exact_research_duplicate(storage, item):
        raise HTTPException(422, "A matching live or retired opportunity already exists. Review the duplicate before publishing.")
    if permission["publications_used"] >= permission["publication_limit"]:
        raise HTTPException(403, "The publication trial limit has been reached. The owner must extend it before another publication.")
    if storage.connection.execute("SELECT 1 FROM app_settings WHERE key=?", ("research-publication:"+item["id"],)).fetchone():
        raise HTTPException(422, "This opportunity was published and then withdrawn. Ask the owner before republishing.")


def exact_research_duplicate(storage, item):
    """Draft intake URLs are unique; equal employer/title/date still identify a repost."""
    doc = item["opportunity"]
    employer = value(doc, "identity", "organisation")
    if not known(employer):
        return False
    ids = storage.connection.execute("SELECT id FROM opportunities WHERE lower(title)=lower(?) AND id<>? AND (visible=1 OR COALESCE(json_extract(opportunity_json,'$.stageviva_admin.deleted'),0)=1)", (item["title"], item["id"])).fetchall()
    for row in ids:
        other = storage.get_opportunity_for_admin(row[0])["opportunity"]
        if str(value(other, "identity", "organisation") or "").casefold() != employer.casefold():
            continue
        anchors = [(value(doc, "dates", k), value(other, "dates", k)) for k in ("application_deadline", "audition_dates", "contract_start")]
        meaningful = [(a,b) for a,b in anchors if a and b and a not in ("unknown", "not specified") and b not in ("unknown", "not specified")]
        if meaningful and all(a == b for a,b in meaningful):
            return True
    return False


def register(app, CurrentUser, OwnerUser, Storage, access, scrub, workspace_save):
    def require_publisher(user: CurrentUser, storage: Storage):
        if not access(storage, user["id"])["can_publish_catalogue"]:
            raise HTTPException(403, "Validated publication has not been granted or has been revoked.")
        return user
    Publisher = Annotated[dict, Depends(require_publisher)]

    def publish(identifier, payload, user, storage):
        if not access(storage, user["id"])["can_publish_catalogue"]:
            raise HTTPException(403, "Validated publication has not been granted or has been revoked.")
        item = storage.get_opportunity_for_admin(identifier)
        if not item or item["opportunity"].get("stageviva_admin", {}).get("deleted"):
            raise HTTPException(404, "Opportunity not found.")
        scores = storage.get_evidence_assessment("opportunity", identifier, item["opportunity"], repair=False)
        record = workspace_record(item, scores)
        if item["visible"]:
            saved = storage.connection.execute("SELECT 1 FROM app_settings WHERE key=? AND json_extract(value,'$.actor')=?", ("research-publication:"+identifier, user["id"])).fetchone()
            if saved:
                return JSONResponse({"published": True, "already_published": True, "opportunity_id": identifier})
        if record["revision"] != payload.revision:
            raise HTTPException(409, "This opportunity changed. Reload before publishing.")
        validate(storage, user["id"], item, scores)
        saved = workspace_save(identifier, WorkspaceSave(revision=payload.revision, completion=record["completion"],
                               publish=True, equal_primary_disciplines=scores.get("facts", {}).get("equal_primary_disciplines", False),
                               research_note=payload.note), {**user, "research_editor": True, "research_publisher": True}, storage)
        return JSONResponse(scrub({"published": saved["workspace"]["live"], "opportunity_id": identifier,
                                  "message": "Published and verified Live. Other opportunities were not changed."}))

    @app.post("/research/opportunities/{identifier}/publish")
    def researcher_publish(identifier: str, payload: Publish, user: Publisher, storage: Storage):
        return publish(identifier, payload, user, storage)

    @app.post("/admin/research-access/{user_id}/publish-test/{identifier}")
    def owner_test(user_id: str, identifier: str, payload: Publish, owner: OwnerUser, storage: Storage):
        user = storage.get_user(user_id)
        if not user:
            raise HTTPException(404, "Research account not found.")
        # The owner exercises exactly the same bounded researcher policy.
        return publish(identifier, payload, {**user, "owner_test_by": owner["id"]}, storage)
