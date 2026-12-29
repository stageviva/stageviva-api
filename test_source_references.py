"""Offline regressions for evidence references on multi-column career CVs."""
import json
import unittest
from unittest.mock import Mock, patch

from evidence_scoring import ARTIST_FACTS_SCHEMA, FACTS_FIELD, grounded_facts, take_facts
from source_references import registry, indexed_source, resolve


SOURCE = """TRAINING
Fictional Dance College | Trinity Level 6 Diploma
Full Scholarship | 2023 - 2026
PROFESSIONAL EXPERIENCE
Fictional Ballet | Company dancer
Apr 2026 - present
Classical Repertoire
Bluebird — Sleeping Beauty
Contemporary Repertoire
Woven
"""


class SourceReferenceTest(unittest.TestCase):
    def test_column_fragments_keep_programme_contract_and_partial_dates(self):
        refs = {value: key for key, value in registry(SOURCE).items()}
        events = [
            {"id": "training", "kind": "vocational", "style": "unknown",
             "institution": "Fictional Dance College", "end_date": "2026",
             "evidence": [refs["Fictional Dance College | Trinity Level 6 Diploma"], refs["Full Scholarship | 2023 - 2026"]]},
            {"id": "contract", "kind": "professional", "style": "classical_ballet",
             "institution": "Fictional Ballet", "start_date": "2026-04", "end_date": "present",
             "evidence": [refs["Fictional Ballet | Company dancer"], refs["Apr 2026 - present"], refs["Classical Repertoire"]]},
        ]
        result = grounded_facts({"events": events}, SOURCE)
        self.assertEqual(len(result["events"]), 2)
        self.assertEqual(result["events"][1]["start_date"], "2026-04")
        self.assertEqual(result["events"][0]["style"], "unknown")
        self.assertEqual(result["grounding_report"], {"accepted_events": 2, "rejected": []})
        self.assertEqual(result["events"][1]["evidence"][0], "Fictional Ballet | Company dancer")

    def test_foreign_document_references_are_rejected_with_diagnostics(self):
        ref = next(iter(registry("Entirely different document source")))
        result = grounded_facts({"events": [{"id": "foreign", "evidence": [ref]}]}, SOURCE)
        self.assertEqual(result["events"], [])
        self.assertEqual(result["grounding_report"]["rejected"][0]["id"], "foreign")

    def test_hash_and_line_reference_without_display_prefix_is_still_document_bound(self):
        ref = list(registry(SOURCE))[4]
        for token in (ref.removeprefix("svref:"), "["+ref.removeprefix("svref:")+"]", ref.upper()):
            result = grounded_facts({"events": [{"id":"contract","evidence":[token]}]},SOURCE)
            self.assertEqual(result["events"][0]["evidence"],["Fictional Ballet | Company dancer"])
        foreign = next(iter(registry("Entirely different document source"))).removeprefix("svref:")
        for token in (foreign,"0005","[0005]","untrusted:0005"):
            self.assertEqual(grounded_facts({"events":[{"id":"foreign","evidence":[token]}]},SOURCE)["events"],[])

    def test_model_copying_full_displayed_reference_still_resolves_literal_fragment(self):
        ref = list(registry(SOURCE))[4]
        for evidence in (f"[{ref}] Fictional Ballet | Company dancer", f"{ref} Fictional Ballet | Company dancer",
                         f"[{ref}] rewritten words must never become stored evidence"):
            result = grounded_facts({"events": [{"id": "contract", "evidence": [evidence]}]}, SOURCE)
            self.assertEqual(result["events"][0]["evidence"], ["Fictional Ballet | Company dancer"])
        foreign = next(iter(registry("Entirely different document source")))
        result = grounded_facts({"events": [{"id": "foreign", "evidence": [f"[{foreign}] Fictional Ballet | Company dancer"]}]}, SOURCE)
        self.assertEqual(result["events"], [])

    def test_rewritten_stitched_quotes_still_fail(self):
        result = grounded_facts({"events": [{"id": "made-up-quote", "evidence": [
            "Fictional Dance College Full Scholarship 2023 - 2026"]}]}, SOURCE)
        self.assertEqual(result["events"], [])

    def test_short_standalone_language_and_skill_lines_are_not_lost(self):
        source = "SKILLS\nEnglish\nTap\nPartnering\n"
        refs = {value: key for key, value in registry(source).items()}
        raw = {"abilities": [{"name": name, "present": True, "evidence": [f"[{refs[name]}] {name}"]}
                             for name in ("English", "Tap")]}
        result = grounded_facts(raw, source)
        self.assertEqual([row["name"] for row in result["abilities"]], ["English", "Tap"])
        result = grounded_facts({"abilities": [{"name": "Partner", "evidence": ["Partner"]}]}, source)
        self.assertEqual(result["abilities"], [])

    def test_public_evidence_is_resolved_without_changing_user_identity(self):
        ref = list(registry(SOURCE))[1]
        document = {"identity": {"name": ref}, "training": [{"evidence": ["[" + ref + "]"]}],
                    FACTS_FIELD: {"events": []}}
        result = take_facts(document, SOURCE)
        self.assertEqual(result["training"][0]["evidence"], ["Fictional Dance College | Trinity Level 6 Diploma"])
        self.assertEqual(result["identity"]["name"], ref)
        self.assertEqual(document["training"][0]["evidence"], ["[" + ref + "]"])

    def test_index_is_deterministic_and_long_lines_remain_literal(self):
        source = "\n" + "actual credit " * 200 + "\n"
        refs = registry(source)
        self.assertGreater(len(refs), 1)
        self.assertEqual(indexed_source(source), indexed_source(source))
        self.assertTrue(all(value in source and len(value) <= 900 for value in refs.values()))
        self.assertTrue(set(refs).isdisjoint(registry(source + " changed")))

    @patch("scoring_backfill.reserve_ai_request")
    @patch("scoring_backfill.OpenAI")
    def test_focused_cv_extraction_sends_reference_index_and_artist_only_schema(self, client, reserve):
        from scoring_backfill import extract_facts
        ref = list(registry(SOURCE))[4]
        client.return_value.responses.create.return_value = Mock(
            status="completed", output_text=json.dumps({"engine_version": "career-dna-v1",
                "events": [{"id": "contract", "kind": "professional", "style": "unknown", "evidence": [ref]}]}))
        result = extract_facts(SOURCE, "artist")
        call = client.return_value.responses.create.call_args.kwargs
        self.assertIn("[" + ref + "]", call["input"])
        self.assertEqual(call["text"]["format"]["schema"], ARTIST_FACTS_SCHEMA)
        self.assertNotIn("requirements", ARTIST_FACTS_SCHEMA["properties"])
        self.assertIn("every college", call["instructions"])
        self.assertIn("performing=true", call["instructions"])
        self.assertIn("named languages individually", call["instructions"])
        self.assertEqual(result["events"][0]["evidence"], ["Fictional Ballet | Company dancer"])


if __name__ == "__main__":
    unittest.main()
