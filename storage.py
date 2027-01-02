"""SQLite persistence for StageViva's first end-to-end pipeline."""

from __future__ import annotations

import hashlib
import copy
import json
import os
import re
import sqlite3
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from opportunity_discovery import DiscoveredOpportunity
from opportunity_lifecycle import opportunity_deadline
from artist_profile import normalise_profile
from applicant_eligibility import apply_us_applicant_guard
from opportunity_source_facts import complete_source_facts
from style_assessment import FIELD as NUMERIC_STYLE_FIELD, VERSION as NUMERIC_STYLE_VERSION, assessment_fingerprint, normalise_assessment
from evidence_scoring import (FACTS_FIELD, VERSION as EVIDENCE_VERSION, CONFIG as SCORING_CONFIG, document_signature,
                              legacy_facts, assess_artist, assess_opportunity, name_key, style_key, scoring_style,
                              institution_tier as institution_tier_for_storage)
from institution_research import ACTOR as RESEARCH_ACTOR, VERSION as RESEARCH_VERSION, research_pairs, requires_company_score


def norm_institution_unknown(value):
    return str(value or "").strip().casefold() in {"", "unknown", "not specified", "n/a", "none"}


def merge_opportunity_updates(opportunity: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Apply the complete admin-editable field set without losing evidence metadata."""
    result = copy.deepcopy(updates.get("opportunity") or opportunity)

    def set_value(path: tuple[str, ...], value: Any) -> None:
        target: dict[str, Any] = result
        for key in path[:-1]:
            child = target.get(key)
            if not isinstance(child, dict):
                child = {}
                target[key] = child
            target = child
        field = target.get(path[-1])
        if isinstance(field, dict) and "value" in field:
            field["value"] = value
        else:
            target[path[-1]] = {"value": value}

    paths = {
        "title": ("identity", "title"), "organisation": ("identity", "organisation"),
        "role_summary": ("identity", "opportunity_type"), "description": ("identity", "description"),
        "country": ("location", "country"), "location": ("location", "city"),
        "venue": ("location", "venue"), "audition_locations": ("location", "audition_locations"),
        "remote_application": ("location", "remote_application"), "published": ("dates", "published"),
        "deadline": ("dates", "application_deadline"), "audition_dates": ("dates", "audition_dates"),
        "contract_start": ("dates", "contract_start"), "contract_end": ("dates", "contract_end"),
        "styles": ("requirements", "styles"), "techniques": ("requirements", "techniques"),
        "experience_required_level": ("requirements", "experience", "required_level"),
        "professional_experience_required": ("requirements", "experience", "professional_experience_required"),
        "roles_or_ranks": ("requirements", "experience", "roles_or_ranks"),
        "age_requirement": ("requirements", "physical", "age_requirement"),
        "height_requirement": ("requirements", "physical", "height_requirement"),
        "gender_requirement": ("requirements", "physical", "gender_requirement"),
        "other_requirements": ("requirements", "physical", "other_requirements"),
        "languages": ("requirements", "languages"), "work_rights_or_visa": ("requirements", "work_rights_or_visa"),
        "contract_type": ("contract_and_compensation", "contract_type"),
        "duration": ("contract_and_compensation", "duration"),
        "compensation": ("contract_and_compensation", "compensation"),
        "accommodation": ("contract_and_compensation", "accommodation"),
        "travel": ("contract_and_compensation", "travel"),
        "visa_support": ("contract_and_compensation", "visa_support"),
        "application_method": ("application", "method"), "official_url": ("application", "application_url"),
        "application_email": ("application", "email"), "application_materials": ("application", "materials"),
        "audition_fee": ("application", "audition_fee"),
    }
    for key, path in paths.items():
        if key in updates:
            set_value(path, updates[key])
    if "official_url" in updates:
        set_value(("source", "official_url"), updates["official_url"])
    experience_path = ("requirements", "experience")
    if any(_document_text(result, *experience_path, key) != _document_text(opportunity, *experience_path, key)
           for key in ("required_level", "professional_experience_required", "roles_or_ranks")):
        experience = result.get("requirements", {}).get("experience")
        if isinstance(experience, dict):
            experience.pop("criteria", None)
    from opportunity_quality import normalize_application_fields
    normalize_application_fields(result)
    review = result.get("stageviva_review", {})
    pathway = review.get("pathway", {})
    if pathway:
        path = ("application", "email" if pathway["kind"] == "email" else "application_url")
        target = _document_text(result, *path)
        if (pathway["kind"] == "official_website"
                and target == _document_text(opportunity, *path)
                and target in {"", "unknown"}):
            target = _document_text(result, "source", "official_url")
        if target != pathway.get("target"):
            review["previous_pathway"] = review.pop("pathway")
    # Refresh the route after an intentional admin edit without overriding
    # the role assessment or any remaining source conflicts.
    from opportunity_quality import VALID, application_from_fields
    from opportunity_publication import prepare_publication
    application_changed = any(_document_text(result, *path) != _document_text(opportunity, *path)
        for path in (("application", "email"), ("application", "application_url"), ("source", "official_url")))
    if application_changed:
        result.setdefault("stageviva_admin", {})["application_edited"] = True
    if review.get("decision") == VALID and application_changed:
        review["pathway"] = application_from_fields(result)
        result = prepare_publication(result)
    if updates.get("review_confirmed"):
        from opportunity_quality import confirm_editorial_review
        confirm_editorial_review(result)
    admin = result.setdefault("stageviva_admin", {})
    if "track" in updates:
        admin["track"] = updates["track"]
    if "categories" in updates:
        admin["categories"] = updates["categories"]
    return result


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _stable_id(prefix: str, value: str) -> str:
    return f"{prefix}_{hashlib.sha256(value.encode('utf-8')).hexdigest()[:24]}"


def _redact_source_run_value(value: Any) -> Any:
    """Keep old source-run records from exposing credentials in API responses."""
    if isinstance(value, str):
        return re.sub(r"(access_token=)[^&\s]+", r"\1[redacted]", value, flags=re.IGNORECASE)
    if isinstance(value, list):
        return [_redact_source_run_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_source_run_value(item) for key, item in value.items()}
    return value


def _document_text(document: dict[str, Any], *path: str) -> str:
    value: Any = document
    for key in path:
        if not isinstance(value, dict):
            return ""
        value = value.get(key)
    if isinstance(value, dict):
        value = value.get("value", "")
    return str(value or "").strip()


def _known_text(value: str) -> bool:
    return bool(value.strip()) and value.strip().lower() not in {"unknown", "not specified", "n/a"}


def _generic_application_url(value: str) -> bool:
    """Shared home, advert and login pages do not identify an individual role."""
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/").lower()
    if not path:
        return True
    if host == "entertainersworldwide.com" and path == "/user/gigs.php" and not parsed.query:
        return True
    if host in {"facebook.com", "instagram.com"}:
        return not any(part in path for part in ("/posts/", "/p/", "/reel/", "/reels/", "/videos/", "/permalink/"))
    return False


def _canonical_url(opportunity: dict[str, Any], fallback: str) -> str:
    for value in (
        _document_text(opportunity, "application", "application_url"),
        _document_text(opportunity, "source", "official_url"),
        fallback,
    ):
        if value.startswith(("https://", "http://")) and not _generic_application_url(value):
            from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
            parsed = urlsplit(value.rstrip("/").lower())
            query = [(key, val) for key, val in parse_qsl(parsed.query, keep_blank_values=True)
                     if not key.startswith("utm_") and key not in {"fbclid", "gclid", "igsh", "mc_cid", "mc_eid"}]
            return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(sorted(query)), ""))
    return ""


def _title_tokens(value: str) -> set[str]:
    return {
        token for token in re.findall(r"[a-z0-9]+", value.lower())
        if len(token) > 2 and token not in {"the", "and", "for", "with", "from", "are", "that"}
    }


def _same_live_opportunity(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Identify reposts of one casting without merging distinct roles blindly."""
    first_opportunity = first["opportunity"]
    second_opportunity = second["opportunity"]
    first_url = _canonical_url(first_opportunity, str(first["listing_url"]))
    second_url = _canonical_url(second_opportunity, str(second["listing_url"]))
    shared_url = bool(first_url and first_url == second_url)
    for path in (("identity", "organisation"), ("location", "city"), ("location", "country"),
                 ("dates", "application_deadline"), ("dates", "audition_dates"),
                 ("dates", "contract_start"), ("requirements", "physical", "gender_requirement"),
                 ("requirements", "experience", "roles_or_ranks")):
        left, right = (_document_text(value, *path).casefold() for value in (first_opportunity, second_opportunity))
        if _known_text(left) and _known_text(right) and left != right:
            return False
    first_role = _document_text(first_opportunity, "identity", "title").casefold()
    second_role = _document_text(second_opportunity, "identity", "title").casefold()
    if shared_url and _known_text(first_role) and first_role == second_role:
        return True

    # Some boards create two URLs for the same casting. Only merge these when
    # the source, deadline, city and most of the advertised title agree.
    if str(first["source_name"]).casefold() != str(second["source_name"]).casefold():
        return False
    first_deadline = _document_text(first_opportunity, "dates", "application_deadline").casefold()
    second_deadline = _document_text(second_opportunity, "dates", "application_deadline").casefold()
    first_city = _document_text(first_opportunity, "location", "city").casefold()
    second_city = _document_text(second_opportunity, "location", "city").casefold()
    if not (_known_text(first_deadline) and first_deadline == second_deadline and _known_text(first_city) and first_city == second_city):
        return False
    first_title = _title_tokens(str(first["title"]))
    second_title = _title_tokens(str(second["title"]))
    if not first_title or not second_title:
        return False
    return len(first_title & second_title) / max(len(first_title), len(second_title)) >= 0.55


def _opportunity_quality(item: dict[str, Any]) -> int:
    opportunity = item["opportunity"]
    fields = (
        _document_text(opportunity, "identity", "organisation"),
        _document_text(opportunity, "identity", "description"),
        _document_text(opportunity, "location", "country"),
        _document_text(opportunity, "dates", "application_deadline"),
        _document_text(opportunity, "application", "application_url"),
    )
    return sum(_known_text(value) for value in fields)


def _new_account_membership_tier() -> str:
    """Return the public-launch default, never the retired Beta tier.

    New performers begin on Free.  The optional Render setting lets the owner
    grant an intentional complimentary plan, but cannot accidentally restore
    the retired beta default.
    """
    tier = os.getenv("STAGEVIVA_DEFAULT_MEMBERSHIP_TIER", "free").strip().lower()
    return tier if tier in {"free", "pro", "school"} else "free"


class StageVivaStorage:
    """Small, portable persistence boundary; replaceable by a hosted DB later."""

    def __init__(self, database_path: str | Path) -> None:
        # FastAPI runs synchronous endpoint code in a worker thread, while the
        # dependency that opens this per-request connection may run elsewhere.
        # The connection is never shared between requests, so allowing that
        # hand-off is safe and prevents CV analysis from failing while saving.
        self.connection = sqlite3.connect(database_path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self._create_schema()

    def _create_schema(self) -> None:
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS artists (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, dna_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS opportunities (
                id TEXT PRIMARY KEY, listing_url TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
                source_name TEXT NOT NULL, source_url TEXT NOT NULL, category TEXT NOT NULL,
                opportunity_json TEXT NOT NULL, visible INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS match_results (
                artist_id TEXT NOT NULL, opportunity_id TEXT NOT NULL, match_json TEXT NOT NULL,
                updated_at TEXT NOT NULL, PRIMARY KEY (artist_id, opportunity_id)
            );
            CREATE TABLE IF NOT EXISTS notification_outbox (
                id TEXT PRIMARY KEY, artist_id TEXT NOT NULL, opportunity_id TEXT NOT NULL,
                match_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL, UNIQUE (artist_id, opportunity_id)
            );
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL, display_name TEXT NOT NULL,
                profile_json TEXT NOT NULL DEFAULT '{}', artist_id TEXT,
                membership_tier TEXT NOT NULL DEFAULT 'free',
                email_notifications INTEGER NOT NULL DEFAULT 1,
                in_app_notifications INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY, value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS numeric_style_assessments (
                kind TEXT NOT NULL, entity_id TEXT NOT NULL, assessment_json TEXT NOT NULL,
                PRIMARY KEY (kind, entity_id)
            );
            CREATE TABLE IF NOT EXISTS scoring_institutions (
                name_key TEXT PRIMARY KEY, name TEXT NOT NULL, aliases_json TEXT NOT NULL,
                tiers_json TEXT NOT NULL, actor TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS scoring_institution_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name_key TEXT NOT NULL,
                previous_json TEXT, next_json TEXT NOT NULL, actor TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS scoring_institution_style_metadata (
                name_key TEXT NOT NULL, style TEXT NOT NULL, metadata_json TEXT NOT NULL,
                PRIMARY KEY (name_key, style)
            );
            CREATE TABLE IF NOT EXISTS scoring_institution_research (
                name_key TEXT NOT NULL, name TEXT NOT NULL, style TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
                not_before TEXT NOT NULL, lease_token TEXT, lease_until TEXT, error TEXT,
                updated_at TEXT NOT NULL, PRIMARY KEY (name_key, style)
            );
            INSERT OR IGNORE INTO scoring_institutions VALUES
                ('royal ballet school', 'Royal Ballet School', '["The Royal Ballet School"]',
                 '{"classical_ballet":"A"}', 'initial-agreed-rating', '2026-12-22');
            CREATE TABLE IF NOT EXISTS evidence_assessments (
                kind TEXT NOT NULL, entity_id TEXT NOT NULL, facts_json TEXT NOT NULL,
                source_signature TEXT NOT NULL, overrides_json TEXT NOT NULL DEFAULT '{}',
                history_json TEXT NOT NULL DEFAULT '[]', PRIMARY KEY (kind, entity_id)
            );
            CREATE TABLE IF NOT EXISTS source_runs (
                id TEXT PRIMARY KEY, source_name TEXT NOT NULL, started_at TEXT NOT NULL,
                completed_at TEXT NOT NULL, status TEXT NOT NULL, result_json TEXT NOT NULL,
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS rejected_listings (
                listing_url TEXT PRIMARY KEY, source_name TEXT NOT NULL,
                reason TEXT NOT NULL, rejected_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cv_analysis_jobs (
                user_id TEXT PRIMARY KEY, status TEXT NOT NULL,
                error TEXT, started_at TEXT NOT NULL, completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS cv_upload_events (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS weekly_match_releases (
                user_id TEXT NOT NULL, week_start TEXT NOT NULL,
                opportunity_ids_json TEXT NOT NULL, created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, week_start)
            );
            CREATE TABLE IF NOT EXISTS opportunity_tracking (
                user_id TEXT NOT NULL, opportunity_id TEXT NOT NULL,
                application_status TEXT NOT NULL DEFAULT 'saved',
                reminder_days_json TEXT NOT NULL DEFAULT '[]',
                audition_at TEXT, audition_location TEXT, notes TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, opportunity_id)
            );
            CREATE TABLE IF NOT EXISTS deadline_reminder_events (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, opportunity_id TEXT NOT NULL,
                deadline TEXT NOT NULL, days_before INTEGER NOT NULL,
                created_at TEXT NOT NULL, read_at TEXT,
                UNIQUE (user_id, opportunity_id, deadline, days_before)
            );
            CREATE TABLE IF NOT EXISTS billing_subscriptions (
                user_id TEXT PRIMARY KEY,
                provider TEXT NOT NULL DEFAULT 'stripe',
                provider_customer_id TEXT,
                provider_subscription_id TEXT,
                plan TEXT,
                price_id TEXT,
                status TEXT NOT NULL,
                current_period_end INTEGER,
                cancel_at_period_end INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS billing_events (
                event_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                processed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS apple_subscriptions (
                original_transaction_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                transaction_id TEXT NOT NULL,
                account_token TEXT NOT NULL,
                product_id TEXT NOT NULL,
                environment TEXT NOT NULL,
                status TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                signed_at INTEGER NOT NULL,
                auto_renew INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_apple_user ON apple_subscriptions(user_id);
            CREATE TABLE IF NOT EXISTS apple_accounts (
                user_id TEXT PRIMARY KEY, account_token TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, endpoint TEXT NOT NULL UNIQUE,
                subscription_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS native_push_tokens (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token TEXT NOT NULL UNIQUE,
                platform TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS push_deliveries (
                notification_id TEXT NOT NULL, subscription_id TEXT NOT NULL,
                delivered_at TEXT NOT NULL,
                PRIMARY KEY (notification_id, subscription_id)
            );
            CREATE INDEX IF NOT EXISTS idx_cv_upload_events_user
            ON cv_upload_events (user_id);
            CREATE INDEX IF NOT EXISTS idx_tracking_user
            ON opportunity_tracking (user_id);
        """)
        self._ensure_column("notification_outbox", "read_at", "TEXT")
        self._ensure_column("notification_outbox", "email_sent_at", "TEXT")
        self._ensure_column("users", "external_auth_id", "TEXT")
        self._ensure_column("scoring_institution_research", "priority", "INTEGER NOT NULL DEFAULT 0")
        for name, declaration in {
            "matching_attempts": "INTEGER NOT NULL DEFAULT 0",
            "matching_retry_at": "TEXT", "matching_lease_until": "TEXT",
            "matching_updated_at": "TEXT", "matching_targets_json": "TEXT",
            "matching_completed": "INTEGER NOT NULL DEFAULT 0",
            "matching_total": "INTEGER NOT NULL DEFAULT 0",
            "matching_pause_reason": "TEXT",
        }.items():
            self._ensure_column("cv_analysis_jobs", name, declaration)
        # Existing beta testers keep their entitlement. New accounts are
        # explicitly created as Free below, regardless of an old SQLite column
        # default left behind by a prior deployment.
        self._ensure_column("users", "membership_tier", "TEXT NOT NULL DEFAULT 'free'")
        # Manual founder grants must never be revoked by a later Stripe event.
        # Only memberships explicitly marked ``stripe`` are downgraded when a
        # paid subscription ends.
        self._ensure_column("users", "membership_source", "TEXT NOT NULL DEFAULT 'manual'")
        billing_columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(billing_subscriptions)")}
        if "entitled" not in billing_columns:
            self._ensure_column("billing_subscriptions", "entitled", "INTEGER NOT NULL DEFAULT 0")
            # Preserve only previously granted, recognised Stripe purchases.
            # An old active row with an unknown price must not acquire access.
            self.connection.execute("""
                UPDATE billing_subscriptions SET entitled = 1
                WHERE status IN ('active', 'trialing')
                    AND plan IN ('premium_monthly', 'audition_season')
                    AND user_id IN (SELECT id FROM users WHERE membership_source = 'stripe' AND membership_tier = 'pro')
            """)
        self._ensure_column("opportunities", "visible", "INTEGER NOT NULL DEFAULT 1")
        # Record why a listing is hidden so automatic catalogue maintenance
        # never restores something the founder deliberately removed.  Rows
        # hidden before this column existed keep NULL and are handled once by
        # ``restore_current_legacy_hidden_opportunities`` at startup.
        self._ensure_column("opportunities", "hidden_reason", "TEXT")
        self.connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_external_auth_id
            ON users(external_auth_id) WHERE external_auth_id IS NOT NULL
        """)
        self.connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_billing_customer
            ON billing_subscriptions(provider_customer_id)
            WHERE provider_customer_id IS NOT NULL AND provider_customer_id != ''
        """)
        self.connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_billing_subscription
            ON billing_subscriptions(provider_subscription_id)
            WHERE provider_subscription_id IS NOT NULL AND provider_subscription_id != ''
        """)
        # A user who already analysed a CV before this limit was introduced has
        # used one upload.  This migration is idempotent and contains no CV
        # content, only the existing job timestamp.
        self.connection.execute("""
            INSERT OR IGNORE INTO cv_upload_events (id, user_id, created_at)
            SELECT 'legacy_cv_' || user_id, user_id, started_at FROM cv_analysis_jobs
            WHERE status = 'complete' AND NOT EXISTS (
                SELECT 1 FROM cv_upload_events
                WHERE cv_upload_events.user_id = cv_analysis_jobs.user_id
            )
        """)
        # Earlier versions counted failed analyses as uploads. Refund the
        # current allowance once for affected performers (including accounts
        # whose image-only PDF could not previously be read).
        refund_key = "migration_refund_failed_cv_uploads_2026_10"
        if self.connection.execute(
            "SELECT 1 FROM app_settings WHERE key = ?", (refund_key,),
        ).fetchone() is None:
            month_start = datetime.now(timezone.utc).replace(
                day=1, hour=0, minute=0, second=0, microsecond=0,
            ).isoformat()
            self.connection.execute("""
                DELETE FROM cv_upload_events
                WHERE created_at >= ? AND user_id IN (
                    SELECT user_id FROM cv_analysis_jobs WHERE status = 'failed'
                )
            """, (month_start,))
            self.connection.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, 'complete')",
                (refund_key,),
            )
        self.connection.commit()

    def track_opportunity(
        self, user_id: str, opportunity_id: str, *, application_status: str,
        reminder_days: list[int], audition_at: str | None, audition_location: str | None,
        notes: str | None,
    ) -> dict[str, Any] | None:
        opportunity = self.connection.execute(
            "SELECT 1 FROM opportunities WHERE id = ? AND visible = 1", (opportunity_id,),
        ).fetchone()
        if not opportunity:
            return None
        previous = self.connection.execute(
            "SELECT reminder_days_json FROM opportunity_tracking WHERE user_id = ? AND opportunity_id = ?",
            (user_id, opportunity_id),
        ).fetchone()
        now = _utc_now()
        self.connection.execute("""
            INSERT INTO opportunity_tracking (
                user_id, opportunity_id, application_status, reminder_days_json,
                audition_at, audition_location, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, opportunity_id) DO UPDATE SET
                application_status=excluded.application_status,
                reminder_days_json=excluded.reminder_days_json,
                audition_at=excluded.audition_at,
                audition_location=excluded.audition_location,
                notes=excluded.notes, updated_at=excluded.updated_at
        """, (user_id, opportunity_id, application_status, json.dumps(reminder_days),
              audition_at, audition_location, notes, now, now))
        previous_days = set(json.loads(previous["reminder_days_json"])) if previous else set()
        current_days = set(reminder_days)
        if previous_days != current_days:
            if current_days:
                placeholders = ",".join("?" for _ in current_days)
                self.connection.execute(
                    f"""DELETE FROM deadline_reminder_events
                        WHERE user_id = ? AND opportunity_id = ?
                          AND days_before NOT IN ({placeholders})""",
                    (user_id, opportunity_id, *sorted(current_days)),
                )
            else:
                self.connection.execute(
                    "DELETE FROM deadline_reminder_events WHERE user_id = ? AND opportunity_id = ?",
                    (user_id, opportunity_id),
                )
        self.connection.commit()
        return self.tracked_opportunity(user_id, opportunity_id)

    def tracked_opportunity(self, user_id: str, opportunity_id: str) -> dict[str, Any] | None:
        return next((item for item in self.list_tracked_opportunities(user_id)
                     if item["opportunity_id"] == opportunity_id), None)

    def list_tracked_opportunities(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT opportunity_tracking.*, opportunities.title, opportunities.listing_url,
                   opportunities.opportunity_json, match_results.match_json
            FROM opportunity_tracking
            JOIN opportunities ON opportunities.id = opportunity_tracking.opportunity_id
            LEFT JOIN users ON users.id = opportunity_tracking.user_id
            LEFT JOIN match_results ON match_results.artist_id = users.artist_id
                AND match_results.opportunity_id = opportunity_tracking.opportunity_id
            WHERE opportunity_tracking.user_id = ?
            ORDER BY opportunity_tracking.updated_at DESC
        """, (user_id,)).fetchall()
        return [{
            **dict(row),
            "reminder_days": json.loads(row["reminder_days_json"]),
            "opportunity": json.loads(row["opportunity_json"]),
            "match": json.loads(row["match_json"]) if row["match_json"] else {"overall": {}},
        } for row in rows]

    def untrack_opportunity(self, user_id: str, opportunity_id: str) -> bool:
        cursor = self.connection.execute(
            "DELETE FROM opportunity_tracking WHERE user_id = ? AND opportunity_id = ?",
            (user_id, opportunity_id),
        )
        self.connection.execute(
            "DELETE FROM deadline_reminder_events WHERE user_id = ? AND opportunity_id = ?",
            (user_id, opportunity_id),
        )
        self.connection.commit()
        return cursor.rowcount == 1

    def materialize_due_deadline_reminders(self, today: date | None = None) -> int:
        """Create each requested Premium reminder once; never create Basic reminders."""
        today = today or date.today()
        rows = self.connection.execute("""
            SELECT opportunity_tracking.user_id, opportunity_tracking.opportunity_id,
                   opportunity_tracking.reminder_days_json, opportunities.opportunity_json
            FROM opportunity_tracking
            JOIN opportunities ON opportunities.id = opportunity_tracking.opportunity_id
            JOIN users ON users.id = opportunity_tracking.user_id
            WHERE users.membership_tier IN ('pro', 'school', 'admin')
              AND opportunities.visible = 1
        """).fetchall()
        created = 0
        for row in rows:
            opportunity = json.loads(row["opportunity_json"])
            deadline = opportunity_deadline(opportunity)
            if deadline is None:
                continue
            days_remaining = (deadline - today).days
            requested = {int(value) for value in json.loads(row["reminder_days_json"])}
            if days_remaining not in requested:
                continue
            reminder_id = _stable_id(
                "deadline", f"{row['user_id']}:{row['opportunity_id']}:{deadline.isoformat()}:{days_remaining}",
            )
            cursor = self.connection.execute("""
                INSERT OR IGNORE INTO deadline_reminder_events (
                    id, user_id, opportunity_id, deadline, days_before, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
            """, (reminder_id, row["user_id"], row["opportunity_id"], deadline.isoformat(),
                  days_remaining, _utc_now()))
            created += cursor.rowcount
        self.connection.commit()
        return created

    def list_deadline_reminders_for_user(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT deadline_reminder_events.*, opportunities.title, opportunities.listing_url
            FROM deadline_reminder_events
            JOIN opportunities ON opportunities.id = deadline_reminder_events.opportunity_id
            WHERE deadline_reminder_events.user_id = ?
            ORDER BY deadline_reminder_events.created_at DESC
        """, (user_id,)).fetchall()
        return [dict(row) for row in rows]

    def mark_deadline_reminder_read(self, user_id: str, reminder_id: str) -> bool:
        cursor = self.connection.execute("""
            UPDATE deadline_reminder_events SET read_at = ? WHERE id = ? AND user_id = ?
        """, (_utc_now(), reminder_id, user_id))
        self.connection.commit()
        return cursor.rowcount == 1

    def pending_deadline_push_notifications(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT deadline_reminder_events.id AS notification_id,
                   deadline_reminder_events.days_before, deadline_reminder_events.deadline,
                   opportunities.id AS opportunity_id, opportunities.title,
                   push_subscriptions.id AS subscription_id, push_subscriptions.endpoint,
                   push_subscriptions.subscription_json
            FROM deadline_reminder_events
            JOIN users ON users.id = deadline_reminder_events.user_id
            JOIN opportunities ON opportunities.id = deadline_reminder_events.opportunity_id
            JOIN push_subscriptions ON push_subscriptions.user_id = users.id
            LEFT JOIN push_deliveries ON push_deliveries.notification_id = deadline_reminder_events.id
                AND push_deliveries.subscription_id = push_subscriptions.id
            WHERE users.in_app_notifications = 1
              AND users.membership_tier IN ('pro', 'school', 'admin')
              AND push_deliveries.notification_id IS NULL
            ORDER BY deadline_reminder_events.created_at ASC LIMIT ?
        """, (limit,)).fetchall()
        return [{**dict(row), "subscription": json.loads(row["subscription_json"])} for row in rows]

    def pending_deadline_native_push_notifications(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT deadline_reminder_events.id AS notification_id,
                   deadline_reminder_events.days_before, deadline_reminder_events.deadline,
                   opportunities.id AS opportunity_id, opportunities.title,
                   native_push_tokens.id AS token_id, native_push_tokens.token,
                   native_push_tokens.platform
            FROM deadline_reminder_events
            JOIN users ON users.id = deadline_reminder_events.user_id
            JOIN opportunities ON opportunities.id = deadline_reminder_events.opportunity_id
            JOIN native_push_tokens ON native_push_tokens.user_id = users.id
            LEFT JOIN push_deliveries ON push_deliveries.notification_id = deadline_reminder_events.id
                AND push_deliveries.subscription_id = native_push_tokens.id
            WHERE users.in_app_notifications = 1
              AND users.membership_tier IN ('pro', 'school', 'admin')
              AND push_deliveries.notification_id IS NULL
            ORDER BY deadline_reminder_events.created_at ASC LIMIT ?
        """, (limit,)).fetchall()
        return [dict(row) for row in rows]

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        columns = {row["name"] for row in self.connection.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            self.connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def close(self) -> None:
        self.connection.close()

    def opportunity_exists(self, listing_url: str) -> bool:
        return self.connection.execute(
            "SELECT 1 FROM opportunities WHERE listing_url = ?", (listing_url,),
        ).fetchone() is not None

    def listing_seen(self, listing_url: str) -> bool:
        return self.opportunity_exists(listing_url) or self.connection.execute(
            "SELECT 1 FROM rejected_listings WHERE listing_url = ?", (listing_url,),
        ).fetchone() is not None

    def opportunity_by_listing_url(self, listing_url: str) -> dict[str, Any] | None:
        """Return an existing catalogue row for a rolling official listing."""
        row = self.connection.execute("""
            SELECT id, visible, hidden_reason, opportunity_json FROM opportunities WHERE listing_url = ?
        """, (listing_url,)).fetchone()
        if not row:
            return None
        return {
            "id": str(row["id"]),
            "visible": bool(row["visible"]),
            "hidden_reason": row["hidden_reason"],
            "opportunity": json.loads(row["opportunity_json"]),
        }

    def reject_listing(self, listing_url: str, source_name: str, reason: str) -> None:
        self.connection.execute("""
            INSERT OR IGNORE INTO rejected_listings (listing_url, source_name, reason, rejected_at)
            VALUES (?, ?, ?, ?)
        """, (listing_url, source_name, reason, _utc_now()))
        self.connection.commit()

    def hide_opportunity(self, opportunity_id: str, reason: str = "manual") -> None:
        """Remove an ineligible listing from every user's feed without deleting history."""
        self.connection.execute(
            "UPDATE opportunities SET visible = 0, hidden_reason = ?, updated_at = ? WHERE id = ?",
            (reason, _utc_now(), opportunity_id),
        )
        self.connection.commit()

    def restore_current_legacy_hidden_opportunities(self) -> int:
        """Publish current trusted-source rows hidden by the old quality gate.

        Before ``hidden_reason`` existed, incomplete but valid listings and
        intentional moderation shared the same ``visible = 0`` state.  Restore
        legacy discovered listings once, then immediately run expiry and
        deduplication maintenance.  Manually-created rows stay untouched and
        all future founder hides are explicitly marked ``manual``.
        """
        from opportunity_lifecycle import is_current_opportunity

        rows = self.connection.execute("""
            SELECT id, category, source_name, opportunity_json
            FROM opportunities
            WHERE visible = 0 AND hidden_reason IS NULL
        """).fetchall()
        restored: list[str] = []
        for row in rows:
            category = str(row["category"] or "").lower()
            source_name = str(row["source_name"] or "").lower()
            if category == "manual" or "manual" in source_name:
                continue
            opportunity = json.loads(row["opportunity_json"])
            if is_current_opportunity(opportunity):
                restored.append(str(row["id"]))
        if restored:
            self.connection.executemany(
                "UPDATE opportunities SET visible = 1, hidden_reason = NULL, updated_at = ? WHERE id = ?",
                [(_utc_now(), opportunity_id) for opportunity_id in restored],
            )
            self.connection.commit()
        return len(restored)

    def hide_duplicate_opportunities(self) -> int:
        """Hide repeated live listings, retaining the best populated version.

        This is moderation rather than deletion: a founder can still inspect
        or restore a hidden row in Content Review if two apparently similar
        listings prove to be separate castings.
        """
        live = [item for item in self.list_all_opportunities() if item["visible"]]
        retained: list[dict[str, Any]] = []
        duplicates: set[str] = set()
        for candidate in live:
            duplicate_index = next(
                (index for index, primary in enumerate(retained) if _same_live_opportunity(primary, candidate)),
                None,
            )
            if duplicate_index is None:
                retained.append(candidate)
                continue
            primary = retained[duplicate_index]
            if _opportunity_quality(candidate) > _opportunity_quality(primary):
                duplicates.add(str(primary["id"]))
                retained[duplicate_index] = candidate
            else:
                duplicates.add(str(candidate["id"]))
        if duplicates:
            self.connection.executemany(
                "UPDATE opportunities SET visible = 0, hidden_reason = 'duplicate', updated_at = ? WHERE id = ?",
                [(_utc_now(), opportunity_id) for opportunity_id in duplicates],
            )
            self.connection.commit()
        return len(duplicates)

    def restore_false_generic_url_duplicates(self) -> int:
        """Recover current rows incorrectly merged through a shared generic link.

        Manual hides and real duplicates stay hidden. Existing matches are
        retained; this repair never calls AI or queues new notifications.
        """
        from opportunity_lifecycle import is_current_opportunity
        from opportunity_policy import is_school_or_training_opportunity, is_non_performer_opportunity
        from opportunity_quality import review_reason

        restored = 0
        for item in self.list_all_opportunities():
            if item["visible"] or item.get("hidden_reason") != "duplicate":
                continue
            opportunity = item["opportunity"]
            urls = (
                _document_text(opportunity, "application", "application_url"),
                _document_text(opportunity, "source", "official_url"),
            )
            if not any(url.startswith(("https://", "http://")) and _generic_application_url(url) for url in urls):
                continue
            if (not is_current_opportunity(opportunity)
                    or review_reason(opportunity)
                    or is_school_or_training_opportunity(opportunity)
                    or is_non_performer_opportunity(opportunity)
                    or self.duplicate_of(item, exclude_id=item["id"])):
                continue
            self.set_opportunity_visibility(item["id"], True)
            restored += 1
        return restored

    def set_opportunity_visibility(self, opportunity_id: str, visible: bool) -> bool:
        cursor = self.connection.execute("""
            UPDATE opportunities
            SET visible = ?, hidden_reason = ?, updated_at = ?
            WHERE id = ? AND COALESCE(json_extract(opportunity_json, '$.stageviva_admin.deleted'),0)=0
        """, (int(visible), None if visible else "manual", _utc_now(), opportunity_id))
        self.connection.commit()
        return cursor.rowcount == 1

    def get_opportunity_for_admin(self, opportunity_id: str) -> dict[str, Any] | None:
        # Import history and notifications call this repeatedly. Load one row,
        # rather than parsing the entire evidence-heavy catalogue for each job.
        row = self.connection.execute("""
            SELECT id, listing_url, title, source_name, source_url, category, visible, hidden_reason,
                   opportunity_json, created_at, updated_at
            FROM opportunities WHERE id=?
        """, (opportunity_id,)).fetchone()
        if row is None:
            return None
        return {**dict(row), "visible": bool(row["visible"]),
                "opportunity": json.loads(row["opportunity_json"])}

    def duplicate_of(self, candidate: dict[str, Any], *, exclude_id: str | None = None) -> dict[str, Any] | None:
        return next((item for item in self.list_all_opportunities()
                     if item["visible"] and item["id"] != exclude_id and _same_live_opportunity(item, candidate)), None)

    def deleted_duplicate_of(self, candidate: dict[str, Any]) -> dict[str, Any] | None:
        """The bin also suppresses identified reposts under another source URL."""
        for row in self.connection.execute("SELECT id,title,listing_url,source_name,opportunity_json FROM opportunities WHERE COALESCE(json_extract(opportunity_json,'$.stageviva_admin.deleted'),0)=1"):
            item = {**dict(row), "opportunity": json.loads(row["opportunity_json"])}
            if _same_live_opportunity(item, candidate):
                return item
        return None

    def update_opportunity_title(self, opportunity_id: str, title: str) -> bool:
        row = self.connection.execute(
            "SELECT opportunity_json FROM opportunities WHERE id = ?", (opportunity_id,),
        ).fetchone()
        if not row:
            return False
        opportunity = json.loads(row["opportunity_json"])
        before = copy.deepcopy(opportunity)
        identity = opportunity.setdefault("identity", {})
        title_field = identity.get("title")
        if isinstance(title_field, dict):
            title_field["value"] = title
        else:
            identity["title"] = {"value": title}
        self.connection.execute("""
            UPDATE opportunities SET title = ?, opportunity_json = ?, updated_at = ? WHERE id = ?
        """, (title, json.dumps(opportunity, ensure_ascii=False), _utc_now(), opportunity_id))
        self._carry_editorial_scoring(opportunity_id, before, opportunity)
        self.connection.commit()
        return True

    def update_opportunity_details(self, opportunity_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        """Update the editable editorial fields while retaining raw import history."""
        row = self.connection.execute(
            "SELECT opportunity_json FROM opportunities WHERE id = ?", (opportunity_id,),
        ).fetchone()
        if not row:
            return None
        before = json.loads(row["opportunity_json"])
        opportunity = merge_opportunity_updates(before, updates)
        title = updates.get("title") or _document_text(opportunity, "identity", "title") or "Untitled opportunity"
        cursor = self.connection.execute("""
            UPDATE opportunities SET title = ?, opportunity_json = ?, updated_at = ? WHERE id = ?
            AND COALESCE(json_extract(opportunity_json, '$.stageviva_admin.deleted'),0)=0
        """, (title, json.dumps(opportunity, ensure_ascii=False), _utc_now(), opportunity_id))
        if cursor.rowcount:
            self._carry_editorial_scoring(opportunity_id, before, opportunity)
        self.connection.commit()
        return opportunity if cursor.rowcount else None

    def _carry_editorial_scoring(self, entity_id: str, before: dict, after: dict) -> None:
        """Renaming a listing cannot invalidate unchanged source requirements."""
        left, right = copy.deepcopy(before), copy.deepcopy(after)
        for document in (left, right):
            document.get("identity", {}).pop("title", None)
        if document_signature(left) != document_signature(right):
            return
        record = self.connection.execute("SELECT source_signature,overrides_json FROM evidence_assessments WHERE kind='opportunity' AND entity_id=?", (entity_id,)).fetchone()
        if not record or record["source_signature"] != document_signature(before):
            return
        new_signature = document_signature(after)
        overrides = json.loads(record["overrides_json"])
        for value in overrides.values():
            if value.get("source_signature") == record["source_signature"]:
                value["source_signature"] = new_signature
        self.connection.execute("UPDATE evidence_assessments SET source_signature=?,overrides_json=? WHERE kind='opportunity' AND entity_id=?",
                                (new_signature, json.dumps(overrides), entity_id))

    def list_all_opportunities(self) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT id, listing_url, title, source_name, source_url, category, visible, hidden_reason,
                   opportunity_json, created_at, updated_at
            FROM opportunities ORDER BY updated_at DESC
        """).fetchall()
        return [{**dict(row), "visible": bool(row["visible"]),
                 "opportunity": json.loads(row["opportunity_json"])} for row in rows]

    def upsert_artist(self, artist: dict[str, Any]) -> str:
        name = str(artist.get("identity", {}).get("name") or "unknown artist")
        artist_id = _stable_id("artist", name.lower())
        self.connection.execute("""
            INSERT INTO artists (id, name, dna_json, updated_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name, dna_json=excluded.dna_json,
                updated_at=excluded.updated_at
        """, (artist_id, name, json.dumps(artist, ensure_ascii=False), _utc_now()))
        self.connection.commit()
        return artist_id

    def upsert_artist_for_user(self, user_id: str, artist: dict[str, Any]) -> str:
        """Store a user's Artist DNA without relying on their display name."""
        artist = normalise_profile(artist)
        facts = artist.pop(FACTS_FIELD, None)
        numeric_rows = artist.pop(NUMERIC_STYLE_FIELD, None)
        if facts is not None:
            self.save_scoring_facts("artist", user_id, facts, artist)
        if numeric_rows is not None:
            self.save_numeric_assessment("artist", user_id, numeric_rows, artist, commit=False)
        name = str(artist.get("identity", {}).get("name") or "unknown artist")
        artist_id = _stable_id("artist", user_id)
        self.connection.execute("""
            INSERT INTO artists (id, name, dna_json, updated_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name, dna_json=excluded.dna_json,
                updated_at=excluded.updated_at
        """, (artist_id, name, json.dumps(artist, ensure_ascii=False), _utc_now()))
        self.connection.execute(
            "UPDATE users SET artist_id = ?, updated_at = ? WHERE id = ?",
            (artist_id, _utc_now(), user_id),
        )
        self.connection.commit()
        return artist_id

    def create_user(self, email: str, password_hash: str, display_name: str) -> dict[str, Any]:
        user_id = _stable_id("user", email.lower())
        now = _utc_now()
        membership_tier = _new_account_membership_tier()
        try:
            self.connection.execute("""
                INSERT INTO users (id, email, password_hash, display_name, membership_tier, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (user_id, email.lower(), password_hash, display_name, membership_tier, now, now))
            self.connection.commit()
        except sqlite3.IntegrityError as error:
            raise ValueError("An account with this email already exists.") from error
        return self.get_user(user_id)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        row = self.connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._user_from_row(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        row = self.connection.execute("SELECT * FROM users WHERE email = ?", (email.lower(),)).fetchone()
        return self._user_from_row(row) if row else None

    def get_or_create_external_user(
        self, external_auth_id: str, email: str | None, display_name: str | None,
    ) -> dict[str, Any]:
        """Link a verified Lovable Cloud identity to one StageViva user record."""
        row = self.connection.execute(
            "SELECT * FROM users WHERE external_auth_id = ?", (external_auth_id,),
        ).fetchone()
        if row:
            user = self._user_from_row(row)
            changed_email = str(email or user["email"]).lower()
            changed_name = str(display_name or user["display_name"]).strip() or user["display_name"]
            if changed_email != user["email"] or changed_name != user["display_name"]:
                self.connection.execute("""
                    UPDATE users SET email = ?, display_name = ?, updated_at = ? WHERE id = ?
                """, (changed_email, changed_name, _utc_now(), user["id"]))
                self.connection.commit()
                return self.get_user(user["id"])  # type: ignore[return-value]
            return user

        # If the user previously used the local development login with this email,
        # preserve their existing Artist DNA and connect that account instead.
        existing = self.get_user_by_email(email) if email else None
        if existing:
            self.connection.execute("""
                UPDATE users SET external_auth_id = ?, updated_at = ? WHERE id = ?
            """, (external_auth_id, _utc_now(), existing["id"]))
            self.connection.commit()
            return self.get_user(existing["id"])  # type: ignore[return-value]

        user_id = _stable_id("external-user", external_auth_id)
        safe_email = str(email or f"{external_auth_id}@lovable-auth.invalid").lower()
        safe_name = str(display_name or "StageViva performer").strip() or "StageViva performer"
        now = _utc_now()
        membership_tier = _new_account_membership_tier()
        self.connection.execute("""
            INSERT INTO users (
                id, email, password_hash, display_name, external_auth_id, membership_tier, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (user_id, safe_email, "external-auth-managed", safe_name, external_auth_id, membership_tier, now, now))
        self.connection.commit()
        return self.get_user(user_id)  # type: ignore[return-value]

    @staticmethod
    def _user_from_row(row: sqlite3.Row) -> dict[str, Any]:
        user = dict(row)
        user["profile"] = json.loads(user.pop("profile_json"))
        user["email_notifications"] = bool(user["email_notifications"])
        user["in_app_notifications"] = bool(user["in_app_notifications"])
        return user

    def update_user_profile(self, user_id: str, display_name: str, profile: dict[str, Any]) -> dict[str, Any]:
        self.connection.execute("""
            UPDATE users SET display_name = ?, profile_json = ?, updated_at = ? WHERE id = ?
        """, (display_name, json.dumps(profile, ensure_ascii=False), _utc_now(), user_id))
        self.connection.commit()
        return self.get_user(user_id)  # type: ignore[return-value]

    def update_notification_preferences(self, user_id: str, *, email: bool, in_app: bool) -> dict[str, Any]:
        self.connection.execute("""
            UPDATE users SET email_notifications = ?, in_app_notifications = ?, updated_at = ?
            WHERE id = ?
        """, (int(email), int(in_app), _utc_now(), user_id))
        self.connection.commit()
        return self.get_user(user_id)  # type: ignore[return-value]

    def update_membership_tier(
        self, user_id: str, membership_tier: str, *, source: str = "manual",
    ) -> dict[str, Any] | None:
        """Internal billing boundary; Stripe/App Store wiring will call this later."""
        self.connection.execute("""
            UPDATE users SET membership_tier = ?, membership_source = ?, updated_at = ? WHERE id = ?
        """, (membership_tier, source, _utc_now(), user_id))
        self.connection.commit()
        return self.get_user(user_id)

    def update_stripe_membership(self, user_id: str, *, entitled: bool) -> dict[str, Any] | None:
        """Apply Stripe access without overriding School, Admin, or founder grants."""
        user = self.get_user(user_id)
        if not user:
            return None
        self.connection.execute("UPDATE billing_subscriptions SET entitled = ? WHERE user_id = ?", (int(entitled), user_id))
        self.connection.commit()
        return self.reconcile_paid_membership(user_id)

    def reconcile_paid_membership(self, user_id: str) -> dict[str, Any] | None:
        """Union of paid providers; preserve independent manual/School grants."""
        user = self.get_user(user_id)
        if not user:
            return None
        source = str(user.get("membership_source") or "manual")
        tier = str(user.get("membership_tier") or "free")
        if tier in {"admin", "school", "beta"} or (tier == "pro" and source == "manual"):
            return user
        stripe = self.get_billing_subscription_for_user(user_id)
        apple = self.connection.execute(
            "SELECT 1 FROM apple_subscriptions WHERE user_id = ? AND status = 'active' AND expires_at > ? LIMIT 1",
            (user_id, int(time.time())),
        ).fetchone()
        new_source = ("stripe" if stripe and stripe["entitled"] and stripe["status"] in {"active", "trialing"}
                      else "apple" if apple else "manual")
        new_tier = "pro" if new_source != "manual" else "free"
        if (new_tier, new_source) != (tier, source):
            return self.update_membership_tier(user_id, new_tier, source=new_source)
        return user

    def save_apple_subscription(self, user_id: str, details: dict[str, Any]) -> None:
        """Bind an original purchase once; never move it between accounts."""
        original = details["original_transaction_id"]
        with self.connection:
            self.connection.execute("""
                INSERT INTO apple_subscriptions (
                    original_transaction_id, user_id, transaction_id, account_token,
                    product_id, environment, status, expires_at, signed_at, auto_renew, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(original_transaction_id) DO UPDATE SET
                    transaction_id=excluded.transaction_id, status=excluded.status,
                    expires_at=excluded.expires_at, signed_at=excluded.signed_at,
                    auto_renew=excluded.auto_renew, updated_at=excluded.updated_at
                WHERE apple_subscriptions.user_id=excluded.user_id
                    AND apple_subscriptions.environment=excluded.environment
                    AND apple_subscriptions.signed_at <= excluded.signed_at
            """, (original, user_id, details["transaction_id"], details["account_token"],
                  details["product_id"], details["environment"], details["status"], details["expires_at"],
                  details["signed_at"], int(details["auto_renew"]), _utc_now()))
            row = self.connection.execute(
                "SELECT user_id, environment FROM apple_subscriptions WHERE original_transaction_id = ?", (original,),
            ).fetchone()
            if row["user_id"] != user_id or row["environment"] != details["environment"]:
                raise ValueError("This Apple subscription is already connected to another account.")
        self.reconcile_paid_membership(user_id)

    def apple_subscriptions_for_user(self, user_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM apple_subscriptions WHERE user_id = ? ORDER BY expires_at DESC", (user_id,),
        ).fetchall()]

    def register_apple_account(self, user_id: str, token: str) -> None:
        self.connection.execute("INSERT OR IGNORE INTO apple_accounts (user_id, account_token) VALUES (?, ?)", (user_id, token))
        self.connection.commit()

    def apple_user_for_token(self, token: str) -> str | None:
        row = self.connection.execute("SELECT user_id FROM apple_accounts WHERE account_token = ?", (token.lower(),)).fetchone()
        return str(row["user_id"]) if row else None

    def get_billing_subscription_for_user(self, user_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM billing_subscriptions WHERE user_id = ?", (user_id,),
        ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["cancel_at_period_end"] = bool(result["cancel_at_period_end"])
        return result

    def find_billing_user(
        self, *, provider_customer_id: str = "", provider_subscription_id: str = "",
    ) -> str | None:
        if provider_subscription_id:
            row = self.connection.execute(
                "SELECT user_id FROM billing_subscriptions WHERE provider_subscription_id = ?",
                (provider_subscription_id,),
            ).fetchone()
            if row:
                return str(row["user_id"])
        if provider_customer_id:
            row = self.connection.execute(
                "SELECT user_id FROM billing_subscriptions WHERE provider_customer_id = ?",
                (provider_customer_id,),
            ).fetchone()
            if row:
                return str(row["user_id"])
        return None

    def upsert_billing_subscription(
        self, user_id: str, *, provider_customer_id: str, provider_subscription_id: str,
        plan: str, price_id: str, status: str, current_period_end: int | None,
        cancel_at_period_end: bool,
    ) -> dict[str, Any]:
        self.connection.execute("""
            INSERT INTO billing_subscriptions (
                user_id, provider, provider_customer_id, provider_subscription_id,
                plan, price_id, status, current_period_end, cancel_at_period_end, updated_at, entitled
            ) VALUES (?, 'stripe', ?, ?, ?, ?, ?, ?, ?, ?, 0)
            ON CONFLICT(user_id) DO UPDATE SET
                provider='stripe',
                provider_customer_id=excluded.provider_customer_id,
                provider_subscription_id=excluded.provider_subscription_id,
                plan=excluded.plan,
                price_id=excluded.price_id,
                status=excluded.status,
                current_period_end=excluded.current_period_end,
                cancel_at_period_end=excluded.cancel_at_period_end,
                updated_at=excluded.updated_at,
                entitled=0
        """, (
            user_id, provider_customer_id or None, provider_subscription_id or None,
            plan or None, price_id or None, status, current_period_end,
            int(cancel_at_period_end), _utc_now(),
        ))
        self.connection.commit()
        return self.get_billing_subscription_for_user(user_id)  # type: ignore[return-value]

    def billing_event_processed(self, event_id: str) -> bool:
        return self.connection.execute(
            "SELECT 1 FROM billing_events WHERE event_id = ?", (event_id,),
        ).fetchone() is not None

    def record_billing_event(self, event_id: str, event_type: str) -> None:
        self.connection.execute("""
            INSERT OR IGNORE INTO billing_events (event_id, event_type, processed_at)
            VALUES (?, ?, ?)
        """, (event_id, event_type, _utc_now()))
        self.connection.commit()

    def delete_user_account(self, user_id: str) -> dict[str, Any] | None:
        """Permanently remove one account and its active StageViva data."""
        user = self.get_user(user_id)
        if not user:
            return None
        self.connection.execute("DELETE FROM numeric_style_assessments WHERE kind='artist' AND entity_id=?", (user_id,))
        self.connection.execute("DELETE FROM evidence_assessments WHERE kind='artist' AND entity_id=?", (user_id,))
        if self.connection.execute("SELECT 1 FROM sqlite_master WHERE name='scoring_backfill_jobs'").fetchone():
            self.connection.execute("DELETE FROM scoring_backfill_jobs WHERE kind='artist' AND entity_id=?", (user_id,))
        if self.connection.execute("SELECT 1 FROM sqlite_master WHERE name='numeric_match_refresh_jobs'").fetchone():
            self.connection.execute("DELETE FROM numeric_match_refresh_jobs WHERE user_id=?", (user_id,))
        artist_id = str(user.get("artist_id") or "")
        from profile_setup import intake_key
        self.connection.execute("DELETE FROM app_settings WHERE key IN (?,?)", (intake_key(user_id), "questionnaire-profile:"+user_id))
        self.connection.execute("DELETE FROM cv_analysis_jobs WHERE user_id = ?", (user_id,))
        self.connection.execute("DELETE FROM cv_upload_events WHERE user_id = ?", (user_id,))
        self.connection.execute("DELETE FROM weekly_match_releases WHERE user_id = ?", (user_id,))
        self.connection.execute("DELETE FROM opportunity_tracking WHERE user_id = ?", (user_id,))
        self.connection.execute("DELETE FROM deadline_reminder_events WHERE user_id = ?", (user_id,))
        self.connection.execute("DELETE FROM billing_subscriptions WHERE user_id = ?", (user_id,))
        self.connection.execute("DELETE FROM apple_subscriptions WHERE user_id = ?", (user_id,))
        self.connection.execute("DELETE FROM apple_accounts WHERE user_id = ?", (user_id,))
        self.connection.execute("DELETE FROM push_subscriptions WHERE user_id = ?", (user_id,))
        if artist_id:
            self.connection.execute("DELETE FROM notification_outbox WHERE artist_id = ?", (artist_id,))
            self.connection.execute("DELETE FROM match_results WHERE artist_id = ?", (artist_id,))
            self.connection.execute("DELETE FROM artists WHERE id = ?", (artist_id,))
        self.connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
        self.connection.commit()
        return {"id": user_id, "email": user["email"], "artist_id": artist_id}

    def list_performers_for_admin(self) -> list[dict[str, Any]]:
        """Return the creator's private profile overview without account secrets or CV files."""
        rows = self.connection.execute("""
            SELECT users.id, users.email, users.display_name, users.profile_json,
                   users.membership_tier, users.artist_id, users.created_at, users.updated_at,
                   artists.dna_json
            FROM users LEFT JOIN artists ON artists.id = users.artist_id
            ORDER BY users.updated_at DESC
        """).fetchall()
        performers: list[dict[str, Any]] = []
        for row in rows:
            performer = dict(row)
            performer["profile"] = json.loads(performer.pop("profile_json"))
            raw_dna = performer.pop("dna_json")
            performer["artist_dna"] = json.loads(raw_dna) if raw_dna else None
            performers.append(performer)
        return performers

    def start_cv_analysis(self, user_id: str) -> dict[str, Any]:
        now = _utc_now()
        self.connection.execute("""
            INSERT INTO cv_analysis_jobs (user_id, status, error, started_at, completed_at)
            VALUES (?, 'processing', NULL, ?, NULL)
            ON CONFLICT(user_id) DO UPDATE SET status='processing', error=NULL,
                started_at=excluded.started_at, completed_at=NULL
        """, (user_id, now))
        self.connection.commit()
        return self.get_cv_analysis(user_id)  # type: ignore[return-value]

    def cv_upload_count(self, user_id: str) -> int:
        return int(self.connection.execute(
            "SELECT COUNT(*) FROM cv_upload_events WHERE user_id = ?", (user_id,),
        ).fetchone()[0])

    def cv_upload_count_this_month(self, user_id: str) -> int:
        """Return CV analyses started since the current UTC calendar month began."""
        now = datetime.now(timezone.utc)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
        return int(self.connection.execute(
            "SELECT COUNT(*) FROM cv_upload_events WHERE user_id = ? AND created_at >= ?",
            (user_id, month_start),
        ).fetchone()[0])

    def reserve_cv_upload_this_month(self, user_id: str, limit: int) -> tuple[bool, int]:
        """Atomically reserve one monthly CV upload without ever exceeding its allowance."""
        if limit < 1:
            raise ValueError("CV upload allowance must be positive.")
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            now = datetime.now(timezone.utc)
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
            used = int(self.connection.execute(
                "SELECT COUNT(*) FROM cv_upload_events WHERE user_id = ? AND created_at >= ?",
                (user_id, month_start),
            ).fetchone()[0])
            if used >= limit:
                self.connection.rollback()
                return False, used
            created_at = now.replace(microsecond=0).isoformat()
            self.connection.execute(
                "INSERT INTO cv_upload_events (id, user_id, created_at) VALUES (?, ?, ?)",
                (_stable_id("cv_upload", f"{user_id}:{created_at}:{uuid.uuid4().hex}"), user_id, created_at),
            )
            self.connection.commit()
            return True, used + 1
        except Exception:
            self.connection.rollback()
            raise

    def claim_cv_upload_this_month(
        self, user_id: str, limit: int, save_upload: Callable[[], None],
    ) -> tuple[str, int, dict[str, Any] | None]:
        """Claim one job and allowance together, saving only the winning upload.

        Keep the short local file write inside the transaction so another
        request cannot replace the CV or start work before its file is ready.
        File-write failures roll back both the job and allowance.
        """
        if limit < 1:
            raise ValueError("CV upload allowance must be positive.")
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            used = self.cv_upload_count_this_month(user_id)
            job = self.get_cv_analysis(user_id)
            if job and job["status"] in {"processing", "matching"}:
                self.connection.rollback()
                return "processing", used, job
            if used >= limit:
                self.connection.rollback()
                return "limit", used, None
            now = _utc_now()
            self.connection.execute(
                "INSERT INTO cv_upload_events (id, user_id, created_at) VALUES (?, ?, ?)",
                (_stable_id("cv_upload", f"{user_id}:{now}:{uuid.uuid4().hex}"), user_id, now),
            )
            save_upload()
            self.connection.execute("""
                INSERT INTO cv_analysis_jobs (user_id, status, error, started_at, completed_at)
                VALUES (?, 'processing', NULL, ?, NULL)
                ON CONFLICT(user_id) DO UPDATE SET status='processing', error=NULL,
                    started_at=excluded.started_at, completed_at=NULL
            """, (user_id, now))
            job = self.get_cv_analysis(user_id)
            self.connection.commit()
            return "started", used + 1, job
        except Exception:
            self.connection.rollback()
            raise

    def release_latest_cv_upload_this_month(self, user_id: str) -> bool:
        """Return an allowance consumed by an analysis that could not complete."""
        now = datetime.now(timezone.utc)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
        cursor = self.connection.execute("""
            DELETE FROM cv_upload_events
            WHERE id = (
                SELECT id FROM cv_upload_events
                WHERE user_id = ? AND created_at >= ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
            )
        """, (user_id, month_start))
        self.connection.commit()
        return cursor.rowcount > 0

    def reserve_cv_upload(self, user_id: str) -> bool:
        """Record a CV analysis while allowing performers to update freely."""
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            now = _utc_now()
            self.connection.execute(
                "INSERT INTO cv_upload_events (id, user_id, created_at) VALUES (?, ?, ?)",
                (_stable_id("cv_upload", f"{user_id}:{now}:{uuid.uuid4().hex}"), user_id, now),
            )
            self.connection.commit()
            return True
        except Exception:
            self.connection.rollback()
            raise

    def complete_cv_analysis(self, user_id: str, error: str | None = None) -> None:
        self.connection.execute("""
            UPDATE cv_analysis_jobs SET status = ?, error = ?, completed_at = ? WHERE user_id = ?
        """, ("failed" if error else "complete", error, _utc_now(), user_id))
        self.connection.commit()

    def mark_cv_profile_ready(self, user_id: str) -> None:
        self.connection.execute("""
            UPDATE cv_analysis_jobs SET status = 'matching', error = NULL,
                matching_attempts = 0, matching_retry_at = NULL, matching_lease_until = NULL,
                matching_updated_at = ?, matching_targets_json = NULL,
                matching_completed = 0, matching_total = 0, matching_pause_reason = NULL
            WHERE user_id = ? AND status = 'processing'
        """, (_utc_now(), user_id))
        self.connection.commit()

    def defer_cv_matching(self, user_id: str, reason: str) -> None:
        later = (datetime.now(timezone.utc)+timedelta(seconds=60)).isoformat()
        self.connection.execute("UPDATE cv_analysis_jobs SET matching_pause_reason=?,matching_lease_until=?,matching_updated_at=? WHERE user_id=? AND status='matching'", (reason, later, _utc_now(), user_id))
        self.connection.commit()

    def complete_cv_matching(self, user_id: str, *, failed: bool = False, pause_reason: str | None = None) -> None:
        from datetime import timedelta
        job = self.get_cv_analysis(user_id) or {}
        attempts = int(job.get("matching_attempts") or 0)
        retry_at = (datetime.now(timezone.utc) + timedelta(minutes=2 * max(1, attempts))).isoformat() if failed and attempts < 3 else None
        if pause_reason == "daily_budget":
            retry_at = (datetime.now(timezone.utc).replace(hour=0, minute=1, second=0, microsecond=0) + timedelta(days=1)).isoformat()
            attempts = max(0, attempts - 1)
        elif pause_reason == "configuration":
            retry_at = None
        self.connection.execute("""
            UPDATE cv_analysis_jobs SET status = ?, completed_at = ?, matching_retry_at = ?,
                matching_lease_until = NULL, matching_updated_at = ?
                , matching_pause_reason = ?, matching_attempts = ?
            WHERE user_id = ? AND status = 'matching'
        """, ("matching_failed" if failed else "complete", _utc_now(), retry_at, _utc_now(), pause_reason, attempts, user_id))
        self.connection.commit()

    def claim_cv_matching(self, user_id: str) -> bool:
        from datetime import timedelta
        now = _utc_now()
        lease = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        cursor = self.connection.execute("""
            UPDATE cv_analysis_jobs SET status='matching', matching_attempts=matching_attempts+1,
                matching_lease_until=?, matching_updated_at=?, matching_retry_at=NULL, matching_pause_reason=NULL
            WHERE user_id=? AND matching_attempts < 4 AND (
                (status='matching' AND (matching_lease_until IS NULL OR matching_lease_until < ?)) OR
                (status='matching_failed' AND matching_retry_at IS NOT NULL AND matching_retry_at <= ?)
            )
        """, (lease, now, user_id, now, now))
        self.connection.commit()
        return cursor.rowcount == 1

    def queue_cv_matching_retry(self, user_id: str) -> bool:
        now = _utc_now()
        cursor = self.connection.execute("""
            UPDATE cv_analysis_jobs SET matching_retry_at=?, matching_updated_at=?,
                matching_attempts=CASE WHEN matching_updated_at < ? THEN 0 ELSE matching_attempts END
            WHERE user_id=? AND status='matching_failed' AND (matching_attempts < 4 OR matching_updated_at < ?)
                AND (matching_retry_at IS NULL OR matching_retry_at <= ?)
                AND (matching_updated_at IS NULL OR matching_updated_at < ?)
        """, (now, now, datetime.now(timezone.utc).date().isoformat(), user_id, datetime.now(timezone.utc).date().isoformat(), now, (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()))
        self.connection.commit()
        return cursor.rowcount == 1

    def due_cv_matching(self) -> list[str]:
        now = _utc_now()
        return [str(row[0]) for row in self.connection.execute("""
            SELECT user_id FROM cv_analysis_jobs WHERE matching_attempts < 4 AND (
                (status='matching_failed' AND matching_retry_at IS NOT NULL AND matching_retry_at <= ?) OR
                (status='matching' AND (matching_lease_until IS NULL OR matching_lease_until < ?))
            ) LIMIT 5
        """, (now, now)).fetchall()]

    def save_matching_progress(self, user_id: str, targets: list[str], completed: int) -> None:
        self.connection.execute("UPDATE cv_analysis_jobs SET matching_targets_json=?, matching_completed=?, matching_total=?, matching_updated_at=?, matching_lease_until=? WHERE user_id=? AND status='matching'",
                                (json.dumps(targets), completed, len(targets), _utc_now(), (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(), user_id))
        self.connection.commit()

    def list_matching_cv_analyses(self) -> list[str]:
        rows = self.connection.execute(
            "SELECT user_id FROM cv_analysis_jobs WHERE status = 'matching'",
        ).fetchall()
        return [str(row["user_id"]) for row in rows]

    def get_cv_analysis(self, user_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT status, error, started_at, completed_at, matching_attempts, matching_retry_at, matching_lease_until, matching_updated_at, matching_targets_json, matching_completed, matching_total, matching_pause_reason FROM cv_analysis_jobs WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return dict(row) if row else None

    def list_processing_cv_analyses(self) -> list[str]:
        rows = self.connection.execute(
            "SELECT user_id FROM cv_analysis_jobs WHERE status = 'processing'",
        ).fetchall()
        return [str(row["user_id"]) for row in rows]

    def claim_legacy_unreadable_cv_retries(self, limit: int = 10) -> list[str]:
        """Retry pre-OCR image PDFs once after the OCR-capable release."""
        setting_key = "migration_retry_unreadable_cvs_with_ocr_2026_10_v3"
        if self.connection.execute(
            "SELECT 1 FROM app_settings WHERE key = ?", (setting_key,),
        ).fetchone() is not None:
            return []
        rows = self.connection.execute("""
            SELECT user_id FROM cv_analysis_jobs
            WHERE status = 'failed' AND (
                error LIKE 'No usable text could be extracted%'
                OR error LIKE 'This PDF could not be read%'
            )
            ORDER BY completed_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
        user_ids = [str(row["user_id"]) for row in rows]
        for user_id in user_ids:
            self.start_cv_analysis(user_id)
        self.connection.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, 'complete')",
            (setting_key,),
        )
        self.connection.commit()
        return user_ids

    def get_artist_for_user(self, user_id: str) -> dict[str, Any] | None:
        row = self.connection.execute("""
            SELECT artists.id, artists.name, artists.dna_json, artists.updated_at
            FROM users JOIN artists ON artists.id = users.artist_id WHERE users.id = ?
        """, (user_id,)).fetchone()
        if not row:
            return None
        artist = dict(row)
        artist["dna"] = normalise_profile(json.loads(artist.pop("dna_json")))
        return artist

    def list_registered_artists(self) -> list[tuple[str, dict[str, Any]]]:
        rows = self.connection.execute("""
            SELECT artists.id, artists.dna_json FROM users
            JOIN artists ON artists.id = users.artist_id
        """).fetchall()
        return [(row["id"], normalise_profile(json.loads(row["dna_json"]))) for row in rows]

    def list_opportunity_dnas(self, limit: int | None = None) -> list[tuple[str, dict[str, Any]]]:
        query = (
            "SELECT id, opportunity_json FROM opportunities WHERE visible = 1 "
            "AND COALESCE(hidden_reason,'')='' AND COALESCE(json_extract(opportunity_json,'$.stageviva_admin.deleted'),0)=0 "
            "ORDER BY updated_at DESC"
        )
        parameters: tuple[int, ...] = ()
        if limit is not None:
            query += " LIMIT ?"
            parameters = (max(1, limit),)
        rows = self.connection.execute(query, parameters).fetchall()
        return [(row["id"], json.loads(row["opportunity_json"])) for row in rows]

    def list_cached_matches_for_artist(
        self, artist_id: str,
    ) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
        rows = self.connection.execute("""
            SELECT match_results.opportunity_id, opportunities.opportunity_json,
                   match_results.match_json
            FROM match_results
            JOIN opportunities ON opportunities.id = match_results.opportunity_id
            WHERE match_results.artist_id = ? AND opportunities.visible = 1
              AND COALESCE(opportunities.hidden_reason,'')=''
              AND COALESCE(json_extract(opportunities.opportunity_json,'$.stageviva_admin.deleted'),0)=0
        """, (artist_id,)).fetchall()
        return [(
            row["opportunity_id"],
            json.loads(row["opportunity_json"]),
            json.loads(row["match_json"]),
        ) for row in rows]

    def list_matches_for_user(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT match_results.opportunity_id, match_results.match_json, match_results.updated_at,
                   opportunities.title, opportunities.listing_url, opportunities.opportunity_json
            FROM users
            JOIN match_results ON match_results.artist_id = users.artist_id
            JOIN opportunities ON opportunities.id = match_results.opportunity_id
            WHERE users.id = ? AND opportunities.visible = 1
              AND COALESCE(opportunities.hidden_reason,'')=''
              AND COALESCE(json_extract(opportunities.opportunity_json,'$.stageviva_admin.deleted'),0)=0
            ORDER BY match_results.updated_at DESC
        """, (user_id,)).fetchall()
        matches = [{
            "opportunity_id": row["opportunity_id"], "title": row["title"],
            "listing_url": row["listing_url"], "match": json.loads(row["match_json"]),
            "opportunity": json.loads(row["opportunity_json"]), "updated_at": row["updated_at"],
        } for row in rows]
        # The dashboard is a recommendation feed, not an import history.
        # Return the strongest relevant opportunity first, falling back to the
        # most recently updated item only when scores are identical or absent.
        matches.sort(
            key=lambda item: (
                int(item["match"].get("overall", {}).get("match_score", 0) or 0),
                item["updated_at"],
            ),
            reverse=True,
        )
        return matches

    def weekly_released_match_ids(
        self, user_id: str, week_start: str, candidate_ids: list[str], *, limit: int = 3, finalize: bool = True,
        repair: bool = False,
    ) -> set[str]:
        """Freeze a Basic member's three weekly matches on their first visit that week."""
        row = self.connection.execute("""
            SELECT opportunity_ids_json FROM weekly_match_releases
            WHERE user_id = ? AND week_start = ?
        """, (user_id, week_start)).fetchone()
        if row:
            saved = [str(value) for value in json.loads(row["opportunity_ids_json"])]
            if repair and finalize:
                # Preserve valid weekly access, replacing only missing,
                # ineligible or unscored slots with the strongest candidates.
                valid = set(candidate_ids)
                repaired = list(dict.fromkeys([value for value in saved if value in valid] + candidate_ids))[:limit]
                if repaired != saved:
                    self.connection.execute("""
                        UPDATE weekly_match_releases SET opportunity_ids_json = ?
                        WHERE user_id = ? AND week_start = ?
                    """, (json.dumps(repaired), user_id, week_start))
                    self.connection.commit()
                return set(repaired)
            return set(saved)
        if not finalize:
            return set()
        ids = list(dict.fromkeys(candidate_ids))[:limit]
        self.connection.execute("""
            INSERT OR IGNORE INTO weekly_match_releases
            (user_id, week_start, opportunity_ids_json, created_at) VALUES (?, ?, ?, ?)
        """, (user_id, week_start, json.dumps(ids), _utc_now()))
        self.connection.commit()
        stored = self.connection.execute("""
            SELECT opportunity_ids_json FROM weekly_match_releases
            WHERE user_id = ? AND week_start = ?
        """, (user_id, week_start)).fetchone()
        return {str(value) for value in json.loads(stored["opportunity_ids_json"])} if stored else set(ids)

    def _notification_applicant_allowed(self, notification_id: str) -> bool:
        """Recheck old queued alerts against current requirements and profile.

        This performs no AI calls and never modifies a delivery preference.
        """
        row = self.connection.execute("""
            SELECT artists.dna_json, opportunities.opportunity_json
            FROM notification_outbox
            JOIN artists ON artists.id = notification_outbox.artist_id
            JOIN opportunities ON opportunities.id = notification_outbox.opportunity_id
            WHERE notification_outbox.id = ?
        """, (notification_id,)).fetchone()
        if not row:
            return False
        guarded = apply_us_applicant_guard(
            json.loads(row["dna_json"]), complete_source_facts(json.loads(row["opportunity_json"])), {},
        )
        return guarded.get("applicant_access") != "unconfirmed"

    def list_notifications_for_user(self, user_id: str) -> list[dict[str, Any]]:
        preferences = self.connection.execute(
            "SELECT in_app_notifications FROM users WHERE id = ?", (user_id,),
        ).fetchone()
        if not preferences or not preferences["in_app_notifications"]:
            return []
        rows = self.connection.execute("""
            SELECT notification_outbox.id, notification_outbox.status, notification_outbox.created_at,
                   notification_outbox.read_at, notification_outbox.match_json,
                   opportunities.id AS opportunity_id, opportunities.title, opportunities.listing_url
            FROM users
            JOIN notification_outbox ON notification_outbox.artist_id = users.artist_id
            JOIN opportunities ON opportunities.id = notification_outbox.opportunity_id
            WHERE users.id = ? ORDER BY notification_outbox.created_at DESC
        """, (user_id,)).fetchall()
        return [{**dict(row), "match": json.loads(row["match_json"])} for row in rows
                if self._notification_applicant_allowed(row["id"])]

    def pending_email_notifications(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT notification_outbox.id, users.email, users.display_name,
                   opportunities.title, opportunities.listing_url, notification_outbox.match_json
            FROM notification_outbox
            JOIN users ON users.artist_id = notification_outbox.artist_id
            JOIN opportunities ON opportunities.id = notification_outbox.opportunity_id
            WHERE users.email_notifications = 1 AND notification_outbox.email_sent_at IS NULL
            ORDER BY notification_outbox.created_at ASC LIMIT ?
        """, (limit,)).fetchall()
        return [{**dict(row), "match": json.loads(row["match_json"])} for row in rows
                if self._notification_applicant_allowed(row["id"])]

    def mark_notification_email_sent(self, notification_id: str) -> None:
        self.connection.execute("""
            UPDATE notification_outbox SET email_sent_at = ?, status = 'email_sent' WHERE id = ?
        """, (_utc_now(), notification_id))
        self.connection.commit()

    def mark_notification_read(self, user_id: str, notification_id: str) -> bool:
        cursor = self.connection.execute("""
            UPDATE notification_outbox SET read_at = ?
            WHERE id = ? AND artist_id = (SELECT artist_id FROM users WHERE id = ?)
        """, (_utc_now(), notification_id, user_id))
        self.connection.commit()
        return cursor.rowcount == 1

    def upsert_push_subscription(self, user_id: str, subscription: dict[str, Any]) -> None:
        endpoint = str(subscription.get("endpoint") or "")
        if not endpoint:
            raise ValueError("A push subscription needs an endpoint.")
        subscription_id = _stable_id("push", endpoint)
        now = _utc_now()
        self.connection.execute("""
            INSERT INTO push_subscriptions (id, user_id, endpoint, subscription_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(endpoint) DO UPDATE SET user_id=excluded.user_id,
                subscription_json=excluded.subscription_json, updated_at=excluded.updated_at
        """, (subscription_id, user_id, endpoint, json.dumps(subscription), now, now))
        self.connection.commit()

    def remove_push_subscription(self, user_id: str, endpoint: str) -> bool:
        cursor = self.connection.execute(
            "DELETE FROM push_subscriptions WHERE user_id = ? AND endpoint = ?", (user_id, endpoint),
        )
        self.connection.commit()
        return cursor.rowcount == 1

    def remove_push_subscription_by_id(self, subscription_id: str) -> bool:
        cursor = self.connection.execute("DELETE FROM push_subscriptions WHERE id = ?", (subscription_id,))
        self.connection.commit()
        return cursor.rowcount == 1

    def list_push_subscriptions_for_user(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT id, subscription_json FROM push_subscriptions WHERE user_id = ?
        """, (user_id,)).fetchall()
        return [{"id": row["id"], "subscription": json.loads(row["subscription_json"])} for row in rows]

    def upsert_native_push_token(self, user_id: str, token: str, *, platform: str) -> None:
        """Register one APNs/FCM device token without mixing it with Web Push."""
        token_id = _stable_id("native_push", f"{platform}:{token}")
        now = _utc_now()
        self.connection.execute("""
            INSERT INTO native_push_tokens (id, user_id, token, platform, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(token) DO UPDATE SET user_id=excluded.user_id,
                platform=excluded.platform, updated_at=excluded.updated_at
        """, (token_id, user_id, token, platform, now, now))
        self.connection.commit()

    def remove_native_push_token(self, user_id: str, token: str) -> bool:
        cursor = self.connection.execute(
            "DELETE FROM native_push_tokens WHERE user_id = ? AND token = ?", (user_id, token),
        )
        self.connection.commit()
        return cursor.rowcount == 1

    def remove_native_push_token_by_id(self, token_id: str) -> bool:
        cursor = self.connection.execute("DELETE FROM native_push_tokens WHERE id = ?", (token_id,))
        self.connection.commit()
        return cursor.rowcount == 1

    def list_native_push_tokens_for_user(self, user_id: str) -> list[dict[str, str]]:
        rows = self.connection.execute("""
            SELECT id, token, platform FROM native_push_tokens WHERE user_id = ?
        """, (user_id,)).fetchall()
        return [{"id": row["id"], "token": row["token"], "platform": row["platform"]} for row in rows]

    def pending_push_notifications(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT notification_outbox.id AS notification_id, notification_outbox.match_json,
                   opportunities.id AS opportunity_id, opportunities.title, users.membership_tier,
                   push_subscriptions.id AS subscription_id, push_subscriptions.endpoint,
                   push_subscriptions.subscription_json
            FROM notification_outbox
            JOIN users ON users.artist_id = notification_outbox.artist_id
            JOIN opportunities ON opportunities.id = notification_outbox.opportunity_id
            JOIN push_subscriptions ON push_subscriptions.user_id = users.id
            LEFT JOIN push_deliveries ON push_deliveries.notification_id = notification_outbox.id
                AND push_deliveries.subscription_id = push_subscriptions.id
            WHERE users.in_app_notifications = 1
              AND push_deliveries.notification_id IS NULL
              AND notification_outbox.created_at >= push_subscriptions.created_at
            ORDER BY notification_outbox.created_at ASC LIMIT ?
        """, (limit,)).fetchall()
        return [{**dict(row), "match": json.loads(row["match_json"]),
                 "subscription": json.loads(row["subscription_json"])} for row in rows
                if self._notification_applicant_allowed(row["notification_id"])]

    def pending_native_push_notifications(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT notification_outbox.id AS notification_id, notification_outbox.match_json,
                   opportunities.id AS opportunity_id, opportunities.title, users.membership_tier, native_push_tokens.id AS token_id,
                   native_push_tokens.token, native_push_tokens.platform
            FROM notification_outbox
            JOIN users ON users.artist_id = notification_outbox.artist_id
            JOIN opportunities ON opportunities.id = notification_outbox.opportunity_id
            JOIN native_push_tokens ON native_push_tokens.user_id = users.id
            LEFT JOIN push_deliveries ON push_deliveries.notification_id = notification_outbox.id
                AND push_deliveries.subscription_id = native_push_tokens.id
            WHERE users.in_app_notifications = 1
              AND push_deliveries.notification_id IS NULL
              AND notification_outbox.created_at >= native_push_tokens.created_at
            ORDER BY notification_outbox.created_at ASC LIMIT ?
        """, (limit,)).fetchall()
        return [{**dict(row), "match": json.loads(row["match_json"])} for row in rows
                if self._notification_applicant_allowed(row["notification_id"])]

    def mark_push_delivered(self, notification_id: str, subscription_id: str) -> None:
        self.connection.execute("""
            INSERT OR IGNORE INTO push_deliveries (notification_id, subscription_id, delivered_at)
            VALUES (?, ?, ?)
        """, (notification_id, subscription_id, _utc_now()))
        self.connection.commit()

    def get_or_create_setting(self, key: str, factory: Callable[[], str]) -> str:
        row = self.connection.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        if row:
            return str(row["value"])
        value = str(factory())
        self.connection.execute("INSERT INTO app_settings (key, value) VALUES (?, ?)", (key, value))
        self.connection.commit()
        return value

    def record_source_run(
        self, source_name: str, started_at: str, result: dict[str, Any], *, error: str | None = None,
    ) -> str:
        run_id = _stable_id("source_run", f"{source_name}:{started_at}")
        self.connection.execute("""
            INSERT INTO source_runs (id, source_name, started_at, completed_at, status, result_json, error)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            run_id, source_name, started_at, _utc_now(), "failed" if error else "completed",
            json.dumps(result, ensure_ascii=False), error,
        ))
        self.connection.commit()
        return run_id

    def list_source_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.connection.execute("""
            SELECT * FROM source_runs ORDER BY rowid DESC LIMIT ?
        """, (limit,)).fetchall()
        return [
            _redact_source_run_value({**dict(row), "result": json.loads(row["result_json"])})
            for row in rows
        ]

    def bin_opportunity(self, opportunity_id: str, *, restore: bool = False, expected_revision: str | None = None, research_audit: dict | None = None) -> bool:
        # One atomic transaction: workers cannot resurrect a tombstoned listing.
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            row = self.connection.execute("SELECT opportunity_json FROM opportunities WHERE id=?", (opportunity_id,)).fetchone()
            if not row:
                self.connection.rollback()
                return False
            document = json.loads(row[0])
            if expected_revision and hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest() != expected_revision:
                raise ValueError("Opportunity changed. Reload before removing it.")
            if research_audit:
                if research_audit.get("reason") == "duplicate":
                    kept = self.connection.execute("SELECT opportunity_json FROM opportunities WHERE id=?", (research_audit.get("duplicate_of"),)).fetchone()
                    if not kept or json.loads(kept[0]).get("stageviva_admin", {}).get("deleted"):
                        raise ValueError("The opportunity to keep was removed. Reload first.")
                admin = document.setdefault("stageviva_admin", {})
                admin["research_removal_audit"] = [*admin.get("research_removal_audit", []), research_audit][-50:]
            document.setdefault("stageviva_admin", {})["deleted"] = not restore
            self.connection.execute("UPDATE opportunities SET visible=0,hidden_reason=?,opportunity_json=?,updated_at=? WHERE id=?",
                ("manual" if restore else "deleted", json.dumps(document, ensure_ascii=False), _utc_now(), opportunity_id))
            if not restore:
                self.connection.execute("UPDATE notification_outbox SET status='cancelled' WHERE opportunity_id=? AND status='pending'", (opportunity_id,))
                self.connection.execute("UPDATE opportunity_imports SET status='removed',matching_status='',message='Removed from the catalogue.' WHERE opportunity_id=?", (opportunity_id,))
                self.connection.execute("UPDATE catalogue_match_jobs SET status='cancelled',generation=? WHERE opportunity_id=?", (uuid.uuid4().hex, opportunity_id))
            self.connection.commit()
            return True
        except BaseException:
            self.connection.rollback()
            raise

    def upsert_opportunity(self, item: DiscoveredOpportunity, opportunity: dict[str, Any], *, hidden_reason: str | None = None) -> str:
        # Instagram shortcodes are case-sensitive. Keep existing IDs stable while
        # preventing two different posts from colliding after lowercasing.
        from urllib.parse import urlsplit
        existing = self.opportunity_by_listing_url(item.listing_url)
        if existing is None:
            removed = self.deleted_duplicate_of({"title": item.title, "listing_url": item.listing_url, "source_name": item.source_name, "opportunity": opportunity})
            if removed:
                self.connection.commit()
                return removed["id"]
        instagram = (urlsplit(item.listing_url).hostname or "").lower() in {"instagram.com", "www.instagram.com", "m.instagram.com"}
        identity = item.listing_url.rstrip("/") if instagram else item.listing_url.rstrip("/").lower()
        opportunity_id = existing["id"] if existing else _stable_id("opportunity", identity)
        opportunity = copy.deepcopy(opportunity)
        if existing:
            from opportunity_overrides import apply_locks
            opportunity = apply_locks(existing["opportunity"], opportunity)
        facts = opportunity.pop(FACTS_FIELD, None)
        numeric_rows = opportunity.pop(NUMERIC_STYLE_FIELD, None)
        if facts is not None:
            self.save_scoring_facts("opportunity", opportunity_id, facts, opportunity)
        if numeric_rows is not None:
            self.save_numeric_assessment("opportunity", opportunity_id, numeric_rows, opportunity, commit=False)
        now = _utc_now()
        self.connection.execute("""
            INSERT INTO opportunities (id, listing_url, title, source_name, source_url, category,
                opportunity_json, created_at, updated_at, visible, hidden_reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(listing_url) DO UPDATE SET title=excluded.title,
                source_name=excluded.source_name, source_url=excluded.source_url,
                category=excluded.category, opportunity_json=excluded.opportunity_json,
                updated_at=excluded.updated_at,
                visible=CASE WHEN opportunities.hidden_reason='manual' THEN 0 ELSE excluded.visible END,
                hidden_reason=CASE WHEN opportunities.hidden_reason='manual' THEN 'manual' ELSE excluded.hidden_reason END
            WHERE COALESCE(json_extract(opportunities.opportunity_json, '$.stageviva_admin.deleted'), 0)=0
        """, (opportunity_id, item.listing_url, _document_text(opportunity, "identity", "title") or item.title,
              item.source_name, item.source_url, item.category, json.dumps(opportunity, ensure_ascii=False),
              now, now, int(hidden_reason is None), hidden_reason))
        self.connection.commit()
        return str(self.connection.execute("SELECT id FROM opportunities WHERE listing_url=?", (item.listing_url,)).fetchone()[0])

    def list_scoring_institutions(self, *, include_sources: bool = True) -> list[dict]:
        metadata = {}
        if include_sources:
            for r in self.connection.execute("SELECT * FROM scoring_institution_style_metadata"):
                metadata.setdefault(r["name_key"], {})[r["style"]] = json.loads(r["metadata_json"])
        else:
            for r in self.connection.execute("""SELECT name_key, style,
                json_extract(metadata_json, '$.origin') AS origin,
                json_extract(metadata_json, '$.confidence') AS confidence,
                json_extract(metadata_json, '$.company_score') AS company_score,
                json_extract(metadata_json, '$.context_confirmed') AS context_confirmed,
                json_extract(metadata_json, '$.training_depth') AS training_depth,
                json_extract(metadata_json, '$.primary_styles') AS primary_styles,
                json_extract(metadata_json, '$.verification.method') AS research_method,
                json_extract(metadata_json, '$.locked') AS locked FROM scoring_institution_style_metadata"""):
                metadata.setdefault(r["name_key"], {})[r["style"]] = {"origin": r["origin"], "confidence": r["confidence"], "locked": bool(r["locked"]), "company_score": r["company_score"], "context_confirmed": bool(r["context_confirmed"]), "training_depth": r["training_depth"], "primary_styles": json.loads(r["primary_styles"] or "[]"), "verification": {"method": r["research_method"] or "not_recorded"}}
        return [{"name": r["name"], "aliases": json.loads(r["aliases_json"]),
                 "tiers": json.loads(r["tiers_json"]), "actor": r["actor"], "updated_at": r["updated_at"],
                 "style_metadata": metadata.get(r["name_key"], {})}
                for r in self.connection.execute("SELECT * FROM scoring_institutions ORDER BY name")]

    def save_scoring_institution(self, name: str, aliases: list[str], tiers: dict, actor: str, *, company_scores: dict | None = None, training_depths: dict | None = None, primary_styles: list | None = None) -> dict:
        key = name_key(name)
        previous = next((i for i in self.list_scoring_institutions() if name_key(i["name"]) == key), None)
        # A background job may add another style while the owner edits one.
        # Omitted styles must survive the correction.
        tiers = {**(previous["tiers"] if previous else {}), **tiers}
        candidates = {key, *(name_key(a) for a in aliases)}
        for institution in self.list_scoring_institutions():
            if name_key(institution["name"]) != key and candidates & {name_key(institution["name"]), *(name_key(a) for a in institution["aliases"])}:
                raise ValueError("This name or alias already belongs to another institution.")
        self.connection.execute("""INSERT INTO scoring_institutions VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(name_key) DO UPDATE SET name=excluded.name, aliases_json=excluded.aliases_json,
            tiers_json=excluded.tiers_json, actor=excluded.actor, updated_at=excluded.updated_at""",
            (key, name.strip(), json.dumps(aliases), json.dumps(tiers), actor, _utc_now()))
        self.connection.execute("""INSERT INTO scoring_institution_history
            (name_key, previous_json, next_json, actor, updated_at) VALUES (?, ?, ?, ?, ?)""",
            (key, json.dumps(previous), json.dumps({"name": name.strip(), "aliases": aliases, "tiers": tiers, "company_scores": company_scores or {}, "training_depths": training_depths or {}, "primary_styles": primary_styles}), actor, _utc_now()))
        company_scores = company_scores or {}
        training_depths = training_depths or {}
        for style in set(tiers) | set(company_scores) | set(training_depths):
            if previous is None or previous["tiers"].get(style) != tiers.get(style) or style in company_scores or style in training_depths or primary_styles is not None:
                metadata = {**((previous or {}).get("style_metadata", {}).get(style, {})), "origin": "owner", "locked": True, "confidence": "high", "reason": "Owner correction", "updated_at": _utc_now()}
                if style in company_scores:
                    metadata["company_score"] = company_scores[style]
                if style in training_depths:
                    metadata["training_depth"] = training_depths[style]
                if primary_styles is not None:
                    metadata["primary_styles"] = primary_styles
                metadata["context_confirmed"] = True
                metadata.setdefault("sources", [])
                self.connection.execute("INSERT OR REPLACE INTO scoring_institution_style_metadata VALUES (?, ?, ?)", (key, style, json.dumps(metadata)))
                self.connection.execute("UPDATE scoring_institution_research SET status='complete', lease_token=NULL WHERE name_key=? AND style=? AND status!='running'", (key, style))
        self.connection.commit()
        return next(i for i in self.list_scoring_institutions() if name_key(i["name"]) == key)

    def unreviewed_scoring_institutions(self) -> list[dict]:
        institutions, pending = self.list_scoring_institutions(include_sources=False), {}
        # Stream small private evidence records; never load the whole catalogue.
        for record in self.connection.execute("SELECT kind, facts_json FROM evidence_assessments"):
            facts = json.loads(record["facts_json"])
            pairs = [(e.get("institution", ""), e.get("style", "unknown")) for e in facts.get("events", []) if e.get("kind") in {"vocational", "trainee", "professional", "soloist", "principal"}]
            if record["kind"] == "opportunity":
                pairs += [(facts.get("company", ""), e.get("style", "unknown")) for e in facts.get("requirements", [])]
            for name, style in pairs:
                if name_key(name) in {"", "unknown", "not specified"} or style_key(style) in {"", "unknown"}:
                    continue
                if institution_tier_for_storage(name, style, institutions) == "Unreviewed":
                    pending[(name_key(name), style_key(style))] = {"name": name, "style": style_key(style)}
        return sorted(pending.values(), key=lambda x: (x["name"].casefold(), x["style"]))[:500]

    def save_scoring_facts(self, kind: str, entity_id: str, facts: dict, document: dict, *, research_priority: int = 2) -> None:
        self.connection.execute("""INSERT INTO evidence_assessments (kind, entity_id, facts_json, source_signature)
            VALUES (?, ?, ?, ?) ON CONFLICT(kind, entity_id) DO UPDATE SET
            facts_json=excluded.facts_json, source_signature=excluded.source_signature""",
            (kind, entity_id, json.dumps(facts, ensure_ascii=False), document_signature(document)))
        for name, style in research_pairs(facts):
            self.enqueue_institution_research(name, style, require_company_score=requires_company_score(facts, name, style), require_context=facts.get("engine_version") == "career-dna-v1", priority=research_priority)

    def enqueue_institution_research(self, name: str, style: str, *, require_company_score: bool = False, require_context: bool = False, priority: int = 1) -> bool:
        key, style = name_key(name), scoring_style(style)
        if not key or norm_institution_unknown(name) or style in {"", "unknown"}:
            return False
        found = self.connection.execute("SELECT name_key, name, tiers_json FROM scoring_institutions WHERE name_key=?", (key,)).fetchone()
        if found is None:
            from institution_identity import reference_key
            found = next((r for r in self.connection.execute("SELECT name_key, name, tiers_json, aliases_json FROM scoring_institutions")
                          if reference_key(name) in {reference_key(r["name"]), *(reference_key(a) for a in json.loads(r["aliases_json"]))}), None)
        if found:
            name, key = found["name"], name_key(found["name"])
            meta = self.connection.execute("SELECT metadata_json FROM scoring_institution_style_metadata WHERE name_key=? AND style=?", (key, style)).fetchone()
            metadata = json.loads(meta[0]) if meta else {}
            if metadata.get("locked"):
                return False
            from institution_freshness import stale
            if stale(metadata):
                renewed=self.connection.execute("UPDATE scoring_institution_research SET status='queued',not_before=?,attempts=0,error=NULL,priority=MAX(priority,?),updated_at=? WHERE name_key=? AND style=? AND status IN ('complete','uncertain','failed')",(_utc_now(),priority,_utc_now(),key,style)).rowcount
                if renewed: return True
            if metadata.get("context_confirmed") and (metadata.get("training_depth") not in {None, "unknown"} or type(metadata.get("company_score")) is int):
                if not require_company_score or metadata.get("institution_kind") == "school" or type(metadata.get("company_score")) is int:
                    return False
            # Retry a previously unverified source set once when its verifier
            # changes. This is a new bounded investigation, not a usage reset.
            if require_context and metadata and metadata.get("version") != RESEARCH_VERSION and json.loads(found["tiers_json"]).get(style, "Unreviewed") == "Unreviewed":
                marker = f"institution-verifier-retry:{RESEARCH_VERSION}:{key}"
                inserted = self.connection.execute("INSERT OR IGNORE INTO app_settings(key,value) VALUES (?,?)", (marker, "queued")).rowcount
                if inserted:
                    self.connection.execute("UPDATE scoring_institution_research SET status='queued',not_before=?,error=NULL WHERE name_key=? AND status='uncertain'", (_utc_now(), key))
            if json.loads(found["tiers_json"]).get(style, "Unreviewed") != "Unreviewed":
                if (not require_context or metadata.get("version") in {"institution-research-v3", RESEARCH_VERSION}) and (not require_company_score or metadata.get("company_score") is not None or metadata.get("version") in {"institution-research-v2", "institution-research-v3", RESEARCH_VERSION}):
                    return False
                self.connection.execute("UPDATE scoring_institution_research SET status='queued',not_before=?,attempts=0 WHERE name_key=? AND style=? AND status IN ('complete','uncertain')", (_utc_now(), key, style))
        cursor = self.connection.execute("""INSERT OR IGNORE INTO scoring_institution_research
            (name_key, name, style, not_before, updated_at) VALUES (?, ?, ?, ?, ?)""", (key, name.strip()[:600], style, _utc_now(), _utc_now()))
        # Priority belongs to the triggering CV/import, including older-format
        # facts; it must not depend on whether curriculum context is required.
        self.connection.execute("UPDATE scoring_institution_research SET priority=MAX(priority,?) WHERE name_key=? AND style=?", (priority, key, style))
        return cursor.rowcount > 0

    def seed_institution_research(self) -> None:
        if self.connection.execute("SELECT 1 FROM app_settings WHERE key='institution-research-seed-v1'").fetchone():
            return
        for record in self.connection.execute("SELECT facts_json FROM evidence_assessments"):
            for name, style in research_pairs(json.loads(record[0])):
                self.enqueue_institution_research(name, style)
        # Research institutions already on file without sending CVs or inferring
        # which programme/style the individual actually trained in.
        for record in self.connection.execute("SELECT dna_json FROM artists"):
            dna = json.loads(record[0])
            styles = {style_key(r.get("discipline")) for r in dna.get("disciplines", []) if isinstance(r, dict)} - {"", "unknown"}
            training = dna.get("training", [])
            if isinstance(training, dict):
                training = training.get("institutions", [])
            for row in training if isinstance(training, list) else []:
                if isinstance(row, dict):
                    for style in styles:
                        self.enqueue_institution_research(str(row.get("institution") or ""), style)
        for record in self.connection.execute("SELECT opportunity_json FROM opportunities WHERE visible=1"):
            document = json.loads(record[0])
            identity, requirements = document.get("identity", {}), document.get("requirements", {})
            name = identity.get("organisation", {})
            name = name.get("value", "") if isinstance(name, dict) else str(name or "")
            styles = requirements.get("styles", {})
            styles = styles.get("value", []) if isinstance(styles, dict) else styles
            for style in styles if isinstance(styles, list) else []:
                self.enqueue_institution_research(name, str(style))
        self.connection.execute("INSERT INTO app_settings VALUES ('institution-research-seed-v1','complete')")
        self.connection.commit()

    def institution_research_jobs(self) -> list[dict]:
        return [dict(r) for r in self.connection.execute("""SELECT name, style, status, attempts,
            not_before, error FROM scoring_institution_research ORDER BY updated_at DESC LIMIT 500""")]

    def claim_institution_research(self, *, minimum_priority: int = 0) -> dict | None:
        now = _utc_now()
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            self.connection.execute("UPDATE scoring_institution_research SET status='queued', lease_token=NULL WHERE status='running' AND lease_until<?", (now,))
            if self.connection.execute("SELECT 1 FROM scoring_institution_research WHERE status='running' LIMIT 1").fetchone():
                self.connection.commit()
                return None
            first = self.connection.execute("""SELECT name_key, name FROM scoring_institution_research
                WHERE status IN ('queued','failed','uncertain','paused') AND not_before<=? AND priority>=?
                ORDER BY priority DESC,updated_at LIMIT 1""", (now, minimum_priority)).fetchone()
            if not first:
                self.connection.commit()
                return None
            rows = self.connection.execute("""SELECT style FROM scoring_institution_research
                WHERE name_key=? AND status IN ('queued','failed','uncertain','paused') AND not_before<=?
                ORDER BY style LIMIT 10""", (first["name_key"], now)).fetchall()
            token = uuid.uuid4().hex
            until = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
            styles = [r["style"] for r in rows]
            for style in styles:
                self.connection.execute("""UPDATE scoring_institution_research SET status='running',
                    attempts=attempts+1, lease_token=?, lease_until=?, updated_at=? WHERE name_key=? AND style=?""", (token, until, now, first["name_key"], style))
            self.connection.commit()
            return {"name_key": first["name_key"], "name": first["name"], "styles": styles, "token": token}
        except Exception:
            self.connection.rollback()
            raise

    def finish_institution_research(self, job: dict, ratings: list[dict]) -> None:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            institution = self.connection.execute("SELECT * FROM scoring_institutions WHERE name_key=?", (job["name_key"],)).fetchone()
            tiers = json.loads(institution["tiers_json"]) if institution else {}
            before, changed = dict(tiers), False
            metadata_before, metadata_after = {}, {}
            for style in job["styles"]:
                active = self.connection.execute("SELECT * FROM scoring_institution_research WHERE name_key=? AND style=? AND lease_token=? AND status='running'", (job["name_key"], style, job["token"])).fetchone()
                if active is None:
                    continue
                meta = self.connection.execute("SELECT metadata_json FROM scoring_institution_style_metadata WHERE name_key=? AND style=?", (job["name_key"], style)).fetchone()
                metadata_before[style] = json.loads(meta[0]) if meta else None
                locked = bool(meta and json.loads(meta[0]).get("locked"))
                rating = next((r for r in ratings if r["style"] == style), {"style": style, "tier": "Unreviewed", "reason": "No usable research result", "confidence": "unknown", "origin": "ai", "sources": []})
                def usable(value):
                    return bool(value and value.get("context_confirmed") and value.get("sources") and value.get("tier") in {"A", "B", "C"}
                                and (type(value.get("company_score")) is int or value.get("training_depth") not in {None, "unknown", "none"}))
                previous = metadata_before[style]
                if not locked and not usable(previous):
                    # Recover source-verified metadata that an earlier faulty
                    # refresh replaced. Never touch an owner's correction.
                    for history in self.connection.execute("SELECT next_json FROM scoring_institution_history WHERE name_key=? ORDER BY id DESC LIMIT 20", (job["name_key"],)):
                        candidate = json.loads(history[0]).get("style_metadata", {}).get(style)
                        if usable(candidate) and candidate.get("origin") == "ai":
                            previous = candidate
                            break
                less_corroborated = (previous or {}).get("tier") in {"A", "B"} and rating.get("tier") == "C" and "Verified provision; higher-tier corroboration remains incomplete." in str(rating.get("reason", ""))
                if not locked and usable(previous) and (not usable(rating) or less_corroborated or type(previous.get("company_score")) is int and type(rating.get("company_score")) is not int):
                    rating = {**previous, "last_refresh_uncertain_at": _utc_now()}
                    tiers[style] = previous["tier"]
                if not locked:
                    # Permit numeric upgrades of previously researched tiers.
                    if tiers.get(style, "Unreviewed") == "Unreviewed" or rating.get("version") in {"institution-research-v3", RESEARCH_VERSION}:
                        tiers[style] = rating["tier"]
                    changed = True
                    self.connection.execute("INSERT OR REPLACE INTO scoring_institution_style_metadata VALUES (?, ?, ?)", (job["name_key"], style, json.dumps({**rating, "locked": False, "researched_at": _utc_now()})))
                    metadata_after[style] = {**rating, "locked": False}
                state = "complete" if tiers.get(style, "Unreviewed") != "Unreviewed" or locked else "uncertain"
                later = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
                self.connection.execute("""UPDATE scoring_institution_research SET status=?, not_before=?, lease_token=NULL,
                    error=NULL, updated_at=? WHERE name_key=? AND style=? AND lease_token=?""", (state, later, _utc_now(), job["name_key"], style, job["token"]))
            if changed:
                self.connection.execute("""INSERT INTO scoring_institutions VALUES (?, ?, '[]', ?, ?, ?)
                    ON CONFLICT(name_key) DO UPDATE SET tiers_json=excluded.tiers_json, actor=excluded.actor, updated_at=excluded.updated_at""", (job["name_key"], job["name"], json.dumps(tiers), RESEARCH_ACTOR, _utc_now()))
                self.connection.execute("""INSERT INTO scoring_institution_history
                    (name_key, previous_json, next_json, actor, updated_at) VALUES (?, ?, ?, ?, ?)""", (job["name_key"], json.dumps({"tiers": before, "style_metadata": metadata_before}), json.dumps({"tiers": tiers, "style_metadata": metadata_after}), RESEARCH_ACTOR, _utc_now()))
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def fail_institution_research(self, job: dict, *, paused: bool = False) -> None:
        count = self.connection.execute("SELECT MAX(attempts) FROM scoring_institution_research WHERE name_key=? AND lease_token=?", (job["name_key"], job["token"])).fetchone()[0] or 0
        exhausted = not paused and count >= 3
        later = (datetime.now(timezone.utc) + (timedelta(days=1) if paused else timedelta(days=30) if exhausted else timedelta(hours=4))).isoformat()
        self.connection.execute("""UPDATE scoring_institution_research SET status=?, not_before=?, lease_token=NULL,
            attempts=MAX(0, attempts-?), error=?, updated_at=? WHERE name_key=? AND lease_token=?""", ("paused" if paused else "uncertain" if exhausted else "failed", later, int(paused),
            "Waiting for the AI allowance to reset" if paused else "Research unavailable; an automatic retry is scheduled", _utc_now(), job["name_key"], job["token"]))
        self.connection.commit()

    def get_evidence_assessment(self, kind: str, entity_id: str, document: dict, *, repair: bool = True, institutions: list | None = None) -> dict:
        from career_dna import CALCULATION_POLICY
        record = self.connection.execute("SELECT * FROM evidence_assessments WHERE kind=? AND entity_id=?", (kind, entity_id)).fetchone()
        signature = document_signature(document)
        outdated = bool(record and record["source_signature"] != signature)
        facts = json.loads(record["facts_json"]) if record and not outdated else legacy_facts(document, kind)
        from career_fact_normalisation import normalise as normalise_career_facts
        repaired = normalise_career_facts(facts)
        if repair and record and not outdated and repaired != facts:
            # Repair deterministic interpretation of already verified evidence;
            # no new AI call, public edit or owner-score override is involved.
            changed = self.connection.execute("UPDATE evidence_assessments SET facts_json=? WHERE kind=? AND entity_id=? AND source_signature=? AND facts_json=?",
                (json.dumps(repaired, ensure_ascii=False), kind, entity_id, signature, record["facts_json"])).rowcount
            if changed:
                for name, style in research_pairs(repaired):
                    self.enqueue_institution_research(name, style, require_company_score=requires_company_score(repaired, name, style), require_context=True, priority=2)
            self.connection.commit()
        facts = repaired
        if kind == "artist" and record and not outdated:
            # Adding a self-reported style never invalidates unrelated CV evidence.
            current = {style_key(r.get("discipline")) for r in document.get("disciplines", []) if isinstance(r, dict)} - {"", "unknown"}
            known = {style_key(e.get("style")) for e in facts.get("events", [])}
            if facts.get("engine_version") == "career-dna-v1":
                from career_dna import discipline
                from profile_fact_rules import cv_style_evidence
                current = {discipline(s) for s in current} - {None}
                known = {discipline(s) for s in known} | set(cv_style_evidence(facts))
            for style in sorted(current - known):
                facts.setdefault("events", []).append({"id": f"self-listed-{style}", "kind": "listed", "style": style,
                    "institution": "unknown", "evidence": ["Performer-listed style; training and experience not yet confirmed"]})
            if facts.get("engine_version") == "career-dna-v1":
                reported = {discipline(style) for style in document.get("self_reported_disciplines", [])} - {None}
                for style in reported:
                    identifier = f"self-listed-{style}"
                    event = next((event for event in facts.get("events", []) if event.get("id") == identifier), None)
                    if event is None:
                        event = {"id": identifier, "kind": "listed", "style": style, "institution": "unknown", "evidence": ["Performer confirmed they are comfortable performing this discipline"]}
                        facts.setdefault("events", []).append(event)
                    event["self_reported"] = True
        institutions = self.list_scoring_institutions(include_sources=False) if institutions is None else institutions
        from career_dna import research_reference
        from institution_identity import reference_key
        names = {reference_key(e.get("institution")) for e in facts.get("events", [])} | {reference_key(research_reference(e)) for e in facts.get("events", [])} | {reference_key(facts.get("company"))}
        if kind == "artist" and facts.get("engine_version") == "career-dna-v1":
            from programme_references import relevant_institutions
            institutions = relevant_institutions(facts, institutions)
        else:
            institutions = [i for i in institutions if names & {reference_key(i["name"]), *(reference_key(a) for a in i["aliases"])}]
        result = assess_artist(facts, institutions, date.today()) if kind == "artist" else assess_opportunity(facts, institutions)
        facts = result.pop("confirmation_facts", facts)
        calculated = copy.deepcopy(result["styles"])
        overrides = json.loads(record["overrides_json"]) if record else {}
        legacy_history = []
        if record is None:
            previous = self.get_numeric_assessment(kind, entity_id, document)
            if previous.get("actor", "ai") != "ai" and previous.get("status") == "current":
                overrides = {r["style"]: {"row": r, "actor": previous["actor"], "source_signature": signature} for r in previous["styles"]}
                legacy_history = previous.get("history", [])
        for row in result["styles"]:
            override = overrides.get(row["style"])
            if override and override.get("source_signature") == signature:
                row.update(override["row"], origin="admin_override")
            else:
                row["origin"] = "calculated"
        result["styles"] = [r for r in result["styles"] if not r.get("removed")]
        existing_styles = {r["style"] for r in result["styles"]}
        for style, override in overrides.items():
            if style not in existing_styles and not override["row"].get("removed") and override.get("source_signature") == signature:
                result["styles"].append({**override["row"], "origin": "admin_override"})
        if kind == "opportunity":
            for row in result["styles"]:
                row["weight"] = 1 / len(result["styles"])
        unresolved = []
        for entry in facts.get("events", []):
            name, style = entry.get("institution", ""), entry.get("style", "unknown")
            if scoring_style(style) in {"", "unknown"}:
                continue
            if entry.get("kind") not in {"listed", "short_course", "award", "featured"} and name_key(name) not in {"", "unknown"} and institution_tier_for_storage(name, style, institutions) == "Unreviewed":
                unresolved.append({"name": name, "style": style})
        if kind == "opportunity":
            for requirement in facts.get("requirements", []):
                name, style = facts.get("company", "unknown"), requirement.get("style", "unknown")
                if scoring_style(style) in {"", "unknown"}:
                    continue
                if name_key(name) not in {"", "unknown"} and institution_tier_for_storage(name, style, institutions) == "Unreviewed":
                    unresolved.append({"name": name, "style": style})
        if facts.get("engine_version") == "career-dna-v1" and kind == "artist":
            unresolved = result.get("research_pending", [])
            waiting = []
            for entry in unresolved:
                states = [r[0] for r in self.connection.execute("SELECT status FROM scoring_institution_research WHERE name_key=?", (name_key(entry["name"]),))]
                waiting.append({**entry, "state": "researching" if any(s in {"queued", "running", "paused", "failed"} for s in states) else "needs_information"})
            result["research_pending"] = waiting
            result["research_state"] = "researching" if any(e["state"] == "researching" for e in waiting) else "needs_information" if waiting else "ready"
        return {**result, "mode": "shadow", "version": facts.get("engine_version", EVIDENCE_VERSION),
                "as_of": date.today().isoformat(),
                "calculation_signature": hashlib.sha256(json.dumps([signature, facts, institutions, SCORING_CONFIG, CALCULATION_POLICY, result.get("programme_library_revision"), date.today().isoformat()], sort_keys=True).encode()).hexdigest(),
                "status": "outdated" if outdated else "current", "facts_status": facts.get("provenance", "unknown"),
                "source_signature": signature, "calculated_styles": calculated, "facts": facts,
                "unreviewed_institutions": [dict(t) for t in {tuple(sorted(i.items())) for i in unresolved}],
                "history": json.loads(record["history_json"]) if record else legacy_history,
                "stale_overrides": [key for key, value in overrides.items() if value.get("source_signature") != signature]}

    def correct_evidence_assessment(self, kind: str, entity_id: str, rows: list[dict], document: dict, actor: str) -> dict:
        current = self.get_evidence_assessment(kind, entity_id, document)
        record = self.connection.execute("SELECT * FROM evidence_assessments WHERE kind=? AND entity_id=?", (kind, entity_id)).fetchone()
        if record is None or current["status"] == "outdated":
            self.save_scoring_facts(kind, entity_id, legacy_facts(document, kind), document)
        overrides = json.loads(record["overrides_json"]) if record else {
            r["style"]: {"row": r, "actor": actor, "source_signature": current["source_signature"]}
            for r in current["styles"] if r.get("origin") == "admin_override"}
        before = {r["style"]: r for r in current["styles"]}
        calculated = {r["style"]: r for r in current["calculated_styles"]}
        keys = ("score", "confidence", "importance", "primary", "reason", "evidence")
        for raw in rows:
            row = {**raw, "style": style_key(raw["style"])}
            style = row["style"]
            if all(row.get(k) == calculated.get(style, {}).get(k) for k in keys):
                overrides.pop(style, None)
            elif any(row.get(k) != before.get(style, {}).get(k) for k in keys):
                overrides[style] = {"row": row, "actor": actor, "source_signature": current["source_signature"]}
        # A removed style is an explicit unknown override, never silently restored.
        for style in before.keys() - {style_key(r["style"]) for r in rows}:
            overrides[style] = {"row": {**before[style], "score": None, "confidence": "unknown", "reason": "Admin removed this assessment"}, "actor": actor, "source_signature": current["source_signature"]}
        history = [*current["history"], {"styles": current["styles"], "actor": actor, "assessed_at": _utc_now(),
                   "version": EVIDENCE_VERSION, "calculation_signature": current["calculation_signature"]}][-20:]
        self.connection.execute("UPDATE evidence_assessments SET overrides_json=?, history_json=? WHERE kind=? AND entity_id=?",
                                (json.dumps(overrides), json.dumps(history), kind, entity_id))
        self.connection.commit()
        return self.get_evidence_assessment(kind, entity_id, document)

    def get_numeric_assessment(self, kind: str, entity_id: str, document: dict) -> dict:
        row = self.connection.execute("SELECT assessment_json FROM numeric_style_assessments WHERE kind=? AND entity_id=?", (kind, entity_id)).fetchone()
        if not row:
            return {"mode": "shadow", "version": NUMERIC_STYLE_VERSION, "status": "not_assessed", "styles": [], "history": []}
        result = json.loads(row[0])
        result["status"] = "current" if result.get("input_signature") == assessment_fingerprint(document, kind) else "outdated"
        return result

    def save_numeric_assessment(self, kind: str, entity_id: str, rows: list, document: dict, actor: str = "ai", *, commit: bool = True) -> dict:
        previous = self.get_numeric_assessment(kind, entity_id, document)
        styles = normalise_assessment(rows)
        if actor == "ai" and previous.get("actor", "ai") != "ai" and previous["status"] == "current":
            result = {**previous, "ai_suggestion": styles}
        else:
            history = previous.get("history", [])
            if previous["status"] != "not_assessed":
                history = [*history, {key: previous.get(key) for key in ("styles", "actor", "assessed_at", "input_signature")}][-20:]
            result = {"mode": "shadow", "version": NUMERIC_STYLE_VERSION, "styles": styles,
                      "actor": actor, "assessed_at": _utc_now(), "input_signature": assessment_fingerprint(document, kind),
                      "status": "current", "history": history}
        self.connection.execute("INSERT INTO numeric_style_assessments (kind,entity_id,assessment_json) VALUES (?,?,?) ON CONFLICT(kind,entity_id) DO UPDATE SET assessment_json=excluded.assessment_json", (kind, entity_id, json.dumps(result, ensure_ascii=False)))
        if commit:
            self.connection.commit()
        return result

    def upsert_match(self, artist_id: str, opportunity_id: str, match: dict[str, Any]) -> None:
        self.connection.execute("""
            INSERT INTO match_results (artist_id, opportunity_id, match_json, updated_at)
            VALUES (?, ?, ?, ?) ON CONFLICT(artist_id, opportunity_id) DO UPDATE SET
                match_json=excluded.match_json, updated_at=excluded.updated_at
        """, (artist_id, opportunity_id, json.dumps(match, ensure_ascii=False), _utc_now()))
        self.connection.commit()

    def career_v2_matching_enabled(self) -> bool:
        """Read-only rollout check shared by API and scheduled discovery."""
        return self.connection.execute(
            "SELECT COUNT(*) FROM app_settings WHERE key IN "
            "('career-numeric-matching','career-v2-matching') AND value='true'"
        ).fetchone()[0] == 2

    def career_match(self, user_id: str, opportunity_id: str, *, existing: dict | None = None, context: dict | None = None) -> dict | None:
        """Owner-activated rollout. No AI calls; shared by generation and reads."""
        if not self.connection.execute("SELECT 1 FROM app_settings WHERE key='career-numeric-matching' AND value='true'").fetchone():
            return None
        context = {} if context is None else context
        artists = context.setdefault("artists", {})
        if user_id not in artists:
            artists[user_id] = self.get_artist_for_user(user_id)
        artist = artists[user_id]
        target = self.get_opportunity_for_admin(opportunity_id)
        if not artist or not target or not target["visible"] or target.get("hidden_reason"):
            return None
        v2 = bool(self.connection.execute("SELECT 1 FROM app_settings WHERE key='career-v2-matching' AND value='true'").fetchone())
        if "institutions" not in context:
            context["institutions"] = self.list_scoring_institutions(include_sources=False)
        assessments = context.setdefault("assessments", {})
        def assessed(kind, identifier, document):
            key = (kind, identifier, document_signature(document))
            if key not in assessments:
                assessments[key] = self.get_evidence_assessment(kind, identifier, document, institutions=context["institutions"])
            return assessments[key]
        a = assessed("artist", user_id, artist["dna"])
        o = assessed("opportunity", opportunity_id, target["opportunity"])
        if not v2 and (a.get("version") != "career-dna-v1" or a.get("status") != "current" or o.get("version") != "career-dna-v1" or o.get("status") != "current"):
            return None
        if v2:
            # Unmigrated evidence stays pending; never fan out paid legacy
            # comparisons or convert an old category into a new ability score.
            for assessment in (a,o):
                if assessment.get("version") != "career-dna-v1" or assessment.get("status") != "current":
                    assessment["styles"]=[{**r,"score":None} for r in assessment.get("styles",[])]
        from career_rollout import numeric_match
        result = numeric_match(artist["dna"], target["opportunity"], a, o, existing, rubric="stageviva-career-v2" if v2 else "career-dna-v1")
        if not v2 and result.get("career_match", {}).get("partial") and result.get("eligibility", {}).get("status") != "ineligible":
            # Gradual migration must not turn a usable saved comparison into
            # a blank percentage. A proven mandatory failure still overrides.
            return None
        from match_engine import _apply_gender_requirement_guard
        result = _apply_gender_requirement_guard(artist["dna"], target["opportunity"], result)
        result = apply_us_applicant_guard(artist["dna"], target["opportunity"], result)
        if result.get("overall", {}).get("recommendation") == "not_recommended":
            result["overall"]["match_score"] = None
            result["career_match"].update(status="ineligible")
        elif result.get("applicant_access") == "unconfirmed":
            result["overall"].update(match_score=None, recommendation="unknown")
            result["career_match"].update(status="pending", partial=True)
        return result

    def saved_match_score_for_user(self, user_id: str, opportunity_id: str) -> int | None:
        row = self.connection.execute("""SELECT match_json FROM match_results
            JOIN users ON users.artist_id=match_results.artist_id
            WHERE users.id=? AND opportunity_id=?""", (user_id, opportunity_id)).fetchone()
        score = json.loads(row[0]).get("overall", {}).get("match_score") if row else None
        return score if type(score) is int else None

    def cached_match(self, artist_id: str, opportunity_id: str, signature: str) -> dict[str, Any] | None:
        row = self.connection.execute("""
            SELECT match_json FROM match_results WHERE artist_id = ? AND opportunity_id = ?
        """, (artist_id, opportunity_id)).fetchone()
        if row:
            result = json.loads(row["match_json"])
            if result.get("stageviva_assessment", {}).get("input_signature") == signature:
                return result
        return None

    def queue_notification(self, artist_id: str, opportunity_id: str, match: dict[str, Any]) -> bool:
        preferences = self.connection.execute("""
            SELECT email_notifications, in_app_notifications FROM users WHERE artist_id = ?
        """, (artist_id,)).fetchone()
        if preferences and not (preferences["email_notifications"] or preferences["in_app_notifications"]):
            return False
        notification_id = _stable_id("notification", f"{artist_id}:{opportunity_id}")
        cursor = self.connection.execute("""
            INSERT OR IGNORE INTO notification_outbox (id, artist_id, opportunity_id, match_json, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (notification_id, artist_id, opportunity_id, json.dumps(match, ensure_ascii=False), _utc_now()))
        self.connection.commit()
        return cursor.rowcount == 1

    def count(self, table: str) -> int:
        if table not in {"artists", "opportunities", "match_results", "notification_outbox"}:
            raise ValueError("Unknown StageViva table.")
        return int(self.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
