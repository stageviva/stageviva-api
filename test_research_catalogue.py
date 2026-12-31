import json
import unittest
from test_research_drafts import ResearchDraftTest
from storage import StageVivaStorage

class CatalogueTest(unittest.TestCase):
    setUp = ResearchDraftTest.setUp
    prepare = ResearchDraftTest.prepare
    enable = ResearchDraftTest.enable
    body = ResearchDraftTest.body
    post = ResearchDraftTest.post

    def test_grant_promotion_idempotency_hidden_and_revocation(self):
        self.prepare()
        self.enable(create_drafts=True)
        draft=self.post().json()['draft']
        url=f"/research/drafts/{draft['id']}/catalogue"
        body={'revision':draft['revision']}
        self.assertEqual(self.client.post(url,headers=self.reader_headers,json=body).status_code,403)
        self.enable(manage_catalogue=True)
        self.assertEqual(self.client.post(url,headers=self.reader_headers,json={'revision':'stale'}).status_code,409)
        result=self.client.post(url,headers=self.reader_headers,json=body)
        self.assertEqual(result.status_code,200,result.text)
        self.assertTrue(self.client.post(url,headers=self.reader_headers,json=body).json()['already_created'])
        store=StageVivaStorage(self.database)
        item=store.get_opportunity_for_admin(result.json()['opportunity_id'])
        self.assertFalse(item['visible'])
        self.assertEqual(item['opportunity']['stageviva_workflow']['styles'][0]['score'],75)
        store.close()
        self.enable(manage_catalogue=False)
        self.assertEqual(self.client.post(url,headers=self.reader_headers,json=body).status_code,403)

    def test_removal_revision_reason_and_restore(self):
        self.prepare();self.enable(create_drafts=True,manage_catalogue=True)
        import api
        from opportunity_imports import ImportQueue
        store=StageVivaStorage(self.database)
        store.connection.execute("DROP TABLE opportunity_imports")
        store.connection.commit()
        ImportQueue(store,api.IMPORTS_DIR)
        store.close()
        draft=self.post().json()['draft']
        oid=self.client.post(f"/research/drafts/{draft['id']}/catalogue",headers=self.reader_headers,json={'revision':draft['revision']}).json()['opportunity_id']
        detail=self.client.get('/research/opportunities/'+oid,headers=self.reader_headers).json()
        url='/research/opportunities/'+oid+'/retire'
        body={'revision':detail['workspace']['revision'],'reason':'duplicate','evidence':'Same company, role, season and original announcement.'}
        self.assertEqual(self.client.post(url,headers=self.reader_headers,json=body).status_code,422)
        body['duplicate_of']=self.opportunity_id
        stale={**body,'revision':'stale'}
        self.assertEqual(self.client.post(url,headers=self.reader_headers,json=stale).status_code,409)
        result=self.client.post(url,headers=self.reader_headers,json=body)
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(self.client.get('/research/opportunities/'+oid,headers=self.reader_headers).status_code,404)
        store=StageVivaStorage(self.database)
        item=store.get_opportunity_for_admin(oid)
        self.assertTrue(item['opportunity']['stageviva_admin']['deleted'])
        self.assertEqual(item['opportunity']['stageviva_admin']['research_removal_audit'][0]['reason'],'duplicate')
        self.assertTrue(store.bin_opportunity(oid,restore=True))
        self.assertFalse(store.get_opportunity_for_admin(oid)['visible'])
        store.close()
