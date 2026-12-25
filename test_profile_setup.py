import json
import tempfile
import unittest
from unittest.mock import Mock

from profile_setup import apply_basic, language_names, nationalities, limit_questions, record_followups, save_intake, read_intake
from evidence_scoring import profile_fact_questions, apply_fact_answers
from test_career_dna import event, facts
from storage import StageVivaStorage


class ProfileSetupTest(unittest.TestCase):
    def test_paid_question_is_bounded_and_no_dance_interview_per_credit(self):
        f = facts([event(id=str(n), kind='unclear', style='unknown', paid=None) for n in range(20)])
        questions = profile_fact_questions(f)
        self.assertEqual(len(questions), 1)
        self.assertEqual(questions[0]['options'], ['Yes', 'No'])
        self.assertIn('paid?', questions[0]['question'])
        updated, count = apply_fact_answers(f, [{'id': questions[0]['id'], 'answer': 'No'}])
        self.assertEqual(count, 1)
        self.assertEqual(updated['events'][0]['kind'], 'unclear')
        self.assertFalse(updated['events'][0]['paid'])
        doc = {}
        record_followups(doc, [{'id': questions[0]['id'], 'answer': 'No'}], questions)
        self.assertEqual(limit_questions(profile_fact_questions(updated), doc), [])

    def test_five_followups_total_not_endless_batches(self):
        questions = [{'id': f'field-{n}', 'question': 'Missing fact'} for n in range(12)]
        doc = {}
        first = limit_questions(questions, doc)
        self.assertEqual(len(first), 5)
        record_followups(doc, [{'id': q['id'], 'answer': 'Confirmed'} for q in first[:3]], first)
        second = limit_questions(questions, doc)
        self.assertEqual(len(second), 2)
        record_followups(doc, [{'id': q['id'], 'answer': 'Confirmed'} for q in second], second)
        self.assertEqual(limit_questions(questions, doc), [])
        record_followups(doc, [{'id': 'forged', 'answer': 'yes'}], first)
        self.assertNotIn('forged', doc['profile_followup_answered'])

    def test_multi_values_round_trip_preserves_language_proficiency_and_deletions(self):
        doc = {'languages': [{'language': 'English', 'proficiency': 'native', 'evidence': 'CV native English'}]}
        doc = apply_basic(doc, 'languages', json.dumps(['English', 'French', 'Spanish', 'Italian', 'German', 'Greek', 'Irish', 'Welsh']))
        self.assertEqual(len(language_names(doc)), 8)
        self.assertEqual(doc['languages'][0]['proficiency'], 'native')
        doc = apply_basic(doc, 'languages', '["French"]')
        self.assertEqual(language_names(doc), ['French'])
        doc = apply_basic(doc, 'nationality', '["United Kingdom", "Ireland"]')
        self.assertEqual(nationalities(doc['identity']), ['United Kingdom', 'Ireland'])
        self.assertNotIn('work_rights', doc.get('eligibility', {}))
        doc = apply_basic(doc, 'nationality', '[]')
        self.assertEqual(nationalities(doc['identity']), [])
        self.assertEqual(doc['identity']['nationality'], '')

    def test_optional_styles_have_no_self_assigned_level(self):
        doc = apply_basic({}, 'all_disciplines', '["Jazz", "Tap"]')
        self.assertTrue(doc['disciplines_reviewed'])
        self.assertTrue(all(r['level'] == 'unknown' for r in doc['disciplines']))
        with self.assertRaises(ValueError):
            apply_basic({}, 'all_disciplines', '["Jazz", "No other styles"]')

    def test_cv_known_language_and_nationality_are_not_asked_again(self):
        import api
        dna = {'identity': {'age': 25, 'gender': 'female', 'nationality': 'British', 'location': 'London'}, 'languages': [{'language': 'English'}]}
        questions = api._matching_profile_questions(dna)
        self.assertNotIn('nationality', {q['id'] for q in questions})
        self.assertNotIn('languages', {q['id'] for q in questions})

    def test_multi_value_answer_does_not_detach_later_preference_updates(self):
        import api
        doc, count = api._apply_profile_answers_locally({}, [
            {'id': 'languages', 'answer': '["English", "Spanish"]'},
            {'id': 'availability', 'answer': 'Available now'},
            {'id': 'nationality', 'answer': '["Ireland"]'},
            {'id': 'relocation', 'answer': 'Yes, internationally'},
        ])
        self.assertEqual(count, 4)
        self.assertEqual(doc['preferences']['availability'], 'Available now')
        self.assertEqual(doc['preferences']['relocation_preferences'], 'Yes, internationally')
        self.assertEqual(nationalities(doc['identity']), ['Ireland'])

    def test_intake_before_during_and_after_cv_readiness(self):
        with tempfile.TemporaryDirectory() as folder:
            s = StageVivaStorage(folder+'/db.sqlite')
            user = s.create_user('profile-setup@example.com', 'unused-test-hash', 'Test')
            uid = user['id']
            save_intake(s, uid, [{'id': 'languages', 'answer': '["English", "Spanish"]'}])
            self.assertIsNone(s.get_artist_for_user(uid))
            self.assertIn('languages', read_intake(s, uid)['pending'])
            s.connection.execute("INSERT INTO cv_analysis_jobs(user_id,status,started_at) VALUES (?, 'processing','2026-12-24')", (uid,))
            s.connection.commit()
            s.upsert_artist_for_user(uid, {'identity': {'name': 'CV Name', 'nationality': 'British'}, 'languages': [{'language': 'English', 'proficiency': 'native', 'evidence': 'CV'}]})
            save_intake(s, uid, [{'id': 'nationality', 'answer': '["Ireland", "United Kingdom"]'}])
            self.assertEqual(s.get_artist_for_user(uid)['dna']['identity']['nationality'], 'British')
            s.mark_cv_profile_ready(uid)
            save_intake(s, uid)
            dna = s.get_artist_for_user(uid)['dna']
            self.assertEqual(dna['identity']['name'], 'CV Name')
            self.assertEqual(nationalities(dna['identity']), ['Ireland', 'United Kingdom'])
            self.assertEqual(dna['languages'][0]['proficiency'], 'native')
            self.assertEqual(language_names(dna), ['English', 'Spanish'])
            self.assertEqual(read_intake(s, uid)['pending'], {})
            save_intake(s, uid, [{'id': 'availability', 'answer': 'Available now'}])
            self.assertEqual(s.get_artist_for_user(uid)['dna']['preferences']['availability'], 'Available now')
            s.delete_user_account(uid)
            self.assertEqual(read_intake(s, uid), {})
            s.close()


if __name__ == '__main__':
    unittest.main()
