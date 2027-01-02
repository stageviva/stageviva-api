"""Real shared adapter with fictional CVs: no provider calls or profile writes."""
import copy
import unittest
from datetime import date

from career_dna import STYLES, training_range, professional_duration
from evidence_scoring import assess_artist
from programme_reference_data import REFERENCES, PLANNED_REFERENCES
from programme_reference_pilot import fictional_facts, fictional_training
from programme_references import library, prepare, reference_for


def event(prefix, **changes):
    ref = next(r for r in REFERENCES if r['id'].startswith(prefix))
    fields = dict(institution=ref['school'], programme=ref['programme'], campus=ref['campus'],
                  start_date=f"{ref['years'][1]-max(2, ref.get('minimum_completion_years', 0))}-09-01", end_date=f"{ref['years'][1]}-07-01")
    return fictional_training(**{**fields, **changes})


class JazzMTTest(unittest.TestCase):
    def bands(self, e):
        calculated, _, reports, _, _ = prepare(fictional_facts([e]), [])
        return {s: training_range(calculated['events'][0], s, reports[-1]) for s in STYLES}

    def test_all_new_records_keep_ten_disciplines_and_all_stage_bands(self):
        for ref in REFERENCES[21:]:
            for stage in ('initial', 'advanced', 'graduated'):
                with self.subTest(reference=ref['id'], stage=stage):
                    e = event(ref['id'], training_stage=stage, evidence=['Fictional training stage recorded explicitly.'])
                    got = self.bands(e)
                    self.assertEqual(set(got), set(STYLES))
                    for style in STYLES:
                        expected = ref['graduate_ranges'].get(style) if stage == 'graduated' else ref['student_ranges'].get(style, {}).get(stage)
                        self.assertEqual(got[style], tuple(expected) if expected else None)

    def test_mt_school_does_not_inherit_ballet_specialist_jazz_or_unknowns(self):
        mt = event('mountview-')
        bands = self.bands(mt)
        self.assertEqual(bands['acting'], (60,70))
        self.assertEqual(bands['singing'], (60,70))
        self.assertEqual(bands['jazz'], (45,55))
        self.assertEqual(bands['classical_ballet'], (40,50))
        self.assertIsNone(bands['ballroom_latin'])
        self.assertIsNone(bands['acrobatics'])
        result = assess_artist(fictional_facts([mt]), [], date(2030,1,1))
        scores = {s['style']: s['score'] for s in result['styles']}
        self.assertGreater(scores['acting'], scores['jazz'])
        self.assertLess(scores['jazz'], 50)  # No ballet-graduate personal Jazz uplift.

    def test_urdang_and_italia_unknown_track_use_common_not_strongest_route(self):
        for prefix in ('urdang-', 'italia-conti-musical-theatre-ba-'):
            common = event(prefix)
            original = self.bands(common)
            tracks = ('Track A','Track B','Track C') if prefix == 'urdang-' else ('Triple Threat','Dance Performance')
            for track in tracks:
                explicit = {**common, 'programme': f"{common['programme']} ({track})"}
                self.assertEqual(self.bands(explicit), original)
            result = assess_artist(fictional_facts([common]), [], date(2030,1,1))
            self.assertFalse(any('major' in q.get('question','').lower() for q in result.get('questions',[])))
        self.assertIsNone(self.bands(event('urdang-'))['commercial'])
        self.assertIsNone(self.bands(event('urdang-'))['urban_dance'])

    def test_lsc_and_hammond_routes_never_replace_existing_ballet_dance(self):
        jazz = self.bands(event('lsc-jazz-')); mt = self.bands(event('lsc-musical-'))
        self.assertEqual(jazz['jazz'], (60,70)); self.assertIsNone(jazz['singing'])
        self.assertEqual(mt['singing'], (60,70)); self.assertIsNone(mt['commercial'])
        self.assertIsNone(reference_for({**event('lsc-jazz-'), 'programme': 'BA (Hons) Professional Dance Performance'}))
        ballet = next(r for r in REFERENCES if r['id'] == 'lsc-professional-dance-ballet-ba-v1')
        self.assertEqual(ballet['graduate_ranges']['classical_ballet'], [60,70])
        dance = next(r for r in REFERENCES if r['id'] == 'hammond-professional-dance-diploma-v1')
        self.assertNotIn('singing', dance['graduate_ranges'])

    def test_bird_future_awards_are_not_matched_even_when_explicitly_supplied(self):
        old = event('bird-professional-')
        self.assertIsNotNone(reference_for(old))
        for ref in PLANNED_REFERENCES:
            candidate = {**old, 'programme':ref['programme'], 'end_date':'2030-07-01'}
            self.assertIsNone(reference_for(candidate, [ref]))
            self.assertIsNone(reference_for({**candidate, 'end_date':'2026-07-01'}))

    def test_bodywork_version_is_dated_and_separate_without_graduate_invention(self):
        old = event('bodywork-2016-dance-'); newer = event('bodywork-2022-dance-')
        for e in (old, newer):
            self.assertIsNone(reference_for({**e,'start_date':'unknown','end_date':'unknown'}))
            self.assertTrue(all(v is None for v in self.bands(e).values()))
        calculated, _, reports, used, _ = prepare(fictional_facts([old, newer]), [])
        self.assertEqual(len(reports), 2)
        self.assertNotEqual(used[0]['canonical_reference'],used[1]['canonical_reference'])
        self.assertEqual([e['cohort'] for e in calculated['events']], ['2016','2022'])

    def test_new_laine_ba_is_not_historical_diploma_or_completed_award(self):
        ba = event('laine-musical-')
        self.assertTrue(all(v is None for v in self.bands(ba).values()))
        result = assess_artist(fictional_facts([ba]), [], date(2030,1,1))
        self.assertEqual(result['programme_reference_checks'][0]['reason'],'award_before_first_cohort')
        self.assertIsNotNone(self.bands(event('laine-trinity-'))['jazz'])

    def test_student_bands_do_not_overflow_graduate_and_unknown_stays_pending(self):
        self.assertEqual(self.bands(event('artsed-',training_stage='initial'))['acting'],(35,45))
        self.assertEqual(self.bands(event('artsed-',training_stage='advanced'))['acting'],(45,60))
        self.assertIsNone(self.bands(event('artsed-',training_stage='initial'))['contemporary'])
        self.assertIsNone(self.bands(event('artsed-'))['contemporary'])
        self.assertTrue(all(v is None for v in self.bands(event('artsed-',training_stage='unknown')).values()))

    def test_sources_stay_intact_and_training_does_not_become_employment(self):
        fs = fictional_facts([event('artsed-')]); before = copy.deepcopy(fs)
        calculated, _, _, _, _ = prepare(fs, [])
        self.assertEqual(professional_duration(calculated['events'], date(2030,1,1))['years'],0)
        self.assertEqual(fs,before)
        self.assertEqual(len(library()),86)


if __name__ == '__main__':
    unittest.main()
