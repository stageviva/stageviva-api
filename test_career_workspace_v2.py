"""Offline contract tests. No OpenAI, source requests or production records."""

import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone, date
from typing import Annotated
from unittest.mock import patch
from fastapi import FastAPI, Depends, HTTPException
from fastapi.testclient import TestClient
from career_dna import STYLES, assess_artist, year_bonus
from career_matching_v2 import compare
from matching_policy import discipline_fit
from opportunity_workspace import (
    decorate,
    essentials,
    infer_contracts,
    workspace_record,
)
from opportunity_overrides import apply_locks, lock_changes
from opportunity_workspace_api import register
from opportunity_discovery import DiscoveredOpportunity
from opportunity_publication import publication_reason
from opportunity_presentation import opportunity_detail
from storage import StageVivaStorage


def field(v):
    return {"value": v, "evidence": ["Announcement source"], "confidence": "high"}


def document():
    return {
        "identity": {
            "title": field("Company dancers"),
            "organisation": field("Fictional Ballet"),
            "opportunity_type": field("Professional dancers"),
            "description": field("Professional paid company performance contracts."),
        },
        "classification": {
            "contract_types": ["long_term"],
            "payment_status": "paid",
            "track": "contract",
            "categories": ["ballet"],
        },
        "dates": {"application_deadline": field("2099-12-01")},
        "application": {"email": field("casting@example.org")},
        "stageviva_review": {
            "decision": "VALID_DANCER_OPPORTUNITY",
            "evidence": ["Professional company performing work"],
            "conflicts": [],
        },
        "stageviva_workflow": {
            "version": "opportunity-workspace-v2",
            "styles": [style("classical_ballet", 70, True)],
        },
    }


def style(s, n, primary=True):
    return {
        "style": s,
        "score": n,
        "primary": primary,
        "importance": "essential" if primary else "preferred",
        "reason": "Verified company and role evidence",
        "evidence": ["Source announcement"],
        "confidence": "moderate",
    }


def condition(**changes):
    return {
        "category": "capability",
        "name": "partnering",
        "importance": "preferred",
        "operator": "present",
        "values": [],
        "evidence": ["Partnering preferred"],
        "role_group": "all",
        **changes,
    }


class MatchingV2Test(unittest.TestCase):
    def test_curve_and_interpolation(self):
        for diff, fit in [
            (-30, 0),
            (-25, 20),
            (-20, 40),
            (-15, 60),
            (-10, 75),
            (-5, 85),
            (0, 90),
            (5, 95),
            (10, 100),
        ]:
            self.assertEqual(discipline_fit(50 + diff, 50), fit)
        self.assertEqual(discipline_fit(48, 50), 88)
        self.assertIsNone(discipline_fit(None, 70))
        self.assertIsNone(discipline_fit(0, 70))

    def test_agreed_example_and_no_overqualification_penalty(self):
        artist = {
            "preferences": {
                "preferred_countries": ["Spain"],
                "contract_preferences": ["contract"],
                "availability": "2027-01-01",
            }
        }
        opportunity = {
            "location": {"country": field("France")},
            "classification": {"track": "contract"},
        }
        a = {
            "styles": [
                style("classical_ballet", 70),
                style("contemporary", 65),
                style("jazz", 55),
            ],
            "facts": {
                "abilities": [
                    {"name": "partnering", "present": True, "evidence": ["Partnering"]}
                ]
            },
        }
        o = {
            "styles": [
                style("classical_ballet", 75),
                style("contemporary", 65),
                style("jazz", 60, False),
            ],
            "facts": {"conditions": [condition()]},
        }
        # 65*87.5% + 15*85% + 10*100% + artist preferences 7.5.
        result = compare(a, o, artist, opportunity)
        self.assertEqual(result["match_score"], 87)
        self.assertEqual(
            result["breakdown"]["weights"],
            {"primary": 65, "secondary": 15, "preferred": 10, "preferences": 10},
        )
        a["styles"] = [
            style("classical_ballet", 95),
            style("contemporary", 95),
            style("jazz", 95),
        ]
        self.assertGreater(
            compare(a, o, artist, opportunity)["match_score"], result["match_score"]
        )

    def test_exact_agreed_eighty_eight_ninety_five_and_sixty_examples(self):
        o = {
            "styles": [
                style("classical_ballet", 75),
                style("contemporary", 65),
                style("jazz", 60, False),
            ],
            "facts": {"conditions": [condition()]},
        }
        artist = {
            "preferences": {
                "preferred_countries": ["Spain"],
                "contract_preferences": ["contract"],
                "availability": "Available now",
            }
        }
        for scores, expected in [
            ((70, 65, 55), 88),
            ((80, 75, 60), 95),
            ((55, 50, 45), 60),
        ]:
            a = {
                "styles": [
                    style(s, n)
                    for s, n in zip(
                        ("classical_ballet", "contemporary", "jazz"), scores
                    )
                ],
                "facts": {
                    "abilities": [
                        {
                            "name": "partnering",
                            "present": True,
                            "evidence": ["Partnering"],
                        }
                    ]
                },
            }
            with patch(
                "career_matching.preference_conflicts",
                return_value=[{"id": "location", "conflict": 0.4, "mandatory": False}],
            ):
                self.assertEqual(compare(a, o, artist)["match_score"], expected)

    def test_alternative_requirements_and_mandatory_precedence(self):
        a = {
            "styles": [style("classical_ballet", 75)],
            "facts": {
                "abilities": [
                    {"name": "partnering", "present": True, "evidence": ["Partnering"]}
                ]
            },
        }
        o = {
            "styles": [style("classical_ballet", 75)],
            "facts": {
                "conditions": [
                    condition(importance="mandatory", alternative_group="either"),
                    condition(
                        name="pointe",
                        importance="mandatory",
                        alternative_group="either",
                    ),
                ]
            },
        }
        self.assertEqual(compare(a, o)["eligibility"], "eligible")
        a["facts"]["abilities"][0]["present"] = False
        o["facts"]["conditions"] = [condition(), condition(importance="mandatory")]
        self.assertEqual(compare(a, o)["eligibility"], "ineligible")

    def test_unknown_preferred_does_not_block_but_mandatory_does(self):
        a = {"styles": [style("classical_ballet", 75)], "facts": {}}
        o = {
            "styles": [style("classical_ballet", 75)],
            "facts": {"conditions": [condition()]},
        }
        self.assertIsNotNone(compare(a, o)["match_score"])
        o["facts"]["conditions"][0]["importance"] = "mandatory"
        r = compare(a, o)
        self.assertEqual(r["eligibility"], "pending")
        self.assertIsNone(r["match_score"])
        self.assertFalse(any(not f["positive"] for f in r["factors"]))
        a["facts"] = {
            "abilities": [
                {"name": "partnering", "present": False, "evidence": ["No partnering"]}
            ]
        }
        self.assertEqual(compare(a, o)["eligibility"], "ineligible")

    def test_three_primary_requires_equal_evidence_flag(self):
        a = {"styles": [style(s, 75) for s in STYLES[:3]]}
        o = {"styles": copy.deepcopy(a["styles"]), "facts": {}}
        self.assertIsNone(compare(a, o)["match_score"])
        o["facts"]["equal_primary_disciplines"] = True
        self.assertIsNotNone(compare(a, o)["match_score"])

    def test_unknown_alternative_question_can_be_answered_and_resolved(self):
        a = {"styles": [style("classical_ballet", 75)], "facts": {}}
        o = {
            "styles": [style("classical_ballet", 75)],
            "facts": {
                "conditions": [
                    condition(importance="mandatory", alternative_group="either"),
                    condition(
                        name="pointe",
                        importance="mandatory",
                        alternative_group="either",
                    ),
                ]
            },
        }
        pending = compare(a, o)
        self.assertIn("partnering", pending["questions"][0]["id"])
        self.assertNotIn("_or_", pending["questions"][0]["id"])
        self.assertEqual(
            compare(a, o, {"matching_facts": {"capability:partnering": True}})[
                "eligibility"
            ],
            "eligible",
        )

    def test_historical_curriculum_identity_is_preserved_when_explicit(self):
        from career_dna import research_reference
        from institution_identity import reference_key

        e = {
            "institution": "Example School",
            "kind": "vocational",
            "programme": "Ballet Diploma",
            "cohort": "former syllabus",
        }
        f = {**e, "cohort": "revised syllabus"}
        self.assertNotEqual(
            reference_key(research_reference(e)), reference_key(research_reference(f))
        )

    def test_ten_independent_unknown_scores(self):
        rows = assess_artist(
            {"events": [], "engine_version": "career-dna-v1"}, [], date.today()
        )["styles"]
        self.assertEqual({r["style"] for r in rows}, set(STYLES))
        self.assertTrue(all(r["score"] is None for r in rows))
        self.assertEqual(year_bonus(3), 7)
        self.assertEqual(year_bonus(8), 12)


class OpportunityV2Test(unittest.TestCase):
    def test_five_essentials_and_email_without_website(self):
        d = decorate(document())
        self.assertTrue(all(c["complete"] for c in essentials(d)))
        self.assertIsNone(publication_reason(d))
        del d["application"]
        self.assertEqual(publication_reason(d), "missing_application")

    def test_company_root_website_valid_not_javascript(self):
        d = document()
        d["application"] = {"application_url": field("https://company.example/")}
        self.assertTrue(
            next(c["complete"] for c in essentials(d) if c["code"] == "application")
        )
        d["application"]["application_url"] = field("javascript:alert(1)")
        self.assertFalse(
            next(c["complete"] for c in essentials(d) if c["code"] == "application")
        )

    def test_contract_start_is_not_audition_date(self):
        d = document()
        d["dates"] = {"contract_start": field("2099-01-01")}
        self.assertEqual(publication_reason(d), "missing_date")

    def test_six_types_duration_boundaries_and_separate_pay(self):
        for duration, expected in [
            ("7 days", "short_production"),
            ("8 days", "project"),
            ("2 months", "project"),
            ("6 months", "long_term"),
        ]:
            d = {"contract_and_compensation": {"duration": field(duration)}}
            self.assertEqual(infer_contracts(d), [expected])
        d = {
            "dates": {
                "contract_start": field("2027-01-01"),
                "contract_end": field("2027-06-30"),
            }
        }
        self.assertEqual(infer_contracts(d), ["long_term"])
        d = {
            "classification": {"track": "apprenticeship", "payment_status": "paid"},
            "identity": {"description": field("Paid apprentice contract")},
        }
        self.assertEqual(decorate(d)["classification"]["payment_status"], "paid")
        self.assertEqual(
            infer_contracts(
                {
                    "identity": {
                        "description": field(
                            "Agency advertises dancers for a 4-day shoot"
                        )
                    },
                    "contract_and_compensation": {"duration": field("4 days")},
                }
            ),
            ["short_production"],
        )

    def test_live_partial_and_complete_best_available(self):
        d = document()
        item = {"opportunity": d, "visible": True}
        self.assertEqual(workspace_record(item)["bucket"], "missing_info")
        d["stageviva_workflow"]["completion"] = "complete"
        self.assertEqual(workspace_record(item)["bucket"], "complete")
        item["visible"] = False
        self.assertEqual(workspace_record(item)["bucket"], "missing_essentials")
        d["dates"]["application_deadline"] = field("2000-01-01")
        self.assertEqual(workspace_record(item)["bucket"], "not_valid")

    def test_performer_feed_does_not_expose_admin_levels_or_workflow(self):
        from opportunity_presentation import matches_for_filters

        d = document()
        d["stageviva_admin"] = {"field_locks": {"title": {"actor": "private-owner-id"}}}
        d["private_scoring_facts"] = {"never_public": True}
        d["numeric_style_assessment"] = [{"style": "classical_ballet", "score": 77}]
        feed = matches_for_filters(
            [
                {
                    "opportunity_id": "x",
                    "opportunity": d,
                    "match": {},
                    "listing_url": "https://company.example/",
                }
            ],
            track=None,
            categories=set(),
        )
        encoded = json.dumps(feed)
        for private in (
            "stageviva_admin",
            "stageviva_workflow",
            "private_scoring_facts",
            "numeric_style_assessment",
            "private-owner-id",
        ):
            self.assertNotIn(private, encoded)

    def test_owner_locks_survive_refresh_without_erasing_other_facts(self):
        before = document()
        edited = copy.deepcopy(before)
        edited["identity"]["title"]["value"] = "Owner title"
        edited = lock_changes(before, edited, "owner", "now")
        incoming = copy.deepcopy(before)
        incoming["location"] = {"city": field("Paris")}
        merged = apply_locks(edited, incoming)
        self.assertEqual(merged["identity"]["title"]["value"], "Owner title")
        self.assertEqual(merged["location"]["city"]["value"], "Paris")
        self.assertEqual(
            merged["identity"]["title"]["evidence"], ["Announcement source"]
        )

    def test_detail_keeps_email_form_and_company_website(self):
        d = document()
        d["application"]["form_url"] = field("https://company.example/apply")
        d["source"] = {"official_url": field("https://company.example/")}
        result = opportunity_detail(
            {"opportunity_id": "x", "opportunity": d, "match": {}}
        )
        self.assertEqual(result["application"]["email"], "casting@example.org")
        self.assertEqual(
            result["application"]["form_url"], "https://company.example/apply"
        )


class WorkspaceApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = StageVivaStorage(self.temp.name + "/test.db")
        self.id = self.store.upsert_opportunity(
            DiscoveredOpportunity(
                "Company dancers",
                "https://company.example/audition",
                "Test",
                "https://company.example/",
                "ballet",
            ),
            document(),
            hidden_reason="needs_information",
        )
        self.authorised = True

        def owner():
            if not self.authorised:
                raise HTTPException(403, "Owner only")
            return {"id": "owner"}

        def store():
            return self.store

        app = FastAPI()
        register(
            app,
            Annotated[dict, Depends(owner)],
            Annotated[StageVivaStorage, Depends(store)],
            lambda x: x,
            self.temp.name,
        )
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.store.close()
        self.temp.cleanup()

    def test_owner_only_and_dot_not_connected(self):
        self.assertFalse(self.client.get("/admin/dot/readiness").json()["connected"])
        self.authorised = False
        self.assertEqual(
            self.client.get("/admin/opportunity-workspace").status_code, 403
        )

    def test_save_scores_publish_and_reject_stale_revision(self):
        path = f"/admin/opportunities/{self.id}/workspace"
        d = self.client.get(path).json()
        payload = {
            "revision": d["workspace"]["revision"],
            "assessment_revision": d["assessment"]["calculation_signature"],
            "styles": [style("classical_ballet", 72)],
            "completion": "complete",
            "publish": True,
            "conditions": [],
        }
        response = self.client.patch(path, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()
        self.assertTrue(saved["workspace"]["live"])
        self.assertEqual(saved["workspace"]["bucket"], "complete")
        self.assertEqual(saved["assessment"]["styles"][0]["score"], 72)
        self.assertEqual(self.client.patch(path, json=payload).status_code, 409)

    def test_failed_publish_preserves_saved_data(self):
        path = f"/admin/opportunities/{self.id}/workspace"
        d = self.client.get(path).json()
        candidate = copy.deepcopy(d["opportunity"])
        candidate["application"] = {}
        response = self.client.patch(
            path,
            json={
                "revision": d["workspace"]["revision"],
                "opportunity": candidate,
                "completion": "missing_info",
                "publish": True,
                "styles": [style("classical_ballet", 70)],
            },
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(
            self.store.get_opportunity_for_admin(self.id)["opportunity"]["application"][
                "email"
            ]["value"],
            "casting@example.org",
        )

    def test_catalogue_and_deletion_pagination(self):
        rows = self.client.get("/admin/opportunity-workspace").json()
        self.assertEqual(rows["total"], 1)
        from opportunity_imports import ImportQueue

        ImportQueue(self.store, self.temp.name + "/imports")
        self.store.bin_opportunity(self.id)
        self.assertEqual(
            self.client.get("/admin/opportunity-workspace").json()["total"], 0
        )


if __name__ == "__main__":
    unittest.main()
