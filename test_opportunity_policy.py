from __future__ import annotations

import unittest

from opportunity_policy import has_verified_official_application_url, is_stageviva_eligible, is_non_performer_opportunity, is_school_or_training_opportunity


def opportunity(*, opportunity_type: str, description: str = "", contract: str = "") -> dict:
    return {
        "identity": {
            "title": {"value": "Test opportunity"},
            "opportunity_type": {"value": opportunity_type},
            "description": {"value": description},
        },
        "contract_and_compensation": {
            "contract_type": {"value": contract}, "compensation": {"value": ""},
        },
    }


class OpportunityPolicyTest(unittest.TestCase):
    def test_structured_academy_advert_cannot_bypass_policy_with_generic_contract_label(self):
        item = opportunity(opportunity_type="Contract", description="Apply for our academy summer stage and training course.", contract="Contract")
        item["identity"]["title"] = {"value": "Princess Grace Academy - Stage audition ete"}
        item["stageviva_review"] = {"decision": "VALID_DANCER_OPPORTUNITY"}
        self.assertTrue(is_school_or_training_opportunity(item))
        self.assertFalse(is_stageviva_eligible(item))

    def test_real_paid_company_internship_is_not_treated_as_tuition(self):
        item = opportunity(opportunity_type="Internship", description="An internship for students enrolled in school.", contract="One season")
        item["identity"]["title"] = {"value": "Company interns"}
        item["contract_and_compensation"]["compensation"] = {"value": "Monthly compensation of €375"}
        item["stageviva_review"] = {"decision": "VALID_DANCER_OPPORTUNITY"}
        self.assertFalse(is_school_or_training_opportunity(item))
    def test_excludes_management_teaching_and_backstage_job_titles(self) -> None:
        for title in (
            "DANCE MANAGER - OPERA BALLET VLAANDEREN", "THE ROYAL BALLET - REHEARSAL DIRECTOR",
            "Artistic Director", "Stage Manager", "Ballet Teacher", "Vocal coach",
            "Lighting technician", "Director, Educational Programming", "Deputy Head of School",
        ):
            with self.subTest(title=title):
                item = opportunity(opportunity_type="employment", description="A paid contract.")
                item["identity"]["title"] = {"value": title}
                self.assertTrue(is_non_performer_opportunity(item))
                self.assertFalse(is_stageviva_eligible(item))

    def test_performing_roles_are_kept_when_the_description_mentions_directors(self) -> None:
        for role in ("Company dancer", "Singer", "Model", "Actor", "Violinist", "Acrobat", "Dance captain"):
            with self.subTest(role=role):
                item = opportunity(
                    opportunity_type=role,
                    description="Paid performers work with our artistic director and rehearsal director.",
                )
                self.assertFalse(is_non_performer_opportunity(item))

    def test_excludes_school_and_training_admission(self) -> None:
        self.assertFalse(is_stageviva_eligible(opportunity(
            opportunity_type="Pre-vocational classical ballet training programme",
            description="Weekend classes and tuition for school-age dancers.",
        )))
        self.assertFalse(is_stageviva_eligible(opportunity(
            opportunity_type="Academy audition",
            description="Join our dance academy for the 2026 programme.",
        )))

    def test_excludes_an_unqualified_audition(self) -> None:
        self.assertFalse(is_stageviva_eligible(opportunity(
            opportunity_type="Audition",
            description="An opportunity for performers.",
        )))

    def test_keeps_paid_work_and_transition_roles(self) -> None:
        self.assertTrue(is_stageviva_eligible(opportunity(
            opportunity_type="Company dancer audition", description="Paid employment contract.",
        )))
        self.assertTrue(is_stageviva_eligible(opportunity(
            opportunity_type="Trainee and company positions", description="Professional company trainee role.",
        )))

    def test_rejects_a_bare_trainee_programme(self) -> None:
        self.assertFalse(is_stageviva_eligible(opportunity(
            opportunity_type="Trainee programme", description="Develop your technique through weekly classes.",
        )))

    def test_rejects_paid_tuition(self) -> None:
        self.assertFalse(is_stageviva_eligible(opportunity(
            opportunity_type="Dance academy course", description="Paid tuition for a one-year programme.",
        )))

    def test_keeps_explicit_agency_representation(self) -> None:
        self.assertTrue(is_stageviva_eligible(opportunity(
            opportunity_type="Professional dancer representation", description="Open submission for our talent agency.",
        )))

    def test_requires_an_official_destination_for_directory_listings(self) -> None:
        item = opportunity(opportunity_type="Company dancer audition", description="Paid employment contract.")
        self.assertFalse(has_verified_official_application_url(
            item, "https://balletplaces.com/auditions/example",
        ))
        item["application"] = {"application_url": {"value": "https://company.example/careers"}}
        self.assertTrue(has_verified_official_application_url(
            item, "https://balletplaces.com/auditions/example",
        ))

    def test_accepts_a_direct_company_listing_as_the_official_destination(self) -> None:
        item = opportunity(opportunity_type="Company dancer audition", description="Paid employment contract.")
        self.assertTrue(has_verified_official_application_url(
            item, "https://company.example/careers/audition",
        ))
