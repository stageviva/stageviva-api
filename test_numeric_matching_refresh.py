"""Local integration checks for rollout wiring; no AI or real user records."""
import copy
import tempfile
import unittest
from unittest.mock import patch

import api
from storage import StageVivaStorage
from opportunity_discovery import DiscoveredOpportunity
from test_career_workspace_v2 import document


class NumericMatchingRefreshTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = StageVivaStorage(self.temp.name + "/test.db")
        self.addCleanup(self.store.close)
        self.user, self.artist = self.add_artist(0)
        self.enable()
        self.ai = patch.object(api, "match_artist_to_opportunity", side_effect=AssertionError("Paid comparison attempted"))
        self.ai_mock = self.ai.start()
        self.addCleanup(self.ai.stop)

    def enable(self):
        for key in ("career-numeric-matching", "career-v2-matching"):
            self.store.connection.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES (?, 'true')", (key,))
        self.store.connection.commit()

    def add_artist(self, number):
        user = self.store.create_user(f"fictional-{number}@example.org", "unused", f"Performer {number}")
        artist = self.store.upsert_artist_for_user(user["id"], {"identity": {"name": f"Performer {number}"}, "career": {}, "disciplines": []})
        return user, artist

    def add_opportunity(self, number, expired=False):
        value = document()
        if expired:
            value["dates"]["application_deadline"]["value"] = "2000-01-01"
        identifier = self.store.upsert_opportunity(DiscoveredOpportunity(
            f"Company {number}", f"https://company.example/{number}", "Test", "https://company.example/", "ballet"
        ), value)
        return identifier, value

    @staticmethod
    def result():
        return {"overall": {"match_score": 85, "recommendation": "strong_match"}, "eligibility": {"status": "eligible"}}

    def test_full_catalogue_ignores_legacy_twenty_limit_and_expired(self):
        current = {self.add_opportunity(i)[0] for i in range(25)}
        self.add_opportunity(99, expired=True)
        with patch.object(self.store, "career_match", return_value=self.result()) as calculate:
            outcome = api._match_artist_against_catalogue(self.artist, {}, self.store)
        self.assertEqual(outcome["matched_opportunities"], 25)
        self.assertEqual({call.args[1] for call in calculate.call_args_list}, current)
        self.ai_mock.assert_not_called()

    def test_new_opportunity_reaches_all_artists_even_with_worker_ai_budget(self):
        for i in range(1, 25):
            self.add_artist(i)
        identifier, value = self.add_opportunity(1)
        with patch.object(self.store, "career_match", return_value=self.result()) as calculate:
            outcome = api._match_opportunity_against_registered_artists(identifier, value, self.store, max_new_matches=1)
        self.assertEqual(outcome["matched_artists"], 25)
        self.assertEqual(calculate.call_count, 25)
        self.assertFalse(outcome["remaining"])
        self.ai_mock.assert_not_called()

    def test_profile_edit_generates_matches_not_previously_cached(self):
        identifiers = {self.add_opportunity(i)[0] for i in range(3)}
        self.assertEqual(self.store.list_cached_matches_for_artist(self.artist), [])
        profile = copy.deepcopy(self.store.get_artist_for_user(self.user["id"])["dna"])
        profile["identity"]["height_cm"] = 180
        with patch.object(self.store, "career_match", return_value=self.result()):
            outcome = api._store_artist_and_refresh_cached_guards(self.user["id"], profile, self.store)
            import numeric_matching_jobs
            self.assertTrue(outcome["queued_rematch"])
            self.assertEqual(self.store.list_cached_matches_for_artist(self.artist), [])
            self.assertTrue(numeric_matching_jobs.process_one(self.store, lambda identifier, dna, store: api._match_artist_against_catalogue(identifier, dna, store, numeric_only=True)))
        self.assertEqual({key for key, _, _ in self.store.list_cached_matches_for_artist(self.artist)}, identifiers)
        self.ai_mock.assert_not_called()

    def test_unavailable_numeric_result_never_uses_ai_or_old_cached_percentage(self):
        identifier, value = self.add_opportunity(1)
        with patch.object(self.store, "career_match", return_value=None), patch.object(self.store, "cached_match") as cached:
            a = api._match_artist_against_catalogue(self.artist, {}, self.store, reuse_existing=True)
            o = api._match_opportunity_against_registered_artists(identifier, value, self.store)
        self.assertEqual(a["matched_opportunities"], 0)
        self.assertEqual(o["matched_artists"], 0)
        cached.assert_not_called()
        self.ai_mock.assert_not_called()

    def test_both_switches_are_required(self):
        self.store.connection.execute("DELETE FROM app_settings WHERE key='career-numeric-matching'")
        self.assertFalse(api._career_v2_matching_enabled(self.store))
        self.enable()
        self.assertTrue(api._career_v2_matching_enabled(self.store))

    def test_expired_opportunity_never_rematches_any_artist(self):
        identifier, value = self.add_opportunity(1, expired=True)
        with patch.object(self.store, "career_match") as calculate:
            result = api._match_opportunity_against_registered_artists(identifier, value, self.store)
        self.assertEqual(result["matched_artists"], 0)
        calculate.assert_not_called()
        self.ai_mock.assert_not_called()

    def test_one_comparison_batch_reuses_artist_and_institution_snapshot(self):
        first, _ = self.add_opportunity(1)
        second, _ = self.add_opportunity(2)
        context = {}
        with patch.object(self.store, "list_scoring_institutions", wraps=self.store.list_scoring_institutions) as institutions, patch.object(self.store, "get_evidence_assessment", wraps=self.store.get_evidence_assessment) as assess:
            self.assertIsNotNone(self.store.career_match(self.user["id"], first, context=context))
            self.assertIsNotNone(self.store.career_match(self.user["id"], second, context=context))
        institutions.assert_called_once()
        self.assertEqual(sum(call.args[0] == "artist" for call in assess.call_args_list), 1)
        self.assertEqual(sum(call.args[0] == "opportunity" for call in assess.call_args_list), 2)

    def test_scheduled_discovery_also_uses_only_numeric_matching(self):
        from stageviva_pipeline import run_pipeline
        from source_registry import Source
        source = Source("Test", "https://company.example/", "ballet")
        value = document()
        value.pop("stageviva_review", None)
        for numerical in (None, self.result()):
            item = DiscoveredOpportunity("Company dancers", f"https://company.example/new-{numerical is None}", source.name, source.url, source.category)
            with patch.object(self.store, "career_match", return_value=numerical) as calculate, patch.object(self.store, "duplicate_of", return_value=None):
                outcome = run_pipeline(source, None, self.store, discover=lambda _: [item], analyse=lambda *_: value, match=self.ai_mock)
            self.assertFalse(outcome.failures)
            self.assertEqual(outcome.stored_matches, int(numerical is not None))
            calculate.assert_called_once()
        self.ai_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
