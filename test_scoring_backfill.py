"""Offline migration and numerical company-baseline regressions."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import scoring_backfill as backfill
import institution_research as research
from evidence_scoring import assess_opportunity, assess_artist, grounded_facts, FACTS_FIELD
from datetime import date
from storage import StageVivaStorage
from test_evidence_scoring import facts, event, audition
from test_institution_research import rating, client_for, fetch
from opportunity_discovery import DiscoveredOpportunity


class CompanyScoreTest(unittest.TestCase):
    def test_role_labels_never_become_styles_or_research_jobs_even_on_old_facts(self):
        raw = facts([event("ensemble", kind="professional"), event("solo", kind="featured"), event("jazz", kind="listed")])
        result = assess_artist(raw, [], date.today())
        self.assertEqual([r["style"] for r in result["styles"]], ["jazz"])
        self.assertEqual(research.research_pairs(raw), [])
        grounded = grounded_facts(raw, event()["evidence"][0])
        self.assertEqual(grounded["events"][0]["style"], "unknown")

    def test_company_scores_are_continuous_separate_styles_with_role_adjustments(self):
        institution = {"name": "Royal Ballet School", "aliases": [], "tiers": {"classical_ballet": "A"},
                       "style_metadata": {"classical_ballet": {"company_score": 87}}}
        self.assertEqual(assess_opportunity(audition(), [institution])["styles"][0]["score"], 87)
        self.assertEqual(assess_opportunity({**audition(), "role": "trainee"}, [institution])["styles"][0]["score"], 75)
        self.assertEqual(assess_opportunity({**audition(), "role": "principal"}, [institution])["styles"][0]["score"], 100)
        other = audition(); other["requirements"][0]["style"] = "contemporary"
        self.assertEqual(assess_opportunity(other, [institution])["styles"][0]["score"], 65)

    @patch.object(research, "reserve_ai_request")
    def test_company_score_requires_company_identity_and_two_verified_domains(self, reserve):
        for kind, score, expected in (("company", 87, 87), ("school", 87, None), ("company", 101, None), ("company", True, None)):
            row = rating(institution_kind=kind, company_score=score)
            result = research.research_institution("Fictional Company", ["ballet"], client=client_for([row]), fetcher=fetch)
            self.assertEqual(result[0]["company_score"], expected)
        row = rating(tier="C", institution_kind="company", company_score=78)
        row["evidence"] = row["evidence"][:1]
        self.assertIsNone(research.research_institution("Fictional Company", ["ballet"], client=client_for([row]), fetcher=fetch)[0]["company_score"])


class BackfillTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.db"
        self.store = StageVivaStorage(self.path); self.addCleanup(self.store.close)
        self.user = self.store.create_user("fictional@example.com", "unused", "Fictional")
        self.uid = self.user["id"]
        self.store.upsert_artist_for_user(self.uid, {"identity": {"name": "Fictional"}, "training": [{"institution": "Fictional School"}], "career": {}})
        self.cv = Path(self.temp.name) / "cv.txt"
        self.cv.write_text("Full-time vocational ballet and contemporary training at Royal Ballet School", encoding="utf-8")
        allowance = patch.object(backfill, "background_allowance_available", return_value=True)
        allowance.start(); self.addCleanup(allowance.stop)

    def run_job(self, extractor=None):
        return backfill.process_next(self.path, lambda _: self.cv, extractor=extractor or Mock(return_value=facts([event()])))

    def test_idempotent_queue_preserves_public_data_and_upload_allowance(self):
        before = self.store.get_artist_for_user(self.uid)
        backfill.enqueue_all(self.store); backfill.enqueue_all(self.store)
        self.assertEqual(backfill.status(self.store)["total"], 1)
        self.assertTrue(self.run_job())
        self.assertFalse(self.run_job())
        self.assertEqual(self.store.get_artist_for_user(self.uid), before)
        self.assertEqual(self.store.connection.execute("SELECT COUNT(*) FROM cv_upload_events").fetchone()[0], 0)
        assessment = self.store.get_evidence_assessment("artist", self.uid, before["dna"])
        self.assertEqual(assessment["styles"][0]["score"], 70)
        self.assertEqual(backfill.status(self.store)["counts"], {"complete": 1})

    def test_source_change_midflight_discards_stale_result(self):
        backfill.enqueue_all(self.store)
        def change(source, kind):
            self.cv.write_text("Different CV source now supersedes the pending extraction.", encoding="utf-8")
            return facts([event()])
        self.run_job(change)
        self.assertEqual(backfill.status(self.store)["counts"], {"superseded": 1})
        self.assertIsNone(self.store.connection.execute("SELECT 1 FROM evidence_assessments WHERE entity_id=?", (self.uid,)).fetchone())

    def test_rejected_new_evidence_never_erases_the_previous_assessment(self):
        previous=facts([event()])
        document=backfill.document_for(self.store,"artist",self.uid)
        self.store.save_scoring_facts("artist",self.uid,previous,document)
        self.store.connection.commit()
        backfill.enqueue_source_repair(self.store,self.uid)
        rejected={"events":[],"requirements":[],"grounding_report":{"accepted_events":0,"rejected":[{"id":"training","reason":"Unmatched source"}]}}
        self.assertTrue(self.run_job(lambda *_:copy.deepcopy(rejected)))
        saved=self.store.connection.execute("SELECT facts_json FROM evidence_assessments WHERE kind='artist' AND entity_id=?",(self.uid,)).fetchone()
        self.assertEqual(json.loads(saved[0]),previous)
        self.assertEqual(backfill.status(self.store)["counts"],{"needs_source":1})
        self.assertIn("Previous assessment preserved",backfill.status(self.store)["jobs"][0]["message"])

    def test_failure_does_not_repeat_a_paid_call_or_expose_error_text(self):
        backfill.enqueue_all(self.store)
        fake = Mock(side_effect=RuntimeError("SECRET provider message"))
        self.run_job(fake); self.run_job(fake)
        self.assertEqual(fake.call_count, 1)
        self.assertNotIn("SECRET", json.dumps(backfill.status(self.store)))

    def test_exhausted_budget_does_not_claim_a_job(self):
        backfill.enqueue_all(self.store)
        with patch.object(backfill, "background_allowance_available", return_value=False):
            self.assertFalse(self.run_job())
        self.assertEqual(backfill.status(self.store)["counts"], {"queued": 1})

    def test_owner_pause_survives_restart_and_leaves_existing_work_queued(self):
        backfill.enqueue_all(self.store)
        self.store.connection.execute("INSERT INTO app_settings(key,value) VALUES ('scoring-backfill-paused','true')"); self.store.connection.commit()
        self.assertTrue(backfill.status(self.store)["paused"])
        self.assertFalse(self.run_job())
        self.assertEqual(backfill.status(self.store)["counts"], {"queued": 1})

    def test_calibration_hold_does_not_override_a_later_owner_resume(self):
        backfill.pause_for_calibration(self.store)
        self.assertTrue(backfill.status(self.store)["paused"])
        self.store.connection.execute("UPDATE app_settings SET value='false' WHERE key='scoring-backfill-paused'"); self.store.connection.commit()
        backfill.pause_for_calibration(self.store)
        self.assertFalse(backfill.status(self.store)["paused"])

    def test_explicit_cv_evidence_check_runs_while_bulk_migration_is_paused(self):
        backfill.pause_for_calibration(self.store)
        backfill.enqueue_source_repair(self.store, self.uid)
        self.assertTrue(self.run_job())
        self.assertTrue(backfill.status(self.store)["paused"])
        self.assertEqual(backfill.status(self.store)["counts"], {"complete": 1})

    def test_queued_cv_evidence_check_is_single_flight_and_idempotent(self):
        backfill.enqueue_source_repair(self.store, self.uid)
        backfill.enqueue_source_repair(self.store, self.uid)
        fake = Mock(return_value=facts([event()]))
        self.assertTrue(self.run_job(fake))
        self.assertFalse(self.run_job(fake))
        self.assertEqual(fake.call_count, 1)

    def test_waiting_matching_does_not_deadlock_private_evidence_research(self):
        self.store.start_cv_analysis(self.uid)
        self.store.connection.execute("UPDATE cv_analysis_jobs SET status='matching' WHERE user_id=?", (self.uid,))
        self.store.connection.commit()
        backfill.enqueue_source_repair(self.store, self.uid)
        self.assertTrue(self.run_job())
        self.assertEqual(backfill.status(self.store)["counts"], {"complete": 1})
        self.assertEqual(self.store.get_cv_analysis(self.uid)["status"], "matching")

    def test_active_cv_extraction_cannot_be_overwritten_by_private_repair(self):
        self.store.start_cv_analysis(self.uid)
        backfill.enqueue_source_repair(self.store, self.uid)
        extract = Mock(return_value=facts([event()]))
        self.assertFalse(self.run_job(extract))
        extract.assert_not_called()

    def test_new_cv_gap_audit_uses_user_budget_and_runs_while_bulk_paused(self):
        backfill.pause_for_calibration(self.store)
        backfill.enqueue_source_repair(self.store, self.uid, priority=2)
        with patch.object(backfill, "background_allowance_available", return_value=True) as allowance:
            self.assertTrue(self.run_job())
        self.assertEqual(allowance.call_args.args[1:3], ("artist_career_facts", 100))
        self.assertEqual(allowance.call_args.kwargs["reserve_for_users"], 0)
        self.assertTrue(backfill.status(self.store)["paused"])

    def test_material_omissions_trigger_one_focused_audit_not_basic_profile_edits(self):
        self.assertTrue(backfill.artist_audit_needed({"training": [{"institution": "Fictional College"}]}))
        self.assertTrue(backfill.artist_audit_needed({"training": [{}], "private_scoring_facts": {"events": [event(kind="student")]}}))
        self.assertTrue(backfill.artist_audit_needed({"career": {"professional_experience": [{"company": "Fictional"}]}}))
        self.assertTrue(backfill.artist_audit_needed({"private_scoring_facts": {"events": [event(kind="professional", performing=None)]}}))
        self.assertFalse(backfill.artist_audit_needed({"training": [{}], "career": {"professional_experience": [{}]},
            "private_scoring_facts": {"events": [event(kind="vocational"), event(kind="professional", performing=True)]}}))

    def test_owner_numeric_override_survives_private_reanalysis(self):
        document = backfill.document_for(self.store, "artist", self.uid)
        self.store.correct_evidence_assessment("artist", self.uid, [{"style": "classical_ballet", "score": 77,
            "reason": "Owner reviewed evidence", "evidence": ["Confirmed vocational ballet training"],
            "confidence": "moderate", "importance": "not_applicable"}], document, "owner")
        backfill.enqueue_all(self.store)
        self.run_job()
        result = self.store.get_evidence_assessment("artist", self.uid, document)
        self.assertEqual(result["styles"][0]["score"], 77)

    def test_numeric_rollout_preserves_older_opportunity_matching_until_upgraded(self):
        item = DiscoveredOpportunity(source_name="Fictional", source_url="https://example.test", category="dance", title="Ballet dancer", listing_url="https://example.test/audition")
        document = {"identity": {"title": {"value": "Ballet dancer"}}}
        oid = self.store.upsert_opportunity(item, document)
        self.store.connection.execute("UPDATE opportunities SET visible=1 WHERE id=?", (oid,))
        self.store.connection.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES ('career-numeric-matching','true')")
        self.store.connection.commit()
        current = {"version": "career-dna-v1", "status": "current", "styles": [{"style": "classical_ballet", "score": 75}], "facts": {}}
        with patch.object(self.store, "get_evidence_assessment", side_effect=[current, {"version": "legacy", "status": "current"}]):
            self.assertIsNone(self.store.career_match(self.uid, oid, existing={"overall": {"match_score": 72}}))

    def test_numeric_rollout_preserves_saved_percentage_while_style_evidence_is_incomplete(self):
        item = DiscoveredOpportunity(source_name="Fictional", source_url="https://example.test", category="dance", title="Ballet dancer", listing_url="https://example.test/audition")
        oid = self.store.upsert_opportunity(item, {"identity": {"title": {"value": "Ballet dancer"}}})
        self.store.connection.execute("UPDATE opportunities SET visible=1 WHERE id=?", (oid,))
        self.store.connection.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES ('career-numeric-matching','true')")
        self.store.connection.commit()
        artist = {"version": "career-dna-v1", "status": "current", "styles": [{"style": "classical_ballet", "score": None}], "facts": {}}
        target = {"version": "career-dna-v1", "status": "current", "styles": [{"style": "classical_ballet", "score": 75, "importance": "essential"}], "facts": {"conditions": []}}
        with patch.object(self.store, "get_evidence_assessment", side_effect=[artist, target]):
            self.assertIsNone(self.store.career_match(self.uid, oid, existing={"overall": {"match_score": 72}}))

    def test_existing_quoted_qualification_is_repaired_and_research_queued_without_ai(self):
        document = backfill.document_for(self.store, "artist", self.uid)
        raw = facts([event(kind="listed", programme="Professional Dance Diploma", training_stage="unknown",
            evidence=["Royal Ballet School | Professional Dance Diploma"])], engine_version="career-dna-v1")
        self.store.save_scoring_facts("artist", self.uid, raw, document)
        self.store.connection.commit()
        assessment = self.store.get_evidence_assessment("artist", self.uid, document)
        self.assertEqual(assessment["facts"]["events"][0]["kind"], "vocational")
        self.assertEqual(assessment["facts"]["events"][0]["training_stage"], "unknown")
        self.assertEqual(self.store.connection.execute("SELECT COUNT(*) FROM scoring_institution_research").fetchone()[0], 10)
        again = self.store.get_evidence_assessment("artist", self.uid, document)
        self.assertEqual(assessment["calculation_signature"], again["calculation_signature"])

    def test_account_deletion_removes_pending_jobs_and_cannot_recreate_profile(self):
        backfill.enqueue_all(self.store)
        self.store.delete_user_account(self.uid)
        self.assertEqual(backfill.status(self.store)["total"], 0)
        self.assertFalse(self.run_job())

    def test_existing_opportunity_uses_archived_source_without_republishing(self):
        item = DiscoveredOpportunity(source_name="Fictional", source_url="https://example.test", category="dance", title="Ballet dancer", listing_url="https://example.test/audition")
        document = {"identity": {"title": {"value": "Ballet dancer"}}, "stageviva_review": {"sources": [{"text": "Seeking ballet dancers for a company contract"}]}}
        oid = self.store.upsert_opportunity(item, document)
        before = self.store.connection.execute("SELECT opportunity_json,visible,updated_at FROM opportunities WHERE id=?", (oid,)).fetchone()
        backfill.enqueue_all(self.store)
        self.run_job()
        extractor = Mock(return_value=audition())
        self.run_job(extractor)
        self.assertIn("Seeking ballet dancers", extractor.call_args.args[0])
        after = self.store.connection.execute("SELECT opportunity_json,visible,updated_at FROM opportunities WHERE id=?", (oid,)).fetchone()
        self.assertEqual(tuple(before), tuple(after))
        assessment = self.store.get_evidence_assessment("opportunity", oid, document)
        self.assertIsNotNone(assessment["styles"][0]["score"])

    def test_restart_recovers_expired_lease(self):
        backfill.enqueue_all(self.store)
        self.store.connection.execute("UPDATE scoring_backfill_jobs SET status='running',token='old',lease_until=0"); self.store.connection.commit()
        self.assertTrue(self.run_job())
        self.assertEqual(backfill.status(self.store)["counts"], {"complete": 1})

    def test_owner_company_correction_survives_running_research_and_lean_loading(self):
        self.store.enqueue_institution_research("Fictional Company", "ballet"); self.store.connection.commit()
        job = self.store.claim_institution_research()
        self.store.save_scoring_institution("Fictional Company", [], {}, "owner", company_scores={"classical_ballet": 83})
        self.store.finish_institution_research(job, [{"style": "classical_ballet", "tier": "A", "company_score": 95}])
        item = next(i for i in self.store.list_scoring_institutions(include_sources=False) if i["name"] == "Fictional Company")
        self.assertEqual(item["style_metadata"]["classical_ballet"]["company_score"], 83)
        self.assertTrue(item["style_metadata"]["classical_ballet"]["locked"])

    def test_preserves_confirmed_classification_and_deferred_answers(self):
        old = facts([event(kind="student", paid=False, performing=True, confirmed_fields=["kind"], deferred_fields=["start_date"])])
        new = backfill.preserve_confirmations(facts([event(kind="professional", paid=True)]), old)
        self.assertEqual(new["events"][0]["kind"], "student")
        self.assertFalse(new["events"][0]["paid"])
        self.assertEqual(new["events"][0]["deferred_fields"], ["start_date"])


class CompanyApiTest(unittest.TestCase):
    from test_cv_upload_safety import CvUploadSafetyTest
    setUp = CvUploadSafetyTest.setUp

    def test_owner_can_correct_every_integer_and_invalid_values_are_rejected(self):
        import api
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"}):
            for value in (1, 73, 100):
                response = self.client.put("/admin/scoring-institutions", headers=self.headers,
                    json={"name": "Fictional Company", "company_scores": {"ballet": value}})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["style_metadata"]["classical_ballet"]["company_score"], value)
            for value in (0, 101, 75.5, True, "75"):
                response = self.client.put("/admin/scoring-institutions", headers=self.headers,
                    json={"name": "Fictional Company", "company_scores": {"ballet": value}})
                self.assertEqual(response.status_code, 422, response.text)
            response = self.client.post("/admin/scoring-backfill", headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
