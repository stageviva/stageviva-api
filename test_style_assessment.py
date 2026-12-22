import copy
import json
import unittest
from unittest.mock import patch, Mock

import api
import test_cv_upload_safety as cv_tests
from match_engine import match_input_signature
from opportunity_discovery import DiscoveredOpportunity
from opportunity_quality import validate_shape
from style_assessment import ASSESSMENT_SCHEMA
from artist_schema import ARTIST_SCHEMA
from artist_intelligence import analyse_artist
from test_opportunity_overhaul import blank
from storage import StageVivaStorage
from style_assessment import FIELD, normalise_assessment, shadow_comparison, take_assessment


def row(score=75, **changes):
    return {"style": "ballet", "score": score, "confidence": "moderate", "importance": "essential", "reason": "Advanced training and demanding repertoire", "evidence": ["Three years of advanced ballet training"], **changes}


class NumericStyleTest(unittest.TestCase):
    def test_all_integer_scores_are_accepted_not_four_categories(self):
        for score in range(1, 101):
            self.assertEqual(normalise_assessment([row(score)])[0]["score"], score)
        for score in [0, 101, 75.4, "75", True]:
            self.assertIsNone(normalise_assessment([row(score)])[0]["score"])
        self.assertTrue(validate_shape([row(73)], ASSESSMENT_SCHEMA))
        self.assertTrue(validate_shape([row(None)], ASSESSMENT_SCHEMA))
        self.assertFalse(validate_shape([row("73")], ASSESSMENT_SCHEMA))

    def test_missing_or_invented_evidence_stays_unknown(self):
        document = take_assessment({FIELD: [row()]}, "A different school name only")
        self.assertIsNone(document[FIELD][0]["score"])
        document = take_assessment({FIELD: [row(77)]}, "Three years of advanced ballet training")
        self.assertEqual(document[FIELD][0]["score"], 77)

    def test_artist_estimate_uses_existing_two_calls_and_grounded_source(self):
        raw = blank(ARTIST_SCHEMA)
        raw[FIELD] = [row(77, importance="not_applicable")]
        client = Mock()
        client.responses.create.return_value = Mock(output_text=json.dumps(raw))
        with patch("artist_intelligence.extract_cv_text", return_value="Three years of advanced ballet training"), patch("artist_intelligence.reserve_ai_request"):
            result = analyse_artist("synthetic.txt", client)
        self.assertNotIn(FIELD, result)
        self.assertEqual(client.responses.create.call_count, 2)
        for call in client.responses.create.call_args_list:
            self.assertIn("Never assign numerical style scores", call.kwargs["instructions"])

    def test_scores_do_not_change_live_matching_signature(self):
        artist = {"identity": {"name": "Synthetic"}}
        opportunity = {}
        before = match_input_signature(artist, opportunity)
        self.assertEqual(before, match_input_signature({**artist, FIELD: [row(81)]}, {**opportunity, FIELD: [row(79)]}))

    def test_shadow_comparison_keeps_essential_preferred_unknown_and_positive_gaps(self):
        result = shadow_comparison([row(73), row(81, style="contemporary")], [row(78), row(70, style="contemporary", importance="preferred"), row(65, style="jazz")])
        self.assertEqual([item["difference"] for item in result["styles"]], [-5, 11, None])
        self.assertEqual(result["styles"][0]["interpretation"], "stretch")
        self.assertEqual(result["styles"][1]["interpretation"], "meets_estimate")
        self.assertEqual(result["styles"][2]["interpretation"], "insufficient_evidence")
        self.assertNotIn("match_score", result)


class NumericStyleApiTest(unittest.TestCase):
    setUp = cv_tests.CvUploadSafetyTest.setUp

    def prepare(self):
        storage = StageVivaStorage(self.database)
        dna = {"identity": {"name": "Synthetic"}, "training": [{"institution": "Example", "programme": "Advanced ballet"}], FIELD: [row(76)]}
        storage.upsert_artist_for_user(self.user_id, dna)
        item = DiscoveredOpportunity(source_name="Synthetic", source_url="https://example.test", category="dance", title="Company dancer", listing_url="https://example.test/audition")
        opportunity_id = storage.upsert_opportunity(item, {"identity": {"title": {"value": "Company dancer"}}, FIELD: [row(78)]})
        return storage, opportunity_id

    def test_assessments_are_private_and_performer_cannot_inject_a_new_score(self):
        storage, opportunity_id = self.prepare()
        self.assertNotIn(FIELD, storage.get_artist_for_user(self.user_id)["dna"])
        self.assertNotIn(FIELD, storage.get_opportunity_for_admin(opportunity_id)["opportunity"])
        storage.close()
        self.assertNotIn(FIELD, self.client.get("/me/artist-dna", headers=self.headers).text)
        path = f"/admin/style-assessments/artist/{self.user_id}"
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 403)
        self.assertEqual(self.client.put(path, headers=self.headers, json={"styles": [row(99)]}).status_code, 403)
        result = self.client.patch("/me/artist-dna", headers=self.headers, json={"updates": {FIELD: [row(99)], "identity": {"name": "Updated"}}})
        self.assertEqual(result.status_code, 200, result.text)
        storage = StageVivaStorage(self.database)
        self.assertEqual(storage.get_numeric_assessment("artist", self.user_id, storage.get_artist_for_user(self.user_id)["dna"])["styles"][0]["score"], 76)
        storage.close()

    def test_admin_can_correct_compare_and_history_is_retained_without_ai(self):
        storage, opportunity_id = self.prepare()
        storage.update_membership_tier(self.user_id, "admin")
        storage.close()
        path = f"/admin/style-assessments/artist/{self.user_id}"
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"}), patch.object(api, "analyse_artist") as analyse, patch.object(api, "match_artist_to_opportunity") as match:
            response = self.client.put(path, headers=self.headers, json={"styles": [row(79)]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(len(response.json()["history"]), 1)
            corrected = self.client.put(f"/admin/style-assessments/opportunity/{opportunity_id}", headers=self.headers, json={"styles": [row(78)]})
            self.assertEqual(corrected.status_code, 200)
            comparison = self.client.post("/admin/style-assessments/compare", headers=self.headers, json={"user_id": self.user_id, "opportunity_id": opportunity_id})
            self.assertEqual(comparison.status_code, 200, comparison.text)
            self.assertEqual(comparison.json()["styles"][0]["difference"], 1)
            analyse.assert_not_called(); match.assert_not_called()
            invalid = self.client.put(path, headers=self.headers, json={"styles": [row(101)]})
            self.assertEqual(invalid.status_code, 422)

    def test_material_edits_mark_scores_outdated_and_manual_corrections_survive_same_source_ai(self):
        storage, _ = self.prepare()
        dna = storage.get_artist_for_user(self.user_id)["dna"]
        storage.save_numeric_assessment("artist", self.user_id, [row(79)], dna, actor="admin")
        storage.save_numeric_assessment("artist", self.user_id, [row(72)], dna)
        self.assertEqual(storage.get_numeric_assessment("artist", self.user_id, dna)["styles"][0]["score"], 79)
        changed = copy.deepcopy(dna); changed["training"][0]["programme"] = "Different course"
        storage.upsert_artist_for_user(self.user_id, changed)
        self.assertEqual(storage.get_numeric_assessment("artist", self.user_id, changed)["status"], "outdated")
        storage.delete_user_account(self.user_id)
        self.assertIsNone(storage.connection.execute("SELECT 1 FROM numeric_style_assessments WHERE kind='artist' AND entity_id=?", (self.user_id,)).fetchone())
        storage.close()
