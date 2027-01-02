"""Shared production integration, all programme records, and source preservation."""
import copy
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from career_dna import assess_artist as calculate
from evidence_scoring import assess_artist
from institution_research import research_pairs
from programme_reference_data import REFERENCES
from programme_references import library, prepare, reference_for
from programme_reference_pilot import fictional_facts, fictional_training
from storage import StageVivaStorage

TODAY = date(2027, 1, 1)


class ProgrammeReferenceIntegrationTest(unittest.TestCase):
    def test_real_assessment_adapter_uses_curated_ks_without_research(self):
        fs = fictional_facts([fictional_training()]); before = copy.deepcopy(fs)
        result = assess_artist(fs, [], TODAY)
        self.assertEqual(fs, before)
        self.assertEqual({r["style"]: r["score"] for r in result["styles"] if r["score"]}, {"classical_ballet": 63, "contemporary": 58, "jazz": 44})
        self.assertEqual(result["programme_references"][0]["reference_id"], REFERENCES[0]["id"])
        self.assertFalse(research_pairs(fs))

    def test_known_diploma_aliases_reuse_reference_and_do_not_double_training(self):
        fs = fictional_facts([fictional_training(), fictional_training(id="alias", institution="Kate Simmons Dance", programme="Level 6 Diploma in Professional Dance", campus="Warrington")])
        calculated, _, reports, used, _ = prepare(fs, [])
        self.assertEqual(len(calculated["events"]), 1)
        self.assertEqual(len(reports), 1)
        self.assertEqual(len(used), 2)
        self.assertEqual(len(calculated["events"][0]["reference_trace"]), 2)

    def test_optional_or_unknown_legacy_subjects_are_not_inherited(self):
        fs = fictional_facts([fictional_training()])
        cache = [{"name": "KS Dance [programme: Trinity Level 6 Diploma]", "aliases": [],
                  "tiers": {"singing": "B"}, "style_metadata": {"singing": {"context_confirmed": True, "training_depth": "complementary", "primary_styles": ["classical_ballet"]}}}]
        result = assess_artist(fs, cache, TODAY)
        self.assertIsNone(next(r["score"] for r in result["styles"] if r["style"] == "singing"))

    def test_owner_correction_under_equivalent_alias_is_preserved(self):
        fs = fictional_facts([fictional_training()])
        cache = [{"name": "Kate Simmons Dance [programme: Level 6 Diploma in Professional Dance; campus: Warrington]", "aliases": [],
                  "tiers": {"classical_ballet": "C"}, "style_metadata": {"classical_ballet": {"origin": "owner", "locked": True, "context_confirmed": True, "confidence": "high", "training_depth": "specialist", "primary_styles": ["classical_ballet"]}}}]
        result = assess_artist(fs, cache, TODAY)
        ballet = next(r for r in result["styles"] if r["style"] == "classical_ballet")
        self.assertEqual(ballet["breakdown"]["evidence_bases"][0]["range"], [55, 65])

    def test_contradictory_stage_requires_confirmation_but_recorded_answer_resolves_it(self):
        fs = fictional_facts([fictional_training(evidence=["Currently in the first year; not yet graduated."])])
        result = assess_artist(fs, [], TODAY)
        self.assertEqual(result["confirmation_facts"]["events"][0]["training_stage"], "unknown")
        fs["events"][0]["confirmed_fields"] = ["training_stage"]
        result = assess_artist(fs, [], TODAY)
        self.assertEqual(result["confirmation_facts"]["events"][0]["training_stage"], "graduated")
        self.assertIsNotNone(result["styles"][0]["score"])

    def test_all_programmes_share_same_resolver_with_pending_fields_respected(self):
        for ref in REFERENCES:
            with self.subTest(reference=ref["id"]):
                end = ref["years"][1]
                start = end - max(2, ref.get("minimum_completion_years", 0))
                e = fictional_training(institution=ref["school"], programme=ref["programme"], campus=ref["campus"], start_date=f"{start}-09-01", end_date=f"{end}-07-01", evidence=["Fictional graduate completed the stated professional programme."])
                self.assertEqual(reference_for(e, REFERENCES)["id"], ref["id"])
                integrated = assess_artist(fictional_facts([e]), [], date(2030, 1, 1))
                self.assertEqual(integrated["programme_references"][0]["reference_id"], ref["id"])
                calculated, _, reports, _, _ = prepare(fictional_facts([e]), [], REFERENCES)
                result = calculate(calculated, reports, TODAY)
                rows = {r["style"]: r for r in result["styles"]}
                for style, band in ref["graduate_ranges"].items():
                    self.assertEqual(rows[style]["breakdown"]["evidence_bases"][0]["range"], band)
                for style in ref["pending_styles"]:
                    self.assertIsNone(rows[style]["score"])
                if not ref["terminal_award_verified"] and not ref.get("completion_based_ranges"):
                    self.assertTrue(all(r["score"] is None for r in rows.values()))

    def test_all_programmes_active_and_original_report_is_preserved(self):
        from programme_reference_data import SOURCE_REPORT, SOURCE_REPORT_SHA256
        import hashlib
        self.assertEqual(len(library()), 86)
        report = Path(__file__).parent / SOURCE_REPORT
        self.assertTrue(report.is_file())
        self.assertIn("KS Dance", report.read_text(encoding="utf-8"))
        self.assertEqual(hashlib.sha256(report.read_bytes()).hexdigest(), SOURCE_REPORT_SHA256)

    def test_wrong_programme_campus_and_cohort_never_use_a_reference(self):
        for fields in ({"programme": "ISTD DDE Level 4"}, {"programme": "Junior School"}, {"programme": "BA Top-up"},
                       {"campus": "Liverpool"}, {"cohort": "2027/28"}, {"institution": "Another School"}):
            self.assertIsNone(reference_for(fictional_training(**fields)))
        elmhurst = next(r for r in REFERENCES if r["id"].startswith("elmhurst"))
        self.assertIsNone(reference_for(fictional_training(institution=elmhurst["school"], programme="Upper School Contemporary Ballet"), REFERENCES))

    def test_read_keeps_saved_cv_facts_and_public_matching_settings_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StageVivaStorage(Path(tmp)/"test.db")
            try:
                doc = {"identity": {"name": "Fictional dancer"}}
                store.save_scoring_facts("artist", "fictional-user", fictional_facts([fictional_training()]), doc)
                before = list(store.connection.iterdump())
                result = store.get_evidence_assessment("artist", "fictional-user", doc, repair=False)
                self.assertTrue(result["programme_references"])
                self.assertEqual(list(store.connection.iterdump()), before)
                self.assertEqual(result["facts"]["events"][0]["programme"], "Trinity Level 6 Diploma")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
