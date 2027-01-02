"""Durable numerical work uses temporary data and never executes a model."""
import tempfile
import time
import unittest
from unittest.mock import Mock
from storage import StageVivaStorage
import numeric_matching_jobs as jobs


class NumericJobsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = StageVivaStorage(self.temp.name + "/test.db")
        self.addCleanup(self.store.close)
        self.user = self.store.create_user("fictional@example.com", "unused", "Fictional")
        self.store.upsert_artist_for_user(self.user["id"], {"identity": {"name": "Fictional"}, "career": {}})
        for key in ("career-numeric-matching", "career-v2-matching"):
            self.store.connection.execute("INSERT INTO app_settings(key,value) VALUES (?, 'true')", (key,))
        self.store.connection.commit()

    def test_disabled_rollout_never_runs_pending_work_or_legacy_matching(self):
        jobs.enqueue(self.store, self.user["id"])
        self.store.connection.execute("DELETE FROM app_settings WHERE key='career-v2-matching'")
        self.store.connection.commit()
        matcher = Mock()
        self.assertFalse(jobs.process_one(self.store, matcher))
        matcher.assert_not_called()
        self.assertEqual(jobs.status(self.store), {"queued": 1})

    def test_profile_saved_after_enqueue_is_the_one_matched(self):
        jobs.enqueue(self.store, self.user["id"])
        self.store.upsert_artist_for_user(self.user["id"], {"identity": {"name": "Latest profile"}, "career": {}})
        matcher = Mock(return_value={"matched_opportunities": 5})
        self.assertTrue(jobs.process_one(self.store, matcher))
        self.assertEqual(matcher.call_args.args[1]["identity"]["name"], "Latest profile")
        self.assertEqual(jobs.status(self.store), {"complete": 1})

    def test_interrupted_lease_resumes_without_reanalysing_cv(self):
        jobs.enqueue(self.store, self.user["id"])
        self.store.connection.execute("UPDATE numeric_match_refresh_jobs SET status='running',lease_until=?", (time.time()-1,))
        self.store.connection.commit()
        self.assertTrue(jobs.process_one(self.store, Mock(return_value={})))
        self.assertEqual(jobs.status(self.store), {"complete": 1})

    def test_edit_during_matching_keeps_new_generation_pending(self):
        jobs.enqueue(self.store, self.user["id"])
        def matcher(*_):
            jobs.enqueue(self.store, self.user["id"])
            return {}
        jobs.process_one(self.store, matcher)
        self.assertEqual(jobs.status(self.store), {"queued": 1})

    def test_failures_are_bounded_and_can_be_explicitly_requeued(self):
        jobs.enqueue(self.store, self.user["id"])
        matcher = Mock(side_effect=RuntimeError("Fictional interruption"))
        for _ in range(3):
            self.store.connection.execute("UPDATE numeric_match_refresh_jobs SET not_before=0")
            self.store.connection.commit()
            self.assertTrue(jobs.process_one(self.store, matcher))
        self.assertEqual(jobs.status(self.store), {"failed": 1})
        self.assertFalse(jobs.process_one(self.store, matcher))
        jobs.enqueue(self.store, self.user["id"])
        self.assertTrue(jobs.process_one(self.store, Mock(return_value={})))
        self.assertEqual(jobs.status(self.store), {"complete": 1})


if __name__ == "__main__":
    unittest.main()
