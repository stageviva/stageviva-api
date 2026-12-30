"""OCR formatting tolerance cannot change an address or relax other evidence."""
import copy
import unittest

from opportunity_quality import apply_source_evidence, email_in_source, normalize_ocr_emails, supported_excerpt
from opportunity_publication import prepare_publication
from test_opportunity_source_quality import stored
from test_opportunity_overhaul import extract
from opportunity_quality import VALID, application_pathway


class OcrApplicationEmailTest(unittest.TestCase):
    def test_fragmented_address_retains_the_original_characters(self):
        for source in ["Send your application to: balet @ mob . com . mk", "Send your application to: balet@\nmob.com.\nmk", "Send your application to: balet@mob.com.\u200bmk", "CV: balet @ mob . com . mk. Deadline not stated.", "CV: BALET @ MOB . COM . MK"]:
            self.assertTrue(email_in_source("balet@mob.com.mk", source))
            self.assertTrue(supported_excerpt("balet@mob.com.mk", source))
            field = {"value": "balet@mob.com.mk", "evidence": ["balet@mob.com.mk"], "confidence": "high"}
            self.assertEqual(apply_source_evidence({"application": {"email": field}}, source), [])
            self.assertEqual(field["value"], "balet@mob.com.mk")

    def test_does_not_invent_address_characters_or_accept_substrings(self):
        for candidate, source in [("balet@mob.com.mk", "ballet@mob.com.mk"), ("balet@mob.com.mk", "balet@mob.com"), ("balet@mob.com.mk", "balet@mob.c0m.mk"), ("et@mob.com.mk", "balet@mob.com.mk"), ("balet@mob.com.mk", "balet@mob.com.m\nk"), ("balet@mob.com.mk", "balet@mob.com.mk.other")]:
            self.assertFalse(email_in_source(candidate, source), (candidate, source))

    def test_other_claims_still_require_the_exact_words_and_numbers(self):
        source = "Send CV to balet @ mob . com . mk. Deadline 16 November 2026. Three years required."
        self.assertFalse(supported_excerpt("Deadline 17 November 2026", source))
        self.assertFalse(supported_excerpt("Two years required", source))
        rejected = {"value": "other@mob.com.mk", "evidence": ["other@mob.com.mk"], "confidence": "high"}
        self.assertEqual(apply_source_evidence({"application": {"email": rejected}}, source)[0]["reason"], "unmatched_evidence")

    def test_full_extraction_keeps_a_fragmented_application_email_without_ai_or_network(self):
        text = "Example Ballet seeks professional principal ballet dancers. Apply by email: balet @ mob . com . mk"
        result = extract(text, VALID, target="balet@mob.com.mk", kind="email")
        self.assertEqual(application_pathway(result)["kind"], "email")
        self.assertEqual(application_pathway(result)["target"], "balet@mob.com.mk")
        self.assertEqual(result["application"]["email"]["value"], "balet@mob.com.mk")

    def test_saved_english_application_instruction_recovery_and_footer_exclusion(self):
        original = stored()
        original["stageviva_review"]["pathway"] = {}
        original["stageviva_review"]["sources"] = [{"type": "caption", "url": "stageviva-upload://fixture", "text": "Send your application to: balet @ mob . com . mk"}]
        snapshot = copy.deepcopy(original)
        result = prepare_publication(original)
        self.assertEqual(result["application"]["email"]["value"], "balet@mob.com.mk")
        self.assertEqual(original, snapshot)
        self.assertEqual(normalize_ocr_emails("Box 16 . Nov . 2026"), "Box 16 . Nov . 2026")
        self.assertEqual(normalize_ocr_emails("CV: balet@mob.com.mk. The announcement continues."), "CV: balet@mob.com.mk. The announcement continues.")
        self.assertFalse(email_in_source("balet@mob.com.mk", "balet@\n\nmob.com.mk"))


if __name__ == "__main__": unittest.main()
