"""Fictional, offline regressions. Never call AI or open the production DB."""
import copy
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from evidence_scoring import (FACTS_FIELD, FACTS_SCHEMA, CONFIG, grounded_facts, take_facts,
                              assess_artist, assess_opportunity, compare_assessments,
                              professional_time, institution_tier, legacy_facts, document_signature,
                              profile_fact_questions, apply_fact_answers, sync_confirmed_credits)
from storage import StageVivaStorage
from artist_profile import normalise_profile
from opportunity_discovery import DiscoveredOpportunity

TODAY = date(2026, 12, 22)
INSTITUTIONS = [{"name": "Royal Ballet School", "aliases": ["The Royal Ballet School"], "tiers": {"classical_ballet": "A"}}]


def event(style="classical_ballet", kind="vocational", **changes):
    return {"id": "training-1", "style": style, "kind": kind, "institution": "Royal Ballet School",
            "start_date": "unknown", "end_date": "unknown", "paid": None, "performing": None,
            "evidence": ["Full-time vocational ballet and contemporary training at Royal Ballet School"], **changes}


def facts(events=None, **changes):
    return {"events": events or [], "requirements": [], "company": "unknown", "role": "unknown",
            "role_evidence": [], "experience_wording": "unknown", "experience_evidence": [],
            "no_professional_experience": None, "no_experience_evidence": [], "provenance": "source_checked", **changes}


def audition(**changes):
    return facts(company="Royal Ballet School", role="member", role_evidence=["Professional company member contract"],
                 requirements=[{"style": "classical_ballet", "level_wording": "unknown", "importance": "essential", "evidence": ["Seeking ballet dancers for a company contract"]}], **changes)


class ScoringCalculationTest(unittest.TestCase):
    def test_styles_never_inherit_school_rating_from_another_style(self):
        result = assess_artist(facts([event(), event("contemporary")]), INSTITUTIONS, TODAY)
        scores = {r["style"]: r["score"] for r in result["styles"]}
        self.assertEqual(scores, {"classical_ballet": 70, "contemporary": 58})
        institutions = copy.deepcopy(INSTITUTIONS)
        institutions[0]["tiers"]["contemporary"] = "B"
        self.assertEqual(assess_artist(facts([event("contemporary")]), institutions, TODAY)["styles"][0]["score"], 64)

    def test_alias_exact_matching_and_unknown_institution(self):
        self.assertEqual(institution_tier("The Royal Ballet School", "ballet", INSTITUTIONS), "A")
        self.assertEqual(institution_tier("Royal Ballet summer studio", "ballet", INSTITUTIONS), "Unreviewed")
        self.assertEqual(institution_tier("Royal Ballet School", "jazz", INSTITUTIONS), "Unreviewed")

    def test_training_is_highest_base_not_sum_of_schools(self):
        events = [event(), event(institution="Other school", id="training-2")]
        self.assertEqual(assess_artist(facts(events), INSTITUTIONS, TODAY)["styles"][0]["score"], 70)

    def test_all_bonuses_are_style_specific_deduplicated_and_capped(self):
        events = [event(), event("jazz", "listed"), event(kind="professional", paid=True, performing=True,
                  start_date="2020-12-22", end_date="2026-12-22"), event(kind="featured"),
                  event(kind="award", evidence=["First prize in the ballet competition"]),
                  event(kind="award", id="duplicate", evidence=["First prize in the ballet competition"]),
                  event(kind="award", id="award-2", evidence=["Gold medal for classical ballet in another competition"])]
        rows = {r["style"]: r for r in assess_artist(facts(events), INSTITUTIONS, TODAY)["styles"]}
        self.assertEqual(rows["classical_ballet"]["score"], 100)
        self.assertEqual(rows["jazz"]["score"], 20)
        self.assertEqual(rows["classical_ballet"]["breakdown"]["award_bonus"], 6)
        self.assertEqual(rows["classical_ballet"]["breakdown"]["year_bonus"], 10)

    def test_same_award_with_two_different_source_quotes_is_counted_once(self):
        events = [event(), event(kind="award", id="award-1", evidence=["First prize in the ballet competition"]),
                  event(kind="award", id="award-1", evidence=["Ballet first-prize winner at the same competition"])]
        self.assertEqual(assess_artist(facts(events), INSTITUTIONS, TODAY)["styles"][0]["score"], 73)

    def test_no_style_or_unclear_credit_is_question_not_invented_score(self):
        result = assess_artist(facts([event("unknown", "unclear")]), INSTITUTIONS, TODAY)
        self.assertEqual(result["styles"], [])
        self.assertEqual(len(result["questions"]), 1)

    def test_paid_experience_unions_overlapping_and_duplicate_style_periods(self):
        e = event(kind="professional", paid=True, performing=True, start_date="2021-12-22", end_date="2023-12-22")
        overlap = {**e, "start_date": "2022-12-22", "end_date": "2024-12-22"}
        time = professional_time([e, {**e, "style": "contemporary"}, overlap], TODAY)
        self.assertEqual(time["years"], 3)
        self.assertEqual(assess_artist(facts([e, overlap]), INSTITUTIONS, TODAY)["experience"]["score"], 70)

    def test_exact_calendar_year_is_not_lost_to_leap_year_division(self):
        e = event(kind="professional", paid=True, performing=True, start_date="2021-01-01", end_date="2022-01-01")
        self.assertEqual(professional_time([e], TODAY)["years"], 1)
        self.assertEqual(assess_artist(facts([e]), INSTITUTIONS, TODAY)["experience"]["score"], 55)

    def test_paid_teaching_and_student_credits_do_not_become_professional_time(self):
        events = [event(kind="vocational", paid=True, performing=True, start_date="2020-01-01", end_date="2025-01-01"),
                  event(kind="professional", paid=True, performing=False, start_date="2020-01-01", end_date="2025-01-01")]
        self.assertIsNone(assess_artist(facts(events), INSTITUTIONS, TODAY)["experience"]["score"])

    def test_teaching_and_future_contract_cannot_supply_a_professional_rank_base(self):
        for changes in ({"performing": False}, {"performing": True, "start_date": "2027-01-01"}):
            result = assess_artist(facts([event(kind="principal", paid=True, **changes)]), INSTITUTIONS, TODAY)
            self.assertIsNone(result["styles"][0]["score"])

    def test_missing_paid_status_or_dates_stays_unknown_with_question(self):
        for update in ({"paid": None}, {"end_date": "2025"}, {"start_date": "unknown"}):
            e = event(kind="professional", paid=True, performing=True, start_date="2020-01-01", end_date="2025-01-01", **{})
            e.update(update)
            result = assess_artist(facts([e]), INSTITUTIONS, TODAY)
            self.assertIsNone(result["experience"]["score"])
            self.assertTrue(result["questions"])

    def test_explicit_no_experience_zero_but_absence_is_unknown(self):
        self.assertIsNone(assess_artist(facts([event()]), INSTITUTIONS, TODAY)["experience"]["score"])
        self.assertEqual(assess_artist(facts([event()], no_professional_experience=True), INSTITUTIONS, TODAY)["experience"]["score"], 0)

    def test_role_changes_company_baseline_but_not_explicit_wording(self):
        f = audition()
        self.assertEqual(assess_opportunity(f, INSTITUTIONS)["styles"][0]["score"], 80)
        f["role"] = "trainee"
        self.assertEqual(assess_opportunity(f, INSTITUTIONS)["styles"][0]["score"], 68)
        self.assertEqual(assess_opportunity(f, INSTITUTIONS)["experience"]["score"], 0)
        f["requirements"][0].update(level_wording="advanced", evidence=["Advanced ballet technique is required"])
        self.assertEqual(assess_opportunity(f, INSTITUTIONS)["styles"][0]["score"], 70)

    def test_unknown_company_has_fallback_and_low_confidence(self):
        f = audition(); f["company"] = "Fictional company"
        result = assess_opportunity(f, INSTITUTIONS)
        self.assertEqual(result["styles"][0]["score"], 65)
        self.assertEqual(result["styles"][0]["confidence"], "limited")

    def test_explicit_three_plus_years_overrides_company_member_default(self):
        f = audition(); f.update(experience_wording="3+ years", experience_evidence=["A minimum of 3+ years of professional experience is required"])
        self.assertEqual(assess_opportunity(f, INSTITUTIONS)["experience"], {"score": 70, "basis": "stated", "required_years": 3})

    def test_unknown_required_styles_produce_no_match_number(self):
        result = compare_assessments(assess_artist(facts([event()]), INSTITUTIONS, TODAY), {"styles": []})
        self.assertIsNone(result["match_score"])

    def test_partial_score_keeps_missing_coverage_visible(self):
        a = {"styles": [{"style": "classical_ballet", "score": 80}], "experience": {"score": None}}
        o = {"styles": [{"style": "classical_ballet", "score": 75, "weight": .5}, {"style": "jazz", "score": 70, "weight": .5}], "experience": {"score": 40}}
        result = compare_assessments(a, o)
        self.assertEqual(result["match_score"], 100)
        self.assertTrue(result["partial"])
        self.assertEqual(result["confidence"], "low")
        self.assertEqual(result["missing"], ["jazz", "professional_experience"])
        self.assertEqual(result["coverage"], {"assessed_styles": 1, "required_styles": 2})

    def test_weighted_formula_and_overqualification_no_penalty(self):
        a = {"styles": [{"style": "ballet", "score": 70}], "experience": {"score": 55}}
        o = {"styles": [{"style": "ballet", "score": 80, "weight": 1}], "experience": {"score": 70}}
        self.assertEqual(compare_assessments(a, o)["match_score"], 62)
        a["styles"][0]["score"] = 100; a["experience"]["score"] = 100
        self.assertEqual(compare_assessments(a, o)["match_score"], 100)

    def test_unknown_experience_satisfies_explicit_zero_requirement(self):
        a = {"styles": [{"style": "ballet", "score": 80}], "experience": {"score": None}}
        o = {"styles": [{"style": "ballet", "score": 80, "weight": 1}], "experience": {"score": 0}}
        self.assertFalse(compare_assessments(a, o)["partial"])
        self.assertEqual(compare_assessments(a, o)["match_score"], 100)

    def test_only_source_supported_facts_survive_and_no_model_scores(self):
        source = "Full-time vocational ballet and contemporary training at Royal Ballet School"
        f = facts([event(), event("jazz", evidence=["Invented professional jazz career"])], role="principal")
        result = grounded_facts(f, source)
        self.assertEqual(len(result["events"]), 1)
        self.assertEqual(result["role"], "unknown")
        self.assertNotIn("numeric_style_assessment", take_facts({FACTS_FIELD: f, "numeric_style_assessment": [{"score": 99}]}, source))

    def test_old_level_labels_never_become_new_ability_scores(self):
        document = {"disciplines": [{"discipline": "ballet", "level": "very_high", "evidence": ["Ballet listed on the CV"]}]}
        result = assess_artist(legacy_facts(document, "artist"), INSTITUTIONS, TODAY)
        self.assertEqual(result["styles"][0]["score"], 20)

    def test_same_facts_config_and_date_always_same_result(self):
        original = facts([event()]); before = copy.deepcopy(original)
        self.assertEqual(assess_artist(original, INSTITUTIONS, TODAY), assess_artist(original, INSTITUTIONS, TODAY))
        self.assertEqual(original, before)

    def test_role_and_experience_source_references_are_resolved_before_grounding(self):
        from opportunity_evidence import resolve_citations
        source = "Seeking trainee dancers. No experience required."
        f = facts(role="trainee", role_evidence=["role-ref"], experience_wording="No experience required", experience_evidence=["experience-ref"])
        doc = {FACTS_FIELD: f}
        resolve_citations(doc, {"role-ref": source, "experience-ref": source})
        grounded = grounded_facts(doc[FACTS_FIELD], source)
        self.assertEqual(grounded["role"], "trainee")
        self.assertEqual(assess_opportunity(grounded, INSTITUTIONS)["experience"]["score"], 0)


class EvidenceStorageTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(); self.addCleanup(self.directory.cleanup)
        self.storage = StageVivaStorage(Path(self.directory.name) / "fictional.db"); self.addCleanup(self.storage.close)
        self.dna = normalise_profile({"identity": {"name": "Fictional"}, "disciplines": [{"discipline": "ballet", "evidence": ["Ballet listed on the CV"]}], "career": {}, "training": []})

    def test_facts_stay_private_and_users_with_same_name_do_not_share_them(self):
        for user, scorefacts in (("one", facts([event()])), ("two", facts([event("jazz", "listed")]))):
            self.storage.upsert_artist_for_user(user, {**self.dna, FACTS_FIELD: scorefacts})
        # Inspect actual stored public DNA independently of users table relations.
        for row in self.storage.connection.execute("SELECT dna_json FROM artists"):
            self.assertNotIn(FACTS_FIELD, json.loads(row[0]))
        a = self.storage.get_evidence_assessment("artist", "one", self.dna)
        b = self.storage.get_evidence_assessment("artist", "two", self.dna)
        self.assertEqual(a["styles"][0]["score"], 70)
        self.assertEqual({r["style"]: r["score"] for r in b["styles"]}, {"classical_ballet": 20, "jazz": 20})

    def test_institution_edit_recalculates_both_sides_without_model_calls(self):
        self.storage.save_scoring_facts("artist", "one", facts([event("contemporary")]), self.dna)
        self.assertEqual(next(r for r in self.storage.get_evidence_assessment("artist", "one", self.dna)["styles"] if r["style"] == "contemporary")["score"], 58)
        self.storage.save_scoring_institution("Royal Ballet School", ["The Royal Ballet School"], {"classical_ballet": "A", "contemporary": "B"}, "owner")
        self.assertEqual(next(r for r in self.storage.get_evidence_assessment("artist", "one", self.dna)["styles"] if r["style"] == "contemporary")["score"], 64)

    def test_manual_override_is_per_style_and_survives_institution_edits(self):
        self.storage.save_scoring_facts("artist", "one", facts([event(), event("contemporary")]), self.dna)
        current = self.storage.get_evidence_assessment("artist", "one", self.dna)
        rows = current["styles"]
        rows[0] = {**rows[0], "score": 73, "reason": "Owner confirmed the ballet evidence"}
        self.storage.correct_evidence_assessment("artist", "one", rows, self.dna, "owner")
        self.storage.save_scoring_institution("Royal Ballet School", [], {"classical_ballet": "B", "contemporary": "B"}, "owner")
        updated = self.storage.get_evidence_assessment("artist", "one", self.dna)
        self.assertEqual([r["score"] for r in updated["styles"]], [73, 64])
        self.assertEqual(len(updated["history"]), 1)

    def test_new_admin_style_is_saved_but_source_edits_invalidate_old_overrides(self):
        row = {"style": "jazz", "score": 63, "reason": "Owner checked jazz training", "confidence": "moderate", "importance": "not_applicable", "evidence": ["Jazz training confirmed by owner"]}
        self.storage.correct_evidence_assessment("artist", "one", [row], self.dna, "owner")
        self.assertIn(63, [r["score"] for r in self.storage.get_evidence_assessment("artist", "one", self.dna)["styles"]])
        changed = copy.deepcopy(self.dna); changed["training"] = [{"institution": "Different programme"}]
        updated = self.storage.get_evidence_assessment("artist", "one", changed)
        self.assertEqual(updated["status"], "outdated")
        self.assertNotIn(63, [r["score"] for r in updated["styles"]])

    def test_alias_collision_cannot_silently_change_school_identity(self):
        with self.assertRaises(ValueError):
            self.storage.save_scoring_institution("Different school", ["Royal Ballet School"], {"jazz": "A"}, "owner")


class FactualQuestionsTest(unittest.TestCase):
    def test_only_unknown_fields_are_asked_and_private_scores_are_not_exposed(self):
        f = facts([event(kind="professional", paid=None, performing=True, start_date="2020-01-01", end_date="2025-01-01")])
        questions = profile_fact_questions(f)
        self.assertEqual(len(questions), 1)
        self.assertTrue(questions[0]["id"].endswith(":paid"))
        self.assertIn("Prefer not to say", questions[0]["options"])
        self.assertNotIn("score", json.dumps(questions))
        updated, count = apply_fact_answers(f, [{"id": questions[0]["id"], "answer": "Yes"}])
        self.assertEqual(count, 1)
        self.assertEqual(profile_fact_questions(updated), [])
        self.assertEqual(assess_artist(updated, INSTITUTIONS, TODAY)["experience"]["score"], 85)

    def test_prefer_not_to_say_keeps_unknown_and_does_not_repeat_question(self):
        f = facts([event(kind="professional", paid=None, performing=True, start_date="2020-01-01", end_date="2025-01-01")])
        question = profile_fact_questions(f)[0]
        updated, _ = apply_fact_answers(f, [{"id": question["id"], "answer": "Prefer not to say"}])
        self.assertIsNone(updated["events"][0]["paid"])
        self.assertEqual(profile_fact_questions(updated), [])

    def test_unknown_job_styles_are_added_separately_and_do_not_relabel_known_style(self):
        f = facts([event("unknown", "professional"), event("classical_ballet", "professional")])
        question = next(q for q in profile_fact_questions(f) if q["id"].endswith(":style"))
        updated, _ = apply_fact_answers(f, [{"id": question["id"], "answer": "Contemporary, Jazz"}])
        self.assertEqual({r["style"] for r in updated["events"]}, {"classical_ballet", "contemporary", "jazz"})

    def test_forged_question_or_another_credit_token_cannot_change_private_facts(self):
        f = facts([event()])
        updated, count = apply_fact_answers(f, [{"id": "scoring_fact:forged:kind", "answer": "Paid professional performance"}])
        self.assertEqual(count, 0)
        self.assertEqual(f, updated)

    def test_student_answer_stays_out_of_professional_experience_and_updates_profile(self):
        f = facts([event(kind="unclear")])
        question = profile_fact_questions(f)[0]
        updated, _ = apply_fact_answers(f, [{"id": question["id"], "answer": "Student performance"}])
        self.assertIsNone(assess_artist(updated, INSTITUTIONS, TODAY)["experience"]["score"])
        doc = {"career": {"unclassified_performances": [{"organisation": "Royal Ballet School", "evidence": event()["evidence"][0]}]}}
        synced = sync_confirmed_credits(doc, updated)
        self.assertEqual(len(synced["career"]["student_performances"]), 1)
        self.assertEqual(synced["career"]["unclassified_performances"], [])


class EvidenceApiTest(unittest.TestCase):
    # Existing harness uses a temporary DB and never enters application lifespan.
    from test_cv_upload_safety import CvUploadSafetyTest
    setUp = CvUploadSafetyTest.setUp

    def prepare(self):
        store = StageVivaStorage(self.database)
        dna = {"identity": {"name": "Fictional"}, "disciplines": [{"discipline": "ballet", "evidence": ["Ballet listed on the CV"]}], "career": {}, "training": [], FACTS_FIELD: facts([event()])}
        store.upsert_artist_for_user(self.user_id, dna)
        item = DiscoveredOpportunity(source_name="Fictional", source_url="https://example.test", category="dance", title="Company dancer", listing_url="https://example.test/audition")
        oid = store.upsert_opportunity(item, {"identity": {"title": {"value": "Company dancer"}}, FACTS_FIELD: audition()})
        store.close()
        return oid

    def test_free_premium_and_collaborator_cannot_read_or_edit_private_scores(self):
        oid = self.prepare()
        for tier in ("free", "pro", "admin"):
            store = StageVivaStorage(self.database); store.update_membership_tier(self.user_id, tier); store.close()
            for path in (f"/admin/style-assessments/artist/{self.user_id}", f"/admin/style-assessments/opportunity/{oid}", "/admin/scoring-institutions", "/admin/scoring-backfill"):
                self.assertEqual(self.client.get(path, headers=self.headers).status_code, 403)
            self.assertEqual(self.client.post("/admin/scoring-backfill", headers=self.headers).status_code, 403)
        response = self.client.get("/me/artist-dna", headers=self.headers)
        self.assertNotIn(FACTS_FIELD, response.text)
        self.assertNotIn("numeric_style_assessment", response.text)

    def test_owner_can_read_correct_and_compare_without_ai(self):
        import api
        oid = self.prepare()
        store = StageVivaStorage(self.database)
        artist = store.get_artist_for_user(self.user_id)
        store.upsert_match(artist["id"], oid, {"overall": {"match_score": 61}})
        store.close()
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"}), patch.object(api, "analyse_artist") as ai:
            path = f"/admin/style-assessments/artist/{self.user_id}"
            response = self.client.get(path, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["styles"][0]["score"], 70)
            rows = response.json()["styles"]; rows[0]["score"] = 77; rows[0]["reason"] = "Owner checked the evidence"
            response = self.client.put(path, headers=self.headers, json={"styles": rows})
            self.assertEqual(response.status_code, 200, response.text)
            comparison = self.client.post("/admin/style-assessments/compare", headers=self.headers, json={"user_id": self.user_id, "opportunity_id": oid})
            self.assertEqual(comparison.status_code, 200, comparison.text)
            self.assertEqual(comparison.json()["styles"][0]["artist_score"], 77)
            self.assertTrue(comparison.json()["partial"])
            self.assertEqual(comparison.json()["current_live_match_score"], 61)
            ai.assert_not_called()

    def test_model_extracts_facts_but_does_not_assign_a_number(self):
        from artist_intelligence import analyse_artist
        from artist_schema import ARTIST_SCHEMA
        from test_opportunity_overhaul import blank
        raw = blank(ARTIST_SCHEMA); raw[FACTS_FIELD] = facts([event()])
        client = Mock(); client.responses.create.return_value = Mock(output_text=json.dumps(raw))
        source = event()["evidence"][0]
        with patch("artist_intelligence.extract_cv_text", return_value=source), patch("artist_intelligence.reserve_ai_request"):
            result = analyse_artist("fictional.txt", client)
        self.assertEqual(result[FACTS_FIELD]["events"][0]["kind"], "vocational")
        self.assertNotIn("numeric_style_assessment", ARTIST_SCHEMA["properties"])
        self.assertEqual(client.responses.create.call_count, 2)
        for call in client.responses.create.call_args_list:
            self.assertIn("Never assign numerical style scores", call.kwargs["instructions"])

    def test_performer_cannot_inject_private_facts_or_scores(self):
        import api
        self.prepare()
        payload = {"updates": {FACTS_FIELD: facts([event(kind="principal")]), "numeric_style_assessment": [{"style": "ballet", "score": 100}]}}
        response = self.client.patch("/me/artist-dna", headers=self.headers, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        store = StageVivaStorage(self.database)
        dna = store.get_artist_for_user(self.user_id)["dna"]
        self.assertNotIn(FACTS_FIELD, dna)
        self.assertEqual(store.get_evidence_assessment("artist", self.user_id, dna)["styles"][0]["score"], 70)
        store.close()

    def test_stale_correction_is_rejected_if_owner_changed_a_rating(self):
        import api
        self.prepare()
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"}):
            path = f"/admin/style-assessments/artist/{self.user_id}"
            first = self.client.get(path, headers=self.headers).json()
            rating = self.client.put("/admin/scoring-institutions", headers=self.headers, json={"name": "Royal Ballet School", "aliases": [], "tiers": {"classical_ballet": "B"}})
            self.assertEqual(rating.status_code, 200, rating.text)
            correction = self.client.put(path, headers=self.headers, json={"styles": first["styles"], "calculation_signature": first["calculation_signature"]})
            self.assertEqual(correction.status_code, 409)

    def test_factual_answer_uses_no_ai_and_keeps_style_numbers_private(self):
        import api
        self.prepare()
        store = StageVivaStorage(self.database); dna = store.get_artist_for_user(self.user_id)["dna"]
        f = facts([event(kind="unclear")]); store.save_scoring_facts("artist", self.user_id, f, dna); store.connection.commit(); store.close()
        response = self.client.get("/me/profile-questions", headers=self.headers)
        question = next(q for q in response.json()["questions"] if q["id"].endswith(":kind"))
        with patch.object(api, "enrich_artist_dna") as enrich, patch.object(api, "match_artist_to_opportunity") as matcher:
            answer = self.client.post("/me/artist-dna/answers", headers=self.headers, json={"answers": [{"id": question["id"], "answer": "Student performance"}]})
            self.assertEqual(answer.status_code, 200, answer.text)
            enrich.assert_not_called(); matcher.assert_not_called()
            self.assertNotIn(FACTS_FIELD, answer.text)
        remaining = self.client.get("/me/profile-questions", headers=self.headers).json()["questions"]
        self.assertNotIn(question["id"], [q["id"] for q in remaining])
