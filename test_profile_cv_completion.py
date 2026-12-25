"""Whole-profile regression fixtures: programme aliases, coverage and missing-only questions."""
import copy
import json
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from career_dna import assess_artist, institution_for, research_reference
from evidence_scoring import profile_fact_questions, apply_fact_answers
from institution_identity import reference_key, qualification_terms
from institution_research import cached_programme_pages, research_cached_programme
from test_career_dna import event, facts, school


class ProfileCompletionTest(unittest.TestCase):
    def test_equivalent_curriculum_titles_preserve_duration_award_and_campus(self):
        names = ["Example Arts [programme: 3 years Dance & Performing Arts Diploma]", "Example Arts [programme: three-year Diploma in Dance and Performing Arts]", "Example Arts [programme: Dance and Performing Arts 3 year course]"]
        self.assertEqual(len({reference_key(n) for n in names}), 1)
        self.assertNotEqual(reference_key(names[0]), reference_key(names[0].replace('3 years', '2 years')))
        self.assertNotEqual(reference_key('School [programme: BA Dance]'), reference_key('School [programme: BFA Dance]'))
        self.assertNotEqual(reference_key('School [programme: Level 6 Diploma]'), reference_key('School [programme: Level 7 Diploma]'))
        self.assertNotEqual(reference_key(names[0]+' [campus: North]'), reference_key(names[0]+' [campus: South]'))

    def test_all_explicit_cv_styles_feed_independent_school_bases(self):
        e = event(style='unknown', institution='Example Arts', programme='3 years Dance & Performing Arts Diploma', campus='unknown')
        f = facts([e])
        f['abilities'] = [{'name': s, 'present': True, 'evidence': [s.replace('_',' ')+'* listed in CV skills']} for s in ['classical_ballet','contemporary','jazz','commercial','tap','acting','singing']]
        inst = school(e, {s:'substantial' for s in ['classical_ballet','contemporary','jazz','commercial','tap','acting','singing']})
        inst['name'] = 'Example Arts [programme: three-year Diploma in Dance and Performing Arts]'
        a = assess_artist(f,[inst],date(2026,12,24))
        self.assertEqual({r['style'] for r in a['styles']}, {x['name'] for x in f['abilities']})
        self.assertTrue(all(type(r['score']) is int for r in a['styles']))
        self.assertNotIn('urban_dance', {r['style'] for r in a['styles']})
        self.assertEqual(profile_fact_questions(f), [])

    def test_listing_a_style_never_creates_a_fictitious_school_or_level(self):
        f=facts([]); f['abilities']=[{'name':'tap','present':True,'evidence':['Tap listed in CV']}]
        r=assess_artist(f,[],date(2026,12,24))['styles'][0]
        self.assertEqual(r['style'],'tap'); self.assertIsNone(r['score'])

    def test_verified_primary_subject_in_a_broad_course_uses_primary_graduate_band(self):
        from career_dna import training_range
        e=event(style='jazz'); inst=school(e,{'jazz':'substantial','classical_ballet':'complementary'},tier='C')
        self.assertEqual(training_range(e,'jazz',inst),(55,65))
        self.assertEqual(training_range(e,'classical_ballet',inst),(25,40))

    def test_awaiting_curriculum_is_not_reported_as_missing_cv_training(self):
        e=event(style='unknown'); f=facts([e]); f['abilities']=[{'name':'jazz','present':True,'evidence':['Jazz*']}]
        inst=school(e,{'jazz':'unknown'}); inst['style_metadata']['jazz']['context_confirmed']=False
        a=assess_artist(f,[inst],date(2026,12,24))
        self.assertEqual(a['styles'][0]['basis'],'research_pending')
        self.assertFalse(any(q['id']=='style_evidence:jazz' for q in a['questions']))

    def test_teaching_and_completed_multidisciplinary_training_are_not_style_questions(self):
        f=facts([event(style='unknown'),event(id='teacher',kind='teaching',style='unknown',programme='Modern Theatre Qualified Teacher')])
        self.assertEqual(profile_fact_questions(f),[])

    def test_mixed_singer_and_dance_credit_asks_only_missing_dance_component(self):
        e=event(style='unknown',kind='student',programme='College production',production='Spring Show',evidence=['Dance Captain, Solo Singer'])
        f=facts([e]); q=profile_fact_questions(f)[0]
        self.assertEqual(q['type'],'multi_select')
        self.assertIn('dance styles',q['question']); self.assertNotIn('Singing',q['options'])
        self.assertNotIn('Dance Captain, Solo Singer',q['question'])
        self.assertLess(len(q['question']),150)
        updated,n=apply_fact_answers(f,[{'id':q['id'],'answer':'Jazz, Commercial'}])
        self.assertEqual(n,1)
        self.assertEqual({e['style'] for e in updated['events']},{'jazz','commercial'})
        a=assess_artist(updated,[],date(2026,12,24))
        self.assertIn('singing',{r['style'] for r in a['styles']})
        self.assertEqual(profile_fact_questions(updated),[])

    def test_stated_singer_credit_does_not_repeat_a_style_question(self):
        f=facts([event(kind='professional',style='unknown',evidence=['Solo Singer in Spring Show'])])
        self.assertFalse(any(q['id'].endswith(':style') for q in profile_fact_questions(f)))
        from profile_fact_rules import role_styles
        self.assertNotIn('singing',role_styles(event(kind='professional',style='unknown',evidence=['Dancer for singer Alex'])))
        from institution_research import research_pairs, requires_company_score
        ref=research_reference(f['events'][0])
        self.assertIn((ref,'singing'),research_pairs(f))
        self.assertTrue(requires_company_score(f,ref,'singing'))

    def test_declined_style_answer_stays_unknown_and_cannot_combine_with_styles(self):
        f=facts([event(kind='professional',style='unknown')]); q=profile_fact_questions(f)[0]
        with self.assertRaises(ValueError):
            apply_fact_answers(f,[{'id':q['id'],'answer':'Ballet, Prefer not to say'}])
        updated,n=apply_fact_answers(f,[{'id':q['id'],'answer':'Prefer not to say'}])
        self.assertEqual(n,1); self.assertFalse(any(x['id']==q['id'] for x in profile_fact_questions(updated)))

    def test_equivalent_cache_names_reuse_verified_rows_and_owner_corrections(self):
        e=event(programme='3 years Dance & Performing Arts Diploma',campus='unknown')
        old=school(e,{'jazz':'unknown'}); old['style_metadata']['jazz']['context_confirmed']=False
        good=school(e,{'jazz':'specialist'}); good['name']=good['name'].replace('3 years','three-year')
        selected=institution_for(research_reference(e),[old,good])
        self.assertEqual(selected['style_metadata']['jazz']['training_depth'],'specialist')
        old['style_metadata']['jazz']['locked']=True; old['tiers']['jazz']='C'
        self.assertEqual(institution_for(research_reference(e),[old,good])['tiers']['jazz'],'C')

    def test_programme_and_school_answers_remain_bound_to_the_same_credit(self):
        e=event(style='unknown',institution='unknown',programme='unknown',training_stage='unknown')
        f=facts([e]); questions=profile_fact_questions(f)
        values={'training_stage':'Graduated','institution':'Example Arts','programme':'Professional Dance Diploma'}
        answers=[{'id':q['id'],'answer':values[q['id'].rsplit(':',1)[-1]]} for q in reversed(questions)]
        updated,n=apply_fact_answers(f,answers)
        self.assertEqual(n,len(questions))
        remaining=profile_fact_questions(updated)
        self.assertEqual(len(remaining),1)
        completed,n=apply_fact_answers(updated,[{'id':remaining[0]['id'],'answer':'Professional Dance Diploma'}])
        self.assertEqual(n,1)
        self.assertEqual(completed['events'][0]['programme'],'Professional Dance Diploma')
        self.assertEqual(profile_fact_questions(completed),[])

    def test_multiple_styles_share_the_same_confirmed_contract_dates(self):
        e=event(kind='professional',style='unknown',start_date='unknown',end_date='unknown')
        f=facts([e]); questions=profile_fact_questions(f)
        values={'style':'Jazz, Commercial','start_date':'2024-01-01','end_date':'2025-01-01'}
        answers=[{'id':q['id'],'answer':values[q['id'].rsplit(':',1)[-1]]} for q in questions]
        updated,n=apply_fact_answers(f,answers)
        self.assertEqual(n,3)
        self.assertTrue(all(e['start_date']=='2024-01-01' and e['end_date']=='2025-01-01' for e in updated['events']))

    def test_cached_curriculum_revalidation_does_not_search_web_again(self):
        import institution_research as research
        from source_references import registry
        url='https://example-school.org/full-time-course'
        summary='Example Arts offers a three-year full-time Dance and Performing Arts course with substantial jazz training.'
        metadata=[{'origin':'ai','identity':'confirmed','sources':[{'url':url,'summary':summary,'retrieval_method':'hosted_web_citation'}]}]
        name='Example Arts [programme: 3 years Dance & Performing Arts Diploma]'
        pages=cached_programme_pages(name,metadata)
        self.assertTrue(pages)
        self.assertFalse(cached_programme_pages(name.replace('3 years','2 years'),metadata))
        row={'style':'jazz','tier':'C','confidence':'moderate','context_confirmed':True,'training_depth':'substantial','primary_styles':['jazz'],'institution_kind':'school','company_score':None,'reason':'Verified vocational programme','evidence':[{'url':url,'quote':next(iter(registry(summary))),'kind':'official'}]}
        client=Mock(); client.responses.create.return_value=SimpleNamespace(status='completed',output_text=json.dumps({'identity':'confirmed','ratings':[row]}))
        with patch.object(research,'reserve_ai_request') as reserve:
            result=research_cached_programme(name,['jazz'],pages,client=client)
        self.assertEqual(client.responses.create.call_count,1)
        self.assertNotIn('tools',client.responses.create.call_args.kwargs)
        self.assertTrue(result[0]['context_confirmed']); self.assertEqual(result[0]['training_depth'],'substantial')
        self.assertEqual(result[0]['confidence'],'limited')
        self.assertTrue(result[0]['verification']['reused_cached_sources'])
        mixed=copy.deepcopy(metadata)
        mixed[0]['sources'].insert(0,{'url':url,'quote':'Example Arts provides established professional arts training.'})
        self.assertEqual(cached_programme_pages(name,mixed)[url]['retrieval_method'],'hosted_web_citation')

    def test_cv_styles_and_aggregate_labels_do_not_become_fake_missing_training(self):
        import tempfile
        from storage import StageVivaStorage
        with tempfile.TemporaryDirectory() as folder:
            store=StageVivaStorage(folder+'/db.sqlite')
            f=facts([event(style='unknown')]); f['abilities']=[{'name':'jazz','present':True,'evidence':['Jazz*']}]
            dna={'disciplines':[{'discipline':'musical_theatre'},{'discipline':'jazz'}]}
            store.save_scoring_facts('artist','user',f,dna)
            a=store.get_evidence_assessment('artist','user',dna)
            self.assertFalse(any(e.get('id','').startswith('self-listed') for e in a['facts']['events']))
            dna['disciplines'].append({'discipline':'tap'})
            a=store.get_evidence_assessment('artist','user',dna)
            self.assertTrue(any(e.get('id')=='self-listed-tap' for e in a['facts']['events']))
            self.assertTrue(any('tap' in q['question'] for q in profile_fact_questions(a['facts'])))
            store.close()

    def test_known_cv_styles_do_not_trigger_a_global_repeat_question(self):
        import api
        f=facts([event(style='unknown')]); f['abilities']=[{'name':'jazz','present':True,'evidence':['Jazz*']}]
        assessment={'version':'career-dna-v1','status':'current','facts_status':'source_checked','facts':f,'styles':[]}
        store=Mock(); store.get_evidence_assessment.return_value=assessment; store.list_opportunity_dnas.return_value=[]
        dna={'identity':{'age':25,'gender':'female','nationality':'British','location':'London'},'eligibility':{'work_rights':'UK'},'preferences':{'availability':'Available now','relocation_preferences':'Yes, internationally','contract_preferences':['Paid company contract'],'preferred_countries':['Worldwide'],'location_priority':'Flexible preference'}}
        self.assertEqual(api._private_fact_questions('user',dna,store),[])
        f['abilities']=[]; f['events'][0]['style']='jazz'
        self.assertEqual(api._private_fact_questions('user',dna,store),[])


if __name__=='__main__': unittest.main()
