"""Draft scope cannot create or publish a catalogue opportunity, even when complete."""
import io
import json
import unittest
from pathlib import Path
from PIL import Image

import api
import test_research_access
from storage import StageVivaStorage


class ResearchDraftTest(unittest.TestCase):
    setUp = test_research_access.ResearchAccessTest.setUp
    prepare = test_research_access.ResearchAccessTest.prepare
    grant = test_research_access.ResearchAccessTest.grant

    def enable(self, **permissions):
        response = self.client.put(self.access_path, headers=self.headers, json={"enabled": True, **permissions})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def body(self):
        return {"title": "Separate draft-only audition", "organisation": "Synthetic Company", "role": "Ballet dancers", "description": "A professional dance opportunity for testing draft intake only.", "source_text": "Synthetic call. Professional Ballet dancers; apply to casting@example.org by 1 December 2099 for a full 2099 season.", "source_urls": ["https://company.example/new-audition"], "application_email": "casting@example.org", "deadline": "2099-12-01", "contract_types": ["season"], "styles": [{"style": "classical_ballet", "primary": True, "score": 75, "evidence": "Synthetic professional ballet company role"}]}

    def post(self, body=None, images=None):
        return self.client.post("/research/drafts", headers=self.reader_headers, data={"payload": json.dumps(body or self.body())}, files=images)

    def snapshot(self):
        store = StageVivaStorage(self.database)
        try:
            return {table: [tuple(row) for row in store.connection.execute(f"SELECT * FROM {table}")] for table in ("opportunities", "evidence_assessments", "scoring_institutions", "scoring_institution_style_metadata", "scoring_institution_research", "match_results", "opportunity_imports")}
        finally: store.close()

    def test_explicit_scope_and_updates_preserve_other_permissions(self):
        self.prepare(); self.grant()
        self.assertEqual(self.post().status_code, 403)
        self.enable(submit_proposals=True)
        self.assertEqual(self.post().status_code, 403)
        granted = self.enable(create_drafts=True)
        self.assertTrue(granted["can_submit_proposals"])
        self.assertTrue(granted["can_create_drafts"])
        self.assertNotIn("publish", json.dumps(granted["scopes"]))
        self.assertTrue(self.enable(submit_proposals=False)["can_create_drafts"])
        self.assertEqual(self.client.put(self.access_path, headers=self.reader_headers, json={"enabled": True, "create_drafts": True}).status_code, 403)

    def test_complete_draft_is_durable_hidden_and_never_queued_or_scored(self):
        self.prepare(); self.enable(create_drafts=True)
        before = self.snapshot()
        first = self.post()
        self.assertEqual(first.status_code, 201, first.text)
        draft = first.json()["draft"]
        self.assertEqual(draft["missing_essentials"], [])
        self.assertFalse(draft["visible"])
        self.assertFalse(draft["published"])
        self.assertEqual(draft["status"], "draft")
        self.assertIsNone(draft["catalogue_opportunity_id"])
        self.assertEqual(draft["preview"]["application"]["email"], "casting@example.org")
        self.assertNotIn("actor", draft)
        self.assertEqual(self.snapshot(), before)
        owner = self.client.get(f"/admin/research-drafts/{draft['id']}", headers=self.headers)
        self.assertEqual(owner.status_code, 200)
        self.assertEqual(owner.json()["input"]["source_text"], self.body()["source_text"])
        repeated = self.post()
        self.assertEqual(repeated.status_code, 200)
        self.assertTrue(repeated.json()["duplicate"])
        self.assertEqual(len(self.client.get("/research/drafts", headers=self.reader_headers).json()["items"]), 1)
        self.assertEqual(self.snapshot(), before)

    def test_publish_flags_and_existing_catalogue_ids_are_never_accepted(self):
        self.prepare(); self.enable(create_drafts=True)
        for field in ["publish", "visible", "opportunity_id", "opportunity"]:
            body = self.body(); body[field] = True
            self.assertEqual(self.post(body).status_code, 422, field)
        saved = self.post().json()["draft"]
        self.assertEqual(self.client.patch(f"/admin/opportunities/{saved['id']}/workspace", headers=self.headers, json={"revision": "x", "completion": "complete", "publish": True}).status_code, 404)
        for method in ("patch", "put", "delete"):
            self.assertEqual(getattr(self.client, method)(f"/research/drafts/{saved['id']}", headers=self.reader_headers).status_code, 405)
        self.assertEqual(self.client.get("/admin/performers", headers=self.reader_headers).status_code, 403)

    def test_missing_fields_and_duplicate_warning_do_not_modify_the_original(self):
        self.prepare(); self.enable(create_drafts=True)
        before = self.snapshot()
        body = {"title": "Company dancers", "source_urls": ["https://company.example/audition"]}
        response = self.post(body)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertIn("Company dancers", response.json()["draft"]["possible_duplicate_titles"])
        self.assertTrue(response.json()["draft"]["missing_essentials"])
        self.assertEqual(self.snapshot(), before)

    def test_sources_scores_and_dates_are_validated(self):
        self.prepare(); self.enable(create_drafts=True)
        for update in [{"source_urls": ["http://127.0.0.1/private"]}, {"deadline": "tomorrow"}, {"application_email": "not-email"}, {"styles": [{"style": "classical_ballet", "score": 75}]}, {"styles": [{"style": "classical_ballet", "score": 101, "evidence": "Synthetic evidence"}]}]:
            body = {**self.body(), **update}
            self.assertEqual(self.post(body).status_code, 422, update)
        self.assertEqual(self.post({"title": "Empty source"}).status_code, 422)

    def test_private_screenshots_and_revocation(self):
        self.prepare(); self.enable(create_drafts=True)
        output = io.BytesIO(); Image.new("RGB", (200, 200), "white").save(output, format="PNG")
        image = output.getvalue()
        before = self.snapshot()
        result = self.post(images=[("screenshots", ("announcement.png", image, "image/png"))])
        self.assertEqual(result.status_code, 201, result.text)
        draft = result.json()["draft"]
        self.assertEqual(len(draft["screenshots"]), 1)
        self.assertNotIn(str(api.IMPORTS_DIR), result.text)
        self.assertEqual(self.client.get(draft["screenshots"][0], headers=self.reader_headers).content, image)
        self.assertEqual(self.client.get(draft["screenshots"][0]).status_code, 401)
        self.assertEqual(self.snapshot(), before)
        self.enable(create_drafts=False)
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(self.client.get("/research/drafts", headers=self.reader_headers).status_code, 200)
        self.client.put(self.access_path, headers=self.headers, json={"enabled": False})
        self.assertEqual(self.client.get(draft["screenshots"][0], headers=self.reader_headers).status_code, 403)

    def test_bad_image_does_not_save_a_partial_draft_or_attachment(self):
        self.prepare(); self.enable(create_drafts=True)
        before = self.snapshot()
        response = self.post(images=[("screenshots", ("../../fake.png", b"not an image", "image/png"))])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.client.get("/research/drafts", headers=self.reader_headers).json()["items"], [])
        self.assertFalse((api.IMPORTS_DIR / "research-drafts").exists())


if __name__ == "__main__": unittest.main()
