import json
import unittest
from unittest.mock import patch
import api
import test_api as base
from test_opportunity_imports import ready
from opportunity_publication import prepare_publication
from opportunity_quality import application_pathway
from opportunity_review import publication_issues
from storage import merge_opportunity_updates


class AdminPublicationTest(unittest.TestCase):
    def setUp(self):
        base.ApiTest.setUp(self)
        worker = patch.object(api, '_start_import_worker', return_value=None)
        worker.start()
        self.addCleanup(worker.stop)
    tearDown = base.ApiTest.tearDown
    register = base.ApiTest.register

    def test_email_only_publish_and_hidden_incomplete_save(self):
        token = self.register('admin-publish@example.org', 'Owner')
        headers = {'Authorization': f'Bearer {token}'}
        with patch.dict(api.os.environ, {'STAGEVIVA_ADMIN_EMAILS': 'admin-publish@example.org'}), patch.object(api, '_start_import_worker'):
            body = {'title':'Company contemporary dancers', 'role_summary':'Contract', 'description':'Paid professional dance employment with a contemporary company.', 'application_email':'casting@company.org', 'visible':True}
            response = self.client.post('/admin/opportunities', headers=headers, json=body)
            self.assertEqual(response.status_code, 201, response.text)
            oid = response.json()['id']
            item = self.client.get('/admin/opportunities', headers=headers).json()[0]
            self.assertEqual(item['publication_issues'], [])
            self.assertEqual(item['application_email'], 'casting@company.org')
            self.assertEqual(item['listing_url'], '')
            draft = self.client.post('/admin/opportunities', headers=headers, json={'title':'Unfinished company dancers', 'visible':False})
            self.assertEqual(draft.status_code, 201, draft.text)
            blocked = self.client.patch('/admin/opportunities/'+draft.json()['id'], headers=headers, json={'visible':True})
            self.assertEqual(blocked.status_code, 422)
            self.assertIn('description', str(blocked.json()))
            saved = self.client.patch('/admin/opportunities/'+oid, headers=headers, json={'visible':False,'description':''})
            self.assertEqual(saved.status_code, 200, saved.text)

    def test_reference_is_retained_even_when_role_needs_review(self):
        document = ready()
        document['stageviva_review'].update(decision='NEEDS_REVIEW',pathway={})
        fixed = prepare_publication(document, 'https://company.org/')
        self.assertEqual(fixed['source']['official_url']['value'], 'https://company.org/')
        self.assertNotEqual(fixed['stageviva_review']['decision'], 'VALID_DANCER_OPPORTUNITY')
        confirmed = merge_opportunity_updates(fixed, {'review_confirmed':True})
        self.assertTrue(application_pathway(confirmed))

    def test_changing_only_application_does_not_clear_role_conflicts(self):
        document = ready()
        document['stageviva_review'].update(pathway={},conflicts=['Two different deadlines'])
        fixed = merge_opportunity_updates(document, {'application_email':'casting@company.org'})
        self.assertEqual(application_pathway(fixed)['kind'], 'email')
        self.assertIn('source_conflict', [v['code'] for v in publication_issues(fixed)])

    def test_current_import_message_does_not_repeat_missing_website(self):
        from opportunity_imports import ImportQueue
        document = ready()
        document['stageviva_review'].update(decision='NEEDS_REVIEW',pathway={})
        job = dict(id='one',source_url='',status='review',message='Old message: add a website',opportunity_id='op',matching_status='',created_at=1,updated_at=2,reference_url='https://company.org/',opportunity_json=json.dumps(document),caption='',source_complete=1,images_json='[]')
        public = ImportQueue.public(job)
        self.assertNotIn('Old message', public['message'])
        self.assertNotIn('Add an application email OR', public['message'])
        self.assertIn('Confirm', public['message'])

    def test_existing_url_rebinds_without_a_second_confirmation(self):
        document = ready()
        document["stageviva_review"].update(pathway={}, blocking_reasons=["application_missing"], ready_for_publication=False)
        document["application"] = {"application_url": {"value": "www.company.org/auditions", "evidence": ["original"]}}
        result = prepare_publication(document)
        self.assertEqual(application_pathway(result)["target"], "https://www.company.org/auditions")
        self.assertEqual(publication_issues(result), [])
        self.assertEqual(result["application"]["application_url"]["evidence"], ["original"])
        self.assertEqual(document["application"]["application_url"]["value"], "www.company.org/auditions")

    def test_preview_and_bin_are_admin_only_reversible_and_do_not_republish(self):
        token = self.register('admin-preview@example.org', 'Owner')
        headers = {'Authorization': f'Bearer {token}'}
        body = {'title':'Company jazz dancers', 'role_summary':'Contract', 'description':'Paid professional dance employment with a jazz company.', 'application_email':'casting@company.org', 'visible':True}
        with patch.dict(api.os.environ, {'STAGEVIVA_ADMIN_EMAILS': 'admin-preview@example.org'}):
            response = self.client.post('/admin/opportunities', headers=headers, json=body)
            self.assertEqual(response.status_code, 201, response.text)
            oid = response.json()['id']
            path = '/admin/opportunities/' + oid
            preview = self.client.post(path+'/preview', headers=headers, json={'title':'Unsaved preview title'})
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()['role'], 'Unsaved preview title')
            self.assertNotEqual(self.client.get('/admin/opportunities', headers=headers).json()[0]['title'], 'Unsaved preview title')
            deleted = self.client.delete(path, headers=headers)
            self.assertEqual(deleted.status_code, 200, deleted.text)
            self.assertEqual(self.client.get('/admin/opportunities', headers=headers).json(), [])
            binned = self.client.get('/admin/opportunities?include_deleted=true', headers=headers).json()[0]
            self.assertFalse(binned['visible'])
            self.assertTrue(binned['opportunity']['stageviva_admin']['deleted'])
            self.assertEqual(self.client.patch(path, headers=headers, json={'visible':True}).status_code, 409)
            restored = self.client.post(path+'/restore', headers=headers)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertFalse(self.client.get('/admin/opportunities', headers=headers).json()[0]['visible'])
        self.assertEqual(self.client.delete(path, headers=headers).status_code, 403)
        self.assertEqual(self.client.post(path+'/restore', headers=headers).status_code, 403)
        self.assertEqual(self.client.post(path+'/preview', headers=headers, json={}).status_code, 403)

    def test_listing_link_shown_by_editor_is_persisted_by_publish_without_retyping(self):
        from opportunity_discovery import DiscoveredOpportunity
        token = self.register('admin-listing@example.org', 'Owner')
        headers = {'Authorization': f'Bearer {token}'}
        url = 'https://allcasting.com/castingcall/327583'
        document = ready()
        document['stageviva_review'].update(pathway={}, blocking_reasons=['application_missing'], ready_for_publication=False)
        document['application'] = {'application_url': {'value':'unknown'}, 'email': {'value':'unknown'}}
        storage = api.StageVivaStorage(api.DATABASE_PATH)
        oid = storage.upsert_opportunity(DiscoveredOpportunity('Company dancers', url, 'Synthetic casting source', url, 'dance'), document, hidden_reason='unverified_application')
        storage.close()
        with patch.dict(api.os.environ, {'STAGEVIVA_ADMIN_EMAILS': 'admin-listing@example.org'}):
            record = self.client.get('/admin/opportunities', headers=headers).json()[0]
            self.assertEqual(record['official_url'], url)
            self.assertEqual(record['publication_issues'], [])
            self.assertEqual(record['opportunity']['application']['application_url']['value'], url)
            preview = self.client.post('/admin/opportunities/'+oid+'/preview', headers=headers, json={})
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()['application']['url'], url)
            storage = api.StageVivaStorage(api.DATABASE_PATH)
            self.assertEqual(storage.get_opportunity_for_admin(oid)['opportunity']['application']['application_url']['value'], 'unknown')
            storage.close()
            response = self.client.patch('/admin/opportunities/'+oid, headers=headers, json={'visible':True, 'opportunity': document, 'title':'Company contemporary dancers'})
            self.assertEqual(response.status_code, 200, response.text)
        storage = api.StageVivaStorage(api.DATABASE_PATH)
        saved = storage.get_opportunity_for_admin(oid)
        self.assertTrue(saved['visible'])
        self.assertEqual(application_pathway(saved['opportunity'])['target'], url)
        storage.close()

    def test_listing_fallback_does_not_replace_an_explicit_link_or_confirm_role(self):
        document = ready()
        document['stageviva_review'].update(pathway={}, decision='NEEDS_REVIEW')
        document['application'] = {'application_url': {'value':'unknown'}}
        result = api._prepare_admin_opportunity({'opportunity': document, 'listing_url':'https://allcasting.com/castingcall/327583'})
        self.assertEqual(result['stageviva_review']['decision'], 'NEEDS_REVIEW')
        self.assertIn('role_review', [issue['code'] for issue in publication_issues(result)])
        document['application']['application_url']['value'] = 'broken explicit link'
        result = api._prepare_admin_opportunity({'opportunity': document, 'listing_url':'https://allcasting.com/castingcall/327583'})
        self.assertEqual(result['application']['application_url']['value'], 'broken explicit link')
        for url in ('https://allcasting.com/', 'https://127.0.0.1/apply', 'https://example.org/login'):
            document['application']['application_url']['value'] = 'unknown'
            result = api._prepare_admin_opportunity({'opportunity': document, 'listing_url':url})
            self.assertEqual(result['application']['application_url']['value'], 'unknown')

    def test_screenshot_check_is_owner_scoped_and_never_analyses_or_publishes(self):
        from opportunity_imports import ImportQueue
        from test_opportunity_imports import screenshot
        from opportunity_screenshots import ScreenshotReadError
        token = self.register('admin-reader@example.org', 'Owner')
        headers = {'Authorization': f'Bearer {token}'}
        owner = self.client.get('/me', headers=headers).json()['id']
        storage = api.StageVivaStorage(api.DATABASE_PATH)
        queue = ImportQueue(storage, api.IMPORTS_DIR)
        job = queue.enqueue(owner, 'reader_check_123', '', '', True, [screenshot()])
        storage.close()
        path = '/admin/opportunity-imports/'+job['id']+'/screenshots/0/check'
        self.assertEqual(self.client.post(path, headers=headers).status_code, 403)
        with patch.dict(api.os.environ, {'STAGEVIVA_ADMIN_EMAILS': 'admin-reader@example.org'}), patch('opportunity_screenshots.read_screenshot', return_value='Company dancers. Apply to casting@example.org.') as reader, patch.object(api, 'analyse_opportunity') as analyser:
            response = self.client.post(path, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['status'], 'read')
            analyser.assert_not_called()
            self.assertEqual(self.client.post(path.replace('/0/check','/99/check'), headers=headers).status_code, 404)
            reader.side_effect = ScreenshotReadError('screenshot_read_timeout', 'The reader timed out; the image is saved.')
            response = self.client.post(path, headers=headers)
            self.assertEqual(response.json()['code'], 'screenshot_read_timeout')
        storage = api.StageVivaStorage(api.DATABASE_PATH)
        self.assertEqual(ImportQueue(storage, api.IMPORTS_DIR).get(job['id'])['status'], 'queued')
        self.assertEqual(storage.list_all_opportunities(), [])
        storage.close()
