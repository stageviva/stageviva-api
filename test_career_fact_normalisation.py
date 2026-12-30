import copy
import unittest
from career_fact_normalisation import normalise
from career_matching import condition_fit
from evidence_scoring import ARTIST_FACTS_SCHEMA, FACTS_SCHEMA


def facts(**changes):
    return {"engine_version": "career-dna-v1", "provenance": "source_checked", "events": [], "conditions": [], **changes}


class CareerFactNormalisationTest(unittest.TestCase):
    def test_named_student_performance_keeps_its_own_literal_year(self):
        event={"id":"student-role","kind":"student","production":"Giselle","start_date":"2024","end_date":"2024","evidence":["Albrecht — Giselle (2026)","Diploma 2023 - 2026"]}
        corrected=normalise(facts(events=[event]))
        self.assertEqual(corrected["events"][0]["start_date"],"2026")
        self.assertEqual(normalise(corrected),corrected)
        professional={**event,"kind":"professional"}
        self.assertEqual(normalise(facts(events=[professional]))["events"][0]["start_date"],"2024")
        confirmed={**event,"confirmed_fields":["start_date","end_date"]}
        self.assertEqual(normalise(facts(events=[confirmed]))["events"][0]["start_date"],"2024")

    def test_formal_quoted_diploma_is_training_not_a_bare_skill(self):
        raw = facts(events=[{"id": "college", "kind": "listed", "institution": "Fictional College",
            "programme": "Trinity Level 6 Diploma", "training_stage": "unknown",
            "evidence": ["Fictional College | Trinity Level 6 Diploma", "2023 - 2026"]}])
        result = normalise(raw)
        self.assertEqual(result["events"][0]["kind"], "vocational")
        self.assertEqual(result["events"][0]["training_stage"], "unknown")
        self.assertEqual(raw["events"][0]["kind"], "listed")
        self.assertEqual(normalise(result), result)

    def test_unquoted_programmes_and_plain_skills_do_not_become_college_training(self):
        raw = facts(events=[{"kind": "listed", "programme": "Degree", "evidence": ["Jazz"]},
                            {"kind": "listed", "evidence": ["Classical ballet"]}])
        self.assertTrue(all(e["kind"] == "listed" for e in normalise(raw)["events"]))

    def test_three_years_is_a_numeric_source_verified_minimum(self):
        raw = facts(conditions=[{"id": "experience", "category": "experience", "importance": "mandatory",
            "operator": "unknown", "values": ["3 years"],
            "evidence": ["Esperienza di almeno 3 anni in compagnie professionali"]}])
        result = normalise(raw)["conditions"][0]
        self.assertEqual(result["values"], ["3"])
        self.assertEqual(result["operator"], "minimum")
        self.assertEqual(condition_fit(.6, result), 0)
        self.assertEqual(condition_fit(3.2, result), 1)

    def test_conflicting_or_wrong_unit_numbers_remain_unknown(self):
        for value in ("36 months", "7 years"):
            result = normalise(facts(conditions=[{"category": "experience", "operator": "unknown", "values": [value],
                "evidence": ["At least 3 years of professional experience"]}]))
            self.assertEqual(result["conditions"][0]["operator"], "unknown")

    def test_deadlines_and_auditions_do_not_become_contract_availability(self):
        raw = facts(conditions=[
            {"id": "deadline", "category": "availability", "name": "application deadline", "evidence": ["Deadline Jan. 20 2027"]},
            {"id": "audition", "category": "availability", "name": "audition date", "evidence": ["Audition Jan. 31 2027"]},
            {"id": "work", "category": "availability", "name": "contract start", "operator": "before", "values": ["2027-07-01"], "evidence": ["Contract starts 1 July 2027"]},
        ])
        result = normalise(raw)
        self.assertEqual([r["id"] for r in result["conditions"]], ["work"])
        self.assertEqual(len(result["non_employment_dates"]), 2)
        self.assertEqual(normalise(result), result)

    def test_legacy_or_unchecked_facts_are_not_silently_promoted(self):
        raw = facts(provenance="legacy_stored_reanalysis")
        self.assertEqual(normalise(raw), raw)
        self.assertNotIn("listed", ARTIST_FACTS_SCHEMA["properties"]["events"]["items"]["properties"]["kind"]["enum"])
        self.assertIn("listed", FACTS_SCHEMA["properties"]["events"]["items"]["properties"]["kind"]["enum"])


if __name__ == "__main__":
    unittest.main()
