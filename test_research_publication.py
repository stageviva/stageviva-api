import json
import unittest
from unittest.mock import patch
from test_research_drafts import ResearchDraftTest
from storage import StageVivaStorage


class PublicationTest(unittest.TestCase):
    setUp = ResearchDraftTest.setUp
    prepare = ResearchDraftTest.prepare
    enable = ResearchDraftTest.enable
    body = ResearchDraftTest.body
    post = ResearchDraftTest.post

    def promoted(self, **changes):
        draft = self.post({**self.body(), **changes}).json()["draft"]
        response = self.client.post(f"/research/drafts/{draft['id']}/catalogue", headers=self.reader_headers, json={"revision": draft["revision"]})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["opportunity_id"]

    def setup_publisher(self):
        self.prepare()
        self.enable(create_drafts=True, manage_catalogue=True, edit_catalogue=True)

    def detail(self, oid):
        return self.client.get(f"/research/opportunities/{oid}", headers=self.reader_headers).json()

    def publish(self, oid, revision=None, owner=False):
        revision = revision or self.detail(oid)["workspace"]["revision"]
        path = f"/admin/research-access/{self.reader_id}/publish-test/{oid}" if owner else f"/research/opportunities/{oid}/publish"
        return self.client.post(path, headers=self.headers if owner else self.reader_headers, json={"revision": revision, "note": "Synthetic source, deadline, levels and requirements verified."})

    def test_promotion_preserves_levels_evidence_and_ready_label_without_jobs(self):
        self.setup_publisher()
        db = StageVivaStorage(self.database)
        before = db.connection.execute("SELECT COUNT(*) FROM scoring_institution_research").fetchone()[0]
        db.close()
        oid = self.promoted()
        saved = self.detail(oid)
        self.assertEqual(saved["workspace"]["bucket"], "ready_to_publish")
        self.assertEqual(saved["workspace"]["missing_essentials"], [])
        self.assertEqual(saved["assessment"]["version"], "career-dna-v1")
        row = saved["assessment"]["styles"][0]
        self.assertEqual(row["score"], 75)
        self.assertTrue(row["primary"])
        self.assertIn("Synthetic professional ballet company role", row["evidence"])
        db = StageVivaStorage(self.database)
        self.assertEqual(db.connection.execute("SELECT COUNT(*) FROM scoring_institution_research").fetchone()[0], before)
        self.assertEqual(db.count("match_results"), 0)
        db.close()

    def test_separate_scope_single_trial_idempotency_revocation_and_owner_proxy(self):
        self.setup_publisher()
        one = self.promoted()
        self.assertEqual(self.publish(one).status_code, 403)
        self.enable(publish_catalogue=True, publication_limit=1)
        stale = self.publish(one, revision="stale")
        self.assertEqual(stale.status_code, 409)
        import api
        with patch.object(api, "match_artist_to_opportunity", side_effect=AssertionError("No paid matching")):
            result = self.publish(one, owner=True)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["published"])
        self.assertTrue(self.detail(one)["workspace"]["live"])
        self.assertTrue(self.publish(one, revision="stale").json()["already_published"])
        two = self.promoted(title="Different synthetic production", organisation="Different Company", deadline="2099-11-01")
        self.assertEqual(self.publish(two).status_code, 403)
        self.assertFalse(self.detail(two)["workspace"]["live"])
        self.assertEqual(self.client.get("/research/access", headers=self.reader_headers).json()["publications_used"], 1)
        self.assertEqual(self.client.post(f"/admin/research-access/{self.reader_id}/publish-test/{two}", headers=self.reader_headers, json={"revision":"x", "note":"Synthetic verified source"}).status_code,403)
        self.enable(publish_catalogue=False)
        self.assertEqual(self.publish(one).status_code, 403)

    def test_missing_secondary_or_unstructured_mandatory_rule_cannot_publish(self):
        self.setup_publisher()
        self.enable(publish_catalogue=True)
        one = self.promoted(styles=[{"style":"classical_ballet","score":75,"primary":True,"evidence":"Synthetic source"},{"style":"contemporary","primary":False}])
        self.assertEqual(self.publish(one).status_code, 422)
        two = self.promoted(title="Second test company", mandatory_requirements=["At least 3 professional years"])
        self.assertEqual(self.publish(two).status_code, 422)
        self.assertEqual(self.client.get("/research/access", headers=self.reader_headers).json()["publications_used"], 0)

    def test_wrong_creator_expired_conflicted_or_deleted_rejected(self):
        self.setup_publisher()
        self.enable(publish_catalogue=True)
        self.assertEqual(self.publish(self.opportunity_id).status_code,403)
        for changes in ({"deadline":"2000-01-01"},{"contract_types":[]},{"application_email":"","company_website":"","application_form":""}):
            oid = self.promoted(**changes)
            self.assertEqual(self.publish(oid).status_code,422)
        oid = self.promoted(title="Conflict test")
        db = StageVivaStorage(self.database)
        item = db.get_opportunity_for_admin(oid)
        item["opportunity"]["stageviva_review"]["conflicts"] = ["Conflicting deadline"]
        from evidence_scoring import document_signature
        db.connection.execute("UPDATE opportunities SET opportunity_json=? WHERE id=?", (json.dumps(item["opportunity"]),oid))
        db.connection.execute("UPDATE evidence_assessments SET source_signature=? WHERE entity_id=?", (document_signature(item["opportunity"]), oid))
        db.connection.commit(); db.close()
        self.assertEqual(self.publish(oid).status_code,422)

    def test_failed_save_rolls_back_publication_and_quota_and_duplicate_is_rejected(self):
        self.setup_publisher()
        self.enable(publish_catalogue=True, publication_limit=2)
        one = self.promoted()
        with patch.object(StageVivaStorage, "save_scoring_facts", side_effect=RuntimeError("Synthetic failed transaction")):
            with self.assertRaises(RuntimeError):
                self.publish(one)
        self.assertFalse(self.detail(one)["workspace"]["live"])
        self.assertEqual(self.client.get("/research/access", headers=self.reader_headers).json()["publications_used"], 0)
        self.assertEqual(self.publish(one).status_code,200)
        # A second draft of the same call, rather than an idempotent retry.
        two = self.promoted(research_notes="Separate draft with the same employer, role and dates")
        self.assertEqual(self.publish(two).status_code,422)
        self.assertEqual(self.client.get("/research/access", headers=self.reader_headers).json()["publications_used"], 1)


if __name__ == "__main__":
    unittest.main()
