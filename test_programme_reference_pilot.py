"""Isolated curriculum integration plus real auth/read-only boundary checks."""
import copy
import unittest
from datetime import date

from career_dna import assess_artist, research_reference
from programme_reference_pilot import (REFERENCE_ID, bind_reference, evaluate, fictional_facts,
                                      fictional_training, matches_reference, pilot_report)


class ProgrammeReferencePilotTest(unittest.TestCase):
    def test_all_preset_cases_pass_using_actual_career_arithmetic(self):
        report = pilot_report()
        self.assertTrue(report["passed"], [(c["id"], c["checks"]) for c in report["cases"]])
        self.assertEqual(len(report["cases"]), 6)
        self.assertFalse(report["production_enabled"])
        graduate = report["cases"][0]
        self.assertEqual({r["style"]: r["score"] for r in graduate["scores"]}, {"classical_ballet": 63, "contemporary": 58, "jazz": 44})
        extra_jazz = next(c for c in report["cases"] if c["id"] == "individual-jazz")
        self.assertEqual(next(r["score"] for r in extra_jazz["scores"] if r["style"] == "jazz"), 50)
        self.assertEqual(report, pilot_report())

    def test_bind_is_non_mutating_and_preserves_duplicate_source_evidence(self):
        first = fictional_training()
        alias = fictional_training(id="second", institution="Kate Simmons Dance", evidence=["Second fictional alias source"])
        original = fictional_facts([first, alias]); before = copy.deepcopy(original)
        bound, references = bind_reference(original)
        self.assertEqual(original, before)
        self.assertEqual(len(references), 1)
        self.assertEqual(len(bound["events"]), 1)
        self.assertEqual(len(bound["events"][0]["reference_trace"]), 2)
        self.assertIn("Second fictional alias source", bound["events"][0]["evidence"])

    def test_different_periods_stages_or_personal_facts_are_not_deduplicated(self):
        for changes in ({"start_date": "2022-09-01"}, {"training_stage": "advanced"},
                        {"style": "jazz"}, {"specialisation": "declared"}, {"end_date": "unknown"}):
            with self.subTest(changes=changes):
                bound, _ = bind_reference(fictional_facts([fictional_training(), fictional_training(id="second", **changes)]))
                self.assertEqual(len(bound["events"]), 2)

    def test_institution_name_alone_does_not_match_other_qualifications_or_schools(self):
        for changes in ({"programme": "Junior School"}, {"programme": "ISTD DDE Level 4"},
                        {"programme": "BA Top-up"}, {"programme": "Professional dance training"},
                        {"institution": "KS Dance Junior"}, {"kind": "student"}, {"kind": "short_course"},
                        {"campus": "Liverpool"}, {"cohort": "2010–2013"}, {"cohort": "2027/28"}, {"cohort": "2026/27"},
                        {"start_date": "2010-09-01"}, {"end_date": "2029-07-01"}):
            with self.subTest(changes=changes):
                self.assertFalse(matches_reference(fictional_training(**changes)))

    def test_ballet_awards_do_not_create_individual_jazz_evidence(self):
        award = {"id": "fictional-award", "kind": "award", "style": "classical_ballet",
                 "achievement_strength": "win", "evidence": ["Fictional classical ballet competition winner"]}
        result = evaluate(fictional_facts([fictional_training(), award]), date(2027, 1, 1))
        jazz = next(r for r in result["assessment"]["styles"] if r["style"] == "jazz")
        self.assertEqual(jazz["score"], 44)
        self.assertEqual(jazz["breakdown"]["evidence_bases"][0]["range"], [40, 55])

    def test_owner_locked_training_correction_still_wins(self):
        fs = fictional_facts([fictional_training()])
        bound, references = bind_reference(fs)
        owner = copy.deepcopy(references[0])
        owner["tiers"]["classical_ballet"] = "C"
        owner["style_metadata"]["classical_ballet"].update(locked=True, origin="owner")
        result = evaluate(fs, date(2027, 1, 1), [owner])
        row = next(r for r in result["assessment"]["styles"] if r["style"] == "classical_ballet")
        self.assertEqual(row["breakdown"]["evidence_bases"][0]["range"], [55, 65])

    def test_normal_profile_path_does_not_use_pilot_reference(self):
        fs = fictional_facts([fictional_training()])
        result = assess_artist(fs, [], date(2027, 1, 1))
        self.assertTrue(all(r["score"] is None for r in result["styles"]))
        self.assertFalse(any(REFERENCE_ID in str(r) for r in result["styles"]))


class ProgrammePilotRouteTest(unittest.TestCase):
    from test_research_access import ResearchAccessTest
    setUp = ResearchAccessTest.setUp
    prepare = ResearchAccessTest.prepare
    grant = ResearchAccessTest.grant

    def test_existing_research_reader_can_run_pilot_without_writes(self):
        from storage import StageVivaStorage
        self.prepare(); self.grant()
        store = StageVivaStorage(self.database)
        try:
            before = list(store.connection.iterdump())
        finally:
            store.close()
        response = self.client.get("/research/scoring-pilots/ks-dance", headers=self.reader_headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertTrue(response.json()["passed"])
        self.assertNotIn(self.user_id, response.text)
        self.assertNotIn(self.reader_id, response.text)
        store = StageVivaStorage(self.database)
        try:
            self.assertEqual(list(store.connection.iterdump()), before)
        finally:
            store.close()

    def test_auth_owner_boundary_and_revocation(self):
        self.prepare()
        path = "/research/scoring-pilots/ks-dance"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.get(path, headers=self.reader_headers).status_code, 403)
        self.grant()
        self.assertEqual(self.client.get("/admin/scoring-pilots/ks-dance", headers=self.reader_headers).status_code, 403)
        self.assertTrue(self.client.get("/admin/scoring-pilots/ks-dance", headers=self.headers).json()["passed"])
        self.client.put(self.access_path, headers=self.headers, json={"enabled": False})
        self.assertEqual(self.client.get(path, headers=self.reader_headers).status_code, 403)

    def test_arbitrary_cv_payloads_cannot_be_submitted(self):
        self.prepare(); self.grant()
        for method in ("post", "put", "patch", "delete"):
            response = self.client.request(method.upper(), "/research/scoring-pilots/ks-dance", headers=self.reader_headers, json={"events": [], "user_id": "not-accepted"})
            self.assertEqual(response.status_code, 405)


if __name__ == "__main__":
    unittest.main()
