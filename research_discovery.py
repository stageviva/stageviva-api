"""Dot's discovery registry and bounded review ledger. Never browses or publishes."""
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from public_source import public_url

BUILTINS = {
 "industry_auditions":{"name":"Industry Auditions","url":"https://industryauditions.com/","notes":"Website confirmed. Dot must establish whether listings are reachable in its authorised web/app session."},
 "danza_app":{"name":"Danza App","url":"https://danza-app.com/","notes":"Public website confirmed. App/login access must be checked by Dot."},
 "backstage":{"name":"Backstage","url":"https://www.backstage.com/casting/open-casting-calls/dance-auditions/","notes":"Dance listing URL confirmed. Detailed casting access has not been verified in Dot."},
 "talent_talks":{"name":"Talent Talks","url":"https://www.talenttalks.co.uk/","notes":"Website confirmed. Dot must check its authorised account for job details."},
}
NOW = lambda: datetime.now(timezone.utc)
class Strict(BaseModel):
 model_config=ConfigDict(extra="forbid")
def safe_url(value):
 value=value.strip()
 if not value:return value
 if not public_url(value) or any(re.search(r"token|password|session|secret|^(?:auth|code|key)$",key,re.I) for key,_ in parse_qsl(urlsplit(value).query)):
  raise ValueError("Use a public HTTP(S) URL without credentials, session codes or private addresses.")
 return value.strip()
class SourceChange(Strict):
 revision: str = Field(max_length=64)
 name: str = Field(min_length=2,max_length=150)
 url: str = Field(min_length=8,max_length=2048)
 enabled: bool = True
 priority: int = Field(default=2,ge=1,le=5,strict=True)
 draft_limit: int = Field(default=3,ge=1,le=20,strict=True)
 notes: str = Field(default="",max_length=1500)
 @field_validator("url")
 @classmethod
 def source_url(cls,value):
  value=safe_url(value)
  if not value:raise ValueError("Add the public starting URL.")
  return value
 @field_validator("name")
 @classmethod
 def source_name(cls,value):
  value=value.strip()
  if len(value)<2:raise ValueError("Add a source name.")
  return value
class Begin(Strict):
 source_id: str = Field(pattern=r"^[a-z0-9_-]{2,80}$")
 request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,80}$")
class Finish(Strict):
 status: Literal["checked","blocked","interrupted"]
 examined: int = Field(default=0,ge=0,le=500,strict=True)
 duplicates_skipped: int = Field(default=0,ge=0,le=500,strict=True)
 not_relevant: int = Field(default=0,ge=0,le=500,strict=True)
 notes: str = Field(default="",max_length=3000)
 last_listing_url: str = Field(default="",max_length=2048)
 _url=field_validator("last_listing_url")(safe_url)
class Candidate(Strict):
 title: str = Field(default="",max_length=300)
 source_urls: list[Annotated[str,Field(max_length=2048)]] = Field(default_factory=list,max_length=6)
 @field_validator("source_urls")
 @classmethod
 def urls(cls,values):return [safe_url(value) for value in values]
def rows(storage,prefix):
 return [json.loads(row[0]) for row in storage.connection.execute("SELECT value FROM app_settings WHERE key LIKE ?",(prefix+"%",))]
def revision(value):
 return hashlib.sha256(json.dumps({k:v for k,v in value.items() if k not in {"revision","actor","audit"}},sort_keys=True).encode()).hexdigest()
def sources(storage):
 values={key:{"id":key,"enabled":True,"priority":2,"draft_limit":3,**value} for key,value in BUILTINS.items()}
 values.update({row["id"]:row for row in rows(storage,"dot-source:")})
 return [{**value,"revision":revision(value)} for value in sorted(values.values(),key=lambda s:(s["priority"],s["name"]))]
def load_run(storage,identifier):
 if not re.fullmatch(r"run_[a-f0-9]{32}",identifier):raise HTTPException(404,"Source review not found.")
 row=storage.connection.execute("SELECT value FROM app_settings WHERE key=?",("dot-run:"+identifier,)).fetchone()
 if not row:raise HTTPException(404,"Source review not found.")
 return json.loads(row[0])
def draft_rows(storage,identifier):
 return [dict(row) for row in storage.connection.execute("SELECT json_extract(value,'$.id') AS id,json_extract(value,'$.title') AS title,json_extract(value,'$.created_at') AS created_at FROM app_settings WHERE key LIKE 'research-draft:%' AND json_extract(value,'$.discovery_run_id')=?",(identifier,))]
def effective_status(run):
 return "expired" if run["status"]=="running" and run["lease_until"]<=NOW().isoformat() else run["status"]
def present_run(storage,run,drafts=None):
 return {**run,"status":effective_status(run),"drafts":draft_rows(storage,run["id"]) if drafts is None else drafts,"activity_kind":"researcher_reported","published_count":0}
def claim_draft(storage,identifier,actor):
 run=load_run(storage,identifier)
 if run["actor"]!=actor or effective_status(run)!="running":raise HTTPException(409,"This source review is not active for your account. Start or reopen the correct review.")
 source=next((s for s in sources(storage) if s["id"]==run["source_id"]),None)
 if not source or not source["enabled"]:raise HTTPException(409,"The owner has paused this source.")
 if len(draft_rows(storage,identifier))>=min(run["draft_limit"],source["draft_limit"]):raise HTTPException(409,"This review has reached its draft limit. Finish its report before starting another review.")
 return run

def canonical(url):
 try:
  p=urlsplit(url)
  if not public_url(url):return ""
  path=p.path.rstrip("/")
  query=urlencode(sorted((k,v) for k,v in parse_qsl(p.query) if not k.lower().startswith("utm_") and k.lower() not in {"fbclid","gclid"}))
  if (path.lower() in {"","/auditions","/casting","/jobs","/careers","/company","/performances"} or re.fullmatch(r"/[a-z]{2}(?:-[A-Za-z]{2})?(?:/(?:auditions|casting|jobs|careers))?",path)) and not query:return ""
  return urlunsplit((p.scheme.lower(),p.netloc.lower(),path,query,""))
 except ValueError:return ""
def title_key(value):return re.sub(r"[^a-z0-9]+"," ",unicodedata.normalize("NFKD",value).encode("ascii","ignore").decode().lower()).strip()
def duplicate_matches(storage,title,urls,exclude_draft=None):
 wanted={canonical(url) for url in urls}-{ ""}; key=title_key(title);matches=[]
 for record in storage.connection.execute("SELECT id,title,listing_url,json_extract(opportunity_json,'$.source.official_url.value') AS official_url,json_extract(opportunity_json,'$.application.form_url.value') AS form_url,json_extract(opportunity_json,'$.application.application_url.value') AS application_url,json_extract(opportunity_json,'$.stageviva_admin.deleted') AS removed FROM opportunities"):
  row=dict(record)
  same_title=bool(key and title_key(row["title"])==key)
  same_url=any(canonical(row.get(field) or "") in wanted for field in ("listing_url","official_url","form_url","application_url"))
  if same_title or same_url:
   removed=row["removed"]
   matches.append({"kind":"removed" if removed else "catalogue","id":row["id"],"title":row["title"],"basis":"source_url" if same_url else "title","message":"Previously removed; do not recreate without owner review." if removed else "Possible existing opportunity. Check season, role and dates before creating another."})
 for record in storage.connection.execute("SELECT json_extract(value,'$.id') AS id,json_extract(value,'$.title') AS title,json_extract(value,'$.input.source_urls') AS urls FROM app_settings WHERE key LIKE 'research-draft:%'"):
  row=dict(record)
  if row["id"]==exclude_draft:continue
  same_title=bool(key and title_key(row["title"])==key)
  same_url=bool(wanted&{canonical(url) for url in json.loads(row["urls"] or "[]")})
  if same_title or same_url:matches.append({"kind":"draft","id":row["id"],"title":row["title"],"basis":"source_url" if same_url else "title","message":"A saved draft may already cover this announcement. Reopen it before creating another."})
 return matches[:25]

def register(app,CurrentUser,Reader,OwnerUser,Storage,access,scrub):
 def require_writer(user:CurrentUser,storage:Storage):
  if not access(storage,user["id"])["can_create_drafts"]:raise HTTPException(403,"Opportunity draft creation is required to record source reviews.")
  return user
 Writer=Annotated[dict,Depends(require_writer)]
 def response(data,status=200):return JSONResponse(scrub(data),status_code=status,headers={"Cache-Control":"private, no-store"})
 def ledger(storage):return [json.loads(row[0]) for row in storage.connection.execute("SELECT value FROM app_settings WHERE key LIKE 'dot-run:%' ORDER BY json_extract(value,'$.started_at') DESC LIMIT 100")]
 def overview(storage):
  runs=ledger(storage)
  grouped={}
  for row in storage.connection.execute("SELECT json_extract(value,'$.discovery_run_id') AS run_id,json_extract(value,'$.id') AS id,json_extract(value,'$.title') AS title,json_extract(value,'$.created_at') AS created_at FROM app_settings WHERE key LIKE 'research-draft:%' AND json_extract(value,'$.discovery_run_id') IS NOT NULL"):
   grouped.setdefault(row["run_id"],[]).append({k:row[k] for k in ("id","title","created_at")})
  return {"sources":[{**source,"latest_run":next((present_run(storage,r,grouped.get(r["id"],[])) for r in runs if r["source_id"]==source["id"]),None)} for source in sources(storage)],"runs":[present_run(storage,r,grouped.get(r["id"],[])) for r in runs],"mode":"draft_only","scheduler_connected":False,"message":"StageViva records Dot’s reviews. Dot must perform browsing and scheduling in its own environment. No paid AI calls or publication are triggered."}
 @app.get("/research/discovery")
 def read(user:Reader,storage:Storage):return response(overview(storage))
 @app.get("/admin/research-discovery")
 def owner_read(owner:OwnerUser,storage:Storage):return response(overview(storage))
 @app.put("/admin/discovery-sources/{identifier}")
 def update_source(identifier:str,payload:SourceChange,owner:OwnerUser,storage:Storage):
  if not re.fullmatch(r"[a-z0-9_-]{2,80}",identifier):raise HTTPException(422,"Use a short source identifier.")
  storage.connection.execute("BEGIN IMMEDIATE")
  try:
   prior=next((s for s in sources(storage) if s["id"]==identifier),None)
   if payload.revision!=(prior["revision"] if prior else ""):raise HTTPException(409,"The source settings changed. Reload before saving.")
   audit={"actor":owner["id"],"at":NOW().isoformat(),"previous_revision":payload.revision}
   saved={"id":identifier,**payload.model_dump(exclude={"revision"}),"actor":owner["id"],"updated_at":audit["at"],"audit":[*(prior or {}).get("audit",[]),audit][-30:]}
   storage.connection.execute("INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",("dot-source:"+identifier,json.dumps(saved)))
   storage.connection.commit();return response(overview(storage))
  except Exception:storage.connection.rollback();raise
 @app.post("/research/duplicate-check")
 def check(payload:Candidate,user:Reader,storage:Storage):return response({"matches":duplicate_matches(storage,payload.title,payload.source_urls),"read_only":True})
 @app.post("/admin/research-duplicate-check")
 def owner_check(payload:Candidate,owner:OwnerUser,storage:Storage):return response({"matches":duplicate_matches(storage,payload.title,payload.source_urls),"read_only":True})
 @app.post("/research/discovery-runs")
 def begin(payload:Begin,user:Writer,storage:Storage):
  storage.connection.execute("BEGIN IMMEDIATE")
  try:
   source=next((s for s in sources(storage) if s["id"]==payload.source_id),None)
   if not source or not source["enabled"]:raise HTTPException(409,"This source is paused or unavailable.")
   identifier="run_"+hashlib.sha256((user["id"]+":"+payload.source_id+":"+payload.request_id).encode()).hexdigest()[:32]
   existing=storage.connection.execute("SELECT value FROM app_settings WHERE key=?",("dot-run:"+identifier,)).fetchone()
   if existing:
    storage.connection.rollback();return response(present_run(storage,json.loads(existing[0])))
   recent=[json.loads(r[0]) for r in storage.connection.execute("SELECT value FROM app_settings WHERE key LIKE 'dot-run:%' AND json_extract(value,'$.source_id')=? AND json_extract(value,'$.started_at')>=?",(payload.source_id,(NOW()-timedelta(days=2)).date().isoformat()))]
   active=next((r for r in recent if effective_status(r)=="running"),None)
   if active:
    if active["actor"]!=user["id"]:raise HTTPException(409,"Another researcher is reviewing this source.")
    storage.connection.rollback();return response(present_run(storage,active))
   if sum(r["started_at"][:10]==NOW().date().isoformat() for r in recent)>=3:raise HTTPException(429,"Three reviews of this source have already started today. Continue existing drafts or another source.")
   run={"id":identifier,"source_id":source["id"],"source_name":source["name"],"source_url":source["url"],"source_revision":source["revision"],"draft_limit":source["draft_limit"],"actor":user["id"],"status":"running","started_at":NOW().isoformat(),"lease_until":(NOW()+timedelta(minutes=90)).isoformat(),"report":None}
   storage.connection.execute("INSERT INTO app_settings(key,value) VALUES(?,?)",("dot-run:"+identifier,json.dumps(run)))
   storage.connection.commit();return response(present_run(storage,run),201)
  except Exception:storage.connection.rollback();raise
 @app.post("/research/discovery-runs/{identifier}/finish")
 def finish(identifier:str,payload:Finish,user:Writer,storage:Storage):
  storage.connection.execute("BEGIN IMMEDIATE")
  try:
   run=load_run(storage,identifier)
   if run["actor"]!=user["id"]:raise HTTPException(403,"Only the researcher who started this review can finish it.")
   report=payload.model_dump()
   if run["report"]==report:
    storage.connection.rollback();return response(present_run(storage,run))
   if run["status"]!="running":raise HTTPException(409,"This review is already closed. Reopen its saved report.")
   if effective_status(run)=="expired" and payload.status!="interrupted":raise HTTPException(409,"This review expired. Save an interrupted report and start a new review if needed.")
   if len(draft_rows(storage,identifier))+payload.duplicates_skipped+payload.not_relevant>payload.examined:raise HTTPException(422,"Examined listings must include saved drafts, skipped duplicates and unsuitable listings.")
   run.update(status=payload.status,report=report,finished_at=NOW().isoformat())
   storage.connection.execute("UPDATE app_settings SET value=? WHERE key=?",(json.dumps(run),"dot-run:"+identifier))
   storage.connection.commit();return response(present_run(storage,run))
  except Exception:storage.connection.rollback();raise
