"""School name continuity must not duplicate qualifications or merge courses."""
import unittest
from datetime import date

from career_dna import training_range
from evidence_scoring import assess_artist
from programme_reference_pilot import fictional_facts, fictional_training
from programme_references import library, prepare, reference_for


class SchoolIdentityTest(unittest.TestCase):
    def test_ks_simmons_sculpture_spellings_are_one_diploma(self):
        names = ['KS', 'KS Dance', 'Kate Simmons', 'Kate Simmons Dance', 'Sculpture',
                 'Sculpture Dance Arts', 'Sculture', 'Sculture Dance Arts', 'sculpture dance arts ltd']
        events = [fictional_training(id=str(i), institution=n) for i, n in enumerate(names)]
        for e in events:
            self.assertEqual(reference_for(e)['id'], 'ks-dance-trinity-level-6-common-v1')
        facts = fictional_facts(events)
        calculated, _, reports, used, _ = prepare(facts, [])
        self.assertEqual(len(calculated['events']), 1)
        self.assertEqual(len(calculated['events'][0]['reference_trace']), len(names))
        self.assertEqual(len(reports), 1)
        self.assertEqual(len(used), len(names))
        one = assess_artist(fictional_facts([events[0]]), [], date(2027, 1, 2))
        many = assess_artist(facts, [], date(2027, 1, 2))
        self.assertEqual([s['score'] for s in one['styles']], [s['score'] for s in many['styles']])

    def test_sculpture_does_not_turn_other_courses_into_diplomas(self):
        for programme in ['DDE', 'Level 4 Diploma in Dance Education', 'Summer school', '1 Year Postgraduate Course', 'Junior School']:
            self.assertIsNone(reference_for(fictional_training(institution='Sculpture', programme=programme)))
        self.assertIsNone(reference_for(fictional_training(institution='Sculpture', campus='Burnley')))

    def test_mibe_and_moorland_have_distinct_programmes_dates_and_campuses(self):
        current = fictional_training(institution='MiBE', programme='Elite Vocational', campus='Burnley', start_date='2026-09-01', end_date='2027-07-01')
        old = fictional_training(institution='Moorland Ballet', programme='Professional Vocational Course', campus='Clitheroe', start_date='2020-09-01', end_date='2021-07-01')
        self.assertNotEqual(reference_for(current)['id'], reference_for(old)['id'])
        self.assertIsNone(reference_for({**current, 'campus': 'Clitheroe'}))
        self.assertIsNone(reference_for({**old, 'campus': 'Burnley'}))
        self.assertIsNone(reference_for({**current, 'programme': 'Elevate Flexi Course Senior'}))
        self.assertIsNone(reference_for({**old, 'programme': 'Level 4 Diploma in Dance Education'}))

    def test_student_ballet_context_does_not_invent_graduate_or_other_style_scores(self):
        for ref in [r for r in library() if r['id'].startswith(('mibe-', 'moorland-'))]:
            for stage in ('initial', 'advanced', 'graduated'):
                e = fictional_training(institution=ref['school'], programme=ref['programme'], campus=ref['campus'],
                                      start_date=f"{ref['years'][0]}-01-01", end_date=f"{ref['years'][1]}-01-01", training_stage=stage,
                                      evidence=['Fictional stage supplied as structured test data.'])
                calculated, _, reports, _, _ = prepare(fictional_facts([e]), [])
                get = lambda style: training_range(calculated['events'][0], style, reports[0])
                self.assertEqual(get('classical_ballet'), {'initial': (40, 50), 'advanced': (50, 60), 'graduated': None}[stage])
                self.assertIsNone(get('contemporary'))
                self.assertIsNone(get('jazz'))


if __name__ == '__main__':
    unittest.main()
