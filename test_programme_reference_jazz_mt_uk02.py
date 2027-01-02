"""Second Jazz/MT batch regressions with fictional profiles, no paid extraction."""
import copy
import unittest
from datetime import date

from career_dna import STYLES, training_range, professional_duration
from evidence_scoring import assess_artist
from programme_reference_data import REFERENCES, PLANNED_REFERENCES
from programme_reference_pilot import fictional_training, fictional_facts
from programme_references import prepare, reference_for, relevant_institutions


def event(prefix, **changes):
    ref = next(r for r in REFERENCES if r['id'].startswith(prefix))
    end = ref['years'][1]
    fields = dict(institution=ref['school'], programme=ref['programme'], campus=ref['campus'],
                  start_date=f'{end-3}-09-01', end_date=f'{end}-07-01',
                  evidence=['Fictional dancer completed the stated full professional course.'])
    return fictional_training(**{**fields, **changes})


class UKSecondJazzBatchTest(unittest.TestCase):
    def bands(self, e, cache=()):
        calculated, _, records, _, _ = prepare(fictional_facts([e]), list(cache))
        self.assertTrue(records)
        return {s: training_range(calculated['events'][0], s, records[-1]) for s in STYLES}

    def test_nineteen_institutions_and_exact_per_style_stage_bands(self):
        rows = REFERENCES[40:]
        self.assertEqual(len(rows), 46)
        self.assertEqual(len({r['school'] for r in rows}), 19)
        self.assertEqual(len({r['id'] for r in REFERENCES + PLANNED_REFERENCES}), len(REFERENCES + PLANNED_REFERENCES))
        for ref in rows:
            for stage in ('initial','advanced','graduated'):
                with self.subTest(id=ref['id'],stage=stage):
                    bands = self.bands(event(ref['id'], training_stage=stage))
                    for style in STYLES:
                        expected = ref['graduate_ranges'].get(style) if stage == 'graduated' else ref['student_ranges'].get(style,{}).get(stage)
                        self.assertEqual(bands[style], tuple(expected) if expected else None)

    def test_morea_aliases_are_one_course_without_inventing_external_award(self):
        ref = next(r for r in REFERENCES if r['id'].startswith('morea-'))
        events = [event('morea-',id=str(i),programme=title) for i,title in enumerate(ref['programme_aliases'])]
        fs = fictional_facts(events); original = copy.deepcopy(fs)
        calculated, _, reports, used, _ = prepare(fs, [])
        self.assertEqual(len(calculated['events']),1)
        self.assertEqual(len(reports),1)
        self.assertEqual(len(used),4)
        self.assertFalse(ref['terminal_award_verified'])
        self.assertTrue(ref['completion_based_ranges'])
        self.assertEqual(self.bands(events[0])['jazz'],(55,65))
        self.assertIsNone(self.bands(events[0])['ballroom_latin'])
        self.assertIsNone(self.bands(events[0])['commercial'])
        self.assertEqual(fs,original)
        self.assertEqual(professional_duration(calculated['events'],date(2030,1,1))['years'],0)

    def test_morea_short_course_wrong_programme_and_incomplete_stage(self):
        e = event('morea-')
        self.assertIsNone(reference_for({**e,'start_date':'2025-09-01'}))
        for title in ('DDE','ISTD Level 4 Diploma in Dance Education','Associate Programme','Foundation','Summer School','BA (Hons) Dance'):
            self.assertIsNone(reference_for({**e,'programme':title}))
        self.assertTrue(all(v is None for v in self.bands({**e,'training_stage':'unknown'}).values()))
        self.assertEqual(self.bands({**e,'training_stage':'initial'})['jazz'],(30,40))

    def test_unlocked_stale_morea_reports_do_not_leak_associates_ballroom(self):
        e = event('morea-')
        cached = [{'name':'Morea Performing Arts [programme: Dance & Performing Arts Diploma]', 'aliases':[],
                   'tiers':{'ballroom_latin':'A','singing':'A'},
                   'style_metadata':{s:{'context_confirmed':True,'training_depth':'specialist','primary_styles':[s]} for s in ('ballroom_latin','singing')}}]
        bands = self.bands(e,cached)
        self.assertIsNone(bands['ballroom_latin'])
        self.assertEqual(bands['singing'],(45,55))

    def test_owner_lock_survives_equivalent_dated_programme_alias(self):
        e = event('morea-')
        cached = [{'name':'Morea Performing Arts [programme: Dance & Performing Arts Diploma; campus: Cheltenham]', 'aliases':[],
                   'tiers':{'jazz':'A'}, 'style_metadata':{'jazz':{'locked':True,'origin':'owner','context_confirmed':True,'training_depth':'specialist','primary_styles':['jazz']}}}]
        self.assertEqual(len(relevant_institutions(fictional_facts([e]),cached)),1)
        self.assertEqual(self.bands(e,cached)['jazz'],(65,75))
        wrong = copy.deepcopy(cached); wrong[0]['name'] += ' [cohort: 2010]'
        self.assertEqual(self.bands(e,wrong)['jazz'],(55,65))

    def test_brighton_common_and_explicit_routes_differ_without_guessing(self):
        common = self.bands(event('brighton-professional-dance-ba-common-'))
        professional = self.bands(event('brighton-dance-ba-professional-'))
        classical = self.bands(event('brighton-dance-ba-classical-'))
        self.assertEqual(common['jazz'],(45,55))
        self.assertIsNone(common['contemporary'])
        self.assertEqual(professional['jazz'],(55,65))
        self.assertEqual(classical['classical_ballet'],(55,65))
        mt = self.bands(event('brighton-musical-'))
        self.assertEqual(mt['singing'],(60,70))
        self.assertIsNone(mt['classical_ballet'])

    def test_emil_dale_optional_package_never_populates_core_automatically(self):
        for stage in ('initial','advanced','graduated'):
            self.assertTrue(all(v is None for v in self.bands(event('emil-dale-',training_stage=stage)).values()))
        ref = next(r for r in REFERENCES if r['id'].startswith('emil-dale-'))
        self.assertIn('optional',ref['optional_provision'].lower())

    def test_rcs_mt_does_not_inherit_modern_ballet(self):
        mt = self.bands(event('rcs-musical-'))
        self.assertIsNone(mt['classical_ballet'])
        self.assertEqual(mt['acting'],(60,70))
        self.assertEqual(self.bands(event('rcs-modern-'))['classical_ballet'],(60,70))

    def test_slp_late_added_subjects_are_not_retroactive(self):
        e = event('slp-professional-dance-',start_date='2022-09-01',end_date='2025-07-01')
        bands = self.bands(e)
        self.assertIsNone(bands['acting']); self.assertIsNone(bands['singing'])
        self.assertIsNotNone(bands['jazz'])
        mt = self.bands(event('slp-musical-'))
        self.assertIsNone(mt['jazz']); self.assertIsNotNone(mt['singing'])

    def test_millennium_versions_awards_and_eras_stay_distinct(self):
        ba = self.bands(event('millennium-worcester-'))
        self.assertIsNone(ba['tap'])
        private = self.bands(event('millennium-dance-diploma-levels3-5-'))
        self.assertEqual(private['tap'],(40,50))
        self.assertTrue(all(v is None for v in self.bands(event('millennium-trinity-dance-')).values()))
        self.assertTrue(all(v is None for v in self.bands(event('millennium-uca-')).values()))

    def test_lcpa_stays_unknown_and_lower_awards_do_not_inherit_degree_scores(self):
        for prefix in ('lcpa-trinity-', 'lcpa-hnc-', 'madd-hnc-', 'madd-hnd-', 'mepa-hnc-', 'mepa-hnd-'):
            self.assertTrue(all(v is None for v in self.bands(event(prefix)).values()))
        self.assertEqual(self.bands(event('liverpool-theatre-dance-level5-'))['contemporary'],(50,60))
        self.assertEqual(self.bands(event('liverpool-theatre-dance-level6-'))['contemporary'],(55,65))

    def test_dancebox_commercial_does_not_imply_universal_acro_or_singing(self):
        bands = self.bands(event('dancebox-commercial-'))
        self.assertEqual(bands['commercial'],(60,70))
        self.assertIsNone(bands['acrobatics']); self.assertIsNone(bands['singing'])

    def test_two_stella_awards_do_not_add_points_or_employment(self):
        internal, external = event('stella-mann-internal-'),event('stella-mann-dance-l6-',id='external')
        first = assess_artist(fictional_facts([internal]),[],date(2030,1,1))
        both = assess_artist(fictional_facts([internal,external]),[],date(2030,1,1))
        self.assertEqual([s['score'] for s in first['styles']],[s['score'] for s in both['styles']])

    def test_future_programmes_cannot_score_any_profile(self):
        self.assertEqual(len(PLANNED_REFERENCES),9)
        for ref in PLANNED_REFERENCES:
            e = fictional_training(institution=ref['school'],programme=ref['programme'],campus=ref['campus'],end_date='2027')
            self.assertIsNone(reference_for(e,[ref]))


if __name__ == '__main__':
    unittest.main()
