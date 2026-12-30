"""Read-only permission boundary using real auth and isolated synthetic storage."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import api
import test_cv_upload_safety
from storage import StageVivaStorage
from opportunity_discovery import DiscoveredOpportunity
from test_career_workspace_v2 import document


class ResearchAccessTest(unittest.TestCase):
    setUp = test_cv_upload_safety.CvUploadSafetyTest.setUp

    def prepare(self):
        owner = patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"})
        owner.start()
        self.addCleanup(owner.stop)
        context = patch.object(api, "IMPORTS_DIR", Path(self.directory.name) / "imports")
        context.start()
        self.addCleanup(context.stop)
        registered = self.client.post("/auth/register", json={"email": "dot@example.com", "password": "synthetic-dot-password-123", "display_name": "dot_reviewer"}).json()
        self.reader_headers = {"Authorization": "Bearer " + registered["access_token"]}
        self.reader_id = self.client.get("/me", headers=self.reader_headers).json()["id"]
        self.access_path = f"/admin/research-access/{self.reader_id}"
        store = StageVivaStorage(self.database)
        try:
            self.opportunity_id = store.upsert_opportunity(DiscoveredOpportunity("Company dancers", "https://company.example/audition", "Test", "https://company.example/", "ballet"), document(), hidden_reason="needs_information")
            store.connection.execute("CREATE TABLE IF NOT EXISTS opportunity_imports (id TEXT PRIMARY KEY, opportunity_id TEXT, created_at INTEGER, images_json TEXT, caption TEXT, source_text TEXT, source_url TEXT, reference_url TEXT, owner_id TEXT)")
            folder = api.IMPORTS_DIR / "source-job"
            folder.mkdir(parents=True)
            image = folder / "announcement.png"
            image.write_bytes(b"synthetic-image-bytes")
            store.connection.execute("INSERT INTO opportunity_imports VALUES (?,?,?,?,?,?,?,?,?)", ("source-job", self.opportunity_id, 1, json.dumps([str(image)]), "Original source caption", "Verified source text", "https://company.example/audition", "https://company.example/", "private-owner-id"))
            store.connection.commit()
        finally:
            store.close()

    def grant(self):
        response = self.client.put(self.access_path, headers=self.headers, json={"enabled": True})
        self.assertEqual(response.status_code, 200, response.text)

    def test_explicit_grant_and_immediate_revocation_without_changing_membership(self):
        self.prepare()
        self.assertEqual(self.client.get("/research/opportunities", headers=self.reader_headers).status_code, 403)
        self.assertEqual(self.client.put(self.access_path, headers=self.reader_headers, json={"enabled": True}).status_code, 403)
        self.grant()
        me = self.client.get("/me", headers=self.reader_headers).json()
        self.assertEqual(me["membership_tier"], "free")
        self.assertFalse(me["is_admin"])
        self.assertEqual(me["research_access"]["role"], "dot_reviewer")
        self.assertEqual(self.client.get("/research/opportunities", headers=self.reader_headers).status_code, 200)
        self.assertEqual(self.client.put(self.access_path, headers=self.headers, json={"enabled": False}).status_code, 200)
        self.assertEqual(self.client.get("/research/opportunities", headers=self.reader_headers).status_code, 403)

    def test_every_read_and_screenshot_leave_saved_data_unchanged(self):
        self.prepare()
        self.grant()
        def dump():
            store = StageVivaStorage(self.database)
            try: return "\n".join(store.connection.iterdump())
            finally: store.close()
        before = dump()
        for path in ["/research/access", "/research/opportunities", f"/research/opportunities/{self.opportunity_id}", "/research/institutions", "/research/queue"]:
            response = self.client.get(path, headers=self.reader_headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "private, no-store")
            self.assertNotIn("private-owner-id", response.text)
            self.assertNotIn("images_json", response.text)
        screenshot = self.client.get(f"/research/opportunities/{self.opportunity_id}/screenshots/0", headers=self.reader_headers)
        self.assertEqual(screenshot.status_code, 200)
        self.assertEqual(screenshot.content, b"synthetic-image-bytes")
        self.assertEqual(dump(), before)

    def test_reader_cannot_reach_privileged_endpoints_or_write_opportunities(self):
        self.prepare()
        self.grant()
        for path in ["/admin/performers", f"/admin/performers/{self.user_id}/cv", "/admin/scoring-backfill", "/admin/career-matching", "/admin/opportunity-workspace", "/admin/scoring-institutions", self.access_path]:
            self.assertEqual(self.client.get(path, headers=self.reader_headers).status_code, 403, path)
        for method, path, body in [("patch", f"/admin/opportunities/{self.opportunity_id}/workspace", {"revision": "x", "completion": "complete", "publish": True}), ("put", self.access_path, {"enabled": True})]:
            self.assertEqual(getattr(self.client, method)(path, headers=self.reader_headers, json=body).status_code, 403)
        for method in ("post", "patch", "put", "delete"):
            self.assertEqual(getattr(self.client, method)(f"/research/opportunities/{self.opportunity_id}", headers=self.reader_headers).status_code, 405)

    def test_read_does_not_run_legacy_repairs_or_enqueue_research(self):
        self.prepare()
        self.grant()
        store = StageVivaStorage(self.database)
        try:
            store.save_scoring_facts("opportunity", self.opportunity_id, {"requirements": [], "events": []}, document())
            store.connection.commit()
            before = list(store.connection.iterdump())
        finally:
            store.close()
        import career_fact_normalisation
        original = career_fact_normalisation.normalise
        def needs_repair(facts):
            return {**original(facts), "synthetic_repair_probe": True}
        with patch.object(career_fact_normalisation, "normalise", side_effect=needs_repair):
            result = self.client.get(f"/research/opportunities/{self.opportunity_id}", headers=self.reader_headers)
        self.assertEqual(result.status_code, 200, result.text)
        store = StageVivaStorage(self.database)
        try:
            self.assertEqual(list(store.connection.iterdump()), before)
        finally:
            store.close()

    def test_deleted_opportunity_and_screenshot_are_not_accessible(self):
        self.prepare()
        self.grant()
        store = StageVivaStorage(self.database)
        try:
            row = store.get_opportunity_for_admin(self.opportunity_id)
            row["opportunity"]["stageviva_admin"] = {"deleted": True}
            store.connection.execute("UPDATE opportunities SET opportunity_json=? WHERE id=?", (json.dumps(row["opportunity"]), self.opportunity_id))
            store.connection.commit()
        finally: store.close()
        self.assertEqual(self.client.get("/research/opportunities", headers=self.reader_headers).json()["total"], 0)
        for path in [f"/research/opportunities/{self.opportunity_id}", f"/research/opportunities/{self.opportunity_id}/screenshots/0"]:
            self.assertEqual(self.client.get(path, headers=self.reader_headers).status_code, 404)

    def test_path_escape_and_negative_screenshot_index_rejected(self):
        self.prepare()
        self.grant()
        path = f"/research/opportunities/{self.opportunity_id}/screenshots/"
        self.assertEqual(self.client.get(path + "-1", headers=self.reader_headers).status_code, 404)
        store = StageVivaStorage(self.database)
        try:
            store.connection.execute("UPDATE opportunity_imports SET images_json=?", (json.dumps([str(self.database)]),))
            store.connection.commit()
        finally: store.close()
        self.assertEqual(self.client.get(path + "0", headers=self.reader_headers).status_code, 404)

    def test_owner_account_cannot_be_designated_independent_reviewer(self):
        self.prepare()
        response = self.client.put(f"/admin/research-access/{self.user_id}", headers=self.headers, json={"enabled": True})
        self.assertEqual(response.status_code, 422)
        self.assertIn("synthetic-cv@example.com is configured as a StageViva founder", response.json()["detail"])
        self.assertEqual(self.client.get("/research/opportunities").status_code, 401)


if __name__ == "__main__":
    unittest.main()
