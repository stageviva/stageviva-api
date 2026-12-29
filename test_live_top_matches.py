"""Synthetic records only: live Basic access and Premium access stay consistent."""
import json
import unittest
from unittest.mock import patch
import api
from contextlib import closing
import test_launch_repairs as base

class LiveTopMatchesTest(unittest.TestCase):
    setUp=base.LaunchFeedTest.setUp
    tearDown=base.LaunchFeedTest.tearDown
    register=base.LaunchFeedTest.register
    seed_tracker_opportunity=base.LaunchFeedTest.seed_tracker_opportunity
    prepare=base.LaunchFeedTest.prepare
    seed=base.LaunchFeedTest.seed

    def free_ids(self, url="/matches"):
        response=self.client.get(url,headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        return {r['opportunity_id'] for r in response.json() if not r.get('locked')}

    def test_new_higher_match_enters_without_waiting_and_replaces_the_third(self):
        self.prepare()
        for key,score in [('first',90),('second',80),('third',70),('fourth',60)]:self.seed(key,score)
        self.assertEqual(self.free_ids(),{'first','second','third'})
        self.seed('new',95)
        self.assertEqual(self.free_ids(),{'new','first','second'})
        self.assertEqual(self.client.get('/opportunities/new',headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/opportunities/third',headers=self.headers).status_code,403)
        self.seed('lower',50)
        self.assertEqual(self.free_ids(),{'new','first','second'})

    def test_snapshot_and_filters_cannot_change_the_free_selection(self):
        self.prepare()
        for key,score in [('first',90),('second',80),('third',70),('fourth',60)]:self.seed(key,score)
        with closing(api.StageVivaStorage(api.DATABASE_PATH)) as store:
            store.weekly_released_match_ids(self.user_id,api._weekly_release_start(),['fourth'])
            doc=store.get_opportunity_for_admin('fourth')['opportunity']
            doc['identity']['opportunity_type']={'value':'Agency representation'}
            store.connection.execute('UPDATE opportunities SET opportunity_json=? WHERE id=?',(json.dumps(doc),'fourth'))
            store.connection.commit()
        self.assertEqual(self.free_ids(),{'first','second','third'})
        self.assertEqual(self.free_ids('/matches?categories=agency'),set())

    def test_expired_and_unconfirmed_matches_are_not_free_and_replacement_is_immediate(self):
        self.prepare()
        for key,score in [('first',90),('second',80),('third',70),('fourth',60)]:self.seed(key,score)
        self.seed('insufficient',100,insufficient=True)
        with closing(api.StageVivaStorage(api.DATABASE_PATH)) as store:
            doc=store.get_opportunity_for_admin('first')['opportunity']
            doc['dates']['application_deadline']={'value':'2000-01-01'}
            store.connection.execute('UPDATE opportunities SET opportunity_json=? WHERE id=?',(json.dumps(doc),'first'))
            store.connection.commit()
        self.assertEqual(self.free_ids(),{'second','third','fourth'})

    def test_ties_do_not_rotate_and_premium_keeps_access_to_more_than_ten(self):
        self.prepare()
        for i in range(12):self.seed('first' if i==0 else f'role-{i:02}',80)
        self.assertEqual(self.free_ids(),self.free_ids())
        self.assertEqual(len(self.free_ids()),3)
        with closing(api.StageVivaStorage(api.DATABASE_PATH)) as store:store.update_membership_tier(self.user_id,'pro')
        self.assertEqual(len(self.free_ids()),12)
        self.assertEqual(self.client.get('/opportunities/role-11',headers=self.headers).status_code,200)

    def test_notifications_for_the_current_free_matches_open_without_premium(self):
        self.prepare()
        for key,score in [('first',90),('second',80),('third',70),('fourth',60)]:self.seed(key,score)
        with closing(api.StageVivaStorage(api.DATABASE_PATH)) as store:
            artist=store.get_artist_for_user(self.user_id)
            for key,score in [('first',90),('fourth',60)]:store.queue_notification(artist['id'],key,{'overall':{'match_score':score,'recommendation':'good_match'}})
        rows=self.client.get('/notifications',headers=self.headers).json()
        by_id={row['opportunity_id']:row for row in rows}
        self.assertFalse(by_id['first']['locked'])
        self.assertTrue(by_id['fourth']['locked'])

if __name__=='__main__':unittest.main()
