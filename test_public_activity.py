import json
import unittest
from datetime import datetime, timezone

from storage import StageVivaStorage
from public_activity import weekly_activity


class PublicActivityTest(unittest.TestCase):
    def test_only_recent_live_current_work_is_counted(self):
        storage = StageVivaStorage(':memory:')
        self.addCleanup(storage.close)
        now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        def add(key, created='2026-12-21T00:00:00+00:00', visible=1, hidden=None, title='Company dancer', **extra):
            document = {'identity': {'title': {'value': title}}, **extra}
            storage.connection.execute('INSERT INTO opportunities (id,listing_url,title,source_name,source_url,category,opportunity_json,created_at,updated_at,visible,hidden_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (key, 'https://example.org/'+key, title, 'test', 'https://example.org', 'test', json.dumps(document), created, now.isoformat(), visible, hidden))
        add('live')
        add('offset', created='2026-12-21T01:00:00+01:00')
        add('old', created='2026-12-20T23:59:59+00:00')
        add('future', created='2026-12-24T00:00:00+00:00')
        add('review', visible=0, hidden='review')
        add('hidden', hidden='manual')
        add('binned', stageviva_admin={'deleted': True})
        add('expired', dates={'application_deadline': {'value': '2026-12-22'}})
        add('school', title='Summer school')
        add('teacher', title='Dance teacher')
        result = weekly_activity(storage, now)
        self.assertEqual(result['opportunities_added_this_week'], 2)
        self.assertEqual(result['week_start'], '2026-12-21T00:00:00+00:00')
        self.assertEqual(set(result), {'opportunities_added_this_week', 'week_start', 'as_of', 'timezone'})

    def test_empty_catalogue_is_zero(self):
        storage = StageVivaStorage(':memory:')
        self.addCleanup(storage.close)
        self.assertEqual(weekly_activity(storage)['opportunities_added_this_week'], 0)
