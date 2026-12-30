"""Performer-entered profile facts. No CV extraction, invented scores or billing writes."""
import hashlib
import json
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from fastapi import HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from artist_profile import normalise_profile
from profile_setup import apply_basic
from storage import _stable_id

Text = Annotated[str, Field(max_length=180)]
Style = Literal["classical_ballet", "contemporary", "jazz", "commercial", "urban_dance", "ballroom_latin", "tap", "acting", "singing", "acrobatics"]
class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")
class Period(Strict):
    start: Text = ""
    end: Text = ""
    @field_validator("start", "end")
    @classmethod
    def date_or_period(cls, value):
        import re
        if value in {"", "Present", "present"}:
            return value
        if not re.fullmatch(r"(?:19|20)\d{2}(?:-\d{2}(?:-\d{2})?)?", value):
            raise ValueError("Use a year, YYYY-MM, YYYY-MM-DD or Present for credit dates.")
        try:
            date.fromisoformat(value + ("-01-01" if len(value)==4 else "-01" if len(value)==7 else ""))
        except ValueError:
            raise ValueError("Enter a valid credit date.")
        return value
    @model_validator(mode="after")
    def ordered(self):
        from career_dna import date_bounds
        start,end=date_bounds(self.start,date.today()),date_bounds(self.end,date.today())
        if start and end and start[0]>end[1]:
            raise ValueError("End cannot be before start.")
        return self
class Training(Period):
    institution: Text = ""
    programme: Text = ""
    stage: Literal["recreational", "intermediate", "initial", "advanced", "graduated", "unknown"] = "unknown"
    styles: list[Style] = Field(default_factory=list, max_length=10)
    start: Text = ""
    end: Text = ""
    kind: Literal["vocational", "short_course"] = "vocational"
class Credit(Period):
    organisation: Text = ""
    production: Text = ""
    role: Text = ""
    kind: Literal["professional", "student", "teaching"] = "professional"
    paid: bool | None = None
    responsibility: Literal["ensemble", "featured", "soloist", "principal", "unknown"] = "unknown"
    styles: list[Style] = Field(default_factory=list, max_length=10)
    start: Text = ""
    end: Text = ""
class Achievement(Strict):
    name: Text = ""
    result: Literal["win", "finalist", "participation", "unknown"] = "unknown"
    style: Style
    year: Text = ""
class Intake(Strict):
    name: Text = ""
    city: Text = ""
    country: Text = ""
    date_of_birth: Text = ""
    gender: Literal["Male", "Female", "Non-binary", "Prefer not to say"] = "Prefer not to say"
    height_cm: int | None = Field(default=None, ge=80, le=250, strict=True)
    nationalities: list[Text] = Field(default_factory=list, max_length=250)
    languages: list[Text] = Field(default_factory=list, max_length=200)
    work_rights: list[Text] = Field(default_factory=list, max_length=100)
    styles: list[Style] = Field(default_factory=list, max_length=10)
    strongest_styles: list[Style] = Field(default_factory=list, max_length=3)
    specialties: list[Text] = Field(default_factory=list, max_length=50)
    training: list[Training] = Field(default_factory=list, max_length=20)
    credits: list[Credit] = Field(default_factory=list, max_length=40)
    achievements: list[Achievement] = Field(default_factory=list, max_length=20)
    availability: Text = "Available now"
    work_location_scope: Literal["near_home", "current_country", "anywhere"] = "anywhere"
    work_types: list[Text] = Field(default_factory=list, max_length=7)
    consent: bool = False

    @field_validator("availability")
    @classmethod
    def valid_availability(cls, value):
        if value not in {"Available now", "Just exploring for now"}:
            if not value.startswith("20"):
                raise ValueError("Choose availability now, a future date, or just exploring.")
            apply_basic({}, "availability", value)
        return value

    @field_validator("work_types")
    @classmethod
    def valid_work_types(cls, value):
        if value:
            apply_basic({}, "contract_preferences", value)
        return value

    @field_validator("date_of_birth")
    @classmethod
    def valid_birth(cls, value):
        from artist_profile import birth_date
        if value and birth_date(value) is None:
            raise ValueError("Enter a valid date of birth or leave it blank.")
        return value


def profile_and_facts(data):
    """The same career rubric consumes structured self-report and extracted CV evidence."""
    events = []
    document = {"identity":{"name":data.name.strip(),"location":", ".join(v.strip() for v in (data.city,data.country) if v.strip())},
        "physical":{"height":str(data.height_cm)+" cm" if data.height_cm else "unknown"},
        "eligibility":{"work_rights":data.work_rights},"training":[],
        "career":{"professional_experience":[],"student_performances":[]},
        "disciplines":[{"discipline":style,"level":"unknown","confidence":"unknown","evidence":["Performer-confirmed discipline"]} for style in dict.fromkeys([*data.styles, *(s for row in data.training for s in row.styles), *(s for row in data.credits for s in row.styles)])],
        "capabilities":[{"capability":name,"level":"unknown","confidence":"unknown","evidence":["Performer-confirmed specialty"]} for name in dict.fromkeys(data.specialties)],
        "achievements":[],"profile_origin":"questionnaire","disciplines_reviewed":True}
    for key,value in (("nationality",data.nationalities),("languages",data.languages),("gender",data.gender),("availability",data.availability),("work_location_scope",data.work_location_scope)):
        document=apply_basic(document,key,value)
    if data.date_of_birth:
        document=apply_basic(document,"date_of_birth",data.date_of_birth)
    if data.work_types:
        document=apply_basic(document,"contract_preferences",data.work_types)
    for i, row in enumerate(data.training):
        evidence=f"Performer confirmed training: {row.institution}; {row.programme}; stage {row.stage}; {row.start} to {row.end}; styles {', '.join(row.styles)}"
        document["training"].append({"institution":row.institution or "Independent classes", "programme":row.programme or "Classes / short courses", "qualification":"unknown", "start_date":row.start or "unknown", "end_date":row.end or "unknown", "status":row.stage,"evidence":evidence})
        for style in dict.fromkeys(row.styles):
            events.append({"id":f"training-{i}-{style}","kind":row.kind,"institution":row.institution or "unknown","programme":row.programme or "unknown","style":style,"training_stage":row.stage,"specialisation":"declared" if style in data.strongest_styles else "unknown","start_date":row.start or "unknown","end_date":row.end or "unknown","evidence":[evidence],"confirmed_fields":["kind","institution","programme","style","training_stage","start_date","end_date"]})
    for i,row in enumerate(data.credits):
        evidence=f"Performer confirmed {row.kind} credit: {row.organisation}; {row.production}; {row.role}; {row.start} to {row.end}; responsibility {row.responsibility}; styles {', '.join(row.styles)}"
        field="student_performances" if row.kind=="student" else "professional_experience" if row.kind=="professional" else "teaching_experience"
        document["career"].setdefault(field,[]).append({"organisation":row.organisation,"role":row.role,"production":row.production,"start_date":row.start or "unknown","end_date":row.end or "unknown","classification_confirmed":"student" if row.kind=="student" else "professional","evidence":evidence})
        for style in dict.fromkeys(row.styles):
            events.append({"id":f"credit-{i}-{style}","kind":row.kind,"institution":row.organisation or "unknown","production":row.production,"role":row.role,"role_responsibility":row.responsibility,"style":style,"paid":row.paid,"performing":row.kind!="teaching","start_date":row.start or "unknown","end_date":row.end or "unknown","evidence":[evidence],"confirmed_fields":["kind","style","paid","performing","role_responsibility","start_date","end_date"]})
    for i,row in enumerate(data.achievements):
        evidence=f"Performer confirmed achievement: {row.name}; {row.result}; {row.year}"
        document["achievements"].append({"achievement":row.name,"result":row.result,"year":row.year,"evidence":evidence})
        events.append({"id":f"award-{i}","kind":"award","style":row.style,"institution":"unknown","achievement_strength":row.result,"evidence":[evidence]})
    facts={"engine_version":"career-dna-v1","provenance":"source_checked","input_origin":"performer_questionnaire","events":events,"abilities":[{"name":style,"present":True,"evidence":["Performer-confirmed discipline"]} for style in data.styles]+[{"name":name,"present":True,"evidence":["Performer-confirmed specialty"]} for name in data.specialties]}
    return normalise_profile(document),facts


def register(app, CurrentUser, Storage):
    def key(user): return "questionnaire-profile:"+user["id"]
    def read(storage,user):
        row=storage.connection.execute("SELECT value FROM app_settings WHERE key=?",(key(user),)).fetchone()
        return json.loads(row[0]) if row else {"answers":{},"submitted":False}
    @app.get("/me/artist-dna/questionnaire")
    def get(response:Response,user:CurrentUser,storage:Storage):
        response.headers["Cache-Control"]="private, no-store"
        return {**read(storage,user),"has_profile":storage.get_artist_for_user(user["id"]) is not None}
    @app.put("/me/artist-dna/questionnaire")
    def save(payload:Intake,user:CurrentUser,storage:Storage):
        storage.connection.execute("BEGIN IMMEDIATE")
        try:
            if storage.get_artist_for_user(user["id"]):
                raise HTTPException(409,"Your profile already exists. Edit it from Profile instead.")
            state={"answers":payload.model_dump(mode="json"),"submitted":False}
            storage.connection.execute("INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key(user),json.dumps(state)))
            storage.connection.commit()
            return {"saved":True}
        except Exception:
            storage.connection.rollback();raise
    @app.post("/me/artist-dna/questionnaire/submit",status_code=202)
    def submit(payload:Intake,user:CurrentUser,storage:Storage):
        if set(payload.strongest_styles)-set(payload.styles):
            raise HTTPException(422,"Choose your strongest styles from your selected disciplines.")
        if not payload.consent or not payload.name.strip() or not payload.styles:
            raise HTTPException(422,"Add your name, at least one discipline, and agree to the Privacy Policy.")
        if any(not row.styles or (row.kind=="vocational" and (not row.institution.strip() or not row.programme.strip())) for row in payload.training):
            raise HTTPException(422,"Each training entry needs its disciplines and vocational training needs a school and course.")
        if any(not row.styles or not (row.organisation.strip() or row.production.strip()) or not row.role.strip() for row in payload.credits):
            raise HTTPException(422,"Each credit needs an organisation or production, a role and its disciplines.")
        if any(not row.name.strip() for row in payload.achievements):
            raise HTTPException(422,"Add the name of each achievement or remove the empty entry.")
        document,facts=profile_and_facts(payload)
        fingerprint=hashlib.sha256(payload.model_dump_json().encode()).hexdigest()
        storage.connection.execute("BEGIN IMMEDIATE")
        try:
            previous=read(storage,user)
            if previous.get("submitted") and previous.get("fingerprint")==fingerprint:
                storage.connection.rollback();return {"profile_ready":True,"matching":(storage.get_cv_analysis(user["id"]) or {}).get("status","queued"),"duplicate":True}
            if storage.get_artist_for_user(user["id"]) or (storage.get_cv_analysis(user["id"]) or {}).get("status") in {"processing","matching"}:
                raise HTTPException(409,"A profile already exists or is being created. Continue from Profile.")
            artist_id=_stable_id("artist",user["id"]);now=datetime.now(timezone.utc).isoformat()
            storage.save_scoring_facts("artist",user["id"],facts,document,research_priority=2)
            storage.connection.execute("INSERT INTO artists(id,name,dna_json,updated_at) VALUES(?,?,?,?)",(artist_id,payload.name.strip(),json.dumps(document),now))
            storage.connection.execute("UPDATE users SET artist_id=?,updated_at=? WHERE id=?",(artist_id,now,user["id"]))
            storage.connection.execute("INSERT INTO cv_analysis_jobs(user_id,status,started_at) VALUES(?,'matching',?) ON CONFLICT(user_id) DO UPDATE SET status='matching',error=NULL,started_at=excluded.started_at,completed_at=NULL,matching_attempts=0,matching_lease_until=NULL,matching_retry_at=NULL,matching_pause_reason=NULL,matching_targets_json=NULL,matching_completed=0,matching_total=0",(user["id"],now))
            storage.connection.execute("INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key(user),json.dumps({"submitted":True,"fingerprint":fingerprint,"answers":payload.model_dump(mode="json")})))
            storage.connection.commit()
            return {"profile_ready":True,"matching":"queued","duplicate":False}
        except Exception:
            storage.connection.rollback();raise
