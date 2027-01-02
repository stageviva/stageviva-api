"""Real permission/transaction boundaries with isolated fictional catalogue data."""
import copy
import json
import unittest
from unittest.mock import patch

from test_research_drafts import ResearchDraftTest
from storage import StageVivaStorage


class ResearchCatalogueEditorTest(unittest.TestCase):
    setUp = ResearchDraftTest.setUp
    prepare = ResearchDraftTest.prepare
    enable = ResearchDraftTest.enable

    def detail(self):
        response = self.client.get(self.path, headers=self.reader_headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def setup_editor(self, live=False):
        self.prepare()
        self.enable(edit_catalogue=True)
        self.path = f"/research/opportunities/{self.opportunity_id}/workspace"
        if live:
            store = StageVivaStorage(self.database)
            store.connection.execute("UPDATE opportunities SET visible=1,hidden_reason=NULL WHERE id=?", (self.opportunity_id,))
            store.connection.commit()
            store.close()

    def payload(self, **changes):
        detail = self.detail()
        return {"revision": detail["workspace"]["revision"], "assessment_revision": detail["assessment"]["calculation_signature"],
                "completion": "missing_info", "research_note": "Official company announcement checked; title clarified.", **changes}

    def test_separate_permission_required_and_revocable(self):
        self.prepare()
        self.path = f"/research/opportunities/{self.opportunity_id}/workspace"
        self.enable(manage_catalogue=True, submit_proposals=True, create_drafts=True)
        self.assertEqual(self.client.get(self.path, headers=self.reader_headers).status_code, 403)
        self.assertEqual(self.client.patch(self.path, headers=self.reader_headers, json={}).status_code, 403)
        self.enable(edit_catalogue=True)
        self.assertTrue(self.detail()["can_edit"])
        self.enable(edit_catalogue=False)
        self.assertEqual(self.client.get(self.path, headers=self.reader_headers).status_code, 403)

    def test_edits_existing_hidden_listing_with_audit_no_publication_or_ai(self):
        self.setup_editor()
        data = self.detail()
        doc = copy.deepcopy(data["opportunity"])
        doc["identity"]["title"]["value"] = "Fictional Company — Professional ballet dancers"
        body = self.payload(opportunity=doc)
        import api
        with patch.object(api, "match_artist_to_opportunity", side_effect=AssertionError("No paid matching")):
            saved = self.client.patch(self.path, headers=self.reader_headers, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertFalse(saved.json()["workspace"]["live"])
        self.assertFalse(saved.json()["can_publish"])
        store = StageVivaStorage(self.database)
        record = store.get_opportunity_for_admin(self.opportunity_id)
        self.assertFalse(record["visible"])
        audit = record["opportunity"]["stageviva_admin"]["research_edit_audit"][-1]
        self.assertEqual(audit["actor"], self.reader_id)
        self.assertIn("identity.title", audit["fields"])
        self.assertEqual(store.count("match_results"), 0)
        store.close()
        stale = self.client.patch(self.path, headers=self.reader_headers, json=body)
        self.assertEqual(stale.status_code, 409)

    def test_publish_unpublish_conflict_resolution_and_permission_injection_rejected(self):
        self.setup_editor()
        body = self.payload()
        for extra in ({"publish": True}, {"publish": False}, {"resolve_conflicts": True}, {"visible": True}, {"edit_catalogue": True}):
            response = self.client.patch(self.path, headers=self.reader_headers, json={**body, **extra})
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.put(self.access_path, headers=self.reader_headers, json={"enabled": True, "edit_catalogue": True}).status_code, 403)

    def test_metadata_cannot_delete_or_publish_and_preview_does_not_save(self):
        self.setup_editor()
        doc = copy.deepcopy(self.detail()["opportunity"])
        doc["stageviva_admin"] = {"deleted": True, "visible": True, "field_locks": {}}
        doc["research_draft"] = {"published": True}
        doc["identity"]["description"]["value"] = "Verified fictional role description."
        body = self.payload(opportunity=doc)
        preview = self.client.post(self.path.replace("/workspace", "/preview"), headers=self.reader_headers, json={"revision": body["revision"], "opportunity": doc})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertNotEqual(self.detail()["opportunity"]["identity"]["description"]["value"], doc["identity"]["description"]["value"])
        result = self.client.patch(self.path, headers=self.reader_headers, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        store = StageVivaStorage(self.database)
        record = store.get_opportunity_for_admin(self.opportunity_id)
        self.assertFalse(record["visible"])
        self.assertFalse(record["opportunity"]["stageviva_admin"].get("deleted", False))
        self.assertNotIn("research_draft", record["opportunity"])
        store.close()

    def test_scores_and_conditions_saved_together_and_can_be_read_back(self):
        self.setup_editor()
        style = {"style": "classical_ballet", "score": 78, "primary": True, "importance": "essential", "confidence": "medium", "reason": "Professional company classical technique", "evidence": ["Excellent classical technique required"]}
        condition = {"id": "experience", "category": "experience", "name": "Professional performing experience", "importance": "mandatory", "operator": "minimum", "values": ["3"], "evidence": ["At least three years professional experience"]}
        body = self.payload(styles=[style], conditions=[condition])
        result = self.client.patch(self.path, headers=self.reader_headers, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        detail = self.detail()
        row = next(row for row in detail["assessment"]["styles"] if row["style"] == "classical_ballet")
        self.assertEqual(row["score"], 78)
        self.assertEqual(detail["assessment"]["facts"]["conditions"][0]["importance"], "mandatory")
        self.assertFalse(detail["workspace"]["live"])

    def test_live_state_preserved_and_owner_field_lock_respected(self):
        self.setup_editor(live=True)
        doc = self.detail()["opportunity"]
        doc["identity"]["description"]["value"] = "Verified short description of this professional casting."
        style = {"style": "classical_ballet", "score": 78, "primary": True, "importance": "essential", "confidence": "medium", "reason": "Professional classical casting", "evidence": ["Excellent classical technique required"]}
        result = self.client.patch(self.path, headers=self.reader_headers, json=self.payload(opportunity=doc, styles=[style]))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["workspace"]["live"])
        store = StageVivaStorage(self.database)
        raw = store.get_opportunity_for_admin(self.opportunity_id)["opportunity"]
        raw.setdefault("stageviva_admin", {}).setdefault("field_locks", {})["identity.title"] = {"actor": "owner", "at": "now"}
        store.connection.execute("UPDATE opportunities SET opportunity_json=? WHERE id=?", (json.dumps(raw), self.opportunity_id))
        store.connection.commit()
        store.close()
        doc = self.detail()["opportunity"]
        doc["identity"]["title"]["value"] = "Do not replace owner correction"
        self.assertEqual(self.client.patch(self.path, headers=self.reader_headers, json=self.payload(opportunity=doc)).status_code, 409)

    def test_existing_live_conflicts_and_missing_score_do_not_block_research_save(self):
        self.setup_editor(live=True)
        store = StageVivaStorage(self.database)
        raw = store.get_opportunity_for_admin(self.opportunity_id)["opportunity"]
        raw["stageviva_review"]["conflicts"] = ["Source A and source B disagree about rehearsal pay"]
        store.connection.execute("UPDATE opportunities SET opportunity_json=? WHERE id=?", (json.dumps(raw), self.opportunity_id))
        store.connection.commit()
        store.close()
        doc = self.detail()["opportunity"]
        doc["identity"]["description"]["value"] = "A professional ballet company seeks dancers for its upcoming season."
        result = self.client.patch(self.path, headers=self.reader_headers, json=self.payload(opportunity=doc))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["workspace"]["live"])
        self.assertEqual(result.json()["opportunity"]["stageviva_review"]["conflicts"], raw["stageviva_review"]["conflicts"])
        self.assertEqual(result.json()["workspace"]["completion"], "missing_info")
        refused = self.client.patch(self.path, headers=self.reader_headers, json=self.payload(completion="complete"))
        self.assertEqual(refused.status_code, 422, refused.text)
        self.assertIn("Missing info", refused.text)

    def test_existing_live_edit_cannot_remove_application_essential(self):
        self.setup_editor(live=True)
        doc = self.detail()["opportunity"]
        doc["application"] = {}
        response = self.client.patch(self.path, headers=self.reader_headers, json=self.payload(opportunity=doc))
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("remove essential", response.text)
        self.assertTrue(self.detail()["workspace"]["live"])

    def test_research_catalogue_loads_only_requested_page(self):
        self.setup_editor()
        with patch.object(StageVivaStorage, "list_all_opportunities", side_effect=AssertionError("Full catalogue decoded")), patch.object(StageVivaStorage, "get_opportunity_for_admin", wraps=None) as get:
            # An empty page still reports the real total without loading any document.
            response = self.client.get("/research/opportunities?limit=1&offset=999", headers=self.reader_headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertGreaterEqual(response.json()["total"], 1)
            self.assertEqual(response.json()["items"], [])
            get.assert_not_called()
        with patch.object(StageVivaStorage, "list_all_opportunities", side_effect=AssertionError("Full catalogue decoded")):
            response = self.client.get("/research/opportunities?limit=1&offset=0", headers=self.reader_headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["items"]), 1)


if __name__ == "__main__":
    unittest.main()
