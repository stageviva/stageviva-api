"""Synthetic onboarding API checks: no workers, providers or real user records."""
import unittest
import test_cv_upload_safety as fixture
from storage import StageVivaStorage
from questionnaire_profile import Intake, profile_and_facts
from pydantic import ValidationError
class QuestionnaireTest(unittest.TestCase):
 setUp=fixture.CvUploadSafetyTest.setUp
 def payload(self):
  return {"name":"Synthetic artist","city":"Madrid","country":"Spain","styles":["classical_ballet","jazz"],"nationalities":["Spain","Ireland"],"languages":["Spanish","English"],"work_rights":["European Union"],"consent":True,"training":[{"institution":"Fictional School","programme":"Ballet Diploma","stage":"graduated","styles":["classical_ballet"],"start":"2020","end":"2023"}]}
 def test_save_resume_submit_and_repeat_preserve_allowance_and_rights(self):
  url="/me/artist-dna/questionnaire";body=self.payload()
  self.assertEqual(self.client.put(url,headers=self.headers,json=body).status_code,200)
  self.assertEqual(self.client.get(url,headers=self.headers).json()["answers"]["name"],body["name"])
  response=self.client.post(url+"/submit",headers=self.headers,json=body)
  self.assertEqual(response.status_code,202,response.text)
  self.assertTrue(self.client.post(url+"/submit",headers=self.headers,json=body).json()["duplicate"])
  body["name"]="Do not overwrite"
  self.assertEqual(self.client.post(url+"/submit",headers=self.headers,json=body).status_code,409)
  self.assertEqual(self.client.put(url,headers=self.headers,json=body).status_code,409)
  store=StageVivaStorage(self.database)
  try:
   artist=store.get_artist_for_user(self.user_id)
   self.assertEqual(artist["dna"]["identity"]["name"],"Synthetic artist")
   self.assertEqual(artist["dna"]["identity"]["location"],"Madrid, Spain")
   self.assertEqual(artist["dna"]["eligibility"]["work_rights"],["European Union"])
   self.assertEqual(store.cv_upload_count_this_month(self.user_id),0)
   self.assertEqual(store.get_cv_analysis(self.user_id)["status"],"matching")
   self.assertEqual(store.get_user(self.user_id)["membership_tier"],"free")
   facts=store.get_evidence_assessment("artist",self.user_id,artist["dna"])
   self.assertEqual(facts["status"],"current")
   self.assertEqual(facts["facts"]["events"][0]["training_stage"],"graduated")
   self.assertEqual(facts["facts"]["input_origin"],"performer_questionnaire")
   self.assertTrue(all(row["score"] is None for row in facts["styles"]))
  finally:store.close()
 def test_missing_essentials_and_score_injection_rejected(self):
  url="/me/artist-dna/questionnaire/submit"
  self.assertEqual(self.client.post(url,headers=self.headers,json={"name":"A"}).status_code,422)
  self.assertEqual(self.client.post(url,headers=self.headers,json={**self.payload(),"score":100}).status_code,422)
  self.assertEqual(self.client.post(url,json=self.payload()).status_code,401)
 def test_student_credits_do_not_become_professional_or_create_work_rights(self):
  data=Intake.model_validate({"name":"A","styles":["jazz"],"nationalities":["United States"],"credits":[{"organisation":"College","role":"Lead","kind":"student","styles":["jazz"],"paid":False}]})
  dna,facts=profile_and_facts(data)
  self.assertEqual(dna["career"]["professional_experience"],[])
  self.assertEqual(len(dna["career"]["student_performances"]),1)
  self.assertEqual(dna["eligibility"]["work_rights"],[])
  self.assertEqual(facts["events"][0]["kind"],"student")
 def test_failed_write_rolls_back_profile_and_can_retry(self):
  from unittest.mock import patch
  with patch.object(StageVivaStorage,"save_scoring_facts",side_effect=RuntimeError("synthetic failure")):
   with self.assertRaises(RuntimeError):self.client.post("/me/artist-dna/questionnaire/submit",headers=self.headers,json=self.payload())
  store=StageVivaStorage(self.database)
  try:
   self.assertIsNone(store.get_artist_for_user(self.user_id))
   self.assertIsNone(store.get_cv_analysis(self.user_id))
  finally:store.close()
  self.assertEqual(self.client.post("/me/artist-dna/questionnaire/submit",headers=self.headers,json=self.payload()).status_code,202)
 def test_bad_dates_and_reversed_periods_are_rejected(self):
  for start,end in (("2026-99","Present"),("2026-02-31","Present"),("2026","2020")):
   body=self.payload();body["training"][0].update(start=start,end=end)
   self.assertEqual(self.client.post("/me/artist-dna/questionnaire/submit",headers=self.headers,json=body).status_code,422)
 def test_new_profile_enters_the_existing_matching_worker(self):
  import api
  from unittest.mock import patch
  self.client.post("/me/artist-dna/questionnaire/submit",headers=self.headers,json=self.payload())
  with patch.object(api,"_match_artist_against_catalogue",return_value={"failed_matches":0}) as matching:
   api._finish_uploaded_cv_matches(self.user_id)
   matching.assert_called_once()
  store=StageVivaStorage(self.database)
  try:self.assertEqual(store.get_cv_analysis(self.user_id)["status"],"complete")
  finally:store.close()
 def test_account_deletion_removes_saved_questionnaire(self):
  self.client.put("/me/artist-dna/questionnaire",headers=self.headers,json=self.payload())
  store=StageVivaStorage(self.database)
  try:
   store.delete_user_account(self.user_id)
   self.assertIsNone(store.connection.execute("SELECT 1 FROM app_settings WHERE key=?",("questionnaire-profile:"+self.user_id,)).fetchone())
  finally:store.close()
if __name__=="__main__":unittest.main()
