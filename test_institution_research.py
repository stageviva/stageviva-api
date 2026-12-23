"""Offline public-source fixtures; no real search, AI calls, or production DB."""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import institution_research as research
from ai_safety import AIRequestsDisabledError
from storage import StageVivaStorage
from test_evidence_scoring import facts, event

OFFICIAL = "https://fictional-school.org/curriculum"
INDEPENDENT = "https://dance-review.org/fictional-school"
QUOTE = "The full-time classical ballet programme prepares graduates for professional company contracts."
OTHER = "Independent review documents the school's sustained national contribution to classical ballet training."


def rating(style="classical_ballet", tier="B", **changes):
    return {"style": style, "tier": tier, "confidence": "moderate", "reason": "Style-specific curriculum and independently documented professional outcomes",
            "evidence": [{"url": OFFICIAL, "quote": QUOTE, "kind": "official"}, {"url": INDEPENDENT, "quote": OTHER, "kind": "independent"}], **changes}


def client_for(rows, *, searched=True, allowed=None):
    raw = {"identity": "confirmed", "canonical_name": "Fictional School", "ratings": rows}
    sources = [{"url": url} for url in (allowed if allowed is not None else [OFFICIAL, INDEPENDENT])]
    output = [{"type": "web_search_call", "status": "completed", "action": {"sources": sources}}] if searched else []
    response = SimpleNamespace(status="completed", output_text=json.dumps(raw), model_dump=lambda: {"output": output})
    client = Mock(); client.responses.create.return_value = response
    return client


def fetch(url, headers, timeout):
    return f"<main>Fictional School. {QUOTE if url == OFFICIAL else OTHER}</main>", url


class ResearchGroundingTest(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(research, "reserve_ai_request")
        self.reserve = patcher.start(); self.addCleanup(patcher.stop)

    def test_auto_ratings_are_per_style_and_require_actual_verified_web_evidence(self):
        client = client_for([rating(), rating("contemporary", "A", evidence=[])])
        rows = research.research_institution("Fictional School", ["ballet", "contemporary"], client=client, fetcher=fetch)
        self.assertEqual([r["tier"] for r in rows], ["B", "Unreviewed"])
        self.assertEqual(len(rows[0]["sources"]), 2)
        request = client.responses.create.call_args.kwargs
        self.assertEqual(json.loads(request["input"]), {"institution": "Fictional School", "styles": ["classical_ballet", "contemporary"]})
        self.assertEqual(request["tool_choice"], "required")
        self.assertEqual(request["max_tool_calls"], 2)
        self.assertEqual(self.reserve.call_args.kwargs["operation_limit"], 100)

    def test_no_search_or_fabricated_quote_or_unsupported_url_does_not_assign_a_tier(self):
        for kwargs, row in (({"searched": False}, rating()), ({}, rating(evidence=[{"url": OFFICIAL, "quote": "An invented ranking that is not present on the source page", "kind": "official"}])), ({"allowed": []}, rating())):
            with self.subTest(kwargs=kwargs):
                result = research.research_institution("Fictional School", ["ballet"], client=client_for([row], **kwargs), fetcher=fetch)
                self.assertEqual(result[0]["tier"], "Unreviewed")

    def test_a_and_b_require_independent_corroboration_but_c_can_use_official_evidence(self):
        for tier, expected in (("A", "Unreviewed"), ("B", "Unreviewed"), ("C", "C")):
            one = rating(tier=tier, evidence=[{"url": OFFICIAL, "quote": QUOTE, "kind": "official"}])
            self.assertEqual(research.research_institution("Fictional School", ["ballet"], client=client_for([one]), fetcher=fetch)[0]["tier"], expected)

    def test_ambiguous_identity_and_unreadable_pages_stay_uncertain(self):
        client = client_for([rating()]); data = json.loads(client.responses.create.return_value.output_text)
        data["identity"] = "ambiguous"; client.responses.create.return_value.output_text = json.dumps(data)
        self.assertEqual(research.research_institution("Central School", ["ballet"], client=client, fetcher=fetch)[0]["tier"], "Unreviewed")
        failed_fetch = Mock(side_effect=research.PublicSourceError("Source unavailable"))
        self.assertEqual(research.research_institution("Fictional School", ["ballet"], client=client_for([rating()]), fetcher=failed_fetch)[0]["tier"], "Unreviewed")

    def test_bad_model_output_or_provider_failure_does_not_return_unverified_numbers(self):
        client = client_for([rating()]); client.responses.create.return_value.status = "incomplete"
        with self.assertRaises(ValueError):
            research.research_institution("Fictional School", ["ballet"], client=client, fetcher=fetch)

    def test_subdomains_of_the_same_school_are_not_independent_corroboration(self):
        self.assertEqual(research.source_domain("https://news.fictional-school.org/review"), research.source_domain(OFFICIAL))
        self.assertNotEqual(research.source_domain("https://school-one.co.uk"), research.source_domain("https://school-two.co.uk"))

    def test_private_or_uncited_urls_are_not_fetched(self):
        fake_fetch = Mock()
        row = rating(tier="C", evidence=[{"url": "http://127.0.0.1/secrets", "quote": QUOTE, "kind": "official"}])
        result = research.research_institution("Fictional School", ["ballet"], client=client_for([row], allowed=["http://127.0.0.1/secrets"]), fetcher=fake_fetch)
        fake_fetch.assert_not_called()
        self.assertEqual(result[0]["tier"], "Unreviewed")

    def test_instructions_in_scripts_or_navigation_do_not_count_as_visible_evidence(self):
        self.assertNotIn(QUOTE, research.visible_text(f"<script>{QUOTE}</script><nav>{QUOTE}</nav><main>Actual curriculum</main>"))
        self.assertIn("Actual curriculum", research.visible_text("<header>Menu</header><main>Actual curriculum</main>"))


class ResearchQueueTest(unittest.TestCase):
    def setUp(self):
        allowance = patch.object(research, "background_allowance_available", return_value=True)
        allowance.start(); self.addCleanup(allowance.stop)
        usage = patch.object(research, "ai_usage_summary", return_value={"available": True, "remaining": 500, "operations": {}})
        usage.start(); self.addCleanup(usage.stop)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "fixture.db"
        self.store = StageVivaStorage(self.path); self.addCleanup(self.store.close)

    def queue(self, name="Fictional School", style="ballet"):
        self.store.enqueue_institution_research(name, style); self.store.connection.commit()

    def result(self, style="classical_ballet", tier="B"):
        return {"style": style, "tier": tier, "origin": "ai", "confidence": "moderate", "sources": [{"url": OFFICIAL, "quote": QUOTE}], "reason": "Verified source-backed estimate"}

    def test_facts_enqueue_unknown_institutions_automatically_without_approval(self):
        self.store.save_scoring_facts("artist", "fictional-user", facts([event("contemporary")]), {})
        self.store.connection.commit()
        jobs = self.store.institution_research_jobs()
        self.assertEqual([(j["name"], j["style"]) for j in jobs], [("Royal Ballet School", "contemporary")])
        self.assertFalse(self.store.enqueue_institution_research("Royal Ballet School", "ballet"))
        self.assertEqual(self.store.connection.execute("SELECT MAX(priority) FROM scoring_institution_research").fetchone()[0], 2)

    def test_duplicate_names_and_known_aliases_reuse_the_same_job(self):
        self.queue(); self.queue(name="Fictional School")
        self.assertEqual(len(self.store.institution_research_jobs()), 1)
        self.store.save_scoring_institution("Fictional School", ["Fictional Academy"], {}, "owner")
        self.queue(name="Fictional Academy")
        self.assertEqual(len(self.store.institution_research_jobs()), 1)

    def test_claim_is_global_single_flight_and_groups_styles(self):
        self.queue(); self.queue(style="contemporary")
        job = self.store.claim_institution_research()
        self.assertEqual(len(job["styles"]), 2)
        other = StageVivaStorage(self.path)
        try:
            self.assertIsNone(other.claim_institution_research())
        finally:
            other.close()

    def test_new_cv_or_opportunity_overtakes_older_queued_research(self):
        self.queue(name="Older catalogue company")
        self.store.enqueue_institution_research("New CV college", "ballet", priority=2)
        self.store.enqueue_institution_research("New CV college", "contemporary", priority=2)
        self.store.connection.commit()
        job = self.store.claim_institution_research()
        self.assertEqual(job["name"], "New CV college")
        self.assertEqual(len(job["styles"]), 2)

    def test_first_twenty_used_slots_protect_remaining_capacity_from_old_work(self):
        self.queue(name="Older company")
        fake = Mock(return_value=[self.result()])
        usage = {"available": True, "remaining": 400, "operations": {"institution_research": 20}}
        with patch.object(research, "ai_usage_summary", return_value=usage), patch.object(research, "require_ai_requests_enabled"):
            self.assertFalse(research.process_next_research(self.path, researcher=fake))
            fake.assert_not_called()
            self.store.enqueue_institution_research("New audition company", "ballet", priority=2)
            self.store.connection.commit()
            self.assertTrue(research.process_next_research(self.path, researcher=fake))
        fake.assert_called_once_with("New audition company", ["classical_ballet"])
        self.assertEqual(next(j for j in self.store.institution_research_jobs() if j["name"] == "Older company")["status"], "queued")

    def test_final_global_allowance_is_available_for_new_records_only(self):
        self.queue(name="Older company")
        fake = Mock(return_value=[self.result()])
        usage = {"available": True, "remaining": 30, "operations": {"institution_research": 3}}
        with patch.object(research, "ai_usage_summary", return_value=usage), patch.object(research, "require_ai_requests_enabled"):
            self.assertFalse(research.process_next_research(self.path, researcher=fake))
            self.store.enqueue_institution_research("New CV company", "ballet", priority=2)
            self.store.connection.commit()
            self.assertTrue(research.process_next_research(self.path, researcher=fake))
        fake.assert_called_once_with("New CV company", ["classical_ballet"])

    def test_higher_quota_recovers_budget_pauses_without_resetting_failures_or_usage(self):
        self.store.enqueue_institution_research("Current college", "ballet", priority=2)
        tomorrow = (datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        self.store.connection.execute("UPDATE scoring_institution_research SET status='paused',not_before=?,error='Waiting for the AI allowance to reset'", (tomorrow,))
        self.queue(name="Unavailable website")
        self.store.connection.execute("UPDATE scoring_institution_research SET status='failed',not_before=?,error='Source failure' WHERE name='Unavailable website'", (tomorrow,))
        self.store.connection.commit()
        with patch.object(research, "require_ai_requests_enabled"):
            self.assertTrue(research.process_next_research(self.path, researcher=Mock(return_value=[self.result()])))
        jobs = {j["name"]: j for j in self.store.institution_research_jobs()}
        self.assertEqual(jobs["Current college"]["status"], "complete")
        self.assertEqual(jobs["Unavailable website"]["status"], "failed")
        self.assertEqual(jobs["Unavailable website"]["not_before"], tomorrow)

    def test_exhausted_total_quota_never_claims_an_urgent_job(self):
        self.store.enqueue_institution_research("New CV college", "ballet", priority=2)
        self.store.connection.commit()
        fake = Mock()
        with patch.object(research, "background_allowance_available", return_value=False):
            self.assertFalse(research.process_next_research(self.path, researcher=fake))
        fake.assert_not_called()
        self.assertEqual(self.store.institution_research_jobs()[0]["attempts"], 0)

    def test_restart_recovers_expired_leases_and_rejects_stale_results(self):
        self.queue(); old = self.store.claim_institution_research()
        self.store.connection.execute("UPDATE scoring_institution_research SET lease_until='2000-01-01'"); self.store.connection.commit()
        new = self.store.claim_institution_research()
        self.assertNotEqual(old["token"], new["token"])
        self.store.finish_institution_research(old, [self.result(tier="A")])
        self.assertEqual(len(self.store.list_scoring_institutions()), 1)
        self.store.finish_institution_research(new, [self.result()])
        self.assertEqual(self.store.list_scoring_institutions()[0]["tiers"]["classical_ballet"], "B")

    def test_automatic_rating_applies_immediately_and_owner_correction_wins(self):
        self.queue(); job = self.store.claim_institution_research()
        self.store.finish_institution_research(job, [self.result()])
        item = next(i for i in self.store.list_scoring_institutions() if i["name"] == "Fictional School")
        self.assertEqual(item["tiers"], {"classical_ballet": "B"})
        self.assertEqual(item["style_metadata"]["classical_ballet"]["origin"], "ai")
        self.store.save_scoring_institution("Fictional School", [], {"classical_ballet": "C"}, "owner")
        self.store.finish_institution_research(job, [self.result(tier="A")])
        item = next(i for i in self.store.list_scoring_institutions() if i["name"] == "Fictional School")
        self.assertEqual(item["tiers"]["classical_ballet"], "C")
        self.assertTrue(item["style_metadata"]["classical_ballet"]["locked"])

    def test_owner_edit_during_research_cannot_be_overwritten(self):
        self.queue(); job = self.store.claim_institution_research()
        self.store.save_scoring_institution("Fictional School", [], {"classical_ballet": "C"}, "owner")
        self.store.finish_institution_research(job, [self.result(tier="A")])
        item = next(i for i in self.store.list_scoring_institutions() if i["name"] == "Fictional School")
        self.assertEqual(item["tiers"]["classical_ballet"], "C")

    def test_owner_correction_preserves_another_style_added_in_background(self):
        self.queue(); self.queue(style="contemporary"); job = self.store.claim_institution_research()
        self.store.finish_institution_research(job, [self.result(), self.result("contemporary", "C")])
        self.store.save_scoring_institution("Fictional School", [], {"classical_ballet": "A"}, "owner")
        item = next(i for i in self.store.list_scoring_institutions() if i["name"] == "Fictional School")
        self.assertEqual(item["tiers"], {"classical_ballet": "A", "contemporary": "C"})
        self.assertEqual(item["style_metadata"]["contemporary"]["origin"], "ai")

    def test_uncertain_result_is_cached_with_a_future_recheck_not_repeated_every_poll(self):
        self.queue(); job = self.store.claim_institution_research()
        self.store.finish_institution_research(job, [self.result(tier="Unreviewed")])
        self.assertEqual(self.store.institution_research_jobs()[0]["status"], "uncertain")
        self.assertIsNone(self.store.claim_institution_research())

    def test_worker_closes_connections_and_uses_only_institution_names_and_styles(self):
        self.queue()
        fake = Mock(return_value=[self.result()])
        with patch.object(research, "require_ai_requests_enabled"):
            self.assertTrue(research.process_next_research(self.path, researcher=fake))
        fake.assert_called_once_with("Fictional School", ["classical_ballet"])
        self.assertEqual(self.store.institution_research_jobs()[0]["status"], "complete")

    def test_budget_pause_and_failure_have_bounded_automatic_retries(self):
        for error, state in ((AIRequestsDisabledError("allowance reached"), "paused"), (RuntimeError("provider failure with sensitive detail"), "failed")):
            self.queue(name=state)
            with patch.object(research, "require_ai_requests_enabled"):
                research.process_next_research(self.path, researcher=Mock(side_effect=error))
            job = next(j for j in self.store.institution_research_jobs() if j["name"] == state)
            self.assertEqual(job["status"], state)
            self.assertNotIn("sensitive", job["error"])
            self.assertGreater(datetime.fromisoformat(job["not_before"]), datetime.now(timezone.utc))
            # Isolate each provider outcome: restored allowance now legitimately
            # makes a quota-paused fixture eligible before the next case.
            self.store.connection.execute("DELETE FROM scoring_institution_research WHERE name=?", (state,))
            self.store.connection.commit()

    def test_disallowed_model_never_claims_or_spends_on_research(self):
        self.queue()
        fake = Mock()
        with patch.object(research, "require_ai_requests_enabled", side_effect=AIRequestsDisabledError("not allowed")):
            self.assertFalse(research.process_next_research(self.path, researcher=fake))
        fake.assert_not_called()
        self.assertEqual(self.store.institution_research_jobs()[0]["status"], "queued")

    def test_company_and_school_styles_are_queued_from_saved_facts(self):
        f = facts(company="Fictional Company", requirements=[{"style": "ballet"}, {"style": "contemporary"}])
        self.store.save_scoring_facts("opportunity", "fictional-opportunity", f, {})
        self.store.connection.commit()
        self.assertEqual({j["style"] for j in self.store.institution_research_jobs()}, {"classical_ballet", "contemporary"})
        self.assertEqual(self.store.connection.execute("SELECT MIN(priority) FROM scoring_institution_research").fetchone()[0], 2)


class ResearchAccessTest(unittest.TestCase):
    from test_cv_upload_safety import CvUploadSafetyTest
    setUp = CvUploadSafetyTest.setUp

    def test_research_status_is_founder_only(self):
        import api
        for tier in ("free", "pro", "admin"):
            store = StageVivaStorage(self.database); store.update_membership_tier(self.user_id, tier); store.close()
            self.assertEqual(self.client.get("/admin/scoring-institutions/research", headers=self.headers).status_code, 403)
        with patch.dict(api.os.environ, {"STAGEVIVA_ADMIN_EMAILS": "synthetic-cv@example.com"}):
            response = self.client.get("/admin/scoring-institutions/research", headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertIn("model_ready", response.json())
            self.assertEqual(response.json()["daily_limit"], 100)
            self.assertEqual(response.json()["reserved_for_new_records"], 80)
            self.assertEqual(response.json()["jobs"], [])

    def test_health_reports_effective_limits_without_private_usage(self):
        import api
        with patch.dict(api.os.environ, {"STAGEVIVA_AI_DAILY_REQUEST_LIMIT": "500", "STAGEVIVA_INSTITUTION_RESEARCH_DAILY_LIMIT": "100"}):
            body = self.client.get("/health").json()
        self.assertEqual(body["institution_research"], {"daily_limit": 100, "background_daily_ceiling": 20, "reserved_for_new_records": 80})
        self.assertEqual(body["daily_ai_request_limit"], 500)
        self.assertNotIn("operations", body)
