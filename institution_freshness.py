"""Cache freshness never bypasses source verification or owner locks."""

from datetime import datetime, timezone, timedelta


def stale(metadata, now=None):
    if metadata.get("locked"):
        return False
    raw = metadata.get("researched_at") or metadata.get("updated_at")
    if not raw:
        return False  # Historical reports refresh through their existing verifier migration.
    try:
        researched = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return True
    if researched.tzinfo is None:
        researched = researched.replace(tzinfo=timezone.utc)
    lifetime = 365 if metadata.get("institution_kind") == "school" else 183
    return (now or datetime.now(timezone.utc)) - researched >= timedelta(days=lifetime)
