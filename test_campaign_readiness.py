import unittest
from artist_schema import ARTIST_SCHEMA
from opportunity_schema import OPPORTUNITY_SCHEMA
from style_assessment import ENABLED, INSTRUCTIONS, FIELD


class CampaignReadinessTest(unittest.TestCase):
    def test_numeric_experiment_is_off_by_default_without_changing_live_levels(self):
        self.assertFalse(ENABLED)
        self.assertEqual(INSTRUCTIONS, "")
        self.assertNotIn(FIELD, ARTIST_SCHEMA["properties"])
        self.assertNotIn(FIELD, OPPORTUNITY_SCHEMA["properties"])
        self.assertIn("level", ARTIST_SCHEMA["properties"]["disciplines"]["items"]["properties"])
