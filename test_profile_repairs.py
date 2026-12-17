import copy
import io
import json
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import api
from artist_profile import normalise_profile, normalise_rights, age_from_birth, experience_id, performer_skill_edits
from cv_headshot import _candidate_images, _portrait_crop, extract_cv_headshot
from match_engine import _apply_requirement_guards
from storage import StageVivaStorage
import test_cv_upload_safety as cv_tests


class ProfileFactsTest(unittest.TestCase):
    def test_stated_target_contracts_do_not_get_asked_again(self):
        profile = normalise_profile({"preferences": {"contract_preferences": ["unknown"], "target_roles": ["Graduate apprenticeships", "Student internships"]}})
        self.assertNotIn("contract_preferences", [q["id"] for q in api._matching_profile_questions(profile)])
        self.assertTrue(api._is_missing(["unknown", "not specified"]))

    def test_editing_style_names_never_changes_assessments(self):
        assessed = {"discipline": "classical_ballet", "level": "high", "evidence": ["School and company evidence"], "confidence": "high"}
        result = performer_skill_edits([assessed], [{"discipline": "Classical ballet", "level": "low"}, {"discipline": "Jazz", "level": "very_high"}, {"discipline": "jazz"}], "discipline")
        self.assertEqual(result[0], assessed)
        self.assertEqual(result[1]["level"], "unknown")
        self.assertEqual(len(result), 2)

    def test_legacy_null_sections_and_negative_contract_are_safe(self):
        profile = normalise_profile({"identity": None, "eligibility": None, "career": None, "training": None})
        self.assertEqual(profile["career"]["professional_experience"], [])
        student = {"organisation": "Dance College", "role": "Student dancer", "evidence": "No professional contract"}
        profile = normalise_profile({"career": {"professional_experience": [student]}})
        self.assertEqual(profile["career"]["student_performances"], [student])

    def test_explicit_birthday_overrides_wrong_ai_age_without_more_questions(self):
        profile = normalise_profile({"identity": {"age": "18", "gender": "Female"}}, "Date of birth: 22 April 2005\nGender / Height\nFemale / 168 cm", date(2026, 11, 29))
        self.assertEqual(profile["identity"]["age"], "21")
        self.assertEqual(profile["identity"]["date_of_birth"], "2005-04-22")
        self.assertEqual(profile["identity"]["gender"], "female")
        self.assertNotIn("date_of_birth", [q["id"] for q in api._matching_profile_questions(profile)])

    def test_explicit_age_alone_is_enough_and_never_invents_a_birthday(self):
        profile = normalise_profile({}, "Age 24\nDance training 2018-2021")
        self.assertEqual(profile["identity"]["age"], "24")
        self.assertNotIn("date_of_birth", [q["id"] for q in api._matching_profile_questions(profile)])
        self.assertNotIn("date_of_birth", profile["identity"])

    def test_missing_age_is_not_inferred_from_training_dates(self):
        profile = normalise_profile({"identity": {"age": "18"}}, "Graduating July 2027. Training since 2018.")
        self.assertEqual(profile["identity"]["age"], "unknown")
        self.assertIn("date_of_birth", [q["id"] for q in api._matching_profile_questions(profile)])
        self.assertIsNone(age_from_birth("1 January 2099"))

    def test_uk_rights_sentence_and_negative_eu_permission_are_not_confused(self):
        profile = normalise_profile({"eligibility": {"work_rights": ["Right to work in the United Kingdom; no EU work permit"]}})
        self.assertEqual(profile["eligibility"]["work_rights"], ["United Kingdom"])
        self.assertTrue(profile["eligibility"]["work_rights_notes"])
        self.assertEqual(normalise_rights(["UK and EU"]), ["United Kingdom", "European Union"])
        self.assertEqual(normalise_rights(["Needs US visa sponsorship"]), [])

    def test_student_credits_are_separate_and_professional_guest_work_is_preserved(self):
        student = {"organisation": "Example Dance College", "role": "Ensemble dancer", "experience_type": "educational performance", "evidence": "College showcase"}
        guest = {"organisation": "Example Dance College", "role": "Guest artist", "evidence": "Professional guest artist contract"}
        profile = normalise_profile({"career": {"professional_experience": [student, guest]}})
        self.assertEqual(profile["career"]["student_performances"], [student])
        self.assertEqual(profile["career"]["professional_experience"], [guest])
        self.assertEqual(profile, normalise_profile(profile))

    def test_only_unclear_credit_gets_followup_and_answer_moves_it_without_ai(self):
        unclear = {"organisation": "Festival Ensemble", "role": "Dancer", "start_date": "2025"}
        profile = normalise_profile({"career": {"unclassified_performances": [unclear], "student_performances": [{"organisation": "College", "role": "Student"}]}})
        questions = [q for q in api._matching_profile_questions(profile) if q["id"].startswith("performance_kind:")]
        self.assertEqual(len(questions), 1)
        resolved, applied = api._apply_profile_answers_locally(profile, [{"id": questions[0]["id"], "answer": "Professional work"}])
        self.assertEqual(applied, 1)
        self.assertEqual(len(resolved["career"]["professional_experience"]), 1)
        self.assertEqual(resolved["career"]["unclassified_performances"], [])
        deferred, _ = api._apply_profile_answers_locally(profile, [{"id": questions[0]["id"], "answer": "Not sure"}])
        self.assertFalse(any(q["id"].startswith("performance_kind:") for q in api._matching_profile_questions(deferred)))

    def test_distinct_productions_at_same_company_are_not_deduplicated(self):
        first = {"organisation": "Company", "role": "Ensemble", "start_date": "2025", "evidence": "Production A"}
        second = {**first, "evidence": "Production B"}
        profile = normalise_profile({"career": {"professional_experience": [first, second]}})
        self.assertEqual(len(profile["career"]["professional_experience"]), 2)

    def test_no_false_month_old_availability_on_new_profile(self):
        self.assertFalse(api._availability_review_due({"availability": "1 July 2027"}))
        self.assertFalse(api._availability_review_due({"availability": "1 July 2027", "availability_confirmed_at": "2026-11-29"}, date(2026, 11, 30)))
        self.assertTrue(api._availability_review_due({"availability": "Available now", "availability_confirmed_at": "2026-10-01"}, date(2026, 11, 30)))

    def test_qualification_is_not_a_graduation_sentence(self):
        profile = normalise_profile({"training": [{"programme": "BA (Hons) Contemporary Dance", "qualification": "expected graduation in July 2027", "status": "unknown"}]})
        self.assertEqual(profile["training"][0]["qualification"], "BA (Hons)")
        self.assertEqual(profile["training"][0]["status"], "currently enrolled")

    def test_school_show_does_not_satisfy_explicit_professional_requirement(self):
        artist = {"career": {"professional_experience": [{"organisation": "Dance College", "role": "Student dancer"}]}}
        result = _apply_requirement_guards(artist, {"requirements": {"experience": {"professional_experience_required": {"value": True}}}}, {"overall": {"match_score": 90}})
        self.assertEqual(result["overall"]["match_score"], 45)


class ProfileEditingTest(unittest.TestCase):
    setUp = cv_tests.CvUploadSafetyTest.setUp

    def test_simple_edits_and_new_styles_keep_system_levels_private_from_editing(self):
        storage = StageVivaStorage(self.database)
        original = {"discipline": "classical_ballet", "level": "high", "evidence": ["Source evidence"], "confidence": "high"}
        storage.upsert_artist_for_user(self.user_id, {"identity": {"name": "Test", "age": "21"}, "disciplines": [original]})
        storage.close()
        with patch.object(api, "match_artist_to_opportunity") as match:
            response = self.client.patch("/me/artist-dna", headers=self.headers, json={"updates": {"identity": {"name": "Updated", "age": "22"}, "disciplines": [{"discipline": "Classical ballet", "level": "low"}, {"discipline": "Jazz", "level": "very_high"}]}})
            self.assertEqual(response.status_code, 200, response.text)
            match.assert_not_called()
        profile = response.json()["artist_dna"]
        self.assertEqual(profile["identity"]["name"], "Updated")
        self.assertEqual(profile["identity"]["age"], "22")
        self.assertEqual(profile["disciplines"][0], original)
        self.assertEqual(profile["disciplines"][1]["level"], "unknown")


class PortraitFormatTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_image_cv_portrait_is_rechecked_at_close_range(self):
        path = self.root / "cv.png"
        Image.new("RGB", (1000, 1000), "white").save(path)
        client = Mock()
        client.responses.create.side_effect = [
            SimpleNamespace(output_text='{"image":1,"box":[100,100,400,500]}'),
            SimpleNamespace(output_text='{"image":1,"box":[181.818,142.857,727.273,714.286],"face_box":[350,300,600,550]}'),
        ]
        target = self.root / "portrait.jpg"
        with patch("cv_headshot.reserve_ai_request"):
            self.assertTrue(extract_cv_headshot(path, target, client))
        self.assertEqual(Image.open(target).size, (300, 400))
        self.assertEqual(client.responses.create.call_count, 2)

    def test_document_crop_rejects_a_face_cut_off_at_the_photo_edge(self):
        path = self.root / "cv.jpg"
        Image.new("RGB", (1000, 1400), "green").save(path)
        client = Mock()
        client.responses.create.side_effect = [
            SimpleNamespace(output_text='{"image":1,"box":[100,100,400,500]}'),
            SimpleNamespace(output_text='{"image":1,"box":[200,200,800,800],"face_box":[750,300,950,600]}'),
        ]
        target = self.root / "portrait.jpg"
        with patch("cv_headshot.reserve_ai_request"):
            self.assertFalse(extract_cv_headshot(path, target, client))
        self.assertFalse(target.exists())

    def test_docx_embedded_photo_and_pdf_page_are_candidates(self):
        stream = io.BytesIO()
        Image.new("RGB", (300, 400), "blue").save(stream, "JPEG")
        docx = self.root / "cv.docx"
        with zipfile.ZipFile(docx, "w") as archive:
            archive.writestr("word/media/image1.jpg", stream.getvalue())
        self.assertEqual(_candidate_images(docx)[0].size, (300, 400))
        import fitz
        pdf = self.root / "cv.pdf"
        document = fitz.open()
        page = document.new_page()
        page.insert_text((40, 40), "Sample CV")
        page.insert_image(fitz.Rect(300, 50, 450, 250), stream=stream.getvalue())
        document.save(pdf)
        document.close()
        self.assertGreaterEqual(len(_candidate_images(pdf)), 2)

    def test_invalid_or_whole_document_box_is_not_used_as_avatar(self):
        image = Image.new("RGB", (1000, 1400))
        image.info["stageviva_document"] = True
        for reply in ['{"image":1,"box":[0,0,1000,1000]}', '{"image":2,"box":[1,1,900,900]}', '{"image":1,"box":[400,400,100,100]}', '{"image":0,"box":[]}', 'not-json']:
            self.assertIsNone(_portrait_crop(reply, [image]))
        text = self.root / "cv.txt"
        text.write_text("No image in plain text")
        self.assertEqual(_candidate_images(text), [])


class MatchingRecoveryTest(unittest.TestCase):
    setUp = cv_tests.CvUploadSafetyTest.setUp

    def prepare(self):
        storage = StageVivaStorage(self.database)
        storage.start_cv_analysis(self.user_id)
        storage.upsert_artist_for_user(self.user_id, {"identity": {"name": "Synthetic"}})
        storage.mark_cv_profile_ready(self.user_id)
        for key in ["one", "two"]:
            storage.connection.execute("INSERT INTO opportunities (id,listing_url,title,source_name,source_url,category,opportunity_json,created_at,updated_at) VALUES (?,?,?,'Test','https://example.test','dance','{}','now','now')", (key, 'https://example.test/'+key, key))
        storage.connection.commit()
        return storage

    def test_matching_retry_preserves_success_and_never_reanalyses_cv(self):
        storage = self.prepare()
        storage.close()
        successful = {"overall": {"match_score": 60, "recommendation": "possible_match"}}
        def first(artist, opportunity):
            # Exactly one success, one provider failure, regardless of thread order.
            with lock:
                counter[0] += 1
                if counter[0] == 1:
                    return copy.deepcopy(successful)
            raise RuntimeError("synthetic provider failure")
        import threading
        lock, counter = threading.Lock(), [0]
        with patch.object(api, "analyse_artist") as analyse, patch.object(api, "match_artist_to_opportunity", side_effect=first) as match:
            api._finish_uploaded_cv_matches(self.user_id)
            self.assertEqual(match.call_count, 2)
            api._finish_uploaded_cv_matches(self.user_id)  # Cooldown: no second submission.
            self.assertEqual(match.call_count, 2)
            storage = StageVivaStorage(self.database)
            self.assertEqual(storage.get_cv_analysis(self.user_id)["matching_completed"], 1)
            storage.connection.execute("UPDATE cv_analysis_jobs SET matching_retry_at='2000-01-01' WHERE user_id=?", (self.user_id,))
            storage.connection.commit()
            storage.close()
            match.side_effect = None
            match.return_value = copy.deepcopy(successful)
            api._finish_uploaded_cv_matches(self.user_id)
            self.assertEqual(match.call_count, 3)  # Only unfinished comparison.
            analyse.assert_not_called()
        status = self.client.get("/me/cv-analysis", headers=self.headers).json()
        self.assertEqual(status["matching_status"], "complete")
        self.assertEqual(status["matching_completed"], 2)
        self.assertEqual(status["cv_uploads"]["used"], 1)

    def test_duplicate_claim_and_manual_endpoint_do_not_start_two_jobs(self):
        storage = self.prepare()
        self.assertTrue(storage.claim_cv_matching(self.user_id))
        self.assertFalse(storage.claim_cv_matching(self.user_id))
        response = self.client.post("/me/cv-analysis/retry-matches", headers=self.headers)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(storage.get_cv_analysis(self.user_id)["matching_attempts"], 1)
        storage.close()

    def test_daily_allowance_pauses_until_tomorrow_without_repeating_failed_calls(self):
        storage = self.prepare()
        storage.close()
        with patch.object(api, "match_artist_to_opportunity", side_effect=api.AIRequestsDisabledError("daily AI safety limit reached")) as match:
            api._finish_uploaded_cv_matches(self.user_id)
            self.assertEqual(match.call_count, 2)
            api._finish_uploaded_cv_matches(self.user_id)
            self.assertEqual(match.call_count, 2)
        status = self.client.get("/me/cv-analysis", headers=self.headers).json()
        self.assertEqual(status["matching_pause_reason"], "daily_budget")
        self.assertEqual(status["matching_status"], "processing")
        self.assertGreater(datetime.fromisoformat(status["matching_retry_at"]).date(), datetime.now(timezone.utc).date())

    def test_photo_recovery_uses_saved_cv_once_without_reanalysis_or_upload_allowance(self):
        directory = self.uploads / self.user_id
        directory.mkdir(parents=True)
        Image.new("RGB", (1000, 1000), "white").save(directory / "cv.png")
        with patch.object(api, "extract_cv_headshot", return_value=False) as extract, patch.object(api, "analyse_artist") as analyse:
            for _ in range(2):
                response = self.client.post("/me/headshot/from-cv", headers=self.headers)
                self.assertEqual(response.status_code, 202, response.text)
            extract.assert_called_once()
            analyse.assert_not_called()
        storage = StageVivaStorage(self.database)
        self.assertEqual(storage.cv_upload_count_this_month(self.user_id), 0)
        storage.close()

    def test_legacy_photo_can_be_repaired_once_and_failure_preserves_original(self):
        directory = self.uploads / self.user_id
        directory.mkdir(parents=True)
        Image.new("RGB", (1000, 1400), "white").save(directory / "cv.png")
        photo = api._headshot_path(self.user_id)
        Image.new("RGB", (300, 400), "green").save(photo)
        original = photo.read_bytes()
        def failed_repair(*args):
            self.assertEqual(api.headshot_extraction_status({"id": self.user_id})["status"], "processing")
            return False
        with patch.object(api, "extract_cv_headshot", side_effect=failed_repair) as extract:
            self.assertEqual(self.client.post("/me/headshot/from-cv", headers=self.headers).json()["status"], "ready")
            extract.assert_not_called()
            for _ in range(2):
                self.assertEqual(self.client.post("/me/headshot/from-cv?refresh=true", headers=self.headers).status_code, 202)
            extract.assert_called_once()
        self.assertEqual(photo.read_bytes(), original)

    def test_legacy_failed_matching_reuses_existing_result_even_when_profile_changed(self):
        storage = self.prepare()
        artist = storage.get_artist_for_user(self.user_id)
        storage.upsert_match(artist["id"], "one", {"overall": {"match_score": 60}})
        storage.connection.execute("UPDATE cv_analysis_jobs SET status='matching_failed', matching_targets_json=NULL, matching_retry_at='2000-01-01' WHERE user_id=?", (self.user_id,))
        storage.connection.commit()
        storage.close()
        with patch.object(api, "match_artist_to_opportunity", return_value={"overall": {"match_score": 60}}) as match:
            api._finish_uploaded_cv_matches(self.user_id)
            match.assert_called_once()


if __name__ == "__main__":
    unittest.main()
