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


def cited_response(passages):
    text, annotations = "", []
    for url, summary in passages:
        if text:
            text += "\n\n"
        text += summary + " "
        start = len(text)
        text += "[source]"
        annotations.append({"type": "url_citation", "url": url, "start_index": start, "end_index": len(text)})
    data = {"output": [
        {"type": "web_search_call", "status": "completed", "action": {"sources": [{"url": url} for url, _ in passages]}},
        {"type": "message", "content": [{"type": "output_text", "text": text, "annotations": annotations}]}]}
    return SimpleNamespace(id="test-response", status="completed", output_text=text, model_dump=lambda: data)


class ResearchGroundingTest(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(research, "reserve_ai_request")
        self.reserve = patcher.start(); self.addCleanup(patcher.stop)

    def test_equivalent_degree_wording_preserves_programme_and_campus_boundaries(self):
        quote = "The Bachelor of Fine Arts in Dance offers full-time classical ballet training."
        row = rating(tier="C", context_confirmed=True, training_depth="specialist", evidence=[{"url": OFFICIAL, "quote": quote, "kind": "official"}])
        raw = {"identity": "confirmed", "ratings": [row]}
        pages = {OFFICIAL: {"url": OFFICIAL, "text": quote}}
        for programme, expected in (("Bachelor of Fine Arts (BFA) in Dance", True), ("B.F.A. Dance", True), ("BA Dance", False), ("MFA Dance", False)):
            result = research.validate_ratings("School [programme: " + programme + "]", ["classical_ballet"], raw, pages)[0]
            self.assertEqual(result["context_confirmed"], expected, programme)
        self.assertFalse(research.validate_ratings("School [programme: BFA Dance; campus: London]", ["classical_ballet"], raw, pages)[0]["context_confirmed"])
        self.assertNotEqual(research.qualification_terms("Level 6 Diploma"), research.qualification_terms("Level 7 Diploma"))

    def test_unreadable_primary_sources_use_one_bounded_alternative_search(self):
        from source_references import registry
        alternate_url = "https://awarding-body.org/school-catalogue"
        quote = "Fictional School's Bachelor of Fine Arts in Dance provides full-time classical ballet training."
        first = client_for([rating()]).responses.create.return_value
        second = cited_response([(alternate_url, quote)])
        alternate_row = rating(tier="C", context_confirmed=True, training_depth="specialist", primary_styles=["classical_ballet"], evidence=[{"url": alternate_url, "quote": next(iter(registry(quote))), "kind": "official"}])
        third = client_for([alternate_row]).responses.create.return_value
        client = Mock()
        for readable_review in (False, True):
            client.responses.create.side_effect = [first, second, third]
            client.responses.create.reset_mock()
            def alternative_fetch(url, headers, timeout):
                if readable_review and url == INDEPENDENT:
                    return "<main>" + OTHER + "</main>", url
                if url != alternate_url:
                    raise research.PublicSourceError("Primary website unavailable")
                return "<main>Fictional School. " + quote + "</main>", url
            result = research.research_institution("Fictional School [programme: BFA Dance]", ["ballet"], client=client, fetcher=alternative_fetch)[0]
            self.assertTrue(result["context_confirmed"])
            self.assertEqual(result["tier"], "C")
            self.assertEqual(result["confidence"], "limited")
            self.assertEqual(client.responses.create.call_count, 3)
            self.assertEqual(result["sources"][0]["quote"], "")
            self.assertEqual(result["sources"][0]["summary"], quote)
            self.assertEqual(result["verification"]["hosted_cited_sources"], 1)
            self.assertEqual(result["verification"]["retrieved_pages"], int(readable_review))
            self.assertEqual(self.reserve.call_args.args[1], "institution_research_grounding")
            # A school can produce a base without waiting for an unknown company.
            from test_career_dna import event, facts
            from career_dna import assess_artist, research_reference
            from datetime import date
            e = event(institution="Fictional School", programme="BFA Dance", campus="unknown")
            institution = {"name": research_reference(e), "tiers": {"classical_ballet": result["tier"]}, "style_metadata": {"classical_ballet": result}}
            assessed = assess_artist(facts([e, event(id="company-credit", kind="professional", institution="Unknown Company", programme="unknown", campus="unknown")]), [institution], date(2026, 12, 22))
            self.assertIsNotNone(assessed["styles"][0]["score"])
            self.assertEqual(assessed["styles"][0]["confidence"], "limited")

    def test_hosted_research_requires_real_completed_search_citations(self):
        good = cited_response([(OFFICIAL, "Fictional School offers a full-time Bachelor of Fine Arts dance programme.")])
        self.assertIn(OFFICIAL, research.cited_research_pages(good))
        data = good.model_dump()
        data["output"] = data["output"][1:]
        self.assertEqual(research.cited_research_pages(good), {})
        fake = cited_response([("http://127.0.0.1/private", "Fictional School offers a full-time Bachelor of Fine Arts dance programme.")])
        self.assertEqual(research.cited_research_pages(fake), {})
        no_citation = cited_response([(OFFICIAL, "Fictional School offers a full-time Bachelor of Fine Arts dance programme.")])
        no_citation.model_dump()["output"][1]["content"][0]["annotations"] = []
        self.assertEqual(research.cited_research_pages(no_citation), {})

    def test_multiple_citations_in_one_paragraph_do_not_prove_independence(self):
        response = cited_response([(OFFICIAL, "Fictional School provides excellent dance training at professional level."), (INDEPENDENT, "An independent organisation supports its professional classical ballet standing.")])
        content = response.model_dump()["output"][1]["content"][0]
        boundary = content["text"].index("\n\n")
        content["text"] = content["text"].replace("\n\n", " ")
        for citation in content["annotations"]:
            if citation["start_index"] > boundary:
                citation["start_index"] -= 1
                citation["end_index"] -= 1
        self.assertEqual(research.cited_research_pages(response), {})

    def test_hosted_research_keeps_supported_tier_but_labels_confidence_and_style_limits(self):
        summary = "Fictional School's BFA Dance degree provides specialist classical ballet preparation for professional performance."
        independent = "Independent reporting describes Fictional School's BFA Dance classical ballet programme as internationally leading professional training."
        pages = research.cited_research_pages(cited_response([(OFFICIAL, summary), (INDEPENDENT, independent)]))
        data = {"identity": "confirmed", "ratings": [rating(tier="A", context_confirmed=True, training_depth="specialist", primary_styles=["classical_ballet"],
            evidence=[{"url": OFFICIAL, "quote": summary, "kind": "official"}, {"url": INDEPENDENT, "quote": independent, "kind": "independent"}])]}
        row = research.validate_ratings("Fictional School [programme: BFA Dance]", ["classical_ballet"], data, pages)[0]
        self.assertEqual(row["tier"], "A")
        self.assertEqual(row["confidence"], "limited")
        self.assertTrue(row["context_confirmed"])
        self.assertEqual(row["verification"]["retrieved_pages"], 0)
        self.assertFalse(research.validate_ratings("Fictional School [programme: MFA Dance]", ["classical_ballet"], data, pages)[0]["context_confirmed"])
        data["ratings"][0]["style"] = "jazz"
        jazz = research.validate_ratings("Fictional School [programme: BFA Dance]", ["jazz"], data, pages)[0]
        self.assertEqual(jazz["training_depth"], "unknown")

    def test_hosted_company_estimates_need_primary_and_separate_independent_evidence(self):
        one = "Fictional Company's demanding professional classical ballet repertoire requires sustained company-member expertise."
        two = "Independent reporting describes Fictional Company's advanced classical ballet practice and international repertoire."
        pages = research.cited_research_pages(cited_response([(OFFICIAL, one), (INDEPENDENT, two)]))
        data = {"identity": "confirmed", "ratings": [rating(tier="B", institution_kind="company", company_score=82, context_confirmed=True,
            evidence=[{"url": OFFICIAL, "quote": one, "kind": "official"}, {"url": INDEPENDENT, "quote": two, "kind": "independent"}])]}
        row = research.validate_ratings("Fictional Company", ["classical_ballet"], data, pages)[0]
        self.assertEqual(row["company_score"], 82)
        self.assertEqual(row["confidence"], "limited")
        data["ratings"][0]["evidence"].pop()
        self.assertIsNone(research.validate_ratings("Fictional Company", ["classical_ballet"], data, pages)[0]["company_score"])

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
        for tier, expected in (("A", "C"), ("B", "C"), ("C", "C")):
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

    def test_tracking_links_and_real_pages_on_the_searched_organisation_are_verified(self):
        self.assertEqual(research.url_key(OFFICIAL + "?utm_source=openai&lang=en"), OFFICIAL + "?lang=en")
        actual = "https://fictional-school.org/diploma"
        row = rating(tier="C", evidence=[{"url": actual + "?utm_source=openai", "quote": QUOTE, "kind": "official"}])
        fetcher = Mock(return_value=("<main>Fictional School. " + QUOTE + "</main>", actual))
        result = research.research_institution("Fictional School", ["ballet"], client=client_for([row], allowed=[OFFICIAL]), fetcher=fetcher)
        self.assertEqual(result[0]["tier"], "C")
        self.assertEqual(result[0]["sources"][0]["url"], actual)
        self.assertEqual(fetcher.call_args_list[0].args[0], actual)

    def test_a_model_supplied_host_outside_the_actual_search_is_not_fetched(self):
        row = rating(tier="C", evidence=[{"url": "https://unsearched.example/school", "quote": QUOTE, "kind": "official"}])
        fetcher = Mock(side_effect=research.PublicSourceError("unavailable"))
        research.research_institution("Fictional School", ["ballet"], client=client_for([row], allowed=[OFFICIAL]), fetcher=fetcher)
        self.assertNotIn("https://unsearched.example/school", [call.args[0] for call in fetcher.call_args_list])

    def test_instructions_in_scripts_or_navigation_do_not_count_as_visible_evidence(self):
        self.assertNotIn(QUOTE, research.visible_text(f"<script>{QUOTE}</script><nav>{QUOTE}</nav><main>Actual curriculum</main>"))
        self.assertIn("Actual curriculum", research.visible_text("<header>Menu</header><main>Actual curriculum</main>"))

    def test_indexed_snippet_mismatch_is_rechecked_against_actual_page_references(self):
        from source_references import registry
        initial = rating(evidence=[{"url": OFFICIAL, "quote": "A paraphrase of a current curriculum that was only in the search index", "kind": "official"},
                                  {"url": INDEPENDENT, "quote": OTHER, "kind": "independent"}])
        corrected = rating(context_confirmed=True, training_depth="specialist", primary_styles=["classical_ballet"],
            evidence=[{"url": OFFICIAL, "quote": next(iter(registry(f"Fictional School. {QUOTE}"))), "kind": "official"},
                      {"url": INDEPENDENT, "quote": next(iter(registry(f"Fictional School. {OTHER}"))), "kind": "independent"}])
        client = client_for([initial])
        client.responses.create.side_effect = [client_for([initial]).responses.create.return_value, client_for([corrected]).responses.create.return_value]
        result = research.research_institution("Fictional School", ["ballet"], client=client, fetcher=fetch)
        self.assertEqual(result[0]["tier"], "B")
        self.assertEqual(result[0]["training_depth"], "specialist")
        self.assertEqual(len(result[0]["sources"]), 2)
        self.assertEqual(client.responses.create.call_count, 2)
        self.assertIn("retrieved_pages", json.loads(client.responses.create.call_args.kwargs["input"]))
        self.assertEqual(self.reserve.call_args.args[1], "institution_research_grounding")

    def test_qualification_word_order_can_vary_inside_verified_same_source_context(self):
        text = "Fictional School offers a Level 6 Diploma in classical ballet, validated by Trinity College London."
        pages = {OFFICIAL: {"url": OFFICIAL, "text": text}, INDEPENDENT: {"url": INDEPENDENT, "text": OTHER}}
        raw = {"identity": "confirmed", "ratings": [rating(context_confirmed=True, training_depth="specialist", primary_styles=["classical_ballet"],
            evidence=[{"url": OFFICIAL, "quote": text, "kind": "official"}, {"url": INDEPENDENT, "quote": OTHER, "kind": "independent"}])]}
        rows = research.validate_ratings("Fictional School [programme: Trinity Level 6 Diploma]", ["classical_ballet"], raw, pages)
        self.assertTrue(rows[0]["context_confirmed"])
        wrong = research.validate_ratings("Fictional School [programme: Trinity Level 7 Diploma]", ["classical_ballet"], raw, pages)
        self.assertFalse(wrong[0]["context_confirmed"])

    def test_statutory_inspection_can_confirm_programme_when_school_site_is_unavailable(self):
        url = "https://files.ofsted.gov.uk/report.pdf"
        text = "Fictional School provides the Level 6 Diploma validated by Trinity and excellent classical ballet training."
        raw = {"identity": "confirmed", "ratings": [rating(context_confirmed=True, training_depth="specialist", institution_kind="school", evidence=[{"url": url, "quote": text, "kind": "independent"}])]}
        row = research.validate_ratings("Fictional School [programme: Trinity Level 6 Diploma]", ["classical_ballet"], raw, {url: {"url": url, "text": text}})[0]
        self.assertTrue(row["context_confirmed"])
        self.assertEqual(row["tier"], "C")
        self.assertIsNone(row["company_score"])

    def test_programme_identity_is_shared_on_same_page_without_transferring_style_tiers(self):
        identity = "Fictional School offers a Trinity Level 6 Diploma in classical ballet."
        subject = "Contemporary dance is a substantial secondary subject in this programme."
        raw = {"identity": "confirmed", "ratings": [
            rating(context_confirmed=True, training_depth="specialist", evidence=[{"url": OFFICIAL, "quote": identity, "kind": "official"}]),
            rating("contemporary", "C", context_confirmed=True, training_depth="substantial", evidence=[{"url": OFFICIAL, "quote": subject, "kind": "official"}])]}
        pages = {OFFICIAL: {"url": OFFICIAL, "text": identity + " " + subject}}
        result = research.validate_ratings("Fictional School [programme: Trinity Level 6 Diploma]", ["classical_ballet", "contemporary"], raw, pages)
        self.assertTrue(result[1]["context_confirmed"])
        self.assertEqual(result[1]["training_depth"], "substantial")
        self.assertEqual(result[1]["tier"], "C")
        raw["ratings"][1]["evidence"][0]["url"] = INDEPENDENT
        pages[INDEPENDENT] = {"url": INDEPENDENT, "text": subject}
        self.assertFalse(research.validate_ratings("Fictional School [programme: Trinity Level 6 Diploma]", ["contemporary"], raw, pages)[0]["context_confirmed"])

    def test_professional_cv_credits_need_company_numbers_but_college_does_not(self):
        from test_career_dna import event as career_event, facts as career_facts
        data = career_facts([career_event(), career_event(kind="professional", institution="Fictional Company", programme="unknown", campus="unknown")])
        self.assertTrue(research.requires_company_score(data, "Fictional Company", "classical_ballet"))
        self.assertFalse(research.requires_company_score(data, "Fictional Institute", "classical_ballet"))
        self.assertFalse(research.requires_company_score(data, "Fictional Company", "acting"))

    def test_named_public_funder_report_and_independent_source_can_support_company_number(self):
        primary = "https://arts.wales/review.pdf"
        text = "Fictional School presents demanding professional classical ballet productions."
        row = rating(institution_kind="company", company_score=77, context_confirmed=True,
            evidence=[{"url": primary, "quote": text, "kind": "independent"}, {"url": INDEPENDENT, "quote": OTHER, "kind": "independent"}])
        data = {"identity": "confirmed", "canonical_name": "Fictional School", "ratings": [row]}
        result = research.validate_ratings("Fictional School", ["classical_ballet"], data, {primary: {"url": primary, "text": text}, INDEPENDENT: {"url": INDEPENDENT, "text": OTHER}})[0]
        self.assertEqual(result["company_score"], 77)
        self.assertTrue(result["context_confirmed"])
        data["canonical_name"] = "Different Company"
        self.assertIsNone(research.validate_ratings("Different Company", ["classical_ballet"], data, {primary: {"url": primary, "text": text}, INDEPENDENT: {"url": INDEPENDENT, "text": OTHER}})[0]["company_score"])

    def test_long_report_keeps_institution_passages_and_grounded_schema_uses_single_refs(self):
        text = "Introduction " * 2500 + "Fictional School offers a professional classical ballet programme." + " Appendix" * 4000
        excerpt = research.research_excerpt(text, "Fictional School [programme: Diploma]")
        self.assertIn("Fictional School offers", excerpt)
        self.assertLessEqual(len(excerpt), 22000)
        spec = research.schema(["classical_ballet"], ["svref:123456789a:0001"])
        evidence = spec["properties"]["ratings"]["items"]["properties"]["evidence"]["items"]
        self.assertEqual(evidence["properties"]["quote"]["enum"], ["svref:123456789a:0001"])

    def test_challenge_page_is_replaced_by_another_search_cited_page(self):
        alternative = "https://fictional-school.org/course"
        initial = rating(evidence=[{"url": OFFICIAL, "quote": QUOTE, "kind": "official"}, {"url": INDEPENDENT, "quote": OTHER, "kind": "independent"}])
        client = client_for([initial], allowed=[OFFICIAL, INDEPENDENT, alternative])
        fetcher = Mock(side_effect=lambda url, *args, **kwargs: ("<main>Please wait while your request is being verified...</main>" if url == OFFICIAL else "<main>Fictional School. " + (QUOTE if url == alternative else OTHER) + "</main>", url))
        result = research.research_institution("Fictional School", ["ballet"], client=client, fetcher=fetcher)
        self.assertIn(alternative, [call.args[0] for call in fetcher.call_args_list])
        self.assertNotIn(OFFICIAL, [s["url"] for s in result[0]["sources"]])
        pages = json.loads(client.responses.create.call_args.kwargs["input"])["retrieved_pages"]
        self.assertEqual({p["url"] for p in pages}, {INDEPENDENT, alternative})

    def test_pdf_research_retains_dns_pinning_tls_and_document_bounds(self):
        import socket
        import pymupdf
        from public_source import fetch_public_html
        with pymupdf.open() as document:
            for _ in range(10):
                document.new_page().insert_text((50, 50), "Introduction to the sector report.")
            document.new_page().insert_text((50, 50), "Independent inspection confirms a professional ballet curriculum.")
            pdf = document.tobytes()
        response = Mock(status=200, headers={"Content-Type": "application/pdf"})
        response.read.return_value = pdf
        with patch("public_source.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 443))]), patch("public_source.urllib3.HTTPSConnectionPool") as pool:
            pool.return_value.urlopen.return_value = response
            html, url = fetch_public_html("https://inspection.example/report", {}, allow_pdf=True)
            self.assertIn("professional ballet curriculum", research.visible_text(html))
            self.assertEqual(pool.call_args.kwargs["assert_hostname"], "inspection.example")
            response.read.assert_called_once_with(2_000_001, decode_content=False)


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

    def test_uncertain_refresh_recovers_previous_verified_programme_metadata(self):
        self.queue(); job = self.store.claim_institution_research()
        known = {**self.result(), "context_confirmed": True, "training_depth": "specialist", "institution_kind": "school", "version": "institution-research-v5"}
        self.store.finish_institution_research(job, [known])
        # Reproduce the old regression while retaining its normal audit history.
        key = job["name_key"]
        self.store.connection.execute("UPDATE scoring_institutions SET tiers_json=? WHERE name_key=?", (json.dumps({"classical_ballet": "Unreviewed"}), key))
        self.store.connection.execute("UPDATE scoring_institution_style_metadata SET metadata_json=? WHERE name_key=?", (json.dumps({"version": research.VERSION, "context_confirmed": False}), key))
        self.store.connection.execute("UPDATE scoring_institution_research SET status='queued',not_before='2000-01-01' WHERE name_key=?", (key,))
        self.store.connection.commit()
        retried = self.store.claim_institution_research()
        self.store.finish_institution_research(retried, [{**self.result(tier="Unreviewed"), "version": research.VERSION}])
        item = self.store.list_scoring_institutions()[0]
        self.assertEqual(item["tiers"]["classical_ballet"], "B")
        self.assertTrue(item["style_metadata"]["classical_ballet"]["context_confirmed"])
        self.assertFalse(self.store.enqueue_institution_research("Fictional School", "ballet", require_context=True))

    def test_partial_hosted_refresh_does_not_replace_a_stronger_verified_report(self):
        self.queue(); job = self.store.claim_institution_research()
        known = {**self.result(tier="A"), "context_confirmed": True, "training_depth": "specialist", "institution_kind": "school", "version": research.VERSION}
        self.store.finish_institution_research(job, [known])
        self.store.connection.execute("UPDATE scoring_institution_research SET status='queued',not_before='2000-01-01'")
        self.store.connection.commit()
        retried = self.store.claim_institution_research()
        partial = {**known, "tier": "C", "confidence": "limited", "reason": "Provisional estimate from cited AI web research; direct source retrieval was unavailable. Verified provision; higher-tier corroboration remains incomplete."}
        self.store.finish_institution_research(retried, [partial])
        item = self.store.list_scoring_institutions()[0]
        self.assertEqual(item["tiers"]["classical_ballet"], "A")
        self.assertEqual(item["style_metadata"]["classical_ballet"]["confidence"], known["confidence"])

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

    def test_verifier_upgrade_retries_old_uncertainty_once_without_resetting_usage(self):
        self.queue()
        first = self.store.claim_institution_research()
        self.store.finish_institution_research(first, [self.result(tier="Unreviewed") | {"version": "institution-research-v3"}])
        self.store.enqueue_institution_research("Fictional School", "ballet", require_context=True, priority=2)
        self.store.connection.commit()
        retry = self.store.claim_institution_research()
        self.assertIsNotNone(retry)
        self.store.finish_institution_research(retry, [self.result(tier="Unreviewed") | {"version": research.VERSION}])
        self.store.enqueue_institution_research("Fictional School", "ballet", require_context=True, priority=2)
        self.store.connection.commit()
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
