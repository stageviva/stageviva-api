"""Anonymous catalogue activity; no listing details, personal data or AI calls."""
import json
from datetime import datetime, timedelta, timezone

from opportunity_lifecycle import is_current_opportunity
from opportunity_policy import is_school_or_training_opportunity, is_non_performer_opportunity


def weekly_activity(storage, now=None):
    now = now or datetime.now(timezone.utc)
    start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    # Project only the fields needed by existing catalogue guards. Never load
    # screenshot/caption evidence blobs or expose Premium listing details.
    rows = storage.connection.execute("""
        SELECT json_object(
          'identity', json_extract(opportunity_json, '$.identity'),
          'dates', json_extract(opportunity_json, '$.dates'),
          'status', json_extract(opportunity_json, '$.status'),
          'stageviva_review', json_object('decision', json_extract(opportunity_json, '$.stageviva_review.decision')),
          'contract_and_compensation', json_extract(opportunity_json, '$.contract_and_compensation')
        ) AS document
        FROM opportunities
        WHERE visible=1 AND COALESCE(hidden_reason,'')=''
          AND COALESCE(json_extract(opportunity_json,'$.stageviva_admin.deleted'),0)=0
          AND julianday(created_at)>=julianday(?) AND julianday(created_at)<=julianday(?)
    """, (start.isoformat(), now.isoformat()))
    count = 0
    for row in rows:
        document = json.loads(row['document'])
        # Null JSON sections are valid for older imported records.
        document = {key: value for key, value in document.items() if value is not None}
        if (is_current_opportunity(document, today=now.date())
                and not is_school_or_training_opportunity(document)
                and not is_non_performer_opportunity(document)):
            count += 1
    return {'opportunities_added_this_week': count, 'week_start': start.isoformat(),
            'as_of': now.isoformat(), 'timezone': 'UTC'}
