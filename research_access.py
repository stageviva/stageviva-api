"""Revocable research access with a separate, optional proposal-only scope."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from opportunity_workspace import workspace_record
from opportunity_presentation import opportunity_detail

ROLE = "dot_reviewer"
SCOPES = ["opportunities:read", "institutions:read", "opportunity_sources:read"]
PRIVATE_KEYS = {"actor", "owner_id", "user_id", "created_by", "updated_by", "audit", "confirmation_audit", "history", "lease_token", "token", "password", "access_token", "refresh_token", "images_json"}


def access(storage, user_id):
    row = storage.connection.execute("SELECT value FROM app_settings WHERE key=?", (f"research-access:{user_id}",)).fetchone()
    try:
        saved = json.loads(row[0]) if row else {}
    except (ValueError, TypeError):
        saved = {}
    enabled = saved.get("enabled") is True
    propose = enabled and saved.get("submit_proposals") is True
    drafts = enabled and saved.get("create_drafts") is True
    manage = enabled and saved.get("manage_catalogue") is True
    edit = enabled and saved.get("edit_catalogue") is True
    publish = enabled and saved.get("publish_catalogue") is True
    used = storage.connection.execute("SELECT COUNT(*) FROM app_settings WHERE key LIKE 'research-publication:%' AND json_extract(value,'$.actor')=?", (user_id,)).fetchone()[0]
    return {"role": ROLE if enabled else None, "read_only": not (propose or drafts or manage or edit or publish),
            "can_publish_catalogue": publish, "publication_limit": saved.get("publication_limit", 1), "publications_used": used,
            "can_edit_catalogue": edit,
            "can_submit_proposals": propose, "can_create_drafts": drafts, "can_manage_catalogue": manage,
            "scopes": [*SCOPES, *(["research:propose"] if propose else []), *(["opportunities:draft:create"] if drafts else []), *(["opportunities:catalogue:manage"] if manage else []), *(["opportunities:catalogue:edit"] if edit else []), *(["opportunities:catalogue:publish"] if publish else [])] if enabled else [], "enabled": enabled}


def scrub(data):
    if isinstance(data, dict):
        return {key: scrub(value) for key, value in data.items() if key not in PRIVATE_KEYS}
    if isinstance(data, list):
        return [scrub(value) for value in data]
    return data


class ResearchAccessChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    submit_proposals: bool | None = None
    create_drafts: bool | None = None
    manage_catalogue: bool | None = None
    edit_catalogue: bool | None = None
    publish_catalogue: bool | None = None
    publication_limit: int | None = Field(default=None, ge=1, le=1000)


def register(app, CurrentUser, OwnerUser, Storage, imports_dir, is_owner_email, workspace_save=None):
    def require_reader(user: CurrentUser, storage: Storage):
        if not access(storage, user["id"])["enabled"]:
            raise HTTPException(403, "Research access has not been granted or has been revoked.")
        storage.connection.execute("PRAGMA query_only=ON")
        return user

    Reader = Annotated[dict, Depends(require_reader)]

    def result(data):
        return JSONResponse(scrub(data), headers={"Cache-Control": "private, no-store"})

    def load(storage, identifier):
        item = storage.get_opportunity_for_admin(identifier)
        if not item or item["opportunity"].get("stageviva_admin", {}).get("deleted"):
            raise HTTPException(404, "Opportunity not found.")
        return item

    def sources(storage, identifier):
        # Never construct ImportQueue here: its constructor can migrate/repair data.
        if not storage.connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='opportunity_imports'").fetchone():
            return None
        row = storage.connection.execute("SELECT * FROM opportunity_imports WHERE opportunity_id=? ORDER BY created_at DESC LIMIT 1", (identifier,)).fetchone()
        return dict(row) if row else None

    def assessment(storage, item):
        return storage.get_evidence_assessment("opportunity", item["id"], item["opportunity"], repair=False)

    @app.get("/admin/research-access/{user_id}")
    def get_access(user_id: str, owner: OwnerUser, storage: Storage):
        if not storage.get_user(user_id):
            raise HTTPException(404, "Account not found.")
        return result(access(storage, user_id))

    @app.put("/admin/research-access/{user_id}")
    def change_access(user_id: str, payload: ResearchAccessChange, owner: OwnerUser, storage: Storage):
        target = storage.get_user(user_id)
        if not target:
            raise HTTPException(404, "Create the independent StageViva account before granting access.")
        if is_owner_email(target["email"]):
            raise HTTPException(422, f"{target['email']} is configured as a StageViva founder account. Choose an independent account.")
        if target.get("membership_tier") == "admin":
            raise HTTPException(422, f"{target['email']} has Admin membership. Choose an independent account with Free membership.")
        key = f"research-access:{user_id}"
        previous = storage.connection.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
        saved = json.loads(previous[0]) if previous else {}
        propose = payload.submit_proposals if payload.submit_proposals is not None else saved.get("submit_proposals", False)
        drafts = payload.create_drafts if payload.create_drafts is not None else saved.get("create_drafts", False)
        manage = payload.manage_catalogue if payload.manage_catalogue is not None else saved.get("manage_catalogue", False)
        edit = payload.edit_catalogue if payload.edit_catalogue is not None else saved.get("edit_catalogue", False)
        publish = payload.publish_catalogue if payload.publish_catalogue is not None else saved.get("publish_catalogue", False)
        entry = {"publish_catalogue": payload.enabled and publish, "publication_limit": payload.publication_limit if payload.publication_limit is not None else saved.get("publication_limit", 1), "edit_catalogue": payload.enabled and edit, "manage_catalogue": payload.enabled and manage, "actor": owner["id"], "enabled": payload.enabled, "submit_proposals": payload.enabled and propose, "create_drafts": payload.enabled and drafts, "at": datetime.now(timezone.utc).isoformat()}
        saved = {**entry, "audit": [*saved.get("audit", []), entry][-50:]}
        storage.connection.execute("INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(saved)))
        storage.connection.commit()
        return result(access(storage, user_id))

    @app.get("/research/access")
    def my_access(user: Reader, storage: Storage):
        return result(access(storage, user["id"]))

    @app.get("/research/opportunities")
    def catalogue(user: Reader, storage: Storage, limit: int = 50, offset: int = 0):
        limit, offset = min(100, max(1, limit)), max(0, offset)
        # Load only the requested page. Source/history-heavy documents from
        # every other page must not be decoded on each research list refresh.
        where = "COALESCE(json_extract(opportunity_json,'$.stageviva_admin.deleted'),0)=0"
        total = storage.connection.execute(f"SELECT COUNT(*) FROM opportunities WHERE {where}").fetchone()[0]
        identifiers = storage.connection.execute(f"SELECT id FROM opportunities WHERE {where} ORDER BY updated_at DESC,id LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        rows = []
        for identifier in identifiers:
            item = storage.get_opportunity_for_admin(identifier[0])
            record = workspace_record(item, assessment(storage, item))
            rows.append({"opportunity_id": item["id"], "title": item["title"], "updated_at": item.get("updated_at"), "workspace": {key: value for key, value in record.items() if key != "opportunity"}})
        return result({"items": rows, "total": total, "offset": offset, "limit": limit, "read_only": True})

    @app.get("/research/opportunities/{identifier}")
    def detail(identifier: str, user: Reader, storage: Storage):
        item = load(storage, identifier)
        scores = assessment(storage, item)
        record = workspace_record(item, scores)
        job = sources(storage, identifier)
        count = len(json.loads(job["images_json"])) if job else 0
        return result({"opportunity_id": identifier, "title": item["title"], "read_only": True,
                       "workspace": {key: value for key, value in record.items() if key != "opportunity"},
                       "opportunity": record["opportunity"], "assessment": scores,
                       "preview": opportunity_detail({"opportunity_id": identifier, "opportunity": record["opportunity"], "match": {}, "listing_url": item.get("listing_url", "")}),
                       "sources": {"caption": job.get("caption", "") if job else "", "read_text": job.get("source_text", "") if job else "",
                                   "source_url": job.get("source_url", "") if job else item.get("source_url", ""),
                                   "reference_url": job.get("reference_url", "") if job else "",
                                   "screenshots": [f"/research/opportunities/{identifier}/screenshots/{index}" for index in range(count)]}})

    @app.get("/research/opportunities/{identifier}/screenshots/{index}")
    def screenshot(identifier: str, index: int, user: Reader, storage: Storage):
        load(storage, identifier)
        job = sources(storage, identifier)
        images = json.loads(job["images_json"]) if job else []
        if index < 0 or index >= len(images):
            raise HTTPException(404, "Screenshot not found.")
        root = Path(imports_dir() if callable(imports_dir) else imports_dir).resolve()
        folder = (root / job["id"]).resolve()
        path = Path(images[index]).resolve()
        if folder.parent != root or path.parent != folder or not path.is_file():
            raise HTTPException(404, "Screenshot not found.")
        return FileResponse(path, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/research/institutions")
    def institutions(user: Reader, storage: Storage):
        from research_proposals import revision
        return result({"items": [{**item, "revision": revision(item)} for item in storage.list_scoring_institutions()], "read_only": True})

    @app.get("/research/queue")
    def queue(user: Reader, storage: Storage):
        return result({"items": [{key: value for key, value in job.items() if key in {"name", "style", "status", "attempts", "not_before"}} for job in storage.institution_research_jobs()], "read_only": True})

    @app.get("/research/programme-references")
    def programme_library(user: Reader):
        from programme_references import library, library_revision, planned_library
        return result({"items": library(), "planned_items": planned_library(), "revision": library_revision(), "usage": "private_artist_dna", "matching_activated_by_this_library": False})

    @app.get("/admin/programme-references")
    def owner_programme_library(owner: OwnerUser):
        from programme_references import library, library_revision, planned_library
        return result({"items": library(), "planned_items": planned_library(), "revision": library_revision(), "usage": "private_artist_dna", "matching_activated_by_this_library": False})

    from programme_reference_pilot import register as register_scoring_pilot
    register_scoring_pilot(app, Reader, OwnerUser)

    from research_proposals import register as register_proposals
    register_proposals(app, CurrentUser, Reader, OwnerUser, Storage, access, scrub)
    from research_drafts import register as register_drafts
    register_drafts(app, CurrentUser, Reader, OwnerUser, Storage, access, scrub, imports_dir)

    from research_discovery import register as register_discovery
    register_discovery(app, CurrentUser, Reader, OwnerUser, Storage, access, scrub)

    from research_catalogue import register as register_catalogue
    register_catalogue(app, CurrentUser, Storage, access, imports_dir)

    from research_catalogue_editor import register as register_editor
    register_editor(app, CurrentUser, Storage, access, scrub, workspace_save)

    from research_publication import register as register_publication
    register_publication(app, CurrentUser, OwnerUser, Storage, access, scrub, workspace_save)
