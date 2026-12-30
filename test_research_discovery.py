"""Discovery records are scoped bookkeeping; never live publishing or paid analysis."""
import json
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import test_research_drafts as fixture
from storage import StageVivaStorage
class DiscoveryTest(unittest.TestCase):
 setUp=fixture.ResearchDraftTest.setUp
 prepare=fixture.ResearchDraftTest.prepare
 enable=fixture.ResearchDraftTest.enable
 body=fixture.ResearchDraftTest.body
 post=fixture.ResearchDraftTest.post
 snapshot=fixture.ResearchDraftTest.snapshot
 def start(self,request_id="request-0001"):
  return self.client.post("/research/discovery-runs",headers=self.reader_headers,json={"source_id":"danza_app","request_id":request_id})
 def test_read_is_read_only_and_writes_require_existing_draft_scope(self):
  self.prepare();self.enable()
  self.assertEqual(self.client.get("/research/discovery").status_code,401)
  self.assertEqual(self.client.get("/admin/research-discovery",headers=self.reader_headers).status_code,403)
  before=self.snapshot()
  data=self.client.get("/research/discovery",headers=self.reader_headers)
  self.assertEqual(data.status_code,200,data.text)
  self.assertFalse(data.json()["scheduler_connected"])
  self.assertEqual(len(data.json()["sources"]),4)
  self.assertEqual(self.start().status_code,403)
  self.assertEqual(self.snapshot(),before)
 def test_source_owner_revision_and_pause_are_enforced(self):
  self.prepare();self.enable(create_drafts=True)
  source=self.client.get("/admin/research-discovery",headers=self.headers).json()["sources"][0]
  body={k:source[k] for k in ("revision","name","url","enabled","priority","draft_limit","notes")};body["enabled"]=False
  path="/admin/discovery-sources/"+source["id"]
  self.assertEqual(self.client.put(path,headers=self.reader_headers,json=body).status_code,403)
  self.assertEqual(self.client.put(path,headers=self.headers,json=body).status_code,200)
  self.assertEqual(self.client.put(path,headers=self.headers,json=body).status_code,409)
  self.assertEqual(self.client.post("/research/discovery-runs",headers=self.reader_headers,json={"source_id":source["id"],"request_id":"paused-test"}).status_code,409)
 def test_run_retry_single_active_draft_budget_and_report_leave_catalogue_unchanged(self):
  self.prepare();self.enable(create_drafts=True);before=self.snapshot()
  first=self.start();self.assertEqual(first.status_code,201,first.text);identifier=first.json()["id"]
  self.assertEqual(self.start().json()["id"],identifier)
  self.assertEqual(self.start("another-request").json()["id"],identifier)
  for index in range(3):
   body=self.body();body.update(title=f"Synthetic new dancer role {index}",discovery_run_id=identifier)
   saved=self.post(body);self.assertEqual(saved.status_code,201,saved.text)
   self.assertEqual(saved.json()["draft"]["discovery_source_id"],"danza_app")
  body=self.body();body.update(title="Over the pilot limit",discovery_run_id=identifier)
  self.assertEqual(self.post(body).status_code,409)
  url=f"/research/discovery-runs/{identifier}/finish"
  self.assertEqual(self.client.post(url,headers=self.reader_headers,json={"status":"checked","examined":0}).status_code,422)
  report={"status":"checked","examined":5,"duplicates_skipped":1,"not_relevant":1,"notes":"Synthetic review only"}
  finished=self.client.post(url,headers=self.reader_headers,json=report)
  self.assertEqual(finished.status_code,200,finished.text)
  self.assertEqual(len(finished.json()["drafts"]),3)
  self.assertEqual(finished.json()["published_count"],0)
  self.assertNotIn("actor",finished.json())
  self.assertEqual(self.client.post(url,headers=self.reader_headers,json=report).status_code,200)
  self.assertEqual(self.post(body).status_code,409)
  self.assertEqual(self.snapshot(),before)
 def test_expiry_revocation_and_other_researcher_cannot_write(self):
  self.prepare();self.enable(create_drafts=True);identifier=self.start().json()["id"]
  registered=self.client.post("/auth/register",json={"email":"other-researcher@example.org","password":"synthetic-password-123","display_name":"Researcher"}).json()
  headers={"Authorization":"Bearer "+registered["access_token"]};user=self.client.get("/me",headers=headers).json()
  self.client.put("/admin/research-access/"+user["id"],headers=self.headers,json={"enabled":True,"create_drafts":True})
  self.assertEqual(self.client.post(f"/research/discovery-runs/{identifier}/finish",headers=headers,json={"status":"checked"}).status_code,403)
  body={**self.body(),"discovery_run_id":identifier}
  response=self.client.post("/research/drafts",headers=headers,data={"payload":json.dumps(body)})
  self.assertEqual(response.status_code,409)
  import research_discovery
  with patch.object(research_discovery,"NOW",return_value=datetime.now(timezone.utc)+timedelta(hours=2)):
   self.assertEqual(self.post(body).status_code,409)
   self.assertEqual(self.client.post(f"/research/discovery-runs/{identifier}/finish",headers=self.reader_headers,json={"status":"checked"}).status_code,409)
   self.assertEqual(self.client.post(f"/research/discovery-runs/{identifier}/finish",headers=self.reader_headers,json={"status":"interrupted","notes":"Session expired"}).status_code,200)
  self.enable(create_drafts=False)
  self.assertEqual(self.start("revoked-test").status_code,403)
 def test_duplicate_check_sees_saved_drafts_tracking_urls_and_removed_catalogue(self):
  self.prepare();self.enable(create_drafts=True)
  saved=self.post().json()["draft"]
  response=self.client.post("/research/duplicate-check",headers=self.reader_headers,json={"source_urls":[self.body()["source_urls"][0]+"?utm_source=synthetic"]})
  self.assertEqual(response.status_code,200,response.text)
  self.assertEqual(response.json()["matches"][0]["id"],saved["id"])
  store=StageVivaStorage(self.database)
  try:
   row=store.get_opportunity_for_admin(self.opportunity_id);doc=row["opportunity"];doc["stageviva_admin"]={"deleted":True,"reason":"private moderation note"}
   store.connection.execute("UPDATE opportunities SET opportunity_json=? WHERE id=?",(json.dumps(doc),self.opportunity_id));store.connection.commit()
  finally:store.close()
  response=self.client.post("/research/duplicate-check",headers=self.reader_headers,json={"title":"Company dancers"})
  self.assertEqual(response.json()["matches"][0]["kind"],"removed")
  self.assertNotIn("private moderation note",response.text)
  warn=self.post({"title":"Company dancers","source_text":"Synthetic reference"}).json()["draft"]
  self.assertEqual(warn["duplicate_matches"][0]["kind"],"removed")
 def test_concurrent_start_claims_one_active_review_and_daily_retry_limit(self):
  from concurrent.futures import ThreadPoolExecutor
  self.prepare();self.enable(create_drafts=True)
  with ThreadPoolExecutor(max_workers=2) as pool:
   results=list(pool.map(self.start,["concurrent-one","concurrent-two"]))
  self.assertEqual({r.status_code for r in results},{200,201})
  self.assertEqual(len({r.json()["id"] for r in results}),1)
  identifier=results[0].json()["id"]
  self.client.post(f"/research/discovery-runs/{identifier}/finish",headers=self.reader_headers,json={"status":"blocked","notes":"Synthetic login blocker"})
  for i in range(2):
   run=self.start(f"later-review-{i}");self.assertEqual(run.status_code,201)
   self.client.post(f"/research/discovery-runs/{run.json()['id']}/finish",headers=self.reader_headers,json={"status":"blocked"})
  self.assertEqual(self.start("too-many-reviews").status_code,429)
 def test_run_filter_and_lowered_owner_budget_apply_to_the_active_review(self):
  self.prepare();self.enable(create_drafts=True);identifier=self.start().json()["id"]
  self.post({**self.body(),"discovery_run_id":identifier})
  self.post({"title":"Unrelated ad hoc draft","source_text":"Synthetic source"})
  linked=self.client.get("/research/drafts",headers=self.reader_headers,params={"discovery_run_id":identifier})
  self.assertEqual(len(linked.json()["items"]),1)
  source=next(s for s in self.client.get("/admin/research-discovery",headers=self.headers).json()["sources"] if s["id"]=="danza_app")
  body={k:source[k] for k in ("revision","name","url","enabled","priority","draft_limit","notes")};body["draft_limit"]=1
  self.assertEqual(self.client.put("/admin/discovery-sources/danza_app",headers=self.headers,json=body).status_code,200)
  self.assertEqual(self.post({**self.body(),"title":"Beyond reduced budget","discovery_run_id":identifier}).status_code,409)
 def test_draft_corrections_preserve_id_scope_sources_and_revision_guard(self):
  self.prepare();self.enable(create_drafts=True);before=self.snapshot()
  saved=self.post().json()["draft"];self.assertTrue(saved["can_edit"])
  url="/research/drafts/"+saved["id"]
  body={"revision":saved["revision"],"input":{**self.body(),"call_type":"private","research_notes":"Invitation-only; corrected without publishing"}}
  edited=self.client.patch(url,headers=self.reader_headers,json=body)
  self.assertEqual(edited.status_code,200,edited.text)
  draft=edited.json()["draft"]
  self.assertEqual(draft["id"],saved["id"]);self.assertFalse(draft["published"])
  self.assertEqual(draft["input"]["call_type"],"private")
  self.assertNotEqual(draft["revision"],saved["revision"])
  self.assertEqual(self.client.patch(url,headers=self.reader_headers,json=body).status_code,409)
  self.assertEqual(self.client.get("/admin/research-drafts/"+saved["id"],headers=self.headers).json()["can_edit"],False)
  injected={"revision":draft["revision"],"input":{**self.body(),"publish":True}}
  self.assertEqual(self.client.patch(url,headers=self.reader_headers,json=injected).status_code,422)
  self.enable(create_drafts=False)
  self.assertEqual(self.client.patch(url,headers=self.reader_headers,json={**body,"revision":draft["revision"]}).status_code,403)
  self.assertEqual(self.snapshot(),before)
 def test_owner_duplicate_check_uses_owner_access_without_impersonating_dot(self):
  self.prepare();self.enable(create_drafts=True);before=self.snapshot()
  result=self.client.post("/admin/research-duplicate-check",headers=self.headers,json={"title":"Company dancers"})
  self.assertEqual(result.status_code,200,result.text)
  self.assertEqual(result.json()["matches"][0]["kind"],"catalogue")
  self.assertEqual(self.client.post("/admin/research-duplicate-check",headers=self.reader_headers,json={"title":"Company dancers"}).status_code,403)
  self.assertEqual(self.snapshot(),before)
 def test_generic_homepage_does_not_merge_unrelated_roles_and_secret_urls_rejected(self):
  self.prepare();self.enable(create_drafts=True)
  self.post({"title":"Ballet dancer role","source_urls":["https://synthetic.example/"]})
  result=self.client.post("/research/duplicate-check",headers=self.reader_headers,json={"title":"Jazz dancer role","source_urls":["https://synthetic.example/"]})
  self.assertEqual(result.json()["matches"],[])
  from research_discovery import canonical
  self.assertEqual(canonical("https://synthetic.example/en/"),"")
  self.assertNotEqual(canonical("https://synthetic.example/auditions?id=123"),canonical("https://synthetic.example/auditions?id=456"))
  self.assertEqual(self.client.post("/research/duplicate-check",headers=self.reader_headers,json={"source_urls":["https://synthetic.example/page?token=do-not-store"]}).status_code,422)
if __name__=="__main__":unittest.main()
