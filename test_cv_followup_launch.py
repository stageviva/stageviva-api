"""Fictional end-to-end facts and follow-ups; never call a paid model."""
import copy
import json
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from cv_followup_questions import questions, height_cm
from profile_setup import apply_basic, record_followups
from evidence_scoring import apply_fact_answers, FACTS_FIELD
from career_dna import assess_artist
from career_matching import artist_fact
from storage import StageVivaStorage
from test_career_dna import event, facts, school


def profile():
    return {"identity": {"name": "Fictional performer", "age": 24, "gender": "female", "nationalities": ["Ireland"], "location": "London, United Kingdom"}, "physical": {"height": "170 cm"}, "languages": [{"language": "English", "proficiency": "native"}], "disciplines": [{"discipline": "classical_ballet"}], "career": {}}


def assessment(events=None):
    return {"version": "career-dna-v1", "facts": facts(events or []), "styles": [], "experience": {"years": 0, "has_period": False, "incomplete": False}}


class CvFollowupLaunchTest(unittest.TestCase):
    def test_known_basics_not_repeated_and_cv_styles_preselected(self):
        data = assessment()
        data["facts"]["abilities"] = [{"name": "jazz", "present": True, "evidence": ["Jazz listed in CV"]}]
        result = questions(profile(), data)
        self.assertFalse({"height", "nationality", "current_location", "languages", "gender", "date_of_birth"} & {row["id"] for row in result})
        styles = next(row for row in result if row["id"] == "all_disciplines")
        self.assertEqual(set(styles["selected_options"]), {"Ballet", "Jazz"})
        self.assertEqual(len(styles["options"]), 10)
        old_shape = profile()
        old_shape["identity"].update(nationalities=[], nationality="Irish")
        self.assertNotIn("nationality", {row["id"] for row in questions(old_shape, data)})

    def test_only_five_questions_and_specialities_come_last(self):
        data = assessment([event(training_stage="unknown")])
        result = questions({}, data)
        self.assertEqual(len(result), 5)
        self.assertIn("Have you graduated", result[0]["question"])
        self.assertNotIn("specialities", {row["id"] for row in result})
        document = {}
        record_followups(document, [{"id": row["id"], "answer": "Prefer not to say"} for row in result], result)
        self.assertEqual(questions(document, data), [])

    def test_graduation_answer_recalculates_without_major_minor(self):
        training = event(training_stage="unknown")
        original = facts([training])
        data = assessment([training])
        question = questions(profile(), data)[0]
        confirmed, count = apply_fact_answers(original, [{"id": question["id"], "answer": "Graduated"}])
        self.assertEqual(count, 1)
        before = assess_artist(original, [school(training)], date(2026, 12, 24))
        after = assess_artist(confirmed, [school(training)], date(2026, 12, 24))
        self.assertIsNone(next(row["score"] for row in before["styles"] if row["style"] == "classical_ballet"))
        self.assertIsInstance(next(row["score"] for row in after["styles"] if row["style"] == "classical_ballet"), int)

    def test_height_units_and_missing_only_detection(self):
        document = apply_basic({}, "height", '{"unit":"ft_in","feet":5,"inches":10}')
        self.assertAlmostEqual(height_cm(document["physical"]["height"]), 177.8)
        self.assertAlmostEqual(height_cm("5'10\""), 177.8)
        self.assertEqual(height_cm("1.78 m"), 178)
        self.assertEqual(height_cm("Height: 1,78 m"), 178)
        self.assertAlmostEqual(height_cm("5’10”"), 177.8)
        for raw in ('{"unit":"cm","value":0}', 'nan', '"invalid"'):
            with self.assertRaises(ValueError):
                apply_basic({}, "height", raw)
        self.assertNotIn("height", {row["id"] for row in questions({**profile(), "physical": {"height": "5'10\""}}, assessment())})

    def test_reported_experience_is_not_added_to_each_style(self):
        professional = event(kind="professional", start_date="unknown", end_date="unknown")
        data = assessment([professional])
        data["experience"]["incomplete"] = True
        self.assertIn("professional_experience", {row["id"] for row in questions(profile(), data)})
        document = apply_basic(profile(), "professional_experience", '{"years":3,"months":6}')
        self.assertEqual(artist_fact(document, data, {"category": "experience", "name": "Professional performing experience"}), 3.5)
        self.assertIsNone(artist_fact(document, data, {"category": "experience", "name": "Ballet"}))
        self.assertNotIn("professional_experience", {row["id"] for row in questions(document, data)})

    def test_added_styles_provisional_forty_and_cv_mentions_stay_unscored(self):
        with tempfile.TemporaryDirectory() as folder:
            store = StageVivaStorage(folder + "/test.db")
            user = store.create_user("fictional@example.com", "unused", "Fictional")
            document = {**profile(), FACTS_FIELD: facts([])}
            store.upsert_artist_for_user(user["id"], document)
            current = store.get_artist_for_user(user["id"])["dna"]
            current = apply_basic(current, "all_disciplines", '["Ballet", "Jazz", "Acrobatics"]')
            store.upsert_artist_for_user(user["id"], current)
            result = store.get_evidence_assessment("artist", user["id"], current)
            rows = {row["style"]: row for row in result["styles"]}
            self.assertEqual(rows["jazz"]["score"], 40)
            self.assertEqual(rows["acrobatics"]["basis"], "self_reported")
            self.assertIsNone(rows["classical_ballet"]["score"])
            store.close()

    def test_specialities_confirm_only_selected_never_invent_absences(self):
        document = apply_basic(profile(), "specialities", '["Heels", "Partnering"]')
        self.assertIs(artist_fact(document, assessment(), {"category": "capability", "name": "Partnering"}), True)
        self.assertIsNone(artist_fact(document, assessment(), {"category": "capability", "name": "Pointe"}))
        self.assertNotIn("specialities", {row["id"] for row in questions(document, assessment())})

    def test_location_and_multiple_nationalities_do_not_create_work_rights(self):
        document = apply_basic({}, "current_location", '{"country":"United Kingdom","city":"London"}')
        document = apply_basic(document, "nationality", '["Ireland", "Spain"]')
        self.assertEqual(document["identity"]["location"], "London, United Kingdom")
        self.assertEqual(len(document["identity"]["nationalities"]), 2)
        self.assertFalse(document.get("eligibility", {}).get("work_rights"))


class CvFollowupApiTest(unittest.TestCase):
    from test_cv_upload_safety import CvUploadSafetyTest
    setUp = CvUploadSafetyTest.setUp

    def prepare(self, events=None):
        store = StageVivaStorage(self.database)
        doc = profile()
        doc[FACTS_FIELD] = facts(events or [])
        store.upsert_artist_for_user(self.user_id, doc)
        store.close()

    def test_structured_answers_save_locally_and_private_baseline_stays_private(self):
        import api
        self.prepare()
        with patch.object(api, "enrich_artist_dna", side_effect=AssertionError("No new extraction")), patch.object(api, "match_artist_to_opportunity", side_effect=AssertionError("No AI comparison")):
            response = self.client.post("/me/artist-dna/answers", headers=self.headers, json={"answers": [
                {"id": "height", "answer": '{"unit":"ft_in","feet":5,"inches":10}'},
                {"id": "all_disciplines", "answer": '["Ballet","Tap"]'},
                {"id": "specialities", "answer": '["Heels"]'}]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn('"score":40', response.text)
        store = StageVivaStorage(self.database)
        saved = store.get_artist_for_user(self.user_id)["dna"]
        self.assertEqual(saved["physical"]["height"], "177.8 cm")
        self.assertEqual(next(row["score"] for row in store.get_evidence_assessment("artist", self.user_id, saved)["styles"] if row["style"] == "tap"), 40)
        store.close()

    def test_unknown_answer_never_triggers_paid_cv_enrichment(self):
        import api
        self.prepare()
        with patch.object(api, "enrich_artist_dna", side_effect=AssertionError("No paid fallback")):
            response = self.client.post("/me/artist-dna/answers", headers=self.headers, json={"answers": [{"id":"unsupported-question","answer":"arbitrary text"}]})
        self.assertEqual(response.status_code, 422, response.text)

    def test_new_matching_reports_background_refresh_and_allows_bounded_retry(self):
        import api
        import numeric_matching_jobs as jobs
        self.prepare()
        store = StageVivaStorage(self.database)
        for key in ("career-numeric-matching", "career-v2-matching"):
            store.connection.execute("INSERT INTO app_settings(key,value) VALUES (?, 'true')", (key,))
        store.connection.commit()
        store.close()
        with patch.object(api, "match_artist_to_opportunity", side_effect=AssertionError("No paid comparison")):
            saved = self.client.post("/me/artist-dna/answers", headers=self.headers, json={"answers": [{"id":"height","answer":"175"}]})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertTrue(saved.json()["queued_rematch"])
        progress = self.client.get("/me/cv-analysis?include_profile=false", headers=self.headers).json()
        self.assertEqual(progress["matching_status"], "processing")
        store = StageVivaStorage(self.database)
        store.connection.execute("UPDATE numeric_match_refresh_jobs SET status='failed'")
        store.connection.commit()
        store.close()
        retry = self.client.post("/me/cv-analysis/retry-matches", headers=self.headers)
        self.assertEqual(retry.status_code, 202, retry.text)
        self.assertEqual(retry.json()["matching_status"], "processing")

    def test_usable_cv_baseline_does_not_wait_for_unrelated_company_research(self):
        import api
        self.prepare()
        store = StageVivaStorage(self.database)
        store.connection.execute("INSERT INTO app_settings(key,value) VALUES ('career-numeric-matching','true')")
        store.connection.execute("INSERT INTO cv_analysis_jobs(user_id,status,started_at) VALUES (?, 'matching','2027-01-01')", (self.user_id,))
        store.connection.commit()
        store.close()
        ready = {"version": "career-dna-v1", "status": "current", "research_state": "researching", "styles": [{"score":65,"basis":"career_evidence"}]}
        with patch.object(StageVivaStorage, "get_evidence_assessment", return_value=ready), patch.object(api, "_match_artist_against_catalogue", return_value={}) as match:
            api._finish_uploaded_cv_matches(self.user_id)
        match.assert_called_once()

    def test_completely_unknown_baseline_still_waits_for_research(self):
        import api
        self.prepare()
        store = StageVivaStorage(self.database)
        store.connection.execute("INSERT INTO app_settings(key,value) VALUES ('career-numeric-matching','true')")
        store.connection.execute("INSERT INTO cv_analysis_jobs(user_id,status,started_at) VALUES (?, 'matching','2027-01-01')", (self.user_id,))
        store.connection.commit()
        store.close()
        pending = {"version": "career-dna-v1", "status": "current", "research_state": "researching", "styles": [{"score":None,"basis":"research_pending"}]}
        with patch.object(StageVivaStorage, "get_evidence_assessment", return_value=pending), patch.object(api, "_match_artist_against_catalogue") as match:
            api._finish_uploaded_cv_matches(self.user_id)
        match.assert_not_called()


if __name__ == "__main__":
    unittest.main()
