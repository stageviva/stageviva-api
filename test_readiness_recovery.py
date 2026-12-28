import copy
import unittest
from unittest.mock import patch

from opportunity_publication import prepare_publication, publication_reason
from opportunity_quality import application_pathway, VALID
from opportunity_intelligence import analyse_opportunity
from test_opportunity_imports import ready
import test_opportunity_imports as fixtures
from ai_safety import AIRequestsDisabledError


class ReadinessRecoveryTest(unittest.TestCase):
    def held(self, text):
        document = ready()
        field = lambda value, quote: {'value': value, 'evidence': [quote], 'confidence': 'high'}
        document['identity'].update(
            organisation=field('Example Entertainment', 'EXAMPLE ENTERTAINMENT'),
            title=field('Strong female dancers', 'Strong Female Dancers'),
            description=field('unknown', ''),
        )
        document['application'] = {'email': field('unknown', ''), 'application_url': field('unknown', '')}
        document['stageviva_review'].update(decision='NEEDS_VERIFICATION', extraction_decision=VALID,
            evidence=[], rejected_decision_evidence=[], blocking_reasons=[],
            required_content_version='complete-opportunity-v1', ready_for_publication=True,
            pathway={}, sources=[{'type': 'caption', 'url': 'stageviva-upload://test', 'text': text}])
        return document

    def test_literal_recruitment_and_email_recover_missing_role_quote_and_description(self):
        text = 'EXAMPLE ENTERTAINMENT\nURGENT\nSEEKING | x\nStrong Female Dancers - Tricks is a bonus\nTo Apply, please email:\ncasting@example.org'
        original = self.held(text)
        result = prepare_publication(original)
        self.assertIsNone(publication_reason(result))
        self.assertEqual(application_pathway(result)['target'], 'casting@example.org')
        self.assertEqual(result['application']['email']['value'], 'casting@example.org')
        self.assertIn('is recruiting strong female dancers', result['identity']['description']['value'])
        self.assertTrue(result['stageviva_review']['role_evidence_recovered_from_source'])
        self.assertEqual(original['identity']['description']['value'], 'unknown')

    def test_missing_title_is_created_from_literal_role_without_inventing_context(self):
        original = self.held('EXAMPLE ENTERTAINMENT is seeking ballet dancers. Apply by email to casting@example.org.')
        original['identity']['title'] = {'value': 'unknown', 'evidence': [], 'confidence': 'unknown'}
        result = prepare_publication(original)
        self.assertEqual(result['identity']['title']['value'], 'Ballet dancers')
        self.assertIsNone(publication_reason(result))

    def test_real_conflicts_rejected_roles_and_uncertain_ai_are_preserved(self):
        document = self.held('EXAMPLE ENTERTAINMENT is seeking Strong Female Dancers. Apply by email to casting@example.org.')
        for blocker in ({'conflicts':['Conflicting dates']}, {'rejected_decision_evidence':['fabricated role']},
                        {'extraction_decision':'NEEDS_VERIFICATION'}, {'blocking_reasons':['critical_requirements_unclear']}):
            held = copy.deepcopy(document)
            held['stageviva_review'].update(blocker)
            self.assertIsNotNone(publication_reason(prepare_publication(held)))
        for source in ('EXAMPLE ENTERTAINMENT is not seeking Strong Female Dancers.',
                       'EXAMPLE ENTERTAINMENT is hiring teachers for Strong Female Dancers.',
                       'EXAMPLE ENTERTAINMENT offers classes for Strong Female Dancers.'):
            self.assertIsNotNone(publication_reason(prepare_publication(self.held(source))))

    def test_other_employers_source_is_not_used_to_fill_this_announcement(self):
        document = self.held('EXAMPLE ENTERTAINMENT. Strong Female Dancers.')
        document['stageviva_review']['sources'].append({'type':'linked_page','url':'https://other.example.org/','text':'Other Company is seeking dancers. Apply to other@example.org.'})
        self.assertIsNotNone(publication_reason(prepare_publication(document)))

    def test_single_extraction_has_a_bounded_timeout_without_sdk_replay(self):
        with patch('opportunity_intelligence.reserve_ai_request'), patch('opportunity_intelligence.OpenAI', side_effect=RuntimeError('test stop')) as client:
            with self.assertRaisesRegex(RuntimeError, 'test stop'):
                analyse_opportunity('stageviva-upload://test', listing_text='Example Entertainment is seeking professional dancers. Apply to casting@example.org.')
        client.assert_called_once_with(timeout=120, max_retries=0)


class ImportRecoveryTest(unittest.TestCase):
    setUp = fixtures.ImportQueueTest.setUp
    tearDown = fixtures.ImportQueueTest.tearDown
    enqueue = fixtures.ImportQueueTest.enqueue
    process = fixtures.ImportQueueTest.process

    def test_one_transient_retry_resumes_same_job_without_duplicate_opportunity(self):
        job = self.enqueue()
        self.ai.side_effect = TimeoutError('provider detail must stay private')
        first = self.process()
        self.assertEqual(first['status'], 'paused')
        self.assertEqual(first['retry_count'], 1)
        self.assertGreater(first['retry_after'], 0)
        self.assertNotIn('private', first['message'])
        self.queue.update(job['id'], retry_after=1)
        self.queue.recover()
        self.ai.side_effect = None
        self.ai.return_value = ready()
        final = self.process()
        self.assertEqual(final['id'], job['id'])
        self.assertEqual(final['status'], 'published')
        self.assertEqual(self.ai.call_count, 2)
        self.assertEqual(len(self.storage.list_all_opportunities()), 1)

    def test_repeated_timeout_stops_after_one_automatic_retry(self):
        job = self.enqueue()
        self.ai.side_effect = TimeoutError()
        self.process()
        self.queue.update(job['id'], retry_after=1)
        self.queue.recover()
        final = self.process()
        self.assertEqual(final['status'], 'failed')
        self.assertEqual(final['retry_after'], 0)
        self.queue.recover()
        self.assertIsNone(self.queue.claim())
        self.assertEqual(self.ai.call_count, 2)

    def test_daily_budget_wait_resumes_but_config_and_historical_failures_do_not(self):
        job = self.enqueue()
        self.ai.side_effect = AIRequestsDisabledError('Daily safety limit reached')
        state = self.process()
        self.assertEqual(state['status'], 'paused')
        self.assertGreater(state['retry_after'], 0)
        self.queue.update(job['id'], retry_after=1)
        self.queue.recover()
        self.ai.side_effect = AIRequestsDisabledError('AI model is not allowed')
        state = self.process()
        self.assertEqual(state['retry_after'], 0)
        self.queue.recover()
        self.assertIsNone(self.queue.claim())
        self.queue.update(job['id'], status='failed', failure_code='analysis_timeout')
        self.queue.recover()
        self.assertEqual(self.queue.get(job['id'])['status'], 'failed')


class ImageMemoryTest(unittest.TestCase):
    def test_image_jobs_share_a_reentrant_lock_and_release_after_errors(self):
        from image_work import serial_image_work
        from concurrent.futures import ThreadPoolExecutor
        import time
        active = 0
        peak = 0
        @serial_image_work
        def inner():
            return 42
        @serial_image_work
        def outer():
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                time.sleep(.01)
                return inner()
            finally:
                active -= 1
        with ThreadPoolExecutor(max_workers=3) as executor:
            self.assertEqual(list(executor.map(lambda _: outer(), range(3))), [42, 42, 42])
        self.assertEqual(peak, 1)


if __name__ == '__main__':
    unittest.main()
