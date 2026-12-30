"""Draft-only intake. No catalogue writes, AI jobs, publication or matching hooks."""
import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from opportunity_imports import MAX_IMAGES, MAX_IMAGE_BYTES, MAX_TOTAL_BYTES, ImportInputError, validate_image
from opportunity_presentation import opportunity_detail
from opportunity_quality import valid_application_email
from opportunity_workspace import CONTRACTS, essentials
from public_source import public_url

StyleName = Literal["classical_ballet", "contemporary", "jazz", "commercial", "urban_dance", "ballroom_latin", "tap", "acting", "singing", "acrobatics"]
Contract = Literal["long_term", "season", "project", "short_production", "agency", "apprenticeship"]
Text = Annotated[str, Field(max_length=500)]


class DraftStyle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    style: StyleName
    primary: bool = True
    score: Annotated[int, Field(strict=True, ge=1, le=100)] | None = None
    evidence: str = Field(default="", max_length=1500)

    @model_validator(mode="after")
    def evidence_for_estimate(self):
        if self.score is not None and not self.evidence.strip():
            raise ValueError("A proposed discipline level needs supporting evidence.")
        return self


class DraftCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    discovery_run_id: str | None = Field(default=None, pattern=r"^run_[a-f0-9]{32}$")
    title: str = Field(min_length=3, max_length=300)
    organisation: str = Field(default="", max_length=240)
    role: Text = ""
    description: str = Field(default="", max_length=3000)
    source_text: str = Field(default="", max_length=20000)
    source_urls: list[Annotated[str, Field(max_length=2048)]] = Field(default_factory=list, max_length=6)
    city: Text = ""
    country: Text = ""
    audition_city: Text = ""
    audition_country: Text = ""
    deadline: date | None = None
    audition_date: date | None = None
    contract_start: date | None = None
    contract_end: date | None = None
    contract_types: list[Contract] = Field(default_factory=list, max_length=2)
    payment_status: Literal["paid", "unpaid", "not_specified"] = "not_specified"
    duration: Text = ""
    pay: Text = ""
    call_type: Literal["open", "private", "unknown"] = "unknown"
    application_email: str = Field(default="", max_length=320)
    company_website: str = Field(default="", max_length=2048)
    application_form: str = Field(default="", max_length=2048)
    application_instructions: str = Field(default="", max_length=3000)
    materials: list[Text] = Field(default_factory=list, max_length=20)
    mandatory_requirements: list[Text] = Field(default_factory=list, max_length=20)
    preferred_requirements: list[Text] = Field(default_factory=list, max_length=20)
    styles: list[DraftStyle] = Field(default_factory=list, max_length=6)
    equal_primary_disciplines: bool = False
    research_notes: str = Field(default="", max_length=3000)

    @field_validator("source_urls")
    @classmethod
    def source_urls_are_public(cls, values):
        if any(not public_url(value) for value in values):
            raise ValueError("Use public HTTP(S) source links without credentials or private addresses.")
        return list(dict.fromkeys(values))

    @field_validator("company_website", "application_form")
    @classmethod
    def public_application_url(cls, value):
        value = value.strip()
        if value and not public_url(value):
            raise ValueError("Use a public HTTP(S) website or application form URL.")
        return value

    @field_validator("application_email")
    @classmethod
    def email_valid(cls, value):
        value = value.strip()
        if value and not valid_application_email(value):
            raise ValueError("Enter a complete email address or leave it blank.")
        return value

    @model_validator(mode="after")
    def valid_styles(self):
        if not self.title.strip() or len({item.style for item in self.styles}) != len(self.styles):
            raise ValueError("Use a title and select each discipline only once.")
        primary = sum(item.primary for item in self.styles)
        if primary > 3 or len(self.styles) - primary > 3 or (primary == 3 and not self.equal_primary_disciplines):
            raise ValueError("Use at most two primary disciplines, three only if equally central, and three secondary disciplines.")
        if len(set(self.contract_types)) != len(self.contract_types):
            raise ValueError("Do not repeat a contract type.")
        if self.contract_start and self.contract_end and self.contract_end < self.contract_start:
            raise ValueError("Contract end cannot precede its start.")
        return self


class DraftUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(min_length=1,max_length=64)
    input: DraftCreate


def draft_revision(entry):
    return hashlib.sha256(json.dumps([entry["input"],entry.get("files",[]),entry.get("edit_count",0)],sort_keys=True).encode()).hexdigest()


def document(payload):
    body = payload.model_dump(mode="json")
    field = lambda value: {"value": value or "unknown", "evidence": [], "confidence": "unknown"}
    rows = [{"style": row.style, "score": row.score, "primary": row.primary,
             "importance": "essential" if row.primary else "preferred", "evidence": [row.evidence] if row.evidence else [],
             "confidence": "unknown", "reason": "Researcher-proposed draft estimate; not yet verified"} for row in payload.styles]
    return {"identity": {"title": field(payload.title.strip()), "organisation": field(payload.organisation.strip()), "opportunity_type": field(payload.role), "description": field(payload.description)},
            "classification": {"contract_types": payload.contract_types, "payment_status": payload.payment_status, "call_type": payload.call_type},
            "location": {"city": field(payload.city), "country": field(payload.country), "audition_city": field(payload.audition_city), "audition_country": field(payload.audition_country)},
            "dates": {"application_deadline": field(body["deadline"]), "audition_dates": {"value": [body["audition_date"]] if body["audition_date"] else []}, "contract_start": field(body["contract_start"]), "contract_end": field(body["contract_end"])},
            "contract_and_compensation": {"contract_type": field(" / ".join(CONTRACTS[key] for key in payload.contract_types)), "duration": field(payload.duration), "compensation": field(payload.pay)},
            "application": {"email": field(payload.application_email), "form_url": field(payload.application_form), "method": field(payload.application_instructions), "materials": {"value": payload.materials}},
            "source": {"official_url": field(payload.company_website)},
            "requirements": {"experience": {"criteria": [field(value) for value in payload.mandatory_requirements]}, "preferred": payload.preferred_requirements},
            "stageviva_workflow": {"styles": rows, "equal_primary_disciplines": payload.equal_primary_disciplines},
            "stageviva_review": {"decision": "NEEDS_VERIFICATION", "pathway": {}, "ready_for_publication": False},
            "research_draft": {"status": "draft", "visible": False, "published": False, "source_status": "submitted_not_verified"}}


def register(app, CurrentUser, Reader, OwnerUser, Storage, access, scrub, imports_dir):
    def require_drafter(user: CurrentUser, storage: Storage):
        if not access(storage, user["id"])["can_create_drafts"]:
            raise HTTPException(403, "Creating opportunity drafts has not been enabled for this account.")
        return user
    Drafter = Annotated[dict, Depends(require_drafter)]

    def root():
        return Path(imports_dir() if callable(imports_dir) else imports_dir).resolve() / "research-drafts"

    def load(storage, identifier):
        if not re.fullmatch(r"draft_[a-f0-9]{32}", identifier):
            raise HTTPException(404, "Draft not found.")
        row = storage.connection.execute("SELECT value FROM app_settings WHERE key=?", (f"research-draft:{identifier}",)).fetchone()
        if not row:
            raise HTTPException(404, "Draft not found.")
        return json.loads(row[0])

    def present(entry, owner=False, detail=True, viewer=None):
        response = {key: value for key, value in entry.items() if key not in {"actor", "files", "opportunity", "input", "original_input", "draft_audit"}}
        response.update(revision=draft_revision(entry),can_edit=bool(not owner and viewer and viewer==entry["actor"]))
        if detail:
            path = f"/admin/research-drafts/{entry['id']}" if owner else f"/research/drafts/{entry['id']}"
            response.update(input=entry["input"], opportunity=entry["opportunity"],
                            screenshots=[f"{path}/screenshots/{index}" for index in range(len(entry.get("files", [])))],
                            preview=opportunity_detail({"opportunity_id": entry["id"], "opportunity": entry["opportunity"], "match": {}, "listing_url": (entry["input"]["source_urls"] or [""])[0]}))
        return response

    def response(data, status=200):
        return JSONResponse(scrub(data), status_code=status, headers={"Cache-Control": "private, no-store"})

    @app.post("/research/drafts")
    async def create(user: Drafter, storage: Storage, payload: Annotated[str, Form(max_length=40000)], screenshots: list[UploadFile] = File(default=[])):
        images = []
        created = []
        folder = None
        try:
            try:
                draft = DraftCreate.model_validate_json(payload)
            except ValidationError as error:
                raise HTTPException(422, "; ".join(f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors()[:3])) from error
            if len(screenshots) > MAX_IMAGES:
                raise HTTPException(422, "Attach up to five screenshots.")
            total = 0
            for image in screenshots:
                data = await image.read(MAX_IMAGE_BYTES + 1)
                total += len(data)
                if total > MAX_TOTAL_BYTES:
                    raise HTTPException(422, "Screenshots must total at most 20 MB.")
                try:
                    suffix = validate_image(data)
                except ImportInputError as error:
                    raise HTTPException(422, str(error)) from error
                images.append((data, suffix, hashlib.sha256(data).hexdigest()))
            if not (draft.source_text.strip() or draft.source_urls or images):
                raise HTTPException(422, "Add original announcement text, a source link or screenshots.")
            body = draft.model_dump(mode="json")
            fingerprint = hashlib.sha256(json.dumps([user["id"], body, [item[2] for item in images]], sort_keys=True).encode()).hexdigest()
            identifier = "draft_" + fingerprint[:32]
            key = f"research-draft:{identifier}"
            storage.connection.execute("BEGIN IMMEDIATE")
            previous = storage.connection.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
            if previous:
                return response({"draft": present(json.loads(previous[0]),viewer=user["id"]), "duplicate": True})
            from research_discovery import claim_draft, duplicate_matches
            run = claim_draft(storage, draft.discovery_run_id, user["id"]) if draft.discovery_run_id else None
            duplicate_checks = duplicate_matches(storage, draft.title, draft.source_urls)
            duplicates = list(dict.fromkeys(match["title"] for match in duplicate_checks))[:10]
            doc = document(draft)
            checks = essentials(doc)
            if images:
                folder = (root() / identifier).resolve()
                if folder.parent != root().resolve():
                    raise HTTPException(422, "Invalid draft attachment location.")
                folder.mkdir(parents=True, exist_ok=True)
            files = []
            for data, suffix, checksum in images:
                name = checksum + suffix
                target = folder / name
                if target.resolve().parent != folder:
                    raise HTTPException(422, "Invalid draft attachment location.")
                if target.exists():
                    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != checksum:
                        raise HTTPException(409, "An attachment could not be verified. Prepare a new draft.")
                else:
                    with target.open("xb") as handle:
                        created.append(target)
                        handle.write(data)
                files.append(name)
            entry = {"id": identifier, "title": draft.title.strip(), "actor": user["id"], "created_at": datetime.now(timezone.utc).isoformat(),
                     "status": "draft", "visible": False, "published": False, "catalogue_opportunity_id": None,
                     "input": body, "opportunity": doc, "files": files, "essentials": checks,
                     "discovery_run_id": draft.discovery_run_id, "discovery_source_id": run["source_id"] if run else None, "duplicate_matches": duplicate_checks,
                     "missing_essentials": [item["label"] for item in checks if not item["complete"]], "possible_duplicate_titles": duplicates,
                     "message": "Draft saved separately. Nothing published; no AI analysis, matching or institution research was started."}
            storage.connection.execute("INSERT INTO app_settings(key,value) VALUES(?,?)", (key, json.dumps(entry, ensure_ascii=False)))
            result = response({"draft": present(entry,viewer=user["id"]), "duplicate": False}, 201)
            storage.connection.commit()
            return result
        except Exception:
            storage.connection.rollback()
            for path in created:
                path.unlink(missing_ok=True)
            if folder and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
            raise
        finally:
            for image in screenshots:
                await image.close()

    def listing(storage, discovery_run_id=None):
        if discovery_run_id is not None:
            from research_discovery import load_run
            load_run(storage, discovery_run_id)
        return [json.loads(row[0]) for row in storage.connection.execute("SELECT value FROM app_settings WHERE key LIKE 'research-draft:%' AND (? IS NULL OR json_extract(value,'$.discovery_run_id')=?) ORDER BY json_extract(value,'$.created_at') DESC LIMIT 250",(discovery_run_id,discovery_run_id))]

    @app.get("/research/drafts")
    def reader_list(user: Reader, storage: Storage, discovery_run_id: str | None = None):
        return response({"items": [present(entry, detail=False, viewer=user["id"] if access(storage,user["id"])["can_create_drafts"] else None) for entry in listing(storage, discovery_run_id)]})

    @app.get("/research/drafts/{identifier}")
    def reader_detail(identifier: str, user: Reader, storage: Storage):
        return response(present(load(storage, identifier),viewer=user["id"] if access(storage,user["id"])["can_create_drafts"] else None))

    @app.patch("/research/drafts/{identifier}")
    def update(identifier: str, payload: DraftUpdate, user: Drafter, storage: Storage):
        storage.connection.execute("BEGIN IMMEDIATE")
        try:
            entry = load(storage, identifier)
            if entry["actor"] != user["id"]:
                raise HTTPException(403,"Only the researcher who created this draft can edit it.")
            if entry["status"] != "draft" or entry.get("published") or entry.get("catalogue_opportunity_id"):
                raise HTTPException(409,"Only isolated unpublished drafts can be edited here.")
            if payload.revision != draft_revision(entry):
                raise HTTPException(409,"This draft changed. Reload it before saving your corrections.")
            draft = payload.input
            if draft.discovery_run_id != entry.get("discovery_run_id"):
                raise HTTPException(422,"Keep this draft linked to its original source review.")
            if not (draft.source_text.strip() or draft.source_urls or entry.get("files")):
                raise HTTPException(422,"Keep original source text, a public source link or the saved screenshots.")
            from research_discovery import duplicate_matches
            matches = duplicate_matches(storage,draft.title,draft.source_urls,exclude_draft=identifier)
            entry.setdefault("original_input",entry["input"])
            entry["draft_audit"] = [*entry.get("draft_audit",[]),{"actor":user["id"],"at":datetime.now(timezone.utc).isoformat(),"previous_revision":payload.revision,"changed_fields":[key for key,value in draft.model_dump(mode="json").items() if value!=entry["input"].get(key)]}][-30:]
            doc=document(draft);checks=essentials(doc)
            entry.update(input=draft.model_dump(mode="json"),opportunity=doc,title=draft.title.strip(),essentials=checks,
                         missing_essentials=[item["label"] for item in checks if not item["complete"]],
                         duplicate_matches=matches,possible_duplicate_titles=list(dict.fromkeys(match["title"] for match in matches))[:10],
                         edit_count=entry.get("edit_count",0)+1,updated_at=datetime.now(timezone.utc).isoformat())
            storage.connection.execute("UPDATE app_settings SET value=? WHERE key=?",(json.dumps(entry,ensure_ascii=False),"research-draft:"+identifier))
            storage.connection.commit()
            return response({"draft":present(entry,viewer=user["id"]),"duplicate":False})
        except Exception:
            storage.connection.rollback();raise

    @app.get("/admin/research-drafts")
    def owner_list(owner: OwnerUser, storage: Storage, discovery_run_id: str | None = None):
        return response({"items": [present(entry, True, False) for entry in listing(storage, discovery_run_id)]})

    @app.get("/admin/research-drafts/{identifier}")
    def owner_detail(identifier: str, owner: OwnerUser, storage: Storage):
        return response(present(load(storage, identifier), True))

    def image(storage, identifier, index):
        entry = load(storage, identifier)
        if index < 0 or index >= len(entry.get("files", [])):
            raise HTTPException(404, "Screenshot not found.")
        name = entry["files"][index]
        if not re.fullmatch(r"[a-f0-9]{64}\.(?:png|jpg|webp)", name):
            raise HTTPException(404, "Screenshot not found.")
        folder = (root() / identifier).resolve()
        path = (folder / name).resolve()
        if folder.parent != root().resolve() or path.parent != folder or not path.is_file():
            raise HTTPException(404, "Screenshot not found.")
        return FileResponse(path, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/research/drafts/{identifier}/screenshots/{index}")
    def reader_image(identifier: str, index: int, user: Reader, storage: Storage):
        return image(storage, identifier, index)

    @app.get("/admin/research-drafts/{identifier}/screenshots/{index}")
    def owner_image(identifier: str, index: int, owner: OwnerUser, storage: Storage):
        return image(storage, identifier, index)
