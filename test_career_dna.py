"""Synthetic calibration and isolation checks; never use live CVs or providers."""
import copy
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from career_dna import VERSION, STYLES, assess_artist, professional_duration, research_reference
from career_matching import compare
from evidence_scoring import grounded_facts
from institution_research import research_pairs
from storage import StageVivaStorage

TODAY = date(2026, 12, 22)


def event(style="classical_ballet", **changes):
    return {"id": "credit-1", "style": style, "kind": "vocational", "institution": "Fictional Institute",
            "programme": "Professional performance diploma", "campus": "North campus", "production": "unknown",
            "training_stage": "graduated", "role_responsibility": "ensemble", "achievement_strength": "unknown",
            "start_date": "2020-12-22", "end_date": "2023-12-22", "performing": True, "paid": True,
            "evidence": ["Professional performance diploma at Fictional Institute, North campus"], **changes}


def facts(events):
    return {"engine_version": VERSION, "events": events, "abilities": [], "conditions": [], "provenance": "source_checked"}


def school(e, styles=None, tier="B"):
    styles = styles or {e["style"]: "specialist"}
    return {"name": research_reference(e), "aliases": [], "tiers": {s: tier for s in styles},
            "style_metadata": {s: {"context_confirmed": True, "training_depth": depth, "primary_styles": [e["style"]], "confidence": "moderate", "sources": []} for s, depth in styles.items()}}


def company(e, score=75):
    return {"name": research_reference(e), "aliases": [], "tiers": {e["style"]: "B"},
            "style_metadata": {e["style"]: {"context_confirmed": True, "company_score": score, "confidence": "moderate"}}}


def assessment(score=80, **changes):
    return {"version": VERSION, "styles": [{"style": "classical_ballet", "score": score, "importance": "essential"}], "facts": {"conditions": [], "abilities": []}, **changes}


def condition(category="capability", name="partnering", **changes):
    return {"id": "requirement-1", "category": category, "name": name, "importance": "preferred", "operator": "present", "values": [], "role_group": "all", "evidence": ["Partnering is desirable for this role"], **changes}


class CareerRubricTest(unittest.TestCase):
    def test_common_curriculum_without_major_minor_produces_usable_bases(self):
        e = event(style="unknown")
        inst = school(e, {"classical_ballet": "specialist", "contemporary": "substantial", "jazz": "complementary"})
        for meta in inst["style_metadata"].values():
            meta["primary_styles"] = ["classical_ballet"]
        result = assess_artist(facts([e]), [inst], TODAY)
        rows = {r["style"]: r for r in result["styles"]}
        for style in ("classical_ballet", "contemporary", "jazz"):
            self.assertIsNotNone(rows[style]["score"])
            detail = rows[style]["breakdown"]["evidence_bases"][0]
            self.assertEqual(detail["specialisation_basis"], "common_programme_curriculum")
            self.assertEqual(detail["formal_major_minor"], "not_required")
        self.assertFalse(any("major" in str(q).lower() or "minor" in str(q).lower() for q in result["questions"]))

    def test_explicit_jazz_uses_ballet_programme_even_with_missing_jazz_report(self):
        e = event()
        fs = facts([e])
        fs["abilities"] = [{"name": "jazz", "present": True, "evidence": ["Jazz"]}]
        result = assess_artist(fs, [school(e)], TODAY)
        jazz = next(r for r in result["styles"] if r["style"] == "jazz")
        self.assertTrue(50 <= jazz["score"] <= 70)
        self.assertEqual(jazz["confidence"], "limited")
        detail = jazz["breakdown"]["evidence_bases"][0]
        self.assertEqual(detail["range"], [50, 70])
        self.assertEqual(detail["specialisation_basis"], "cv_evidence")

    def test_personal_ballet_focus_is_not_inherited_by_other_curriculum_subjects(self):
        e = event(specialisation="declared")
        inst = school(e, {"classical_ballet": "specialist", "contemporary": "substantial"})
        focused = {r["style"]: r for r in assess_artist(facts([e]), [inst], TODAY)["styles"]}
        neutral = {r["style"]: r for r in assess_artist(facts([{**e, "specialisation": "unknown"}]), [inst], TODAY)["styles"]}
        self.assertGreater(focused["classical_ballet"]["score"], neutral["classical_ballet"]["score"])
        self.assertEqual(focused["contemporary"]["score"], neutral["contemporary"]["score"])
        self.assertEqual(focused["contemporary"]["breakdown"]["evidence_bases"][0]["specialisation_basis"], "common_programme_curriculum")

    def test_emphasis_without_supported_training_does_not_create_a_base(self):
        fs = facts([])
        fs["abilities"] = [{"name": "jazz", "present": True, "evidence": ["Jazz *"]}]
        jazz = next(r for r in assess_artist(fs, [], TODAY)["styles"] if r["style"] == "jazz")
        self.assertIsNone(jazz["score"])

    def test_company_research_is_reused_between_roles_and_productions(self):
        first = event(kind="professional", institution="Fictional Ballet", production="First Ballet")
        second = {**first, "production": "Second Ballet", "role_responsibility": "principal"}
        self.assertEqual(research_reference(first), "Fictional Ballet")
        self.assertEqual(research_reference(first), research_reference(second))
        self.assertNotEqual(research_reference(event(programme="Level 6")), research_reference(event(programme="Level 7")))
    def test_one_hundred_varied_profiles_have_independent_repeatable_numbers(self):
        for i in range(100):
            style = STYLES[i % len(STYLES)]
            stage = ("initial", "advanced", "graduated")[(i//9) % 3]
            e = event(style, training_stage=stage)
            fs = facts([e])
            institutions = [school(e, tier=("A", "B", "C")[i % 3])]
            if i % 2:
                professional = event(style, id="work-1", kind="professional", institution="Fictional Production", programme="unknown", campus="unknown",
                                     start_date=f"{2016+i%9}-12-22", end_date="2026-12-22", role_responsibility=("ensemble", "soloist", "principal")[i%3])
                fs["events"].append(professional)
                institutions.append(company(professional, 65+i%25))
            with self.subTest(profile=i, style=style):
                result = assess_artist(fs, institutions, TODAY)
                self.assertEqual(result, assess_artist(fs, institutions, TODAY))
                expected = {style, "jazz"} if style == "classical_ballet" and stage == "graduated" else {style}
                self.assertEqual({row["style"] for row in result["styles"] if row["score"] is not None}, expected)
                if len(expected) == 2:
                    self.assertEqual(result["styles"][1]["score"], 40)
                self.assertTrue(1 <= result["styles"][0]["score"] <= 99)
                self.assertEqual(result["styles"][0]["style"], style)

    def test_hollywood_actor_without_college_can_exceed_top_graduate(self):
        actor = event("acting", kind="professional", institution="Fictional Film Production", programme="unknown", campus="unknown", production="Fictional Feature", start_date="2016-12-22", end_date="2026-12-22", role_responsibility="principal")
        graduate = event("acting")
        actor_score = assess_artist(facts([actor]), [company(actor, 85)], TODAY)["styles"][0]["score"]
        graduate_score = assess_artist(facts([graduate]), [school(graduate, tier="A")], TODAY)["styles"][0]["score"]
        self.assertGreater(actor_score, graduate_score)
        self.assertGreater(actor_score, 90)

    def test_initial_musical_theatre_student_does_not_inherit_graduate_scores(self):
        e = event("jazz", training_stage="initial")
        inst = school(e, {"jazz": "specialist", "acting": "substantial", "singing": "substantial"})
        result = assess_artist(facts([e]), [inst], TODAY)
        self.assertEqual({r["style"] for r in result["styles"] if r["score"] is not None}, {"jazz", "acting", "singing"})
        self.assertTrue(all(30 <= r["score"] <= 50 for r in result["styles"] if r["score"] is not None))
        fs = facts([e]); fs["age"] = 16
        older = {**fs, "age": 60}
        self.assertEqual(assess_artist(fs, [inst], TODAY), assess_artist(older, [inst], TODAY))

    def test_programme_and_campus_are_distinct_cache_identities(self):
        a = event(); b = {**a, "programme": "Weekend summer course"}; c = {**a, "campus": "South campus"}
        self.assertEqual(len({research_reference(a), research_reference(b), research_reference(c)}), 3)
        result = assess_artist(facts([a]), [school(b)], TODAY)
        self.assertIsNone(result["styles"][0]["score"])

    def test_school_research_discovers_secondary_styles_but_not_absent_disciplines(self):
        e = event()
        inst = school(e, {"classical_ballet": "specialist", "contemporary": "substantial", "jazz": "complementary"})
        rows = {r["style"]: r for r in assess_artist(facts([e]), [inst], TODAY)["styles"]}
        self.assertTrue(55 <= rows["contemporary"]["score"] <= 70)
        self.assertTrue(40 <= rows["jazz"]["score"] <= 55)
        self.assertIsNone(rows["acting"]["score"])

    def test_verified_ballet_graduate_keeps_agreed_jazz_prior_when_subject_research_is_missing(self):
        e = event()
        rows = {r["style"]: r for r in assess_artist(facts([e]), [school(e)], TODAY)["styles"]}
        self.assertEqual(rows["jazz"]["score"], 40)
        self.assertEqual(rows["jazz"]["confidence"], "limited")
        self.assertIsNone(rows["singing"]["score"])
        self.assertIsNone(rows["acting"]["score"])

    def test_small_ballet_school_can_have_stronger_jazz_than_famous_ballet_school(self):
        e = event("jazz")
        small = school(e, tier="A")
        large = school(e, tier="C")
        self.assertGreater(assess_artist(facts([e]), [small], TODAY)["styles"][0]["score"], assess_artist(facts([e]), [large], TODAY)["styles"][0]["score"])

    def test_company_level_changes_ability_without_borrowing_other_styles(self):
        e = event("acting", kind="professional", programme="unknown", campus="unknown")
        low = assess_artist(facts([e]), [company(e, 65)], TODAY)
        high = assess_artist(facts([e]), [company(e, 85)], TODAY)
        self.assertGreater(high["styles"][0]["score"], low["styles"][0]["score"])
        self.assertEqual([r["style"] for r in high["styles"] if r["score"] is not None], ["acting"])

    def test_background_credit_at_a_famous_production_does_not_inherit_lead_actor_level(self):
        e = event("acting", kind="professional", programme="unknown", campus="unknown", role_responsibility="background", start_date="2016-12-22", end_date="2026-12-22")
        result = assess_artist(facts([e]), [company(e, 95)], TODAY)
        self.assertLessEqual(result["styles"][0]["score"], 40)

    def test_experience_and_roles_raise_score_but_do_not_create_it_without_evidence(self):
        e = event(kind="professional", programme="unknown", campus="unknown", start_date="2024-12-22", end_date="2026-12-22")
        actor = assess_artist(facts([e]), [company(e)], TODAY)["styles"][0]["score"]
        principal = {**e, "role_responsibility": "principal"}
        self.assertGreater(assess_artist(facts([principal]), [company(e)], TODAY)["styles"][0]["score"], actor)
        self.assertIsNone(assess_artist(facts([e]), [], TODAY)["styles"][0]["score"])

    def test_verified_training_is_not_erased_by_an_unavailable_company_report(self):
        training = event()
        work = event(id="contract", kind="professional", institution="Unknown Company", programme="unknown", campus="unknown", start_date="2026-01-01", end_date="2026-12-01")
        result = assess_artist(facts([training, work]), [school(training)], TODAY)
        self.assertIsInstance(result["styles"][0]["score"], int)
        self.assertEqual(result["styles"][0]["confidence"], "limited")
        self.assertTrue(result["research_pending"])

    def test_explicit_audition_level_remains_usable_without_company_baseline(self):
        from evidence_scoring import assess_opportunity
        data = {"engine_version": VERSION, "company": "Unknown company", "requirements": [{"style": "classical_ballet", "importance": "essential", "level_wording": "excellent", "evidence": ["Excellent classical ballet technique is required."]}]}
        result = assess_opportunity(data, [])
        self.assertIsInstance(result["styles"][0]["score"], int)
        self.assertEqual(result["styles"][0]["basis"], "stated_wording")

    def test_partial_dates_are_bounded_and_unpaid_professional_work_counts(self):
        e = event(kind="professional", paid=False, start_date="2020", end_date="2023")
        duration = professional_duration([e, {**e, "style": "jazz"}], TODAY)
        self.assertTrue(duration["incomplete"])
        self.assertTrue(2 <= duration["years"] <= 3)
        self.assertTrue(3 <= duration["years_max"] <= 4)

    def test_future_and_student_contracts_do_not_add_professional_years(self):
        e = event(kind="professional", start_date="2027-01-01", end_date="2028-01-01")
        self.assertEqual(professional_duration([e], TODAY)["years"], 0)
        self.assertEqual(professional_duration([{**e, "kind": "student", "start_date": "2020-01-01"}], TODAY)["years"], 0)

    def test_one_school_search_covers_nine_styles_and_reuses_saved_cache(self):
        e = event()
        pairs = research_pairs(facts([e]))
        self.assertEqual({s for _, s in pairs}, set(STYLES))
        with tempfile.TemporaryDirectory() as tmp:
            store = StageVivaStorage(Path(tmp)/"test.db")
            try:
                store.save_scoring_facts("artist", "one", facts([e]), {})
                store.connection.commit()
                job = store.claim_institution_research()
                self.assertEqual(len(job["styles"]), 10)
                ratings = [{"style": s, "tier": "B", "version": "institution-research-v3", "context_confirmed": True, "training_depth": "specialist" if s == e["style"] else "unknown"} for s in job["styles"]]
                store.finish_institution_research(job, ratings)
                store.save_scoring_facts("artist", "two", facts([e]), {})
                store.connection.commit()
                self.assertIsNone(store.claim_institution_research())
                result = store.get_evidence_assessment("artist", "two", {})
                self.assertIsInstance(next(r["score"] for r in result["styles"] if r["style"] == "classical_ballet"), int)
            finally:
                store.close()


class CareerMatchingTest(unittest.TestCase):
    def test_unknown_style_never_disappears_to_produce_a_false_hundred(self):
        a = assessment()
        o = assessment(styles=[*assessment()["styles"], {"style": "jazz", "score": 70}])
        result = compare(a, o)
        self.assertIsNone(result["match_score"])
        self.assertIsNone(result["score_range"])

    def test_bonus_capabilities_do_not_count_when_unrequested(self):
        a, o = assessment(), assessment()
        a["facts"]["abilities"] = [{"name": "partnering", "present": True, "evidence": ["Professional partnering work"]}]
        self.assertEqual(compare(a, o)["match_score"], 81)
        o["facts"]["conditions"] = [condition()]
        self.assertEqual(compare(a, o)["match_score"], 82)
        a["facts"]["abilities"][0]["present"] = False
        self.assertEqual(compare(a, o)["match_score"], 72)

    def test_unknown_capability_is_a_question_not_a_confirmed_deficiency(self):
        o = assessment(); o["facts"]["conditions"] = [condition()]
        result = compare(assessment(), o)
        self.assertEqual(result["match_score"], 72)
        self.assertFalse(any(not f["positive"] for f in result["factors"]))

    def test_mandatory_height_and_experience_cannot_be_compensated_by_high_styles(self):
        for c, answer in ((condition("height", "height_cm", importance="mandatory", operator="minimum", values=["180"]), 170),
                          (condition("experience", "professional", importance="mandatory", operator="minimum", values=["3"]), 2)):
            o = assessment(); o["facts"]["conditions"] = [c]
            a = {"matching_facts": {f"{c['category']}:{c['name']}": answer}}
            result = compare(assessment(99), o, a)
            self.assertEqual(result["eligibility"], "ineligible")
            self.assertIsNone(result["match_score"])

    def test_alternative_casting_roles_are_or_not_and(self):
        o = assessment(); o["facts"]["conditions"] = [condition("gender", "casting", importance="mandatory", operator="one_of", values=["female"], role_group="role-a"), condition("height", "height_cm", importance="mandatory", operator="minimum", values=["190"], role_group="role-b")]
        result = compare(assessment(), o, {"identity": {"gender": "female"}})
        self.assertEqual(result["match_score"], 81)
        self.assertEqual(result["selected_role"], "role-a")

    def test_location_preference_reduces_match_but_international_choice_does_not(self):
        opp = {"location": {"country": {"value": "France"}}}
        local = {"preferences": {"preferred_countries": ["Spain"], "location_priority": "strong"}}
        self.assertEqual(compare(assessment(), assessment(), local, opp)["match_score"], 81)
        local["preferences"]["preferred_countries"] = ["Worldwide"]
        self.assertEqual(compare(assessment(), assessment(), local, opp)["match_score"], 86)
        local["preferences"].update(preferred_countries=["Spain"], location_priority="non_negotiable")
        self.assertEqual(compare(assessment(), assessment(), local, opp)["eligibility"], "ineligible")

    def test_overqualification_never_penalises_and_prestige_never_changes_eligibility(self):
        self.assertEqual(compare(assessment(99), assessment(60))["match_score"], 90)


class SourceExtractionTest(unittest.TestCase):
    def test_invented_numeric_conditions_do_not_pass_literal_source_grounding(self):
        raw = facts([])
        raw["conditions"] = [condition("height", "height_cm", importance="mandatory", operator="minimum", values=["180"], evidence=["Minimum height 170 cm is required"]), condition("experience", "professional", importance="mandatory", operator="minimum", values=["5"], evidence=["At least 3 years of professional experience"])]
        checked = grounded_facts(raw, "Minimum height 170 cm is required. At least 3 years of professional experience.")
        self.assertEqual([r["operator"] for r in checked["conditions"]], ["unknown", "unknown"])

    def test_word_table_training_and_nested_credits_are_not_lost(self):
        from docx import Document
        from artist_intelligence import extract_cv_text
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"cv.docx"
            doc = Document(); doc.add_paragraph("Fictional performer")
            table = doc.add_table(rows=1, cols=1)
            table.cell(0, 0).text = "Professional Jazz Diploma at Fictional Institute"
            nested = table.cell(0, 0).add_table(rows=1, cols=1)
            nested.cell(0, 0).text = "Principal in student Chicago production"
            doc.save(path)
            text = extract_cv_text(str(path))
            self.assertIn("Professional Jazz Diploma", text)
            self.assertIn("Principal in student Chicago", text)


class RolloutPrivacyTest(unittest.TestCase):
    from test_cv_upload_safety import CvUploadSafetyTest
    setUp = CvUploadSafetyTest.setUp

    def test_rollout_controls_and_new_context_ratings_are_owner_only(self):
        import api
        for endpoint in ("/admin/career-matching",):
            self.assertEqual(self.client.get(endpoint, headers=self.headers).status_code, 403)
            self.assertEqual(self.client.put(endpoint, json={"enabled": True}, headers=self.headers).status_code, 403)
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"}):
            self.assertFalse(self.client.get("/admin/career-matching", headers=self.headers).json()["enabled"])
            self.assertTrue(self.client.put("/admin/career-matching", json={"enabled": True}, headers=self.headers).json()["enabled"])
            response = self.client.put("/admin/scoring-institutions", headers=self.headers, json={"name": "Fictional Institute", "tiers": {"acting": "B"}, "training_depths": {"acting": "specialist"}, "primary_styles": ["acting"]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["style_metadata"]["acting"]["locked"])

    def test_public_adapter_never_contains_private_style_scores_or_research(self):
        from career_rollout import numeric_match
        a = assessment(83); o = assessment(75)
        a["facts"]["private_personal_detail"] = "never-public"
        result = numeric_match({}, {}, a, o)
        self.assertEqual(result["overall"]["match_score"], 88)
        encoded = __import__("json").dumps(result)
        self.assertNotIn('"artist_score"', encoded)
        self.assertNotIn('"required_score"', encoded)
        self.assertNotIn("never-public", encoded)


if __name__ == "__main__":
    unittest.main()
