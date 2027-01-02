import copy
import unittest
from unittest.mock import patch
from matching_readiness import inspect


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.item = {"id": "one", "title": "Test", "opportunity": {}}
        self.a = {"version": "career-dna-v1", "status": "current", "facts": {}, "styles": [{"style": "classical_ballet", "score": 70, "primary": True}]}
        self.record = {"live": True, "bucket": "complete", "missing_essentials": [], "invalid_reason": None}

    def check(self, item=None, a=None):
        with patch("matching_readiness.workspace_record", return_value=self.record):
            return inspect(item or self.item, a or self.a)

    def test_grounded_current_live_record_is_technically_ready_without_mutation(self):
        before = copy.deepcopy((self.item, self.a))
        self.assertTrue(self.check()["ready"])
        self.assertEqual(before, (self.item, self.a))

    def test_stale_or_unscored_secondary_blocks_a_percentage(self):
        self.assertFalse(self.check(a={**self.a, "status": "outdated"})["ready"])
        self.a["styles"].append({"style": "jazz", "score": None, "primary": False})
        self.assertIn("Missing valid level: jazz (all)", self.check()["blockers"])

    def test_inactive_expired_or_hidden_cannot_join_live_matching(self):
        self.record.update(live=False, invalid_reason="Expired or cancelled")
        self.assertEqual(self.check()["blockers"], ["Expired or cancelled", "Not live"])
        self.assertFalse(self.check(item={**self.item, "hidden_reason": "review"})["ready"])

    def test_three_primaries_need_explicit_equal_priority_evidence(self):
        self.a["styles"] += [{"style": s, "score": 60, "primary": True} for s in ("jazz", "singing")]
        self.assertFalse(self.check()["ready"])
        self.a["facts"]["equal_primary_disciplines"] = True
        self.assertTrue(self.check()["ready"])

    def test_bad_rule_blocks_but_missing_artist_answer_is_not_an_opportunity_error(self):
        self.a["facts"]["conditions"] = [{"name": "Height", "importance": "mandatory", "operator": "minimum", "values": ["170"], "evidence": ["170 cm minimum"]}]
        self.assertTrue(self.check()["ready"])
        self.a["facts"]["conditions"][0]["values"] = ["bad"]
        self.assertFalse(self.check()["ready"])


if __name__ == "__main__":
    unittest.main()
