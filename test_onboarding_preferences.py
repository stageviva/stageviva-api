import copy
import json
import tempfile
import unittest

from profile_setup import apply_basic, intake_suggestions, save_intake
from onboarding_preferences import preference_checks, apply_preference_guards
from match_engine import reapply_deterministic_match_guards
from storage import StageVivaStorage


class OnboardingPreferencesTest(unittest.TestCase):
    def test_gender_is_confirmed_or_declined_without_inference(self):
        doc = apply_basic({}, 'gender', 'Female')
        self.assertEqual(doc['identity']['gender'], 'female')
        self.assertEqual(intake_suggestions(doc)['gender'], 'Female')
        declined = apply_basic(doc, 'gender', 'Prefer not to say')
        self.assertEqual(declined['identity']['gender'], 'unknown')
        self.assertIn('gender', declined['profile_question_deferred'])
        self.assertNotIn('gender', intake_suggestions(declined))
        restored = apply_basic(declined, 'gender', 'Male')
        self.assertNotIn('gender', restored['profile_question_deferred'])
        self.assertNotIn('gender', intake_suggestions({'identity':{'name':'Maya'}}))
        with self.assertRaises(ValueError): apply_basic({}, 'gender', 'inferred')

    def artist(self):
        doc = {'identity': {'name':'Test performer', 'location':'London, United Kingdom'}}
        doc = apply_basic(doc, 'contract_preferences', '["Company contracts"]')
        return apply_basic(doc, 'work_location_scope', 'near_home')

    def opportunity(self, city='London', country='United Kingdom', title='Ballet company dancer'):
        return {'identity': {'title': {'value':title}, 'opportunity_type': {'value':'Contract'}},
                'location': {'city': {'value':city}, 'country': {'value':country}}}

    def match(self):
        return {'overall': {'match_score':90, 'recommendation':'strong_match', 'match_level':'strong'},
                'match_reasons':[{'factor':'Technique','description':'Documented preparation', 'evidence':['CV']}], 'gaps':[]}

    def test_confirmed_preferences_rank_without_excluding_and_are_reversible(self):
        artist = self.artist()
        local = self.opportunity()
        overseas = self.opportunity('Madrid','Spain')
        first = reapply_deterministic_match_guards(artist, overseas, self.match())
        second = reapply_deterministic_match_guards(artist, overseas, first)
        self.assertEqual(first['overall']['match_score'],second['overall']['match_score'])
        self.assertLess(first['overall']['match_score'],90)
        self.assertNotEqual(first['overall']['recommendation'],'not_recommended')
        self.assertEqual(len([g for g in second['gaps'] if g['factor']=='Preferred work location']),1)
        flexible = apply_basic(artist,'work_location_scope','anywhere')
        self.assertEqual(reapply_deterministic_match_guards(flexible,overseas,second)['overall']['match_score'],90)
        self.assertEqual(reapply_deterministic_match_guards(artist,local,self.match())['overall']['match_score'],90)

    def test_country_preference_does_not_treat_another_domestic_city_as_foreign(self):
        artist = apply_basic(self.artist(),'work_location_scope','current_country')
        self.assertFalse(any(c['mismatch'] for c in preference_checks(artist,self.opportunity('Birmingham'))))
        self.assertTrue(any(c['mismatch'] for c in preference_checks(artist,self.opportunity('Paris','France'))))

    def test_unknown_residence_is_not_inferred_from_nationality(self):
        artist = self.artist()
        artist['identity']={'location':'London','nationality':'British'}
        self.assertFalse(any(c['factor']=='Preferred work location' for c in preference_checks(artist,self.opportunity('Madrid','Spain'))))
        self.assertNotIn('eligibility',artist)

    def test_types_and_start_dates_are_preferences_not_new_eligibility_barriers(self):
        artist = apply_basic(self.artist(),'availability','2099-05-01')
        opportunity = self.opportunity(title='Cruise production dancer')
        opportunity['dates']={'contract_start':{'value':'2099-04-01'}}
        result = apply_preference_guards(artist,opportunity,self.match())
        self.assertTrue(any(c['factor']=='Preferred work type' and c['mismatch'] for c in result['onboarding_preferences']['checks']))
        self.assertTrue(any(c['factor']=='Preferred start date' and c['mismatch'] for c in result['onboarding_preferences']['checks']))
        self.assertGreaterEqual(result['overall']['match_score'],75)
        self.assertNotEqual(result['overall']['recommendation'],'not_recommended')
        rejected = self.match(); rejected['overall'].update(match_score=20,recommendation='not_recommended')
        self.assertEqual(apply_preference_guards(artist,opportunity,rejected)['overall']['match_score'],20)

    def test_invalid_options_and_dates_are_rejected_without_fabricated_dob(self):
        for key,value in [('work_location_scope','specific_countries'),('contract_preferences','["invented"]'),
                          ('contract_preferences','["Company contracts", "I\'m open to different options"]'),('availability','2020-01-01')]:
            with self.assertRaises(ValueError): apply_basic({},key,value)
        self.assertNotIn('date_of_birth',intake_suggestions({'identity':{'age':'25'}}))
        self.assertEqual(intake_suggestions({'identity':{'date_of_birth':'2000-05-12','nationalities':['Ireland','United Kingdom']}})['date_of_birth'],'2000-05-12')

    def test_answers_saved_before_extraction_survive_the_cv_worker(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        storage = StageVivaStorage(directory.name+'/db')
        self.addCleanup(storage.close)
        user = storage.create_user('intake@example.invalid','unused','Test')
        save_intake(storage,user['id'],[{'id':'contract_preferences','answer':'["Company contracts"]'},
            {'id':'work_location_scope','answer':'current_country'}, {'id':'availability','answer':'Just exploring for now'}])
        storage.upsert_artist_for_user(user['id'],{'identity':{'name':'CV Name','location':'Madrid, Spain'}})
        save_intake(storage,user['id'])
        saved=storage.get_artist_for_user(user['id'])['dna']
        self.assertEqual(saved['identity']['location'],'Madrid, Spain')
        self.assertEqual(saved['preferences']['work_location_scope'],'current_country')
        self.assertEqual(saved['preferences']['contract_preferences'],['Company contracts'])
        self.assertEqual(saved['preferences']['availability'],'Just exploring for now')
