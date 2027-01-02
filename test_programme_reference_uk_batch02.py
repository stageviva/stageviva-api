"""Programme-specific safeguards, without paid calls or real profile writes."""
import hashlib
import unittest
from datetime import date
from pathlib import Path

from career_dna import professional_duration, training_range
from evidence_scoring import assess_artist
from programme_reference_data import REFERENCES
from programme_reference_pilot import fictional_facts, fictional_training
from programme_references import library, prepare, reference_for


def event(prefix, **changes):
    ref = next(r for r in REFERENCES if r['id'].startswith(prefix))
    end = ref['years'][1]
    return fictional_training(institution=ref['school'], programme=ref['programme'],
                              campus=ref['campus'], start_date=f'{end-2}-09-01',
                              end_date=f'{end}-07-01', **changes)


class UKBatchTest(unittest.TestCase):
    def bands(self, e):
        calculated, _, records, _, _ = prepare(fictional_facts([e]), [])
        return {s: training_range(calculated['events'][0], s, records[0])
                for s in ('classical_ballet', 'contemporary', 'jazz')}

    def test_central_jazz_is_not_assumed_in_first_year(self):
        self.assertIsNone(self.bands(event('central-', training_stage='initial'))['jazz'])
        self.assertEqual(self.bands(event('central-', training_stage='advanced'))['jazz'], (40, 60))
        self.assertEqual(self.bands(event('central-'))['jazz'], (40, 55))

    def test_manchester_unknown_route_never_inherits_classical_specialism(self):
        classical = event('nbs-')
        common = {**classical, 'programme': 'Trinity Level 6 Diploma in Professional Dance'}
        self.assertEqual(reference_for(common)['variant'], 'common-route-unconfirmed')
        self.assertIsNone(self.bands(common)['classical_ballet'])
        self.assertIsNone(self.bands(common)['contemporary'])
        self.assertEqual(self.bands(common)['jazz'], (40, 55))
        self.assertEqual(self.bands(classical)['classical_ballet'], (60, 70))
        self.assertIsNone(reference_for({**classical, 'programme': 'Trinity Level 6 Diploma in Professional Dance - Jazz Focus'}))

    def test_postvocational_courses_do_not_use_novice_or_graduate_defaults(self):
        for prefix in ('northern-ballet-academy-', 'london-city-'):
            for stage in ('initial', 'advanced', 'graduated'):
                with self.subTest(prefix=prefix, stage=stage):
                    self.assertTrue(all(b is None for b in self.bands(event(prefix, training_stage=stage)).values()))

    def test_finishing_course_does_not_create_professional_experience(self):
        e = event('london-city-', kind='trainee', performing=True)
        fs = fictional_facts([e]); calculated, _, _, _, _ = prepare(fs, [])
        self.assertEqual(calculated['events'][0]['kind'], 'vocational')
        self.assertEqual(professional_duration(calculated['events'], date(2030, 1, 1))['years'], 0)
        self.assertEqual(fs['events'][0]['kind'], 'trainee')
        self.assertIsNone(reference_for({**e, 'paid': True}))

    def test_future_graduation_is_held_without_changing_source(self):
        fs = fictional_facts([event('london-city-')])
        result = assess_artist(fs, [], date(2027, 1, 1))
        self.assertEqual(result['programme_reference_checks'][0]['reason'], 'future_completion')
        self.assertEqual(result['confirmation_facts']['events'][0]['training_stage'], 'unknown')
        self.assertEqual(fs['events'][0]['training_stage'], 'graduated')

    def test_other_awards_and_institutions_are_not_equivalent(self):
        for prefix, wrong in [('central-', 'Foundation Degree Professional Dance and Performance'),
                              ('enbs-', 'Trinity Level 5 Diploma in Professional Dance'),
                              ('northern-ballet-academy-', 'Professional Graduate Course'),
                              ('lsc-', 'BA (Hons) Theatre Dance (Classical Ballet)'),
                              ('hammond-', 'Professional Diploma Musical Theatre')]:
            with self.subTest(prefix=prefix):
                found = reference_for({**event(prefix), 'programme': wrong})
                if prefix == 'hammond-':
                    self.assertEqual(found['id'], 'hammond-musical-theatre-diploma-v1')
                else:
                    self.assertIsNone(found)
        self.assertIsNone(reference_for({**event('nbs-'), 'campus': 'Leeds'}))

    def test_postgraduate_context_preserves_prior_ks_training_without_bonus(self):
        ks = fictional_training()
        first = assess_artist(fictional_facts([ks]), [], date(2030, 1, 1))
        both = assess_artist(fictional_facts([ks, event('northern-ballet-academy-')]), [], date(2030, 1, 1))
        self.assertEqual([s['score'] for s in first['styles']], [s['score'] for s in both['styles']])

    def test_original_reports_are_retained_with_separate_hashes(self):
        self.assertEqual(len(library()), 86)
        for ref in REFERENCES:
            actual = hashlib.sha256((Path(__file__).parent / ref['source_report']).read_bytes()).hexdigest()
            self.assertEqual(actual, ref['source_report_sha256'])


if __name__ == '__main__':
    unittest.main()
