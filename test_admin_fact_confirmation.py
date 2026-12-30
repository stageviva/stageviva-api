"""Owner can record a performer's answer, not fabricate an ability score."""
import copy
import json
import unittest
from unittest.mock import patch
import api
from storage import StageVivaStorage
import test_cv_upload_safety as upload_fixture

class AdminFactConfirmationTest(unittest.TestCase):
    setUp=upload_fixture.CvUploadSafetyTest.setUp

    def test_owner_only_revision_guard_and_persistent_training_confirmation(self):
        document={"identity":{"name":"Fictional artist"},"disciplines":[{"discipline":"classical_ballet"}]}
        facts={"engine_version":"career-dna-v1","provenance":"source_checked","events":[{"id":"school","kind":"vocational","style":"classical_ballet","institution":"Fictional School","programme":"Ballet Diploma","training_stage":"unknown","evidence":["Professional Ballet Diploma 2023 - 2026"]}],"abilities":[]}
        store = StageVivaStorage(self.database)
        try:
            store.upsert_artist_for_user(self.user_id,document)
            store.save_scoring_facts("artist",self.user_id,facts,store.get_artist_for_user(self.user_id)["dna"])
            store.connection.commit()
        finally:
            store.close()
        path=f"/admin/style-assessments/artist/{self.user_id}"
        self.assertEqual(self.client.post(path+"/answers",headers=self.headers,json={"calculation_signature":"x","answers":[{"id":"x","answer":"Graduated"}]}).status_code,403)
        with patch.dict(api.os.environ,{"STAGEVIVA_ADMIN_EMAILS":"synthetic-cv@example.com"}):
            before=self.client.get(path,headers=self.headers).json()
            q=before["confirmation_questions"][0]
            self.assertIn("training_stage",q["id"])
            body={"calculation_signature":"stale","answers":[{"id":q["id"],"answer":"Graduated"}]}
            self.assertEqual(self.client.post(path+"/answers",headers=self.headers,json=body).status_code,409)
            body["calculation_signature"]=before["calculation_signature"]
            result=self.client.post(path+"/answers",headers=self.headers,json=body)
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()["facts"]["events"][0]["training_stage"],"graduated")
            self.assertIn("training_stage",result.json()["facts"]["events"][0]["confirmed_fields"])
            self.assertEqual(result.json()["facts"]["confirmation_audit"][-1]["source"],"Owner recorded performer confirmation")
            self.assertFalse(any("training_stage" in row["id"] for row in result.json()["confirmation_questions"]))
            self.assertEqual(self.client.post(path+"/answers",headers=self.headers,json=body).status_code,409)

if __name__=="__main__": unittest.main()
