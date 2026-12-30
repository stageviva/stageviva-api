"""Proposals need a separate permission and never become published facts."""
import json
import unittest

import test_research_access
from storage import StageVivaStorage


class ResearchProposalTest(unittest.TestCase):
    setUp = test_research_access.ResearchAccessTest.setUp
    prepare = test_research_access.ResearchAccessTest.prepare
    grant = test_research_access.ResearchAccessTest.grant

    def body(self):
        detail = self.client.get(f"/research/opportunities/{self.opportunity_id}", headers=self.reader_headers).json()
        return {"kind": "opportunity", "subject": self.opportunity_id, "base_revision": detail["workspace"]["revision"], "corrections": "Propose application email casting@example.org; keep the missing audition date unknown.", "confidence": "moderate", "sources": [{"url": "https://company.example/audition", "quote": "Send applications to casting@example.org"}], "unresolved": "No audition date could be verified."}

    def allow_proposals(self):
        result = self.client.put(self.access_path, headers=self.headers, json={"enabled": True, "submit_proposals": True})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["can_submit_proposals"])

    def snapshot(self):
        storage = StageVivaStorage(self.database)
        try:
            return {table: [tuple(row) for row in storage.connection.execute(f"SELECT * FROM {table}")] for table in ("opportunities", "evidence_assessments", "scoring_institutions", "scoring_institution_style_metadata", "scoring_institution_research")}
        finally: storage.close()

    def test_existing_read_role_cannot_submit_or_elevate_itself(self):
        self.prepare(); self.grant()
        self.assertFalse(self.client.get("/research/access", headers=self.reader_headers).json()["can_submit_proposals"])
        self.assertEqual(self.client.post("/research/proposals", headers=self.reader_headers, json=self.body()).status_code, 403)
        self.assertEqual(self.client.put(self.access_path, headers=self.reader_headers, json={"enabled": True, "submit_proposals": True}).status_code, 403)

    def test_durable_idempotent_save_does_not_change_facts_or_queue(self):
        self.prepare(); self.grant(); self.allow_proposals()
        body = self.body(); before = self.snapshot()
        first = self.client.post("/research/proposals", headers=self.reader_headers, json=body)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertFalse(first.json()["proposal"]["applied"])
        self.assertEqual(first.json()["proposal"]["evidence_status"], "submitted_not_independently_verified")
        self.assertNotIn("actor", first.json()["proposal"])
        repeat = self.client.post("/research/proposals", headers=self.reader_headers, json=body)
        self.assertTrue(repeat.json()["duplicate"])
        self.assertEqual(self.snapshot(), before)
        saved = self.client.get("/admin/research-proposals", headers=self.headers).json()["items"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["corrections"], body["corrections"])
        self.assertEqual(self.client.get("/research/proposals", headers=self.reader_headers).json()["items"][0]["id"], saved[0]["id"])

    def test_stale_revision_private_source_and_missing_quote_rejected(self):
        self.prepare(); self.grant(); self.allow_proposals()
        body = self.body(); body["base_revision"] = "0" * 64
        self.assertEqual(self.client.post("/research/proposals", headers=self.reader_headers, json=body).status_code, 409)
        for source in [{"url": "http://127.0.0.1/private", "quote": "Cannot fetch private services"}, {"url": "https://company.example/audition", "quote": ""}]:
            body = self.body(); body["sources"] = [source]
            self.assertEqual(self.client.post("/research/proposals", headers=self.reader_headers, json=body).status_code, 422)

    def test_institution_proposal_has_its_own_revision_and_does_not_update_ratings(self):
        self.prepare(); self.grant(); self.allow_proposals()
        report = self.client.get("/research/institutions", headers=self.reader_headers).json()["items"][0]
        body = self.body(); body.update(kind="institution", subject=report["name"], base_revision=report["revision"], corrections="Proposed Ballet reference range 80–85; estimate only, pending source review.")
        before = self.snapshot()
        result = self.client.post("/research/proposals", headers=self.reader_headers, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.snapshot(), before)

    def test_revoking_proposals_preserves_read_access_and_blocks_existing_session(self):
        self.prepare(); self.grant(); self.allow_proposals()
        body = self.body()
        self.client.put(self.access_path, headers=self.headers, json={"enabled": True, "submit_proposals": False})
        self.assertEqual(self.client.post("/research/proposals", headers=self.reader_headers, json=body).status_code, 403)
        self.assertEqual(self.client.get("/research/proposals", headers=self.reader_headers).status_code, 200)
        self.assertEqual(self.client.get("/admin/performers", headers=self.reader_headers).status_code, 403)
        self.assertEqual(self.client.patch(f"/admin/opportunities/{self.opportunity_id}/workspace", headers=self.reader_headers, json={"revision": "x", "completion": "complete", "publish": True}).status_code, 403)


if __name__ == "__main__": unittest.main()
