import json
import unittest
from PIL import Image, ImageDraw
from applicant_eligibility import apply_us_applicant_guard, us_restriction
from cv_headshot import trim_document_margins
from opportunity_source_facts import complete_source_facts
import api
import test_api


class LaunchFeedTest(unittest.TestCase):
    setUp = test_api.ApiTest.setUp
    tearDown = test_api.ApiTest.tearDown
    register = test_api.ApiTest.register
    seed_tracker_opportunity = test_api.ApiTest.seed_tracker_opportunity

    def prepare(self):
        token = self.register("basic-repairs@example.com", "Basic test")
        self.headers = {"Authorization": f"Bearer {token}"}
        self.user_id = self.client.get("/me", headers=self.headers).json()["id"]
        self.seed_tracker_opportunity(self.user_id, "first")

    def test_cloud_mode_closes_legacy_registration_and_password_login(self):
        from unittest.mock import patch
        with patch.object(api, "_lovable_auth_enabled", return_value=True), \
             patch.object(api.StageVivaStorage, "create_user") as create, \
             patch.object(api.password_hasher, "hash") as hash_password:
            response = self.client.post("/auth/register", json={"email": "unused@example.com", "password": "test-only-password", "display_name": "Unused"})
            self.assertEqual(response.status_code, 403)
            response = self.client.post("/auth/login", json={"email": "unused@example.com", "password": "test-only-password"})
            self.assertEqual(response.status_code, 403)
        create.assert_not_called()
        hash_password.assert_not_called()

    def test_crawler_history_requires_administrator_access(self):
        from unittest.mock import patch
        self.prepare()
        self.assertEqual(self.client.get("/sources").status_code, 401)
        self.assertEqual(self.client.get("/sources", headers=self.headers).status_code, 403)
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "basic-repairs@example.com"}):
            self.assertEqual(self.client.get("/sources", headers=self.headers).status_code, 200)

    def seed(self, identifier, score, *, insufficient=False, restriction=""):
        if identifier != "first":
            self.seed_tracker_opportunity(self.user_id, identifier)
        storage = api.StageVivaStorage(api.DATABASE_PATH)
        try:
            artist = storage.get_artist_for_user(self.user_id)
            opportunity = storage.get_opportunity_for_admin(identifier)["opportunity"]
            if restriction:
                opportunity["requirements"] = {"work_rights_or_visa": {"value": restriction}}
                storage.connection.execute("UPDATE opportunities SET opportunity_json=? WHERE id=?", (json.dumps(opportunity), identifier))
                storage.connection.commit()
            match = {"overall": {"match_score": score, "recommendation": "good_match"},
                     "match_reasons": [] if insufficient else [{"reason": "Supported training", "evidence": ["CV training"]}],
                     "gaps": [], "stageviva_assessment": {"confidence": "insufficient" if insufficient else "supported"}}
            storage.upsert_match(artist["id"], identifier, match)
        finally:
            storage.close()

    def test_basic_gets_three_highest_scored_matches_not_unscored_placeholder(self):
        self.prepare()
        for identifier, score, insufficient in [("first", 70, False), ("second", 90, False), ("third", 80, False), ("unknown", 99, True), ("fourth", 60, False)]:
            self.seed(identifier, score, insufficient=insufficient)
        feed = self.client.get("/matches", headers=self.headers).json()
        free = [item for item in feed if not item.get("locked")]
        self.assertEqual([item["opportunity_id"] for item in free], ["second", "third", "first"])
        self.assertTrue(all(isinstance(item["card"]["match_score"], int) for item in free))
        self.assertTrue(all(item.get("locked") for item in feed[3:]))

    def test_saved_unscored_slot_is_replaced_without_rotating_valid_weekly_access(self):
        self.prepare()
        for identifier, score, insufficient in [("first", 70, False), ("second", 80, False), ("unknown", 99, True), ("replacement", 85, False)]:
            self.seed(identifier, score, insufficient=insufficient)
        storage = api.StageVivaStorage(api.DATABASE_PATH)
        try:
            storage.weekly_released_match_ids(self.user_id, api._weekly_release_start(), ["first", "second", "unknown"])
        finally:
            storage.close()
        free = [item["opportunity_id"] for item in self.client.get("/matches", headers=self.headers).json() if not item.get("locked")]
        self.assertEqual(free, ["replacement", "second", "first"])

    def test_cached_us_only_match_is_hidden_and_cannot_be_opened_directly(self):
        self.prepare()
        self.seed("first", 95, restriction="US applicants only")
        self.assertEqual(self.client.get("/matches", headers=self.headers).json(), [])
        self.assertEqual(self.client.get("/opportunities/first", headers=self.headers).status_code, 404)

    def test_old_queued_alerts_follow_a_newly_added_applicant_restriction(self):
        self.prepare()
        storage = api.StageVivaStorage(api.DATABASE_PATH)
        try:
            artist = storage.get_artist_for_user(self.user_id)
            storage.upsert_push_subscription(self.user_id, {"endpoint": "https://push.example.test/device", "keys": {}})
            storage.upsert_native_push_token(self.user_id, "synthetic-device-token", platform="ios")
            storage.queue_notification(artist["id"], "first", {"overall": {"match_score": 90, "recommendation": "good_match"}})
            self.assertEqual(len(storage.pending_email_notifications()), 1)
            opportunity = storage.get_opportunity_for_admin("first")["opportunity"]
            opportunity["requirements"] = {"work_rights_or_visa": {"value": "US applicants only"}}
            storage.connection.execute("UPDATE opportunities SET opportunity_json=? WHERE id=?", (json.dumps(opportunity), "first"))
            storage.connection.commit()
            self.assertEqual(storage.list_notifications_for_user(self.user_id), [])
            self.assertEqual(storage.pending_email_notifications(), [])
            self.assertEqual(storage.pending_push_notifications(), [])
            self.assertEqual(storage.pending_native_push_notifications(), [])
            storage.upsert_artist_for_user(self.user_id, {"identity": {"name": "Basic test", "nationality": "American"}})
            self.assertEqual(len(storage.pending_email_notifications()), 1)
        finally:
            storage.close()


class ApplicantGuardTest(unittest.TestCase):
    def check(self, requirement, artist):
        opportunity = {"requirements": {"work_rights_or_visa": {"value": requirement}}}
        return apply_us_applicant_guard(artist, opportunity, {})

    def test_canadian_work_rights_do_not_count_as_us_rights(self):
        self.assertEqual(self.check("US applicants only", {"eligibility": {"work_rights": ["Canada"]}})["applicant_access"], "unconfirmed")

    def test_citizenship_is_distinct_from_residence_and_work_permission(self):
        artist = {"identity": {"nationality": "Spanish", "location": "New York, United States"}, "eligibility": {"work_rights": ["United States"]}}
        self.assertEqual(self.check("US citizens only", artist)["applicant_access"], "unconfirmed")
        self.assertEqual(self.check("US residents only", artist)["applicant_access"], "confirmed")
        self.assertEqual(self.check("Must have the right to work in the US", artist)["applicant_access"], "confirmed")

    def test_dual_citizenship_and_unknown_information(self):
        self.assertEqual(self.check("US citizens only", {"identity": {"nationality": "Irish and US"}})["applicant_access"], "confirmed")
        self.assertEqual(self.check("US applicants only", {})["eligibility"]["status"], "possible_issue")
        self.assertEqual(self.check("Only US citizens", {"identity": {"nationality": "U.S."}})["applicant_access"], "confirmed")
        self.assertEqual(self.check("US applicants only. Ballet not required", {})["applicant_access"], "unconfirmed")
        self.assertEqual(self.check("US citizens only", {"identity": {"nationality": "Not US"}})["applicant_access"], "unconfirmed")

    def test_us_venue_or_negated_restriction_does_not_gate_an_open_audition(self):
        for text in ["Audition in New York, US", "Not restricted to US applicants only", "US citizenship not required"]:
            self.assertIsNone(us_restriction(text))

    def test_restriction_is_recovered_from_saved_screenshot_text(self):
        opportunity = {"stageviva_review": {"sources": [{"text": "Dancers needed. US applicants only. Apply by email."}]}}
        completed = complete_source_facts(opportunity)
        self.assertIn("US applicants only", completed["requirements"]["work_rights_or_visa"]["value"])


class LocationAndPortraitTest(unittest.TestCase):
    def test_home_insights_do_not_repeat_missing_details_already_completed(self):
        artist = {"identity": {"name": "Test", "age": "28", "location": "Leeds, UK"},
                  "preferences": {"contract_preferences": ["Company contracts"]},
                  "intelligence": {"missing_information": ["age or date of birth", "current location", "preferred contract types", "showreel evidence"]}}
        messages = [item["message"] for item in api._cv_insights(artist)]
        self.assertNotIn("Age or date of birth", messages)
        self.assertNotIn("Current location", messages)
        self.assertNotIn("Preferred contract types", messages)
        self.assertIn("Showreel evidence", messages)

    def test_known_city_completes_country_for_old_records_without_source_text(self):
        original = {"location": {"city": {"value": "Prague"}, "country": {"value": "Unknown"}}}
        self.assertEqual(complete_source_facts(original)["location"]["country"]["value"], "Czech Republic")
        self.assertEqual(original["location"]["country"]["value"], "Unknown")

    def test_ambiguous_city_and_explicit_country_are_preserved(self):
        for city, country in [("Birmingham", "Unknown"), ("Prague", "United States")]:
            original = {"location": {"city": {"value": city}, "country": {"value": country}}}
            self.assertEqual(complete_source_facts(original)["location"]["country"]["value"], country)

    def test_photo_padding_is_removed_with_breathing_room(self):
        image = Image.new("RGB", (300, 400), "white")
        ImageDraw.Draw(image).rectangle((0, 100, 239, 399), fill="#666666")
        cleaned = trim_document_margins(image)
        self.assertLess(cleaned.width, 250)
        self.assertLess(cleaned.height, 320)
        self.assertEqual(image.size, (300, 400))

    def test_unpadded_portrait_is_not_cropped(self):
        image = Image.new("RGB", (300, 400), "gray")
        self.assertEqual(trim_document_margins(image).size, image.size)

