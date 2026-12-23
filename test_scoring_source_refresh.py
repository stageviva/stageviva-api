"""Offline regressions for original-language audition evidence and title edits."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import api

from evidence_scoring import (assess_opportunity, stated_experience_years,
    facts_from_saved_opportunity_evidence, FACTS_FIELD)
from storage import StageVivaStorage
from opportunity_discovery import DiscoveredOpportunity
from test_evidence_scoring import audition

SOURCE = "eccellente tecnica di danza classica; altamente qualificato in danza contemporanea; esperienza di almeno 3 anni in compagnie professionali"


def document():
    return {"identity": {"title": {"value": "Dancers"}, "organisation": {"value": "Fictional Company"}},
        "requirements": {"discipline_requirements": {
            "classical_ballet": {"evidence": ["eccellente tecnica di danza classica"]},
            "contemporary": {"evidence": ["altamente qualificato in danza contemporanea"]}},
            "experience": {"criteria": [{"value": "esperienza di almeno 3 anni in compagnie professionali",
                                           "evidence": ["esperienza di almeno 3 anni in compagnie professionali"]}]}},
        "stageviva_review": {"sources": [{"text": "Fictional Company. " + SOURCE}]}}


class SourceScoringTest(unittest.TestCase):
    def test_numeric_and_written_years_in_original_languages(self):
        for text in ("At least 3 years of professional experience", "Three years’ professional experience required",
                     "Almeno 3 anni di esperienza professionale", "esperienza di almeno 3 anni in compagnie professionali",
                     "Experiencia de al menos tres años", "Au moins trois ans d’expérience professionnelle"):
            with self.subTest(text=text):
                self.assertEqual(stated_experience_years([text]), 3)

    def test_company_age_contract_duration_and_conflicting_minima_do_not_become_required_experience(self):
        for text in ("Our company was founded 40 years ago and offers a 3 year contract",
                     "A 3 year contract; professional experience required",
                     "At least 3 years of experience. At least 5 years of experience."):
            self.assertIsNone(stated_experience_years([text]))

    def test_paraphrased_wording_does_not_discard_literal_italian_evidence(self):
        facts = audition()
        facts.update(experience_wording="At least three years of professional experience",
                     experience_evidence=["esperienza di almeno 3 anni in compagnie professionali"])
        self.assertEqual(assess_opportunity(facts, [])["experience"]["score"], 70)

    def test_rebuild_uses_exact_saved_quotes_without_old_high_low_labels(self):
        facts = facts_from_saved_opportunity_evidence(document())
        result = assess_opportunity(facts, [])
        self.assertEqual([r["score"] for r in result["styles"]], [80, 80])
        self.assertEqual(result["experience"]["required_years"], 3)
        self.assertEqual(result["experience"]["score"], 70)
        changed = document(); changed["requirements"]["experience"]["criteria"][0]["value"] = "5 years of professional experience"
        self.assertIsNone(assess_opportunity(facts_from_saved_opportunity_evidence(changed), [])["experience"]["score"])
        changed["requirements"]["discipline_requirements"]["jazz"] = {"evidence": ["Invented jazz requirement"]}
        self.assertNotIn("jazz", [r["style"] for r in facts_from_saved_opportunity_evidence(changed)["requirements"]])

    def test_title_only_edit_keeps_facts_but_requirement_edit_invalidates_them(self):
        with tempfile.TemporaryDirectory() as root:
            store = StageVivaStorage(Path(root)/"test.db")
            try:
                doc = document(); doc[FACTS_FIELD] = facts_from_saved_opportunity_evidence(doc)
                item = DiscoveredOpportunity("Dancers", "https://example.test/audition", "Fictional", "https://example.test", "dance")
                oid = store.upsert_opportunity(item, doc)
                store.update_opportunity_details(oid, {"title": "Clearer dancer title"})
                current = store.get_opportunity_for_admin(oid)["opportunity"]
                self.assertEqual(store.get_evidence_assessment("opportunity", oid, current)["status"], "current")
                store.update_opportunity_details(oid, {"experience_required_level": "5 years professional experience"})
                current = store.get_opportunity_for_admin(oid)["opportunity"]
                self.assertEqual(store.get_evidence_assessment("opportunity", oid, current)["status"], "outdated")
            finally:
                store.close()


class RefreshApiTest(unittest.TestCase):
    from test_cv_upload_safety import CvUploadSafetyTest
    setUp = CvUploadSafetyTest.setUp

    def test_cv_evidence_check_is_owner_only_and_queues_without_rewriting_profile(self):
        store = StageVivaStorage(self.database)
        store.upsert_artist_for_user(self.user_id, {"identity": {"name": "Fictional Dancer"}, "training": []})
        before = store.get_artist_for_user(self.user_id)
        store.close()
        path = api.UPLOADS_DIR / self.user_id / "cv.txt"
        path.parent.mkdir(parents=True, exist_ok=True); path.write_text("Fictional source CV with vocational training", encoding="utf-8")
        source_endpoint = f"/admin/style-assessments/artist/{self.user_id}/source"
        self.assertEqual(self.client.get(source_endpoint, headers=self.headers).status_code, 403)
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"}), patch("scoring_backfill.extract_facts") as ai:
            inspected = self.client.get(source_endpoint, headers=self.headers)
            self.assertEqual(inspected.status_code, 200, inspected.text)
            self.assertEqual(inspected.json(), {"source_kind": "original_cv", "text": path.read_text(encoding="utf-8")})
            ai.assert_not_called()
        endpoint = f"/admin/style-assessments/artist/{self.user_id}/refresh-source"
        self.assertEqual(self.client.post(endpoint, headers=self.headers).status_code, 403)
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"}):
            self.assertEqual(self.client.post(endpoint, headers=self.headers).json()["refresh_status"], "queued")
            self.assertEqual(self.client.post(endpoint, headers=self.headers).json()["refresh_status"], "queued")
        store = StageVivaStorage(self.database)
        try:
            self.assertEqual(store.get_artist_for_user(self.user_id), before)
            self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM scoring_backfill_jobs WHERE priority=1").fetchone()[0], 1)
        finally:
            store.close()

    def test_owner_refresh_is_private_source_grounded_and_calls_no_ai(self):
        import api
        store = StageVivaStorage(self.database)
        item = DiscoveredOpportunity("Dancers", "https://example.test/audition", "Fictional", "https://example.test", "dance")
        oid = store.upsert_opportunity(item, document())
        original = store.get_opportunity_for_admin(oid)
        store.close()
        endpoint = f"/admin/style-assessments/opportunity/{oid}/refresh-source"
        self.assertEqual(self.client.post(endpoint, headers=self.headers).status_code, 403)
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"}), patch("scoring_backfill.extract_facts") as ai:
            response = self.client.post(endpoint, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["experience"]["score"], 70)
            self.assertEqual(response.json()["status"], "current")
            ai.assert_not_called()
        store = StageVivaStorage(self.database)
        try:
            self.assertEqual(store.get_opportunity_for_admin(oid), original)
        finally:
            store.close()
