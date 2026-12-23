"""Moderation applies to old matches, new accounts and structured imports."""
import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import api
import test_api as base
from opportunity_imports import ImportQueue
from opportunity_discovery import DiscoveredOpportunity
from test_opportunity_imports import ready


class ModerationVisibilityTest(unittest.TestCase):
    setUp = base.ApiTest.setUp
    tearDown = base.ApiTest.tearDown
    register = base.ApiTest.register
    seed_tracker_opportunity = base.ApiTest.seed_tracker_opportunity

    def account(self, email):
        token = self.register(email, "Fictional test dancer")
        headers = {"Authorization": f"Bearer {token}"}
        return headers, self.client.get("/me", headers=headers).json()["id"]

    def test_binned_opportunity_never_returns_to_existing_or_new_account_even_with_stale_match(self):
        headers, uid = self.account("moderation-owner@example.com")
        oid = self.seed_tracker_opportunity(uid)
        self.assertEqual(len(self.client.get("/matches", headers=headers).json()), 1)
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "moderation-owner@example.com"}):
            self.assertEqual(self.client.delete(f"/admin/opportunities/{oid}", headers=headers).status_code, 200)
        other_headers, other_uid = self.account("moderation-new@example.com")
        store = api.StageVivaStorage(api.DATABASE_PATH)
        try:
            aid = store.upsert_artist_for_user(other_uid, {"identity": {"name": "New dancer"}})
            store.upsert_match(aid, oid, {"overall": {"match_score": 95}})
            # A stale worker's visibility flag cannot override the tombstone.
            store.connection.execute("UPDATE opportunities SET visible=1,hidden_reason=NULL WHERE id=?", (oid,)); store.connection.commit()
            self.assertEqual(store.list_opportunity_dnas(), [])
            self.assertEqual(store.list_cached_matches_for_artist(aid), [])
        finally:
            store.close()
        for account_headers in (headers, other_headers):
            for path in ("/matches", "/opportunities"):
                self.assertEqual(self.client.get(path, headers=account_headers).json(), [])
            self.assertEqual(self.client.get(f"/opportunities/{oid}", headers=account_headers).status_code, 404)

    def test_all_structured_academy_variants_are_excluded_despite_valid_ai_review(self):
        headers, uid = self.account("academy-visibility@example.com")
        oid = self.seed_tracker_opportunity(uid)
        store = api.StageVivaStorage(api.DATABASE_PATH)
        try:
            doc = store.get_opportunity_for_admin(oid)["opportunity"]
            doc["identity"].update(title={"value": "Princess Grace Academy - Stage audition ete"},
                opportunity_type={"value": "Contract"}, description={"value": "An academy summer training course. Apply for admission."})
            doc["contract_and_compensation"] = {"contract_type": {"value": "Contract"}}
            doc["stageviva_review"] = {"decision": "VALID_DANCER_OPPORTUNITY"}
            store.connection.execute("UPDATE opportunities SET opportunity_json=? WHERE id=?", (json.dumps(doc), oid)); store.connection.commit()
            self.assertEqual(api._hide_school_opportunities(store), 1)
            self.assertEqual(store.get_opportunity_for_admin(oid)["hidden_reason"], "school_or_training")
        finally:
            store.close()
        self.assertEqual(self.client.get("/matches", headers=headers).json(), [])
        self.assertEqual(self.client.get(f"/opportunities/{oid}", headers=headers).status_code, 404)

    def test_identified_repost_stays_binned_but_distinct_job_id_is_not_blocked(self):
        store = api.StageVivaStorage(api.DATABASE_PATH)
        try:
            ImportQueue(store, api.UPLOADS_DIR / "imports")
            doc = ready(); doc["application"] = {"application_url": {"value": "https://company.example/auditions?job=123&utm_source=first"}}
            first = DiscoveredOpportunity("Cruise production dancers", "https://board-one.example/jobs/123", "Board one", "https://board-one.example", "dance")
            oid = store.upsert_opportunity(first, doc)
            store.bin_opportunity(oid)
            other = copy.deepcopy(doc)
            other["application"]["application_url"]["value"] = "https://company.example/auditions?utm_source=second&job=123"
            second = DiscoveredOpportunity("Cruise production dancers", "https://board-two.example/jobs/456", "Board two", "https://board-two.example", "dance")
            self.assertEqual(store.upsert_opportunity(second, other), oid)
            self.assertFalse(store.get_opportunity_for_admin(oid)["visible"])
            self.assertIsNone(store.opportunity_by_listing_url(second.listing_url))
            other["application"]["application_url"]["value"] = "https://company.example/auditions?job=999"
            self.assertNotEqual(store.upsert_opportunity(second, other), oid)
        finally:
            store.close()
