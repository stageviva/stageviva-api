"""Durable research suggestions, isolated from published content and scoring caches."""
import hashlib
import json
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from public_source import public_url


def revision(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class ProposalSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=2000)
    quote: str = Field(min_length=4, max_length=2000)

    @field_validator("url")
    @classmethod
    def public_source_only(cls, value):
        if not public_url(value):
            raise ValueError("Use a public HTTP(S) source URL, without credentials or private addresses.")
        return value


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["opportunity", "institution"]
    subject: str = Field(min_length=1, max_length=500)
    base_revision: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    corrections: str = Field(min_length=10, max_length=8000)
    confidence: Literal["high", "moderate", "limited", "unknown"]
    sources: list[ProposalSource] = Field(min_length=1, max_length=6)
    unresolved: str = Field(default="", max_length=2000)


def register(app, CurrentUser, Reader, OwnerUser, Storage, access, scrub):
    def require_proposer(user: CurrentUser, storage: Storage):
        if not access(storage, user["id"])["can_submit_proposals"]:
            raise HTTPException(403, "Saving research proposals has not been enabled for this account.")
        return user

    Proposer = Annotated[dict, Depends(require_proposer)]

    def response(data):
        return JSONResponse(scrub(data), headers={"Cache-Control": "private, no-store"})

    def list_saved(storage):
        return [json.loads(row[0]) for row in storage.connection.execute("SELECT value FROM app_settings WHERE key LIKE 'research-proposal:%' ORDER BY json_extract(value,'$.created_at') DESC LIMIT 250")]

    def save(payload, user, storage):
        storage.connection.execute("BEGIN IMMEDIATE")
        if payload.kind == "opportunity":
            item = storage.get_opportunity_for_admin(payload.subject)
            if not item or item["opportunity"].get("stageviva_admin", {}).get("deleted"):
                raise HTTPException(404, "Opportunity not found.")
            current, title = revision(item["opportunity"]), item["title"]
        else:
            item = next((item for item in storage.list_scoring_institutions() if item["name"] == payload.subject), None)
            if not item:
                raise HTTPException(404, "School/company report not found. Reload the library.")
            current, title = revision(item), item["name"]
        body = payload.model_dump()
        proposal_id = revision({"actor": user["id"], **body})
        key = f"research-proposal:{proposal_id}"
        previous = storage.connection.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
        if previous:
            return response({"proposal": json.loads(previous[0]), "duplicate": True})
        if current != payload.base_revision:
            raise HTTPException(409, "The opportunity or institution report changed. Reload before proposing corrections.")
        entry = {**body, "id": proposal_id, "title": title, "actor": user["id"], "created_at": datetime.now(timezone.utc).isoformat(),
                 "status": "pending_review", "evidence_status": "submitted_not_independently_verified", "applied": False}
        storage.connection.execute("INSERT OR IGNORE INTO app_settings(key,value) VALUES(?,?)", (key, json.dumps(entry, ensure_ascii=False)))
        storage.connection.commit()
        return response({"proposal": entry, "duplicate": False})

    @app.get("/research/proposals")
    def proposals(user: Reader, storage: Storage):
        return response({"items": sorted(list_saved(storage), key=lambda item: item["created_at"], reverse=True), "applied": False})

    @app.post("/research/proposals")
    def submit(payload: Proposal, user: Proposer, storage: Storage):
        return save(payload, user, storage)

    @app.get("/admin/research-proposals")
    def owner_proposals(owner: OwnerUser, storage: Storage):
        return response({"items": sorted(list_saved(storage), key=lambda item: item["created_at"], reverse=True), "applied": False})
