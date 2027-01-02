"""Lovable-ready REST API for StageViva."""

from __future__ import annotations

import os
import uuid
import re
import secrets
import hmac
import logging
import json
import mimetypes
import shutil
import threading
import tempfile
import zipfile
import time
from datetime import date, datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Annotated
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import jwt
from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request as FastAPIRequest, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from typing import Literal
from style_assessment import FIELD as NUMERIC_STYLE_FIELD, shadow_comparison
from evidence_scoring import (FACTS_FIELD, compare_assessments, style_key, name_key,
                              profile_fact_questions, apply_fact_answers, sync_confirmed_credits)
from pwdlib import PasswordHash

from artist_intelligence import analyse_artist, enrich_artist_dna
import apple_billing
from profile_setup import apply_basic, nationalities, language_names, limit_questions, record_followups, save_intake, read_intake, intake_key
from artist_profile import age_from_birth, known_age, normalise_gender, normalise_profile, experience_id, performer_skill_edits
from ai_safety import AIRequestsDisabledError, require_ai_requests_enabled
import institution_research
import scoring_backfill
from billing import (
    BillingConfigurationError,
    BillingProviderError,
    BillingSignatureError,
    SUPPORTED_PLANS,
    cancel_subscription,
    cancel_subscription_immediately,
    create_checkout_session,
    create_customer_portal_session,
    plan_for_price,
    plan_prices,
    retrieve_subscription,
    stripe_mode,
    stripe_requests_enabled,
    subscription_details,
    verify_webhook,
)
from cv_headshot import extract_cv_headshot, extracted_headshot_preview
import cv_preview
from applicant_eligibility import apply_us_applicant_guard
from catalogue_seed import seed_catalogue_if_empty
from database_backups import create_database_backup, list_database_backups
from match_engine import _apply_location_and_work_rights_guard, match_input_signature, reapply_deterministic_match_guards
from opportunity_quality import review_reason, safe_application_url, safe_official_website
from opportunity_source_facts import complete_source_facts
from public_source import public_url
from match_service import match_artist_to_opportunity
from native_push_notifications import (
    NativePushConfigurationError,
    NativePushDeliveryError,
    deliver_pending_native_push_notifications,
    send_test_native_push_notification,
)
from opportunity_discovery import DiscoveredOpportunity
from opportunity_imports import ImportInputError, ImportQueue, MAX_IMAGE_BYTES, MAX_IMAGES, MAX_TOTAL_BYTES, screenshot_source
from opportunity_intelligence import (
    DiscoveryContext,
    OpportunityFetchError,
    analyse_opportunity,
)
from opportunity_lifecycle import is_current_opportunity, opportunity_deadline
from opportunity_policy import is_school_or_training_opportunity, is_non_performer_opportunity
from opportunity_presentation import (
    OPPORTUNITY_CATEGORIES, OPPORTUNITY_TRACKS, field_value, matches_for_filters,
    opportunity_card, opportunity_categories, opportunity_detail, opportunity_track,
)
from push_notifications import deliver_pending_push_notifications, public_vapid_key, send_test_push_notification
from source_registry import get_active_sources
from opportunity_publication import prepare_publication
from opportunity_review import publication_issues
from storage import StageVivaStorage, merge_opportunity_updates

load_dotenv()

def _persistent_runtime_path(filename: str, environment_key: str, local_default: str) -> str:
    """Prefer Render's attached disk whenever it is available.

    Frontend deployments must never be able to leave the API writing profiles
    or CVs to the service's disposable working directory. Render mounts the
    production disk at ``/var/data``; local development continues to honour
    the configured path or the ordinary project-relative default.
    """
    disk_directory = Path("/var/data")
    if disk_directory.is_dir():
        return str(disk_directory / filename)
    return os.getenv(environment_key, local_default)


DATABASE_PATH = _persistent_runtime_path("stageviva.db", "STAGEVIVA_DB", "stageviva.db")
UPLOADS_DIR = Path(_persistent_runtime_path("uploads", "STAGEVIVA_UPLOADS_DIR", "data/uploads"))
IMPORTS_DIR = Path(_persistent_runtime_path("opportunity-imports", "STAGEVIVA_IMPORTS_DIR", "data/opportunity-imports"))
import_worker_lock = threading.Lock()
TOKEN_LIFETIME_SECONDS = 60 * 60 * 24 * 14
password_hasher = PasswordHash.recommended()
bearer_scheme = HTTPBearer(auto_error=False)
logger = logging.getLogger("stageviva.auth")
SUPPORTED_EXTERNAL_JWT_ALGORITHMS = frozenset({
    "RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "EdDSA",
})
MEMBERSHIP_TIERS = frozenset({"admin", "free", "pro", "school"})
source_scan_lock = threading.Lock()


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    display_name: str = Field(min_length=1, max_length=120)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class ProfileRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    profile: dict[str, Any] = Field(default_factory=dict)


class NotificationPreferencesRequest(BaseModel):
    email_notifications: bool
    in_app_notifications: bool


class PushSubscriptionRequest(BaseModel):
    endpoint: str = Field(min_length=1, max_length=4096)
    keys: dict[str, str]


class NativePushTokenRequest(BaseModel):
    token: str = Field(min_length=16, max_length=512)
    platform: str = Field(default="ios", pattern="^ios$")


class OpportunityTrackerRequest(BaseModel):
    application_status: str | None = Field(
        default=None,
        pattern="^(saved|preparing|applied|audition_booked|callback|offer|not_selected|withdrawn)$",
    )
    reminder_days: list[int] | None = Field(default=None, max_length=3)
    audition_at: str | None = Field(default=None, max_length=80)
    audition_location: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=2000)


class AdminOpportunityUpdateRequest(BaseModel):
    review_confirmed: bool | None = None
    title: str | None = Field(default=None, min_length=1, max_length=300)
    organisation: str | None = Field(default=None, min_length=1, max_length=240)
    role_summary: str | None = Field(default=None, min_length=1, max_length=500)
    location: str | None = Field(default=None, min_length=1, max_length=240)
    deadline: str | None = Field(default=None, min_length=1, max_length=120)
    official_url: str | None = Field(default=None, min_length=8, max_length=2048)
    contract_type: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=3000)
    country: str | None = Field(default=None, max_length=120)
    venue: str | None = Field(default=None, max_length=300)
    audition_locations: list[str] | None = None
    remote_application: bool | None = None
    published: str | None = Field(default=None, max_length=120)
    audition_dates: list[str] | None = None
    contract_start: str | None = Field(default=None, max_length=120)
    contract_end: str | None = Field(default=None, max_length=120)
    styles: list[str] | None = None
    techniques: list[str] | None = None
    experience_required_level: str | None = Field(default=None, max_length=240)
    professional_experience_required: bool | None = None
    roles_or_ranks: list[str] | None = None
    age_requirement: str | None = Field(default=None, max_length=240)
    height_requirement: str | None = Field(default=None, max_length=240)
    gender_requirement: str | None = Field(default=None, max_length=240)
    other_requirements: list[str] | None = None
    languages: list[str] | None = None
    work_rights_or_visa: str | None = Field(default=None, max_length=500)
    duration: str | None = Field(default=None, max_length=240)
    compensation: str | None = Field(default=None, max_length=500)
    accommodation: str | None = Field(default=None, max_length=500)
    travel: str | None = Field(default=None, max_length=500)
    visa_support: str | None = Field(default=None, max_length=500)
    application_method: str | None = Field(default=None, max_length=500)
    application_email: str | None = Field(default=None, max_length=320)
    application_materials: list[str] | None = None
    audition_fee: str | None = Field(default=None, max_length=240)
    track: str | None = Field(default=None, pattern="^(contract|agency|apprenticeship)$")
    categories: list[str] | None = None
    opportunity: dict[str, Any] | None = None
    visible: bool | None = None


class AdminManualOpportunityRequest(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    organisation: str = Field(default="Not specified", max_length=240)
    role_summary: str = Field(default="", max_length=500)
    location: str = Field(default="Not specified", max_length=240)
    deadline: str = Field(default="Not specified", max_length=120)
    official_url: str = Field(default="", max_length=2048)
    contract_type: str = Field(default="Not specified", max_length=240)
    application_email: str = Field(default="", max_length=320)
    description: str = Field(default="", max_length=3000)
    country: str = Field(default="unknown", max_length=120)
    track: str = Field(default="contract", pattern="^(contract|agency|apprenticeship)$")
    categories: list[str] = Field(default_factory=lambda: ["performing_arts"])
    opportunity: dict[str, Any] | None = None
    visible: bool = True
    review_confirmed: bool = False


class AdminOpportunityUrlRequest(BaseModel):
    official_url: str = Field(min_length=8, max_length=2048)


class AdminMembershipUpdateRequest(BaseModel):
    """Creator-controlled complimentary access for launch support."""
    membership_tier: str = Field(pattern="^(free|pro|school|admin)$")


class CheckoutSessionRequest(BaseModel):
    plan: str = Field(pattern="^(premium_monthly|audition_season)$")


class ArtistDNARequest(BaseModel):
    artist_dna: dict[str, Any]


class ArtistDNAAnswersRequest(BaseModel):
    answers: list[dict[str, str]] = Field(min_length=1, max_length=20)


class ArtistDNAUpdateRequest(BaseModel):
    """A safe partial update from the performer-facing profile editor."""
    updates: dict[str, Any] = Field(default_factory=dict)


def get_storage():
    storage = StageVivaStorage(DATABASE_PATH)
    try:
        yield storage
    finally:
        storage.close()


Storage = Annotated[StageVivaStorage, Depends(get_storage)]


def _token_secret(storage: StageVivaStorage) -> str:
    configured = os.getenv("STAGEVIVA_AUTH_SECRET")
    if configured:
        return configured
    return storage.get_or_create_setting("auth_secret", lambda: secrets.token_urlsafe(48))


def _public_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"], "email": user["email"], "display_name": user["display_name"],
        "profile": user["profile"], "artist_id": user["artist_id"],
        "membership_tier": _membership_tier(user),
        "is_admin": _is_admin_user(user),
        "notification_preferences": {
            "email_notifications": user["email_notifications"],
            "in_app_notifications": user["in_app_notifications"],
        },
        "created_at": user["created_at"],
    }


def _membership_tier(user: dict[str, Any]) -> str:
    tier = str(user.get("membership_tier") or "free").lower()
    # Honour early testers' access without exposing Beta as a public plan.
    if tier == "beta":
        return "pro"
    return tier if tier in MEMBERSHIP_TIERS else "free"


def _access_for_user(user: dict[str, Any]) -> dict[str, Any]:
    """One stable contract for Free and premium access."""
    tier = _membership_tier(user)
    immediate_access = tier in {"admin", "pro", "school"}
    return {
        "membership_tier": tier,
        "opportunities": {
            "release": "immediate" if immediate_access else "live_top_three",
            "show_full_details": immediate_access,
            "show_company_or_role_before_release": immediate_access,
            "show_apply_link_before_release": immediate_access,
        },
        "matches": {
            "realtime": True,
            "full_list": immediate_access,
            "explain_match_gaps": immediate_access,
        },
        "cv": {
            "reanalyses": "reasonable_use" if immediate_access else "one_per_30_days",
            "improvement_plan": immediate_access,
        },
    }


STRIPE_ENTITLED_STATUSES = frozenset({"active", "trialing", "past_due"})


def _sync_stripe_subscription(
    subscription: dict[str, Any], storage: StageVivaStorage, *, hinted_user_id: str = "",
) -> dict[str, Any] | None:
    """Persist one verified Stripe subscription and apply its entitlement."""
    details = subscription_details(subscription)
    user_id = (
        hinted_user_id
        or details["user_id"]
        or storage.find_billing_user(
            provider_customer_id=details["stripe_customer_id"],
            provider_subscription_id=details["stripe_subscription_id"],
        )
        or ""
    )
    if not user_id or not storage.get_user(user_id):
        logger.warning(
            "Ignored Stripe subscription %s because no StageViva user could be identified",
            details["stripe_subscription_id"],
        )
        return None
    configured_plan = plan_for_price(details["price_id"])
    entitled = details["status"] in STRIPE_ENTITLED_STATUSES and configured_plan is not None
    saved = storage.upsert_billing_subscription(
        user_id,
        provider_customer_id=details["stripe_customer_id"],
        provider_subscription_id=details["stripe_subscription_id"],
        plan=configured_plan or "",
        price_id=details["price_id"],
        status=details["status"],
        current_period_end=details["current_period_end"],
        cancel_at_period_end=details["cancel_at_period_end"],
    )
    storage.update_stripe_membership(user_id, entitled=entitled)
    if configured_plan is None:
        logger.warning(
            "Stripe subscription %s used an unrecognised price and received no access",
            details["stripe_subscription_id"],
        )
    return saved


def _cancel_billing_before_account_deletion(
    user: dict[str, Any], storage: StageVivaStorage,
) -> None:
    billing = storage.get_billing_subscription_for_user(user["id"])
    if not billing or billing["status"] not in STRIPE_ENTITLED_STATUSES:
        return
    subscription_id = str(billing.get("provider_subscription_id") or "")
    if not subscription_id:
        return
    try:
        cancel_subscription_immediately(subscription_id)
    except (BillingConfigurationError, BillingProviderError) as error:
        logger.exception("Could not cancel Stripe subscription before account deletion")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Your subscription could not be cancelled yet, so your account was not deleted. Please try again.",
        ) from error


def _cv_upload_limit_for_user(user: dict[str, Any]) -> int:
    """Basic users get two fresh CV analyses monthly; paid access gets five."""
    return 2 if _membership_tier(user) == "free" else 5


def _cv_upload_allowance(user: dict[str, Any], storage: StageVivaStorage) -> dict[str, int | bool]:
    limit = _cv_upload_limit_for_user(user)
    used = storage.cv_upload_count_this_month(user["id"])
    return {
        "used": used,
        "limit": limit,
        "remaining": max(0, limit - used),
        "can_upload": used < limit,
    }


def _is_immediate_access_user(user: dict[str, Any]) -> bool:
    return _membership_tier(user) != "free"


def _weekly_release_start() -> str:
    today = date.today()
    return (today.fromordinal(today.toordinal() - today.weekday())).isoformat()


def _released_match_ids(user: dict[str, Any], storage: StageVivaStorage, matches: list[dict[str, Any]]) -> set[str]:
    if _is_immediate_access_user(user):
        return {str(item["opportunity_id"]) for item in matches}
    candidates = [item for item in matches
                  if _is_actionable_match(item["match"])
                  and item["match"].get("stageviva_assessment", {}).get("confidence") != "insufficient"
                  and isinstance(item["match"].get("overall", {}).get("match_score"), (int, float))
                  and not isinstance(item["match"]["overall"]["match_score"], bool)
                  and 0 <= item["match"]["overall"]["match_score"] <= 100
                  and is_current_opportunity(item["opportunity"])
                  and not is_school_or_training_opportunity(item["opportunity"])
                  and not is_non_performer_opportunity(item["opportunity"])]
    # Access follows the three strongest current results. Filters never create
    # a different free selection, and historical weekly snapshots are ignored.
    candidates.sort(key=lambda item: (-item["match"]["overall"]["match_score"], str(item["opportunity_id"])))
    return set(list(dict.fromkeys(str(item["opportunity_id"]) for item in candidates))[:3])


def _locked_match_payload(item: dict[str, Any]) -> dict[str, Any]:
    """Do not send Premium title, company, place, deadline or score to Basic accounts."""
    return {
        "opportunity_id": item["opportunity_id"],
        "updated_at": item["updated_at"],
        "locked": True,
        "card": {
            "title": "Premium opportunity",
            "role_summary": "Full role details are available with Premium",
            "deadline": "",
            "location": "",
            "match_score": None,
            "match_level": "locked",
            "track": "",
            "categories": [],
        },
    }


def _present_matches_for_user(
    user: dict[str, Any], storage: StageVivaStorage, matches: list[dict[str, Any]],
    *, track: str | None, categories: set[str],
) -> list[dict[str, Any]]:
    released = _released_match_ids(user, storage, matches)
    presented = matches_for_filters(matches, track=track, categories=categories)
    if _is_immediate_access_user(user):
        return presented
    result = [
        item if str(item["opportunity_id"]) in released else _locked_match_payload(item)
        for item in presented
    ]
    # Keep the current free top three ahead of locked previews.
    result.sort(key=lambda item: item.get("locked") is True)
    return result


def _generic_basic_notification(item: dict[str, Any]) -> dict[str, Any]:
    score = item.get("match", {}).get("overall", {}).get("match_score", "New")
    return {
        "id": item["id"],
        "status": item["status"],
        "created_at": item["created_at"],
        "read_at": item.get("read_at"),
        "opportunity_id": item["opportunity_id"],
        "title": f"An opportunity matches you at {score}%",
        "opportunity_title": "",
        "locked": True,
    }


def _create_token(user_id: str, storage: StageVivaStorage) -> str:
    import time
    return jwt.encode(
        {"sub": user_id, "iat": int(time.time()), "exp": int(time.time()) + TOKEN_LIFETIME_SECONDS},
        _token_secret(storage), algorithm="HS256",
    )


def _lovable_auth_enabled() -> bool:
    """External auth is opt-in so the API remains runnable locally without Lovable."""
    return bool(os.getenv("STAGEVIVA_AUTH_JWKS_URL"))


@lru_cache(maxsize=4)
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def _verify_lovable_token(token: str) -> dict[str, Any]:
    """Verify a Lovable Cloud/Supabase access token using its published JWKS."""
    jwks_url = os.getenv("STAGEVIVA_AUTH_JWKS_URL")
    if not jwks_url:
        raise jwt.InvalidTokenError("External authentication is not configured.")
    header = jwt.get_unverified_header(token)
    algorithm = header.get("alg")
    if algorithm == "HS256":
        return _verify_hs256_token_with_supabase(token)
    if algorithm not in SUPPORTED_EXTERNAL_JWT_ALGORITHMS:
        raise jwt.InvalidTokenError("Unsupported token algorithm.")
    signing_key = _jwks_client(jwks_url).get_signing_key_from_jwt(token)
    options: dict[str, Any] = {"algorithms": [algorithm]}
    issuer = os.getenv("STAGEVIVA_AUTH_ISSUER")
    audience = os.getenv("STAGEVIVA_AUTH_AUDIENCE")
    if issuer:
        options["issuer"] = issuer
    if audience:
        options["audience"] = audience
    else:
        options["options"] = {"verify_aud": False}
    return jwt.decode(token, signing_key.key, **options)


def _verify_hs256_token_with_supabase(token: str) -> dict[str, Any]:
    """Validate legacy HS256 sessions without copying Supabase's JWT secret."""
    publishable_key = os.getenv("STAGEVIVA_SUPABASE_PUBLISHABLE_KEY")
    issuer = os.getenv("STAGEVIVA_AUTH_ISSUER", "").rstrip("/")
    if not publishable_key or not issuer:
        raise jwt.InvalidTokenError("HS256 verification is not configured.")
    request = Request(
        f"{issuer}/user",
        headers={"Authorization": f"Bearer {token}", "apikey": publishable_key},
        method="GET",
    )
    try:
        with urlopen(request, timeout=10) as response:  # nosec B310 - configured Supabase origin
            user = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
        raise jwt.InvalidTokenError("Supabase rejected the access token.") from error
    if not isinstance(user, dict) or not isinstance(user.get("id"), str):
        raise jwt.InvalidTokenError("Supabase returned an invalid user response.")
    return {**user, "sub": user["id"]}


def _external_display_name(payload: dict[str, Any]) -> str | None:
    metadata = payload.get("user_metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    for value in (metadata.get("full_name"), metadata.get("name"), payload.get("email")):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    storage: Storage,
) -> dict[str, Any]:
    if not credentials:
        logger.warning("Authentication rejected: no bearer token was supplied.")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    try:
        if _lovable_auth_enabled():
            payload = _verify_lovable_token(credentials.credentials)
            subject = str(payload["sub"])
            user = storage.get_or_create_external_user(
                subject,
                payload.get("email") if isinstance(payload.get("email"), str) else None,
                _external_display_name(payload),
            )
        else:
            payload = jwt.decode(credentials.credentials, _token_secret(storage), algorithms=["HS256"])
            user = storage.get_user(str(payload["sub"]))
    except (jwt.PyJWTError, jwt.PyJWKClientError, KeyError) as error:
        logger.warning("Authentication rejected: %s", error)
        user = None
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token.")
    return storage.reconcile_paid_membership(user["id"]) or user


CurrentUser = Annotated[dict[str, Any], Depends(current_user)]


def _is_owner_email(email: str) -> bool:
    """Check the founder allow-list configured in Render without exposing it."""
    allowed = {
        email.strip().casefold()
        for email in os.getenv("STAGEVIVA_ADMIN_EMAILS", "").split(",")
        if email.strip()
    }
    return email.casefold() in allowed


def _is_admin_user(user: dict[str, Any]) -> bool:
    """Allow founder-approved collaborators to moderate content, never self-promote."""
    return _is_owner_email(user["email"]) or _membership_tier(user) == "admin"


def _delete_private_uploads(user_id: str) -> None:
    """Delete only the known user's upload folder, never a broader path."""
    root = UPLOADS_DIR.resolve()
    target = (root / user_id).resolve()
    if target.parent != root:
        raise RuntimeError("Refusing an unsafe account-data deletion path.")
    if target.is_dir():
        shutil.rmtree(target)


def require_admin(user: CurrentUser) -> dict[str, Any]:
    """Restrict moderation to the founder and approved admin collaborators."""
    if not _is_admin_user(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access required.")
    return user


AdminUser = Annotated[dict[str, Any], Depends(require_admin)]


def require_owner(user: CurrentUser) -> dict[str, Any]:
    """Only the founder can grant, revoke, or elevate account access."""
    if not _is_owner_email(user["email"]):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Founder access required.")
    return user


OwnerUser = Annotated[dict[str, Any], Depends(require_owner)]


@asynccontextmanager
async def lifespan(_: FastAPI):
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    # If the service is restarted mid-analysis, resume from the securely saved
    # CV instead of leaving the performer on a permanent loading screen.
    storage = StageVivaStorage(DATABASE_PATH)
    try:
        seeded = seed_catalogue_if_empty(storage)
        if seeded:
            logger.info("Seeded %s validated opportunities for a new database", seeded)
        restored = storage.restore_current_legacy_hidden_opportunities()
        if restored:
            logger.info("Restored %s current opportunities hidden by the legacy quality gate", restored)
        hidden = _hide_expired_opportunities(storage)
        if hidden:
            logger.info("Hidden %s expired opportunities from the live feed", hidden)
        schools = _hide_school_opportunities(storage)
        if schools:
            logger.info("Hidden %s school or general-training adverts from the live feed", schools)
        _hide_non_performer_opportunities(storage)
        duplicates = storage.hide_duplicate_opportunities()
        if duplicates:
            logger.info("Hidden %s duplicate opportunities from the live feed", duplicates)
        recovered_duplicates = storage.restore_false_generic_url_duplicates()
        if recovered_duplicates:
            logger.info("Restored %s distinct opportunities hidden through generic application links", recovered_duplicates)
        matching_users = storage.list_matching_cv_analyses()
        pending_users = storage.list_processing_cv_analyses()
        # The OCR release can repair existing image-only CVs once, including
        # the launch user's failed profile, without asking for another upload.
        pending_users.extend(storage.claim_legacy_unreadable_cv_retries())
        pending_users = list(dict.fromkeys(pending_users))
        artists_to_refresh = storage.list_registered_artists() if seeded else []
        storage.seed_institution_research()
        scoring_backfill.pause_for_calibration(storage)
    finally:
        storage.close()
    for user_id in pending_users:
        user_directory = UPLOADS_DIR / user_id
        files = sorted(user_directory.glob("cv.*"), key=lambda path: path.stat().st_mtime, reverse=True)
        if files:
            threading.Thread(
                target=_analyse_uploaded_cv_in_background,
                args=(user_id, str(files[0])), daemon=True,
            ).start()
    for user_id in matching_users:
        # Resume only the unfinished matching phase, never reanalyse the CV.
        threading.Thread(target=_finish_uploaded_cv_matches, args=(user_id,), daemon=True).start()
    # Headshot extraction was introduced after some beta CVs had already been
    # analysed. Backfill those private uploads once, without asking anyone to
    # re-upload their CV.
    for user_directory in UPLOADS_DIR.iterdir():
        if user_directory.is_dir():
            threading.Thread(
                target=_backfill_cv_headshot,
                args=(user_directory.name,), daemon=True,
            ).start()
    # A performer may upload their CV just before the first catalogue is
    # available. Refresh those stored profiles after seeding so they are not
    # asked to upload the same CV again.
    for artist_id, artist_dna in artists_to_refresh:
        threading.Thread(
            target=_refresh_existing_artist_matches,
            args=(artist_id, artist_dna), daemon=True,
        ).start()
    import_stop = threading.Event()
    import_thread = _start_import_worker(import_stop)
    matching_thread = threading.Thread(target=_cv_matching_retry_worker, args=(import_stop,), daemon=True)
    matching_thread.start()
    research_thread = threading.Thread(target=_institution_research_worker, args=(import_stop,), daemon=True)
    research_thread.start()
    try:
        yield
    finally:
        import_stop.set()
        if import_thread:
            import_thread.join(timeout=2)
        matching_thread.join(timeout=2)
        research_thread.join(timeout=2)


app = FastAPI(title="StageViva API", version="0.1.0", lifespan=lifespan)
origins = [origin.strip() for origin in os.getenv(
    "STAGEVIVA_CORS_ORIGINS",
    "http://localhost:5173,http://localhost:3000",
).split(",") if origin.strip()]
# Capacitor's native WebView identifies itself differently by platform and
# version. Android uses https://localhost, while older iOS builds commonly use
# capacitor://localhost. Keep these native origins regardless of a deployment
# specific browser-origin setting so CV uploads work in the installed apps.
origins = list(dict.fromkeys([
    *origins,
    "http://localhost",
    "https://localhost",
    "capacitor://localhost",
    "ionic://localhost",
]))
app.add_middleware(
    CORSMiddleware, allow_origins=origins, allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    # Lovable Cloud adds its Supabase client-identification headers to browser
    # requests.  They are harmless here (authentication still depends on the
    # verified bearer JWT), but CORS must allow them before a CV reaches us.
    allow_headers=["Authorization", "Content-Type", "Accept", "apikey", "x-client-info"],
)


@app.get("/health")
def health() -> dict[str, Any]:
    payload = {"status": "ok", "service": "stageviva-api",
               "institution_research": institution_research.research_limits(),
               "daily_ai_request_limit": int(os.getenv("STAGEVIVA_AI_DAILY_REQUEST_LIMIT", "100"))}
    if revision := os.getenv("RENDER_GIT_COMMIT", ""):
        payload["revision"] = revision[:12]
    return payload


@app.get("/sources")
def source_status(admin: AdminUser, storage: Storage) -> dict[str, Any]:
    return {
        "sources": [{
            "name": source.name, "category": source.category, "priority": source.priority,
            "active": source.active, "automation_ready": source.automation_ready,
        } for source in get_active_sources()],
        "recent_runs": storage.list_source_runs(),
    }


@app.get("/public/activity")
def public_catalogue_activity(storage: Storage, response: Response) -> dict[str, Any]:
    from public_activity import weekly_activity
    response.headers["Cache-Control"] = "public, max-age=300"
    return weekly_activity(storage)


@app.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, storage: Storage) -> dict[str, Any]:
    if _lovable_auth_enabled():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Create your account through the StageViva website or app.")
    try:
        user = storage.create_user(payload.email, password_hasher.hash(payload.password), payload.display_name)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return {"access_token": _create_token(user["id"], storage), "token_type": "bearer", "user": _public_user(user)}


@app.post("/auth/login")
def login(payload: LoginRequest, storage: Storage) -> dict[str, Any]:
    if _lovable_auth_enabled():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Sign in through the StageViva website or app.")
    user = storage.get_user_by_email(payload.email)
    if not user or not password_hasher.verify(payload.password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    return {"access_token": _create_token(user["id"], storage), "token_type": "bearer", "user": _public_user(user)}


@app.get("/me")
def me(user: CurrentUser, storage: Storage) -> dict[str, Any]:
    from research_access import access as research_access_for
    return {**_public_user(user), "research_access": research_access_for(storage, user["id"])}


@app.get("/me/access")
def get_my_access(user: CurrentUser, storage: Storage) -> dict[str, Any]:
    """Return feature access without exposing billing-provider implementation details."""
    access = _access_for_user(user)
    allowance = _cv_upload_allowance(user, storage)
    # The nested object is convenient for new clients; the flat names retain a
    # stable, simple contract for existing mobile and web builds.
    access["cv_uploads"] = allowance
    access["cv_uploads_used_this_month"] = allowance["used"]
    access["cv_uploads_limit"] = allowance["limit"]
    access["cv_uploads_remaining"] = allowance["remaining"]
    access["can_upload_cv"] = allowance["can_upload"]
    return access


@app.get("/me/billing")
def get_my_billing(user: CurrentUser, storage: Storage) -> dict[str, Any]:
    """Return safe subscription state without exposing Stripe credentials."""
    billing = storage.get_billing_subscription_for_user(user["id"])
    configured_plans = {plan for plan, price in plan_prices().items() if price}
    return {
        "mode": stripe_mode(),
        "checkout_available": stripe_requests_enabled() and configured_plans == SUPPORTED_PLANS,
        "subscription": ({
            "plan": billing.get("plan"),
            "status": billing.get("status"),
            "current_period_end": billing.get("current_period_end"),
            "cancel_at_period_end": billing.get("cancel_at_period_end", False),
            "can_manage": bool(billing.get("provider_customer_id")),
        } if billing else None),
    }


@app.post("/billing/checkout")
def start_billing_checkout(
    payload: CheckoutSessionRequest, user: CurrentUser, storage: Storage,
) -> dict[str, str]:
    """Create a hosted Stripe Checkout without handling card data in StageViva."""
    existing = storage.get_billing_subscription_for_user(user["id"])
    if (existing and existing["status"] in STRIPE_ENTITLED_STATUSES) or _membership_tier(user) != "free":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This account already has an active StageViva subscription.",
        )
    try:
        session = create_checkout_session(
            user_id=user["id"],
            email=user["email"],
            plan=payload.plan,
            stripe_customer_id=(str(existing.get("provider_customer_id") or "") if existing else None),
        )
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    except BillingConfigurationError as error:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from error
    except BillingProviderError as error:
        logger.exception("Stripe Checkout creation failed")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error
    checkout_url = str(session.get("url") or "")
    if not checkout_url.startswith("https://checkout.stripe.com/"):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Stripe returned an invalid checkout link.")
    return {"checkout_url": checkout_url, "session_id": str(session.get("id") or "")}


class ApplePurchaseRequest(BaseModel):
    signed_transaction: str = Field(min_length=20, max_length=40000)


class AppleNotificationRequest(BaseModel):
    signedPayload: str = Field(min_length=20, max_length=120000)


def _apple_billing_error(error: Exception) -> HTTPException:
    code = (503 if isinstance(error, apple_billing.AppleConfigurationError)
            else 502 if isinstance(error, apple_billing.AppleProviderError) else 422)
    return HTTPException(status_code=code, detail=str(error))


@app.get("/me/billing/apple")
def get_apple_billing(user: CurrentUser, storage: Storage) -> dict[str, Any]:
    token = apple_billing.account_token(user["id"])
    storage.register_apple_account(user["id"], token)
    subscriptions = storage.apple_subscriptions_for_user(user["id"])
    return {
        "available": apple_billing.configured(), "product_id": apple_billing.PRODUCT_ID,
        "account_token": token,
        "premium": _membership_tier(user) != "free",
        "subscription": ({key: subscriptions[0][key] for key in (
            "product_id", "status", "expires_at", "auto_renew", "environment",
        )} if subscriptions else None),
    }


@app.post("/billing/apple/verify")
def verify_apple_purchase(payload: ApplePurchaseRequest, user: CurrentUser, storage: Storage) -> dict[str, Any]:
    try:
        details = apple_billing.verify_purchase(payload.signed_transaction, user["id"])
        storage.register_apple_account(user["id"], apple_billing.account_token(user["id"]))
        storage.save_apple_subscription(user["id"], details)
    except (apple_billing.AppleConfigurationError, apple_billing.AppleProviderError,
            apple_billing.AppleVerificationError, ValueError) as error:
        raise _apple_billing_error(error) from error
    updated = storage.get_user(user["id"]) or user
    return {"verified": True, "premium": _membership_tier(updated) != "free", "status": details["status"]}


@app.post("/billing/apple/notifications")
def apple_notifications(payload: AppleNotificationRequest, storage: Storage) -> dict[str, bool]:
    try:
        event_id, details = apple_billing.verify_notification(payload.signedPayload)
        event_key = f"apple:{event_id}"
        if storage.billing_event_processed(event_key):
            return {"received": True}
        if details:
            user_id = storage.apple_user_for_token(details["account_token"])
            # Deleted/unrecognised accounts are never recreated by notifications.
            if user_id and storage.get_user(user_id):
                storage.save_apple_subscription(user_id, details)
        storage.record_billing_event(event_key, "apple")
    except (apple_billing.AppleConfigurationError, apple_billing.AppleProviderError,
            apple_billing.AppleVerificationError, ValueError) as error:
        raise _apple_billing_error(error) from error
    return {"received": True}


@app.post("/billing/portal")
def open_billing_portal(user: CurrentUser, storage: Storage) -> dict[str, str]:
    billing = storage.get_billing_subscription_for_user(user["id"])
    customer_id = str(billing.get("provider_customer_id") or "") if billing else ""
    if not customer_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No paid subscription found.")
    try:
        session = create_customer_portal_session(customer_id)
    except (ValueError, BillingConfigurationError) as error:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from error
    except BillingProviderError as error:
        logger.exception("Stripe customer portal creation failed")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error
    portal_url = str(session.get("url") or "")
    if not portal_url.startswith("https://billing.stripe.com/"):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Stripe returned an invalid billing link.")
    return {"portal_url": portal_url}


@app.post("/billing/cancel")
def schedule_billing_cancellation(user: CurrentUser, storage: Storage) -> dict[str, Any]:
    """Keep access until the paid period ends, then let Stripe revoke it by webhook."""
    billing = storage.get_billing_subscription_for_user(user["id"])
    subscription_id = str(billing.get("provider_subscription_id") or "") if billing else ""
    if not subscription_id or billing["status"] not in STRIPE_ENTITLED_STATUSES:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active subscription found.")
    try:
        subscription = cancel_subscription(subscription_id)
    except BillingConfigurationError as error:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from error
    except BillingProviderError as error:
        logger.exception("Stripe subscription cancellation failed")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error
    saved = _sync_stripe_subscription(subscription, storage, hinted_user_id=user["id"])
    return {
        "status": saved["status"] if saved else billing["status"],
        "cancel_at_period_end": bool(saved["cancel_at_period_end"] if saved else True),
    }


@app.post("/billing/webhook")
async def stripe_billing_webhook(
    request: FastAPIRequest,
    storage: Storage,
    stripe_signature: Annotated[str | None, Header(alias="Stripe-Signature")] = None,
) -> dict[str, bool]:
    """Apply only signed, idempotent Stripe subscription events."""
    payload = await request.body()
    try:
        event = verify_webhook(payload, stripe_signature or "")
    except BillingConfigurationError as error:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from error
    except BillingSignatureError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    event_id = str(event["id"])
    if storage.billing_event_processed(event_id):
        return {"received": True}
    event_type = str(event.get("type") or "")
    event_object = event.get("data", {}).get("object", {})
    if not isinstance(event_object, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Stripe event data is invalid.")
    try:
        if event_type in {"customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"}:
            _sync_stripe_subscription(event_object, storage)
        elif event_type in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
            subscription_id = str(event_object.get("subscription") or "")
            metadata = event_object.get("metadata") if isinstance(event_object.get("metadata"), dict) else {}
            hinted_user_id = str(
                event_object.get("client_reference_id") or metadata.get("stageviva_user_id") or ""
            )
            if subscription_id:
                _sync_stripe_subscription(
                    retrieve_subscription(subscription_id), storage, hinted_user_id=hinted_user_id,
                )
    except (BillingConfigurationError, BillingProviderError) as error:
        logger.exception("Stripe webhook could not be completed")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from error
    storage.record_billing_event(event_id, event_type)
    return {"received": True}


def _require_premium_access(user: dict[str, Any]) -> None:
    if _membership_tier(user) not in {"admin", "pro", "school"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This Premium profile insight is not included with Free access.",
        )


def _cv_insights(artist_dna: dict[str, Any]) -> list[dict[str, str]]:
    """Turn evidence-backed profile gaps into a short Premium improvement plan."""
    insights: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(area: str, message: str, action: str) -> None:
        key = f"{area}:{message}".casefold()
        if key not in seen and len(insights) < 6:
            seen.add(key)
            insights.append({"area": area, "message": message, "action": action})

    intelligence = artist_dna.get("intelligence", {})
    pending_fields = {question["id"] for question in _matching_profile_questions(artist_dna)}
    missing_field_labels = (
        (r"\bage\b|date of birth|birthday", "date_of_birth"),
        (r"\b(?:current )?location\b|based in", "current_location"),
        (r"\bcontract (?:types|preferences)\b", "contract_preferences"),
        (r"\bnationality\b|\bcitizenship\b", "nationality"),
        (r"\bgender\b", "gender"),
        (r"\bwork rights\b|\bvisa status\b", "work_rights"),
        (r"\bavailability\b", "availability"),
        (r"\brelocation\b", "relocation"),
    )
    for missing in intelligence.get("missing_information", []) if isinstance(intelligence, dict) else []:
        text = str(missing).strip()
        # Model notes describe the CV at extraction time. A later profile
        # answer must remove that old prompt without another paid analysis.
        recognised = [key for pattern, key in missing_field_labels if re.search(pattern, text, re.I)]
        if recognised and all(key not in pending_fields for key in recognised):
            continue
        if text:
            add("CV evidence", text[0].upper() + text[1:], "Add this to your performer profile if you can evidence it.")
    physical = artist_dna.get("physical", {})
    if not isinstance(physical, dict) or not physical.get("headshot_available"):
        add("Headshot", "No professional headshot is available yet.", "Add a clear professional headshot.")
    for question in _matching_profile_questions(artist_dna):
        question_id = str(question.get("id", ""))
        labels = {
            "gender": ("Matching", "Your gender preference for gender-specific roles is not set."),
            "work_rights": ("Eligibility", "Your work-rights information is not set."),
            "availability": ("Availability", "Your availability for a new contract is not set."),
            "relocation": ("Preferences", "Your relocation preference is not set."),
        }
        if question_id in labels:
            area, message = labels[question_id]
            add(area, message, "Complete this in your performer profile.")
    return insights


@app.get("/me/cv-insights")
def get_cv_insights(user: CurrentUser, storage: Storage) -> dict[str, Any]:
    """Premium-only, evidence-based prompts to make a performer profile stronger."""
    _require_premium_access(user)
    artist = storage.get_artist_for_user(user["id"])
    if not artist:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload a CV to see profile insights.")
    return {"items": _cv_insights(artist["dna"])}


@app.put("/me/profile")
def update_profile(payload: ProfileRequest, user: CurrentUser, storage: Storage) -> dict[str, Any]:
    saved_user = storage.update_user_profile(user["id"], payload.display_name, payload.profile)
    # Keep a performer-confirmed gender from the compact profile editor in
    # their matching DNA too. This supports both the current basic editor and
    # the full Artist DNA editor without asking the performer twice.
    gender = _normalise_gender(
        payload.profile.get("gender", payload.profile.get("gender_identity"))
    )
    artist = storage.get_artist_for_user(user["id"])
    if artist and gender != "unknown":
        existing = _normalise_gender(artist["dna"].get("identity", {}).get("gender"))
        if gender != existing:
            updated_dna = _deep_merge(artist["dna"], {"identity": {"gender": gender}})
            _store_and_match_artist(user["id"], updated_dna, storage)
    return _public_user(saved_user)


@app.delete("/me/account")
def delete_my_account(user: CurrentUser, storage: Storage) -> dict[str, bool]:
    """Let a performer permanently remove their own active account data."""
    _cancel_billing_before_account_deletion(user, storage)
    try:
        _delete_private_uploads(user["id"])
    except OSError as error:
        logger.exception("Could not remove uploads for account deletion")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail="Your account could not be deleted yet. Please try again.") from error
    deleted = storage.delete_user_account(user["id"])
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
    return {"ok": True}


@app.get("/me/artist-dna")
def get_artist_dna(user: CurrentUser, storage: Storage) -> dict[str, Any]:
    artist = storage.get_artist_for_user(user["id"])
    if not artist:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No Artist DNA yet.")
    artist["dna"] = _artist_dna_with_profile_questions(artist["dna"], _private_fact_questions(user["id"], artist["dna"], storage))
    return artist


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip() or value.strip().lower() in {"unknown", "not specified", "n/a"}
    if isinstance(value, list):
        return not any(not _is_missing(item) for item in value)
    return not bool(value)


def _age_from_date_of_birth(value: Any, today: date | None = None) -> str | None:
    """Calculate age from a confirmed date rather than asking AI to infer it."""
    return age_from_birth(value, today)


def _synchronise_date_of_birth(identity: dict[str, Any]) -> None:
    calculated_age = _age_from_date_of_birth(identity.get("date_of_birth"))
    if calculated_age is not None:
        identity["age"] = calculated_age


_GENDER_ALIASES = {
    "male": "male", "man": "male", "men": "male", "m": "male",
    "female": "female", "woman": "female", "women": "female", "f": "female",
    "non-binary": "non_binary", "nonbinary": "non_binary", "non binary": "non_binary",
    "prefer not to say": "unknown", "unknown": "unknown", "": "unknown",
}


def _normalise_gender(value: Any) -> str:
    """Normalise a performer-confirmed gender without making assumptions."""
    return normalise_gender(value)


def _availability_review_due(preferences: dict[str, Any], today: date | None = None) -> bool:
    """Ask performers to reconfirm a relative start window about monthly."""
    if _is_missing(preferences.get("availability")):
        return False
    confirmed_at = str(preferences.get("availability_confirmed_at") or "").strip()
    try:
        last_confirmation = date.fromisoformat(confirmed_at)
    except ValueError:
        # Missing confirmation time cannot truthfully mean "over a month ago".
        return False
    return ((today or date.today()) - last_confirmation).days >= 30


def _confirm_availability(preferences: dict[str, Any], value: str) -> None:
    preferences["availability"] = value
    preferences["availability_confirmed_at"] = date.today().isoformat()


def _matching_profile_questions(artist_dna: dict[str, Any]) -> list[dict[str, Any]]:
    """Return only short, actionable questions that influence matching."""
    identity = artist_dna.get("identity", {})
    eligibility = artist_dna.get("eligibility", {})
    preferences = artist_dna.get("preferences", {})
    questions: list[dict[str, Any]] = []
    if _age_from_date_of_birth(identity.get("date_of_birth")) is None and not known_age(identity.get("age")):
        questions.append({"id": "date_of_birth", "question": "What is your date of birth?", "type": "date"})
    if _is_missing(identity.get("gender")):
        questions.append({
            "id": "gender", "question": "Which gender should we use when matching gender-specific roles?",
            "type": "single_select", "options": ["Male", "Female", "Non-binary", "Prefer not to say"],
        })
    if not nationalities(identity):
        questions.append({"id": "nationality", "question": "Which nationalities do you hold?", "type": "country_select"})
    if not language_names(artist_dna):
        questions.append({"id": "languages", "question": "Which languages do you speak?", "type": "language_select"})
    if _is_missing(identity.get("location")):
        questions.append({"id": "current_location", "question": "Where are you currently based?", "type": "text"})
    if _is_missing(eligibility.get("work_rights")) and _is_missing(eligibility.get("visa_status")):
        questions.append({
            "id": "work_rights", "question": "Do you currently have the right to work where you are based?",
            "type": "single_select", "options": ["Yes", "No", "I need visa sponsorship", "Not sure"],
        })
    if _is_missing(preferences.get("availability")):
        questions.append({
            "id": "availability", "question": "When are you next available for a new contract?",
            "type": "single_select", "options": ["Available now", "Within 1 month", "Within 3 months", "Choose a date"],
        })
    elif _availability_review_due(preferences):
        questions.append({
            "id": "availability_review",
            "question": "Is your current availability still right?",
            "type": "single_select",
            "options": ["Available now", "Within 1 month", "Within 3 months", "Choose a date"],
            "current_value": str(preferences.get("availability")),
        })
    if _is_missing(preferences.get("relocation_preferences")):
        questions.append({
            "id": "relocation", "question": "Would you be willing to relocate for the right opportunity?",
            "type": "single_select", "options": ["Yes, internationally", "Yes, within my region", "No", "Depends on the contract"],
        })
    if _is_missing(preferences.get("contract_preferences")):
        questions.append({
            "id": "contract_preferences", "question": "What kinds of opportunity are you looking for?",
            "type": "multi_select", "options": ["Paid company contract", "Freelance/project work", "Apprenticeship or trainee role", "Cruise/resort contract", "Commercial or screen work"],
        })
    unresolved = [entry for entry in artist_dna.get("career", {}).get("unclassified_performances", []) if isinstance(entry, dict) and not entry.get("classification_deferred")]
    for entry in unresolved[:1]:
        if isinstance(entry, dict):
            label = " - ".join(str(entry.get(k) or "").strip() for k in ("organisation", "role", "start_date") if entry.get(k))
            questions.append({"id": f"performance_kind:{experience_id(entry)}",
                              "question": f"Was your work in {label[:65]} paid?",
                              "type": "single_select", "options": ["Yes", "No"]})
    deferred = set(artist_dna.get("profile_question_deferred", []))
    return [q for q in questions if q["id"] not in deferred]


def _private_fact_questions(user_id: str, dna: dict, storage: StageVivaStorage) -> list[dict]:
    assessment = storage.get_evidence_assessment("artist", user_id, dna)
    if assessment.get("version") == "career-dna-v1":
        from cv_followup_questions import questions
        return questions(dna, assessment)
    base = _matching_profile_questions(dna)
    preferences = dna.get("preferences", {})
    if assessment.get("version") == "career-dna-v1":
        from profile_fact_rules import cv_style_evidence, role_styles
        from career_dna import discipline
        known_styles = set(cv_style_evidence(assessment.get("facts", {})))
        known_styles.update(discipline(r.get("discipline")) for r in dna.get("disciplines", []) if isinstance(r, dict))
        known_styles.update(r.get("style") for r in assessment.get("styles", []) if r.get("score") is not None)
        known_styles.update(style for e in assessment.get("facts", {}).get("events", []) for style in role_styles(e))
        from profile_setup import STYLE_NAMES
        other_styles = [name for name, style in STYLE_NAMES.items() if style not in known_styles]
        if not dna.get("disciplines_reviewed") and other_styles:
            base.append({"id": "all_disciplines", "question": "Any other styles you feel strong in, train or perform in?", "type": "multi_select", "options": [*other_styles, "No other styles"]})
        if not preferences.get("preferred_countries") and not preferences.get("geography_deferred") and not preferences.get("work_location_scope"):
            base.append({"id": "preferred_countries", "question": "Which countries would you like to work in? Separate names with commas, or write Worldwide or Prefer not to say.", "type": "text"})
        if preferences.get("preferred_countries") and not preferences.get("location_priority") and not preferences.get("work_location_scope"):
            base.append({"id": "location_priority", "question": "How important is your preferred work location?", "type": "single_select", "options": ["Flexible preference", "Strong preference", "Non-negotiable", "Prefer not to say"]})
        # A question is keyed by fact rather than by listing, so one answer
        # resolves the same requirement across multiple relevant opportunities.
        from career_matching import compare
        deferred = set(dna.get("matching_deferred", []))
        asked = {q["id"] for q in base}
        for oid, document in storage.list_opportunity_dnas(limit=20):
            target = storage.get_evidence_assessment("opportunity", oid, document)
            if target.get("version") != "career-dna-v1":
                continue
            preview = compare(assessment, target, dna, document)
            if preview.get("eligibility") == "ineligible":
                continue
            for q in preview.get("questions", []):
                if q["id"] not in asked and q["id"] not in deferred:
                    base.append(q); asked.add(q["id"])
    deferred_profile = set(dna.get("profile_question_deferred", []))
    base = [q for q in base if q["id"] not in deferred_profile]
    if assessment["status"] == "current" and assessment["facts_status"] == "source_checked":
        # The new per-credit questions replace the old classification question;
        # never ask the same professional/student distinction twice.
        base = [q for q in base if not q["id"].startswith("performance_kind:")]
        factual = profile_fact_questions(assessment["facts"])
        essential = [q for q in factual if q["id"].rsplit(":", 1)[-1] in {"kind", "training_stage", "institution", "programme"}]
        details = [q for q in factual if q not in essential]
        questions = [*essential, *base, *details]
        return limit_questions(questions, dna)
    return limit_questions(base, dna)


def _artist_dna_with_profile_questions(artist_dna: dict[str, Any], extra_questions: list[dict] | None = None) -> dict[str, Any]:
    """Expose the practical matching questions with every Artist DNA response.

    The CV model identifies gaps, while this layer consistently turns the
    important gaps into the short setup questions the product can ask.
    """
    enriched = normalise_profile(artist_dna)
    enriched.pop(NUMERIC_STYLE_FIELD, None)
    enriched.pop(FACTS_FIELD, None)
    intelligence = enriched.setdefault("intelligence", {})
    generated = limit_questions(_matching_profile_questions(enriched), enriched) if extra_questions is None else extra_questions
    intelligence["questions_to_ask"] = [item["question"] for item in generated]
    intelligence["profile_questions"] = generated
    return enriched


@app.get("/me/profile-questions")
def get_profile_questions(user: CurrentUser, storage: Storage) -> dict[str, Any]:
    artist = storage.get_artist_for_user(user["id"])
    if not artist:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No Artist DNA yet.")
    return {"questions": _private_fact_questions(user["id"], artist["dna"], storage)}


def _career_v2_matching_enabled(storage: StageVivaStorage) -> bool:
    """Both rollout switches are required; never enable matching as a side effect."""
    return storage.career_v2_matching_enabled()


def _match_artist_against_catalogue(
    artist_id: str, artist_dna: dict[str, Any], storage: StageVivaStorage,
    *, targets: list[str] | None = None, reuse_existing: bool = False, progress: Any = None, numeric_only: bool = False,
) -> dict[str, int]:
    matched = queued = failed = budget_blocked = configuration_blocked = 0
    deterministic = numeric_only or _career_v2_matching_enabled(storage)
    refresh_limit = None if deterministic else max(1, int(os.getenv("STAGEVIVA_MAX_MATCHES_PER_REFRESH", "20")))
    opportunities = storage.list_opportunity_dnas(limit=None if targets is not None else refresh_limit)
    if targets is not None:
        opportunities = [(key, value) for key, value in opportunities if key in set(targets)]
    prior = {key: match for key, _, match in storage.list_cached_matches_for_artist(artist_id)} if reuse_existing else {}

    # OpenAI matching is network-bound. Evaluate a small group concurrently,
    # then keep database writes serial so SQLite remains reliable.
    pending = []
    registered = storage.connection.execute("SELECT id FROM users WHERE artist_id=?", (artist_id,)).fetchone()
    context = {}
    for opportunity_id, opportunity in opportunities:
        if deterministic and not is_current_opportunity(opportunity):
            continue
        numeric = storage.career_match(registered[0], opportunity_id, context=context) if registered else None
        if numeric is not None:
            storage.upsert_match(artist_id, opportunity_id, numeric)
            matched += 1
            if _is_actionable_match(numeric) and numeric.get("overall", {}).get("recommendation") in {"strong_match", "good_match"}:
                queued += int(storage.queue_notification(artist_id, opportunity_id, numeric))
            continue
        if deterministic:
            # Missing evidence/account or a withdrawn listing must not trigger
            # a billable legacy comparison, or reuse an old AI percentage.
            continue
        cached = prior.get(opportunity_id) or storage.cached_match(artist_id, opportunity_id, match_input_signature(artist_dna, opportunity))
        if cached is None:
            pending.append((opportunity_id, opportunity))
        else:
            matched += 1
    if progress:
        progress(matched)
    with ThreadPoolExecutor(max_workers=min(2, max(1, len(opportunities)))) as executor:
        futures = {
            executor.submit(match_artist_to_opportunity, artist_dna, opportunity): opportunity_id
            for opportunity_id, opportunity in pending
        }
        for future in as_completed(futures):
            opportunity_id = futures[future]
            try:
                result = future.result()
                # Persist each success immediately; a later timeout/restart
                # must not discard it or charge for that comparison again.
                storage.upsert_match(artist_id, opportunity_id, result)
                matched += 1
                if _is_actionable_match(result) and result.get("overall", {}).get("recommendation") in {"strong_match", "good_match"}:
                    queued += int(storage.queue_notification(artist_id, opportunity_id, result))
            except Exception as error:
                failed += 1
                if isinstance(error, AIRequestsDisabledError):
                    if "daily" in str(error).lower():
                        budget_blocked += 1
                    else:
                        configuration_blocked += 1
                logger.exception("Matching failed for opportunity %s", opportunity_id)
            if progress:
                progress(matched)
    return {"matched_opportunities": matched, "queued_notifications": queued, "failed_matches": failed,
            "budget_blocked": budget_blocked, "configuration_blocked": configuration_blocked}


def _match_opportunity_against_registered_artists(
    opportunity_id: str, opportunity: dict[str, Any], storage: StageVivaStorage,
    *, max_new_matches: int | None = None,
) -> dict[str, int]:
    """Refresh all scores after an owner adds or materially corrects a listing."""
    matched = queued = new_matches = 0
    deterministic = _career_v2_matching_enabled(storage)
    if deterministic and not is_current_opportunity(opportunity):
        return {"matched_artists": 0, "queued_notifications": 0, "remaining": False}
    artist_limit = max(1, int(os.getenv("STAGEVIVA_MAX_ARTISTS_PER_OPPORTUNITY", "20")))
    artists = storage.list_registered_artists()
    if not deterministic:
        artists = artists[:artist_limit]
    context = {}
    for artist_id, artist_dna in artists:
        account = storage.connection.execute("SELECT id FROM users WHERE artist_id=?", (artist_id,)).fetchone()
        numeric = storage.career_match(account[0], opportunity_id, context=context) if account else None
        if numeric is not None:
            storage.upsert_match(artist_id, opportunity_id, numeric)
            matched += 1
            if _is_actionable_match(numeric) and numeric.get("overall", {}).get("recommendation") in {"strong_match", "good_match"}:
                queued += int(storage.queue_notification(artist_id, opportunity_id, numeric))
            continue
        if deterministic:
            continue
        if storage.cached_match(artist_id, opportunity_id, match_input_signature(artist_dna, opportunity)) is not None:
            matched += 1
            continue
        if max_new_matches is not None and new_matches >= max_new_matches:
            return {"matched_artists": matched, "queued_notifications": queued, "remaining": True}
        result = match_artist_to_opportunity(artist_dna, opportunity)
        storage.upsert_match(artist_id, opportunity_id, result)
        matched += 1
        new_matches += 1
        if _is_actionable_match(result) and result.get("overall", {}).get("recommendation") in {"strong_match", "good_match"}:
            queued += int(storage.queue_notification(artist_id, opportunity_id, result))
    result = {"matched_artists": matched, "queued_notifications": queued}
    if max_new_matches is not None:
        result["remaining"] = False
    return result


def _store_and_match_artist(user_id: str, artist_dna: dict[str, Any], storage: StageVivaStorage) -> dict[str, int]:
    artist_id = storage.upsert_artist_for_user(user_id, artist_dna)
    return _match_artist_against_catalogue(artist_id, artist_dna, storage)


def _store_artist_and_refresh_cached_guards(
    user_id: str, artist_dna: dict[str, Any], storage: StageVivaStorage,
) -> dict[str, int]:
    """Save profile edits without a catalogue-wide billable rematch."""
    artist_dna = normalise_profile(artist_dna)
    artist_id = storage.upsert_artist_for_user(user_id, artist_dna)
    if _career_v2_matching_enabled(storage):
        # Answers/edits can make a previously absent comparison relevant.
        # Revisit the full live catalogue, using only local arithmetic.
        import numeric_matching_jobs
        numeric_matching_jobs.enqueue(storage, user_id)
        return {"matched_opportunities": 0, "queued_notifications": 0, "queued_rematch": True}
    refreshed = queued = 0
    for opportunity_id, opportunity, existing_match in storage.list_cached_matches_for_artist(artist_id):
        result = storage.career_match(user_id, opportunity_id, existing=existing_match)
        if result is None:
            result = reapply_deterministic_match_guards(artist_dna, opportunity, existing_match)
        storage.upsert_match(artist_id, opportunity_id, result)
        refreshed += 1
        if _is_actionable_match(result) and result.get("overall", {}).get("recommendation") in {"strong_match", "good_match"}:
            queued += int(storage.queue_notification(artist_id, opportunity_id, result))
    return {"matched_opportunities": refreshed, "queued_notifications": queued}


def _refresh_existing_artist_matches(artist_id: str, artist_dna: dict[str, Any]) -> None:
    """Populate matches when a fresh database receives its first catalogue."""
    storage = StageVivaStorage(DATABASE_PATH)
    try:
        _match_artist_against_catalogue(artist_id, artist_dna, storage)
    except Exception:
        logger.exception("Catalogue refresh failed for artist %s", artist_id)
    finally:
        storage.close()


def _is_actionable_match(match: dict[str, Any]) -> bool:
    """Keep clear eligibility conflicts out of a performer's live feed.

    A low artistic score can still be useful context, but a role the performer
    is explicitly ineligible for is not a recommendation. In particular this
    prevents gender-specific roles from producing the misleading "Why this
    suits you" presentation, alerts, or push notifications seen in beta.
    """
    if match.get("applicant_access") == "unconfirmed":
        return False
    overall = match.get("overall", {}) if isinstance(match, dict) else {}
    if overall.get("recommendation") == "not_recommended":
        return False
    eligibility = match.get("eligibility", {}) if isinstance(match, dict) else {}
    if eligibility.get("status") == "ineligible":
        return False
    physical = match.get("physical_match", {}) if isinstance(match, dict) else {}
    for requirement in ("gender", "age", "height"):
        if isinstance(physical.get(requirement), dict) and physical[requirement].get("status") == "ineligible":
            return False
    dates = match.get("dates", {}) if isinstance(match, dict) else {}
    return dates.get("status") != "conflict"


def _apply_current_location_guards(
    user: dict[str, Any], storage: StageVivaStorage, matches: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Apply deterministic eligibility caps to matches generated before this release."""
    artist = storage.get_artist_for_user(user["id"])
    if not artist:
        return matches
    context = {}
    for item in matches:
        original = json.dumps(item["match"], ensure_ascii=False, sort_keys=True)
        numeric = storage.career_match(user["id"], item["opportunity_id"], existing=item["match"], context=context)
        if numeric is not None:
            item["match"] = numeric
            continue
        if "stageviva_assessment" in item["match"] or "stageviva_review" in item["opportunity"]:
            guarded = reapply_deterministic_match_guards(artist["dna"], item["opportunity"], item["match"])
        else:
            guarded = _apply_location_and_work_rights_guard(artist["dna"], item["opportunity"], item["match"])
        guarded.pop("applicant_access", None)
        guarded = apply_us_applicant_guard(artist["dna"], complete_source_facts(item["opportunity"]), guarded)
        item["match"] = guarded
        if json.dumps(guarded, ensure_ascii=False, sort_keys=True) != original:
            storage.upsert_match(artist["id"], item["opportunity_id"], guarded)
    matches = [item for item in matches if item["match"].get("applicant_access") != "unconfirmed"]
    # Guards can lower cached scores; sort AFTER applying them.
    matches.sort(key=lambda item: (
        item["match"].get("stageviva_assessment", {}).get("confidence") != "insufficient",
        float(item["match"].get("overall", {}).get("match_score") or 0),
        item["updated_at"],
    ), reverse=True)
    return matches


def _hide_expired_opportunities(storage: Storage) -> int:
    """Remove expired listings from the live feed without deleting history."""
    hidden = 0
    for item in storage.list_all_opportunities():
        if not item["visible"]:
            continue
        opportunity = item["opportunity"]
        if not is_current_opportunity(opportunity):
            storage.hide_opportunity(item["id"], reason="expired")
            hidden += 1
    return hidden


def _hide_school_opportunities(storage: Storage) -> int:
    """Remove education adverts while retaining professional trainee roles."""
    hidden = 0
    for item in storage.list_all_opportunities():
        if item["visible"] and is_school_or_training_opportunity(item["opportunity"]):
            storage.hide_opportunity(item["id"], reason="school_or_training")
            hidden += 1
    return hidden


def _hide_non_performer_opportunities(storage: Storage) -> int:
    hidden = 0
    for item in storage.list_all_opportunities():
        if item["visible"] and is_non_performer_opportunity(item["opportunity"]):
            storage.hide_opportunity(item["id"], reason="non_performer_role")
            hidden += 1
    return hidden


def _run_daily_source_scan() -> None:
    """Run the live discovery pipeline on the web service's persistent data."""
    logger = logging.getLogger("uvicorn.error")
    try:
        # Imported lazily to keep normal API boot lightweight.
        from daily_pipeline import run_daily_pipeline

        limit = max(1, int(os.getenv("STAGEVIVA_DAILY_SOURCE_LIMIT", "1")))
        total_limit = max(1, int(os.getenv("STAGEVIVA_DAILY_TOTAL_ANALYSIS_LIMIT", "5")))
        backup = create_database_backup(
            DATABASE_PATH, keep=max(1, int(os.getenv("STAGEVIVA_BACKUP_RETENTION_DAYS", "14"))),
        )
        logger.info("Daily database backup completed: %s", backup)
        storage = StageVivaStorage(DATABASE_PATH)
        try:
            result = run_daily_pipeline(
                storage,
                limit_per_source=limit,
                total_analysis_limit=total_limit,
            )
            _hide_expired_opportunities(storage)
            _hide_school_opportunities(storage)
            _hide_non_performer_opportunities(storage)
            duplicates = storage.hide_duplicate_opportunities()
            if duplicates:
                logger.info("Hidden %s duplicate opportunities after source scan", duplicates)
            logger.info("Daily source scan completed: %s", result)
            if os.getenv("RESEND_API_KEY") and os.getenv("RESEND_FROM_EMAIL"):
                from email_notifications import deliver_pending_emails

                delivery = deliver_pending_emails(storage)
                logger.info("Notification email delivery completed: %s", delivery)
            else:
                logger.info("Notification emails are queued; Resend is not configured yet")
            reminder_events = storage.materialize_due_deadline_reminders()
            if reminder_events:
                logger.info("Created %s deadline reminder events", reminder_events)
            push_delivery = deliver_pending_push_notifications(storage)
            logger.info("Push notification delivery completed: %s", push_delivery)
            native_push_delivery = deliver_pending_native_push_notifications(storage)
            logger.info("Native push notification delivery completed: %s", native_push_delivery)
        finally:
            storage.close()
    except Exception:
        logger.exception("Daily source scan failed")
    finally:
        source_scan_lock.release()


def _deliver_queued_push_notifications(storage: StageVivaStorage) -> dict[str, Any]:
    """Attempt immediate delivery after a creator publishes or changes a listing.

    The daily source scan remains a safety net. Manual additions, however, are
    expected to reach matching performers straight away rather than waiting for
    tomorrow's scan.
    """
    result: dict[str, Any] = {}
    try:
        result["web"] = deliver_pending_push_notifications(storage)
    except Exception:
        logger.exception("Immediate web push delivery failed")
        result["web"] = {"sent": 0, "failures": ["delivery failed"]}
    try:
        result["native"] = deliver_pending_native_push_notifications(storage)
    except Exception:
        logger.exception("Immediate native push delivery failed")
        result["native"] = {"sent": 0, "failures": ["delivery failed"]}
    logger.info("Immediate notification delivery completed: %s", result)
    return result


def _headshot_path(user_id: str) -> Path:
    """The private CV-extracted headshot location for one performer."""
    return UPLOADS_DIR / user_id / "headshot.jpg"


def _manual_headshot_path(user_id: str) -> Path | None:
    """Return a performer's chosen image, if one has replaced the CV extract."""
    user_directory = UPLOADS_DIR / user_id
    for suffix in (".jpg", ".png", ".webp"):
        candidate = user_directory / f"manual-headshot{suffix}"
        if candidate.is_file():
            return candidate
    return None


def _available_headshot_path(user_id: str) -> Path | None:
    """A manual choice always takes precedence over an image found in a CV."""
    manual = _manual_headshot_path(user_id)
    if manual:
        return manual
    extracted = _headshot_path(user_id)
    return extracted if extracted.is_file() else None


def _headshot_upload_suffix(content: bytes) -> str | None:
    """Recognise a small safe set of image formats from file signatures.

    The file name and browser-provided MIME type are both user-controlled, so
    they are not sufficient validation for a private user upload.
    """
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ".webp"
    return None


def _latest_cv_path(user_id: str) -> Path | None:
    """Return one performer's current CV without allowing path traversal."""
    uploads_root = UPLOADS_DIR.resolve()
    user_directory = (UPLOADS_DIR / user_id).resolve()
    try:
        user_directory.relative_to(uploads_root)
    except ValueError:
        return None
    files = sorted(
        (path for path in user_directory.glob("cv.*") if path.is_file()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return files[0] if files else None


def _headshot_check_marker(user_id: str) -> Path:
    """Remember that this uploaded CV has already been assessed for a portrait."""
    return UPLOADS_DIR / user_id / ".headshot_checked"


def _mark_headshot_checked(user_id: str) -> None:
    marker = _headshot_check_marker(user_id)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()


def _set_cv_headshot_available(user_id: str, artist_dna: dict[str, Any]) -> None:
    physical = artist_dna.setdefault("physical", {})
    physical["headshot_available"] = True
    physical["headshot_source"] = 'manual' if _manual_headshot_path(user_id) else 'cv'


def _backfill_cv_headshot(user_id: str) -> None:
    """Inspect one older CV once, keeping existing profiles and uploads intact."""
    headshot_path = _headshot_path(user_id)
    if _available_headshot_path(user_id) or _headshot_check_marker(user_id).is_file() or (UPLOADS_DIR / user_id / '.headshot_choice').is_file():
        return
    user_directory = UPLOADS_DIR / user_id
    files = sorted(user_directory.glob("cv.*"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not files:
        return
    found = extract_cv_headshot(files[0], headshot_path)
    _mark_headshot_checked(user_id)
    if not found and not headshot_path.is_file():
        return
    storage = StageVivaStorage(DATABASE_PATH)
    try:
        artist = storage.get_artist_for_user(user_id)
        if artist:
            _set_cv_headshot_available(user_id, artist["dna"])
            storage.upsert_artist_for_user(user_id, artist["dna"])
    finally:
        storage.close()


def _analyse_uploaded_cv_in_background(user_id: str, cv_path: str) -> None:
    """Finish a CV analysis after the browser has received its 202 response."""
    storage = StageVivaStorage(DATABASE_PATH)
    try:
        artist_dna = analyse_artist(cv_path)
        headshot_path = _headshot_path(user_id)
        # A performer-selected portrait is never replaced by a later CV
        # upload. CV extraction remains a helpful fallback only.
        # Every new upload now offers explicit selection while analysis runs.
        # Do not delay profile creation with another unreliable vision crop.
        # A prior confirmed CV headshot remains private and available if a
        # later text-only CV contains no new portrait.
        if _available_headshot_path(user_id):
            _set_cv_headshot_available(user_id, artist_dna)
        _mark_headshot_checked(user_id)
        storage.upsert_artist_for_user(user_id, artist_dna)
        storage.mark_cv_profile_ready(user_id)
        save_intake(storage, user_id)
        # A long public-profile response can omit private evidence rows. Audit
        # that gap separately without delaying or rewriting the public profile.
        if scoring_backfill.artist_audit_needed(artist_dna):
            try:
                scoring_backfill.enqueue_source_repair(storage, user_id, priority=2)
            except Exception as error:
                logger.warning("Private CV evidence audit deferred (%s)", type(error).__name__)
    except Exception as error:
        logger.exception("CV analysis failed for user %s", user_id)
        # A failed analysis is not a usable upload and must never reduce the
        # performer's monthly allowance.
        storage.release_latest_cv_upload_this_month(user_id)
        message = str(error)
        if "No usable text could be extracted" in message:
            message = (
                "We couldn't read any text in this CV. Please upload a DOCX, "
                "a text-based PDF, or a clearer scanned PDF, PNG or JPEG and try again."
            )
        storage.complete_cv_analysis(user_id, message)
        return
    finally:
        storage.close()
    _finish_uploaded_cv_matches(user_id)


def _finish_uploaded_cv_matches(user_id: str) -> None:
    """Matching failures never invalidate a successfully extracted CV/profile."""
    storage = StageVivaStorage(DATABASE_PATH)
    try:
        job = storage.get_cv_analysis(user_id)
        resuming = bool(job and (job.get("matching_targets_json") or job["status"] == "matching_failed"))
        if not job:
            return
        artist = storage.get_artist_for_user(user_id)
        if artist and storage.connection.execute("SELECT 1 FROM app_settings WHERE key='career-numeric-matching' AND value='true'").fetchone():
            scoring_backfill.setup(storage)
            pending_evidence = storage.connection.execute("SELECT 1 FROM scoring_backfill_jobs WHERE kind='artist' AND entity_id=? AND priority>0 AND status IN ('queued','running','paused')", (user_id,)).fetchone()
            assessment = storage.get_evidence_assessment("artist", user_id, artist["dna"])
            usable = (assessment.get("version") == "career-dna-v1" and assessment.get("status") == "current"
                      and any(row.get("score") is not None and (row.get("origin") == "admin_override" or row.get("basis") != "self_reported") for row in assessment.get("styles", [])))
            if pending_evidence or (assessment.get("version") == "career-dna-v1" and assessment.get("research_state") == "researching" and not usable):
                storage.defer_cv_matching(user_id, "institution_research")
                return
        if not storage.claim_cv_matching(user_id):
            return
        job = storage.get_cv_analysis(user_id) or job
        artist = storage.get_artist_for_user(user_id)
        if not artist:
            storage.complete_cv_matching(user_id, failed=True)
            return
        targets = json.loads(job.get("matching_targets_json") or "null")
        if targets is None:
            deterministic = _career_v2_matching_enabled(storage)
            targets = [key for key, opportunity in storage.list_opportunity_dnas(
                limit=None if deterministic else max(1, int(os.getenv("STAGEVIVA_MAX_MATCHES_PER_REFRESH", "20"))))
                if not deterministic or is_current_opportunity(opportunity)]
        result = _match_artist_against_catalogue(artist["id"], artist["dna"], storage,
            targets=targets, reuse_existing=resuming,
            progress=lambda completed: storage.save_matching_progress(user_id, targets, completed))
        reason = "daily_budget" if result.get("budget_blocked") else "configuration" if result.get("configuration_blocked") else None
        storage.complete_cv_matching(user_id, failed=bool(result.get("failed_matches")), pause_reason=reason)
    except Exception:
        logger.exception("Post-CV matching failed for user %s", user_id)
        storage.complete_cv_matching(user_id, failed=True)
    finally:
        storage.close()


def _cv_matching_retry_worker(stop: threading.Event) -> None:
    while not stop.wait(15):
        storage = StageVivaStorage(DATABASE_PATH)
        try:
            pending = storage.due_cv_matching()
        except Exception:
            logger.exception("Could not check matching recovery queue")
            pending = []
        finally:
            storage.close()
        for user_id in pending:
            if stop.is_set():
                return
            _finish_uploaded_cv_matches(user_id)


@app.put("/me/artist-dna")
def save_artist_dna(payload: ArtistDNARequest, user: CurrentUser, storage: Storage) -> dict[str, Any]:
    payload.artist_dna.pop(NUMERIC_STYLE_FIELD, None)
    payload.artist_dna.pop(FACTS_FIELD, None)
    return _store_artist_and_refresh_cached_guards(user["id"], payload.artist_dna, storage)


@app.get("/me/headshot")
def get_headshot(user: CurrentUser) -> Response:
    """Return the signed-in performer's chosen or CV-extracted headshot."""
    headshot = _available_headshot_path(user["id"])
    if not headshot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No headshot is available yet.")
    if headshot == _headshot_path(user["id"]):
        try:
            preview = extracted_headshot_preview(headshot)
            if preview:
                return Response(preview, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})
        except (OSError, ValueError):
            pass  # A display cleanup must not make a saved photo unavailable.
    return FileResponse(
        headshot,
        media_type=mimetypes.guess_type(headshot.name)[0] or "application/octet-stream",
        filename=f"stageviva-headshot{headshot.suffix}",
        headers={"Cache-Control": "private, no-store"},
    )


class HeadshotChoiceRequest(BaseModel):
    choice: Literal['no_photo', 'later']


def _save_headshot_choice(user_id: str, choice: str) -> None:
    path = _latest_cv_path(user_id)
    if path:
        marker = UPLOADS_DIR / user_id / '.headshot_choice'
        marker.write_text(json.dumps({'version': cv_preview.version(path), 'choice': choice}))


@app.get('/me/cv/preview')
def my_cv_preview(user: CurrentUser) -> dict[str, Any]:
    path = _latest_cv_path(user['id'])
    if not path:
        raise HTTPException(status_code=404, detail='Upload your CV first, or upload a separate headshot.')
    try:
        info = cv_preview.metadata(path)
        marker = UPLOADS_DIR / user['id'] / '.headshot_choice'
        try:
            choice = json.loads(marker.read_text()) if marker.is_file() else {}
        except (OSError, ValueError):
            choice = {}
        info['choice'] = choice.get('choice') if choice.get('version') == info['version'] else None
        return info
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        raise HTTPException(status_code=422, detail='This CV cannot be previewed. Upload a separate headshot instead.') from error


@app.put('/me/headshot/choice')
def save_my_headshot_choice(payload: HeadshotChoiceRequest, user: CurrentUser) -> dict[str, str]:
    _save_headshot_choice(user['id'], payload.choice)
    return {'choice': payload.choice}


@app.get('/me/cv/preview/{page}')
def my_cv_page(page: int, user: CurrentUser, version: str = '') -> Response:
    path = _latest_cv_path(user['id'])
    if not path:
        raise HTTPException(status_code=404, detail='No uploaded CV is available.')
    if version and version != cv_preview.version(path):
        raise HTTPException(status_code=409, detail='Your CV has changed. Reopen the photo selection.')
    try:
        image = cv_preview.render(path, page)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        raise HTTPException(status_code=422, detail='Could not open that CV page. Upload a separate headshot instead.') from error
    return Response(image, media_type='image/jpeg', headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


def _headshot_recovery_marker(user_id: str) -> Path:
    return UPLOADS_DIR / user_id / ".headshot_recovery_v3"


def _recover_cv_portrait(user_id: str, cv_path: str) -> None:
    found = extract_cv_headshot(cv_path, _headshot_path(user_id))
    marker = _headshot_recovery_marker(user_id)
    marker.write_text(json.dumps({"status": "ready" if found else "failed", "started_at": datetime.now(timezone.utc).isoformat()}))
    if found:
        storage = StageVivaStorage(DATABASE_PATH)
        try:
            artist = storage.get_artist_for_user(user_id)
            if artist:
                _set_cv_headshot_available(user_id, artist["dna"])
                storage.upsert_artist_for_user(user_id, artist["dna"])
        finally:
            storage.close()


@app.get("/me/headshot/extraction")
def headshot_extraction_status(user: CurrentUser) -> dict[str, str]:
    marker = _headshot_recovery_marker(user["id"])
    if not marker.is_file():
        return {"status": "ready" if _available_headshot_path(user["id"]) else "not_started"}
    try:
        state = json.loads(marker.read_text())
        if state.get("status") == "processing" and (datetime.now(timezone.utc) - datetime.fromisoformat(state["started_at"])).total_seconds() > 300:
            return {"status": "failed"}
        return {"status": str(state.get("status", "failed"))}
    except (OSError, ValueError, KeyError):
        return {"status": "processing"}


@app.post("/me/headshot/from-cv", status_code=status.HTTP_202_ACCEPTED)
def recover_my_cv_portrait(user: CurrentUser, background_tasks: BackgroundTasks, refresh: bool = False) -> dict[str, str]:
    existing = headshot_extraction_status(user)
    # One explicit repair of legacy crops per saved CV, claimed atomically.
    # Never keep recharging for taps/reloads while a repair is running/finished.
    if existing["status"] != "not_started" and not (refresh and not _headshot_recovery_marker(user["id"]).exists()):
        return existing
    cv_path = _latest_cv_path(user["id"])
    if not cv_path or cv_path.suffix.lower() == ".txt":
        raise HTTPException(status_code=422, detail="This saved CV contains no extractable image. Please upload a headshot.")
    marker = _headshot_recovery_marker(user["id"])
    marker.parent.mkdir(parents=True, exist_ok=True)
    try:
        with marker.open("x") as handle:
            json.dump({"status": "processing", "started_at": datetime.now(timezone.utc).isoformat()}, handle)
    except FileExistsError:
        return headshot_extraction_status(user)
    background_tasks.add_task(_recover_cv_portrait, user["id"], str(cv_path))
    return {"status": "processing"}


@app.put("/me/headshot")
async def upload_headshot(
    user: CurrentUser, storage: Storage, headshot: UploadFile = File(...),
) -> dict[str, str]:
    """Safely replace the private portrait used on the performer's profile."""
    content = await headshot.read()
    if not content or len(content) > 10 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Headshot must be an image between 1 byte and 10 MB.",
        )
    suffix = _headshot_upload_suffix(content)
    if not suffix:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload a JPEG, PNG, or WebP image for your headshot.",
        )

    user_directory = UPLOADS_DIR / user["id"]
    user_directory.mkdir(parents=True, exist_ok=True)
    target = user_directory / f"manual-headshot{suffix}"
    temporary = user_directory / f".manual-headshot{suffix}.upload"
    temporary.write_bytes(content)
    temporary.replace(target)
    _save_headshot_choice(user['id'], 'selected')
    for other_suffix in (".jpg", ".png", ".webp"):
        alternate = user_directory / f"manual-headshot{other_suffix}"
        if alternate != target:
            alternate.unlink(missing_ok=True)

    artist = storage.get_artist_for_user(user["id"])
    if artist:
        updated_dna = artist["dna"]
        physical = updated_dna.setdefault("physical", {})
        physical["headshot_available"] = True
        physical["headshot_source"] = "manual"
        storage.upsert_artist_for_user(user["id"], updated_dna)
    return {"status": "saved", "source": "manual"}


def _deep_merge(existing: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Merge an editor patch without deleting unrelated Artist DNA evidence."""
    result = json.loads(json.dumps(existing))
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _answer_text(answer: dict[str, Any]) -> str:
    value = answer.get("answer", answer.get("value", ""))
    if isinstance(value, list):
        return ", ".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


def _apply_profile_answers_locally(
    artist_dna: dict[str, Any], answers: list[dict[str, Any]],
) -> tuple[dict[str, Any], int]:
    """Save known setup answers immediately, without an unnecessary AI call."""
    updated = json.loads(json.dumps(artist_dna))
    identity = updated.setdefault("identity", {})
    eligibility = updated.setdefault("eligibility", {})
    preferences = updated.setdefault("preferences", {})
    applied = 0
    for item in answers:
        question = str(item.get("id", item.get("question", ""))).strip().lower()
        value = _answer_text(item)
        if not value:
            continue
        if value.casefold() == "prefer not to say" and not question.startswith("scoring_fact:"):
            updated.setdefault("profile_question_deferred", []).append(question)
            applied += 1
            continue
        if question in {"nationality", "languages", "all_disciplines", "height", "current_location", "professional_experience", "specialities"}:
            updated = apply_basic(updated, question, item.get("answer", item.get("value", value)))
            identity = updated.setdefault("identity", {})
            eligibility = updated.setdefault("eligibility", {})
            preferences = updated.setdefault("preferences", {})
            applied += 1
            continue
        if question.startswith("match_fact:"):
            _, category, name = question.split(":", 2)
            if category not in {"capability", "experience", "height", "age", "gender", "work_rights", "residence", "citizenship", "availability", "other"}:
                continue
            if value.casefold() == "prefer not to say":
                updated.setdefault("matching_deferred", []).append(question)
            else:
                fact = value
                if category in {"capability", "work_rights"}:
                    if value not in {"Yes", "No"}:
                        raise ValueError("Choose Yes, No or Prefer not to say.")
                    fact = value == "Yes"
                elif category in {"height", "experience", "age"}:
                    fact = float(value)
                    if not __import__("math").isfinite(fact) or not (100 <= fact <= 230 if category == "height" else 0 < fact < 120 if category == "age" else 0 <= fact <= 80):
                        raise ValueError("Please enter a valid measurement or experience duration.")
                elif category == "gender":
                    fact = _normalise_gender(value)
                    if fact == "unknown":
                        raise ValueError("Confirm a casting category or choose Prefer not to say.")
                elif category == "availability":
                    fact = date.fromisoformat(value).isoformat()
                elif category == "citizenship":
                    fact = [p.strip() for p in value.split(",") if p.strip()]
                updated.setdefault("matching_facts", {})[f"{category}:{name}"] = fact
                if category == "height":
                    updated.setdefault("physical", {})["height"] = f"{fact:g} cm"
                elif category == "age":
                    identity["age"] = int(fact)
                elif category == "gender":
                    identity["gender"] = fact
                elif category == "availability":
                    _confirm_availability(preferences, fact)
        elif question == "preferred_countries":
            if value.casefold() == "prefer not to say":
                preferences["geography_deferred"] = True
            else:
                preferences["preferred_countries"] = list(dict.fromkeys(p.strip() for p in value.split(",") if p.strip()))[:20]
        elif question == "location_priority":
            choices = {"Flexible preference": "flexible", "Strong preference": "strong", "Non-negotiable": "non_negotiable", "Prefer not to say": "deferred"}
            if value not in choices:
                raise ValueError("Choose how important location is to you.")
            preferences["location_priority"] = choices[value]
        elif question in {"nationality", "what is your nationality?"}:
            updated = apply_basic(updated, "nationality", value)
            identity = updated.setdefault("identity", {})
            eligibility = updated.setdefault("eligibility", {})
            preferences = updated.setdefault("preferences", {})
        elif question in {"gender", "which gender should we use when matching gender-specific roles?"}:
            identity["gender"] = _normalise_gender(value)
        elif question in {"date_of_birth", "date of birth", "what is your date of birth?"}:
            age = _age_from_date_of_birth(value)
            if age is None:
                continue
            identity["date_of_birth"] = value
            identity["age"] = age
        elif question in {"current_location", "where are you currently based?"}:
            identity["location"] = value
        elif question in {
            "work_rights", "do you currently have the right to work where you are based?",
        }:
            # This short setup question confirms status at the performer's
            # current base; it does not claim a right to work in every region.
            # Store it under visa_status so the question is genuinely complete
            # while detailed regional rights remain performer-controlled in
            # Edit profile.
            eligibility["visa_status"] = value
        elif question in {
            "availability", "availability_review", "when are you next available for a new contract?",
            "is your current availability still right?",
        }:
            _confirm_availability(preferences, value)
        elif question in {"relocation", "would you be willing to relocate for the right opportunity?"}:
            preferences["relocation_preferences"] = value
        elif question in {"contract_preferences", "what kinds of opportunity are you looking for?"}:
            selected = [part.strip() for part in value.split(",") if part.strip()]
            preferences["contract_preferences"] = selected
            # Keep the earlier profile field aligned for existing screens.
            preferences["target_roles"] = selected
        elif question.startswith("performance_kind:"):
            identifier = question.split(":", 1)[1]
            career = updated.setdefault("career", {})
            entries = career.get("unclassified_performances", [])
            entry = next((row for row in entries if experience_id(row) == identifier), None)
            if entry is None:
                continue
            if value in {"Yes", "No"}:
                entry["paid"] = value == "Yes"
                entry["classification_deferred"] = True
            elif value == "Not sure":
                entry["classification_deferred"] = True
            elif value in {"Professional work", "Student performance"}:
                kind = "professional" if value == "Professional work" else "student"
                entry["classification_confirmed"] = kind
                career.setdefault("professional_experience" if kind == "professional" else "student_performances", []).append(entry)
                career["unclassified_performances"] = [row for row in entries if experience_id(row) != identifier]
            else:
                continue
        else:
            continue
        applied += 1
    return normalise_profile(updated), applied


@app.patch("/me/artist-dna")
def update_artist_dna(payload: ArtistDNAUpdateRequest, user: CurrentUser, storage: Storage) -> dict[str, Any]:
    """Save performer-confirmed edits and refresh their recommendation feed."""
    artist = storage.get_artist_for_user(user["id"])
    if not artist:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No Artist DNA yet.")
    if not payload.updates:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="No profile changes supplied.")
    payload.updates.pop(NUMERIC_STYLE_FIELD, None)
    payload.updates.pop(FACTS_FIELD, None)
    updated_dna = _deep_merge(artist["dna"], payload.updates)
    for section, name_field in (("disciplines", "discipline"), ("capabilities", "capability")):
        if section in payload.updates:
            updated_dna[section] = performer_skill_edits(artist["dna"].get(section), payload.updates[section], name_field)
    supplied_identity = payload.updates.get("identity", {})
    if isinstance(supplied_identity, dict) and ("nationalities" in supplied_identity or "nationality" in supplied_identity):
        from profile_setup import values
        selected = values(supplied_identity.get("nationalities", supplied_identity.get("nationality")))
        updated_dna.setdefault("identity", {}).update(nationalities=selected, nationality=", ".join(selected))
        updated_dna["matching_facts"] = {key: value for key, value in updated_dna.get("matching_facts", {}).items() if not key.startswith("citizenship:")}
    if isinstance(supplied_identity, dict) and not _is_missing(supplied_identity.get("date_of_birth")) and _age_from_date_of_birth(supplied_identity["date_of_birth"]) is None:
        raise HTTPException(status_code=422, detail="Please enter a valid date of birth in the past.")
    preference_updates = payload.updates.get("preferences")
    if isinstance(preference_updates, dict) and any(
        key in preference_updates and preference_updates[key] != artist["dna"].get("preferences", {}).get(key)
        for key in ("relocation_preferences", "preferred_countries")
    ):
        updated_dna.setdefault("preferences", {}).pop("work_location_scope", None)
    if isinstance(preference_updates, dict) and "availability" in preference_updates:
        _confirm_availability(
            updated_dna.setdefault("preferences", {}),
            str(preference_updates["availability"] or "").strip(),
        )
    _synchronise_date_of_birth(updated_dna.setdefault("identity", {}))
    outcome = _store_artist_and_refresh_cached_guards(user["id"], updated_dna, storage)
    return {"artist_dna": _artist_dna_with_profile_questions(updated_dna, _private_fact_questions(user["id"], updated_dna, storage)), **outcome}


@app.post("/me/artist-dna/answers")
def answer_artist_questions(
    payload: ArtistDNAAnswersRequest, user: CurrentUser, storage: Storage,
) -> dict[str, Any]:
    artist = storage.get_artist_for_user(user["id"])
    if not artist:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No Artist DNA yet.")
    try:
        allowed_followups = _private_fact_questions(user["id"], artist["dna"], storage)
        updated_dna, locally_applied = _apply_profile_answers_locally(artist["dna"], payload.answers)
        assessment = storage.get_evidence_assessment("artist", user["id"], artist["dna"])
        if (any(answer.get("id") == "professional_experience" for answer in payload.answers)
                and type(updated_dna.get("professional_experience_years_confirmed")) in {int, float}):
            reported = updated_dna.get("professional_experience_years_confirmed", 0)
            documented = assessment.get("experience", {}).get("years", 0)
            if reported + 1 / 12 < documented:
                raise ValueError("That is less than the professional time already documented in your CV. Please check your years and months.")
        updated_facts, fact_answers = apply_fact_answers(assessment["facts"], payload.answers) if assessment["status"] == "current" else ({}, 0)
        if fact_answers:
            updated_dna = normalise_profile(sync_confirmed_credits(updated_dna, updated_facts))
            storage.save_scoring_facts("artist", user["id"], updated_facts, updated_dna)
        if locally_applied or fact_answers:
            record_followups(updated_dna, payload.answers, allowed_followups)
            # These answers include availability, contract preferences and
            # gender, all of which can change which opportunities are suitable.
            outcome = _store_artist_and_refresh_cached_guards(user["id"], updated_dna, storage)
        elif assessment.get("version") == "career-dna-v1":
            raise ValueError("This answer no longer matches an outstanding profile question. Reload your questions and try again.")
        else:
            updated_dna = enrich_artist_dna(artist["dna"], payload.answers)
            outcome = _store_artist_and_refresh_cached_guards(user["id"], updated_dna, storage)
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Artist DNA update failed: {error}",
        ) from error
    return {"artist_dna": _artist_dna_with_profile_questions(updated_dna, _private_fact_questions(user["id"], updated_dna, storage)), **outcome}


@app.get("/me/cv/profile-basics")
def get_cv_profile_basics(user: CurrentUser, storage: Storage) -> dict:
    from profile_setup import intake_suggestions
    job = storage.get_cv_analysis(user["id"])
    phase = (job or {}).get("status", "not_started")
    ready = phase in {"matching", "matching_failed", "complete"}
    artist = storage.get_artist_for_user(user["id"]) if ready or not job else None
    return {"answers": read_intake(storage, user["id"]).get("saved", {}),
            "suggested": intake_suggestions(artist["dna"]) if artist else {},
            "phase": phase, "profile_ready": ready}


@app.post("/me/cv/profile-basics")
def save_cv_profile_basics(payload: ArtistDNAAnswersRequest, user: CurrentUser, storage: Storage) -> dict:
    try:
        answers = save_intake(storage, user["id"], payload.answers)
        artist = storage.get_artist_for_user(user["id"])
        job = storage.get_cv_analysis(user["id"])
        if artist and (not job or job["status"] != "processing"):
            _store_artist_and_refresh_cached_guards(user["id"], artist["dna"], storage)
        return {"answers": answers}
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/me/cv", status_code=status.HTTP_202_ACCEPTED)
async def upload_cv(
    user: CurrentUser,
    storage: Storage,
    background_tasks: BackgroundTasks,
    cv: UploadFile = File(...),
) -> dict[str, Any]:
    suffix = Path(cv.filename or "").suffix.lower()
    if suffix not in {".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload a PDF, DOCX, TXT, PNG, or JPEG CV.",
        )
    content = await cv.read()
    if not content or len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CV must be between 1 byte and 10 MB.")
    if suffix == ".png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This is not a valid PNG image.")
    if suffix in {".jpg", ".jpeg"} and not content.startswith(b"\xff\xd8\xff"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This is not a valid JPEG image.")
    limit = _cv_upload_limit_for_user(user)
    user_directory = UPLOADS_DIR / user["id"]
    cv_path = user_directory / f"cv{suffix}"

    def save_upload() -> None:
        user_directory.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=user_directory, prefix=".cv-", delete=False) as output:
                temporary = Path(output.name)
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            _headshot_check_marker(user["id"]).unlink(missing_ok=True)
            _headshot_recovery_marker(user["id"]).unlink(missing_ok=True)
            temporary.replace(cv_path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    try:
        outcome, used, job = storage.claim_cv_upload_this_month(user["id"], limit, save_upload)
    except OSError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="We couldn't save your CV. Your upload allowance hasn't been used. Please try again.",
        ) from None
    if outcome == "limit":
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"You've used {used} of {limit} CV uploads this month. Your allowance resets next month.",
        )
    if outcome == "started":
        storage.connection.execute("DELETE FROM app_settings WHERE key=?", (intake_key(user["id"]),))
        storage.connection.commit()
        background_tasks.add_task(_analyse_uploaded_cv_in_background, user["id"], str(cv_path))
    return {
        "status": job["status"], "started_at": job["started_at"],
        "uploads_used": used,
        "cv_uploads": _cv_upload_allowance(user, storage),
    }


@app.get("/me/cv-analysis")
def get_cv_analysis(user: CurrentUser, storage: Storage, include_profile: bool = True) -> dict[str, Any]:
    """Polling endpoint for the setup screen; never keeps a browser request open."""
    job = storage.get_cv_analysis(user["id"])
    import numeric_matching_jobs
    refresh = numeric_matching_jobs.user_status(storage, user["id"])
    if not job:
        return {
            "status": "complete" if refresh else "not_started",
            "profile_ready": bool(refresh),
            "matching_status": "processing" if refresh in {"queued", "running"} else "failed" if refresh == "failed" else "complete" if refresh else "not_started",
            "can_retry_matching": refresh == "failed",
            "uploads_used": storage.cv_upload_count_this_month(user["id"]),
            "cv_uploads": _cv_upload_allowance(user, storage),
        }
    response: dict[str, Any] = dict(job)
    response.pop("matching_targets_json", None)
    response.pop("matching_lease_until", None)
    phase = str(job["status"])
    response["profile_ready"] = phase in {"matching", "matching_failed", "complete"}
    response["matching_status"] = {
        "matching": "processing", "matching_failed": "failed", "complete": "complete",
    }.get(phase, "not_started")
    if phase == "matching_failed" and job.get("matching_retry_at"):
        response["matching_status"] = "processing"
    response["can_retry_matching"] = phase == "matching_failed" and not job.get("matching_retry_at") and (int(job.get("matching_attempts") or 0) < 4 or str(job.get("matching_updated_at") or "") < date.today().isoformat())
    if response["profile_ready"]:
        # Existing Android builds understand 'complete', so they can open the
        # saved profile too. New clients also show the separate matching phase.
        response["status"] = "complete"
        response["error"] = None
        if refresh in {"queued", "running", "failed"}:
            response["matching_status"] = "failed" if refresh == "failed" else "processing"
            response["can_retry_matching"] = refresh == "failed"
    response["uploads_used"] = storage.cv_upload_count_this_month(user["id"])
    response["cv_uploads"] = _cv_upload_allowance(user, storage)
    if response["profile_ready"] and include_profile:
        artist = storage.get_artist_for_user(user["id"])
        response["artist_dna"] = _artist_dna_with_profile_questions(artist["dna"], _private_fact_questions(user["id"], artist["dna"], storage)) if artist else None
    return response


@app.post("/me/cv-analysis/retry-matches", status_code=status.HTTP_202_ACCEPTED)
def retry_my_cv_matches(user: CurrentUser, storage: Storage) -> dict[str, Any]:
    import numeric_matching_jobs
    if numeric_matching_jobs.user_status(storage, user["id"]) == "failed":
        numeric_matching_jobs.enqueue(storage, user["id"])
        return {"status": "complete", "profile_ready": True, "matching_status": "processing", "queued_rematch": True}
    job = storage.get_cv_analysis(user["id"])
    if not job or job["status"] not in {"matching", "matching_failed"}:
        raise HTTPException(status_code=409, detail="There is no unfinished matching job to retry.")
    if job["status"] == "matching" or job.get("matching_retry_at"):
        return {"queued": True}
    if not storage.queue_cv_matching_retry(user["id"]):
        raise HTTPException(status_code=429, detail="Matching recovery is cooling down or has reached its retry limit. Please try again later.")
    return {"queued": True}


@app.post("/internal/daily-source-scan", status_code=status.HTTP_202_ACCEPTED)
def trigger_daily_source_scan(
    scheduler_secret: Annotated[str | None, Header(alias="X-StageViva-Scheduler-Secret")] = None,
) -> dict[str, Any]:
    """Securely start the daily catalogue refresh from Render Cron."""
    configured_secret = os.getenv("STAGEVIVA_SCHEDULER_SECRET")
    if not configured_secret:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Scheduler is not configured.")
    if not scheduler_secret or not hmac.compare_digest(scheduler_secret, configured_secret):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid scheduler credential.")
    # Keep AI-powered catalogue scans opt-in.  This is deliberately off by
    # default so a scheduler cannot unexpectedly consume model credit.
    scans_enabled = os.getenv("STAGEVIVA_SOURCE_SCANS_ENABLED", "false").strip().lower()
    if scans_enabled not in {"1", "true", "yes", "on"}:
        logger.warning("Daily source scan skipped because source scans are disabled; running non-AI reminders only")
        storage = StageVivaStorage(DATABASE_PATH)
        try:
            created = storage.materialize_due_deadline_reminders()
            return {
                "status": "source_scan_disabled",
                "reminders": {
                    "created": created,
                    "web": deliver_pending_push_notifications(storage),
                    "native": deliver_pending_native_push_notifications(storage),
                },
            }
        finally:
            storage.close()
    if not source_scan_lock.acquire(blocking=False):
        return {"status": "already_running"}

    threading.Thread(target=_run_daily_source_scan, daemon=True).start()
    return {"status": "started"}


@app.post("/internal/daily-deadline-reminders")
def trigger_daily_deadline_reminders(
    storage: Storage,
    scheduler_secret: Annotated[str | None, Header(alias="X-StageViva-Scheduler-Secret")] = None,
) -> dict[str, Any]:
    """Materialize and deliver requested Premium reminders without running AI."""
    configured_secret = os.getenv("STAGEVIVA_SCHEDULER_SECRET")
    if not configured_secret:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Scheduler is not configured.")
    if not scheduler_secret or not hmac.compare_digest(scheduler_secret, configured_secret):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid scheduler credential.")
    created = storage.materialize_due_deadline_reminders()
    return {
        "created": created,
        "web": deliver_pending_push_notifications(storage),
        "native": deliver_pending_native_push_notifications(storage),
    }


@app.get("/matches")
def list_matches(
    user: CurrentUser,
    storage: Storage,
    track: str | None = Query(default=None, pattern="^(contract|apprenticeship|agency|long_term|season|project|short_production)$"),
    categories: str | None = None,
) -> list[dict[str, Any]]:
    selected_categories = {
        value.strip().lower() for value in (categories or "").split(",") if value.strip()
    }
    matches = _apply_current_location_guards(user, storage, storage.list_matches_for_user(user["id"]))
    matches = [
        item for item in matches
        if is_current_opportunity(item["opportunity"])
        and not is_school_or_training_opportunity(item["opportunity"])
        and not is_non_performer_opportunity(item["opportunity"])
    ]
    return _present_matches_for_user(
        user, storage, matches, track=track, categories=selected_categories,
    )


@app.get("/opportunities")
def list_opportunities(user: CurrentUser, storage: Storage) -> list[dict[str, Any]]:
    # Keep this compatibility endpoint presentation-ready as well. The mobile
    # app may use it while the main match feed is loading.
    matches = _apply_current_location_guards(user, storage, storage.list_matches_for_user(user["id"]))
    matches = [
        item for item in matches
        if is_current_opportunity(item["opportunity"])
        and not is_school_or_training_opportunity(item["opportunity"])
        and not is_non_performer_opportunity(item["opportunity"])
    ]
    return _present_matches_for_user(user, storage, matches, track=None, categories=set())


@app.get("/opportunities/{opportunity_id}")
def get_opportunity(
    opportunity_id: str, user: CurrentUser, storage: Storage, verified_application: bool = False,
) -> dict[str, Any]:
    """Return a clean detail screen for one recommendation."""
    all_matches = _apply_current_location_guards(user, storage, storage.list_matches_for_user(user["id"]))
    released = _released_match_ids(user, storage, all_matches)
    for item in all_matches:
        if (item["opportunity_id"] == opportunity_id
                and is_current_opportunity(item["opportunity"])
                and not is_school_or_training_opportunity(item["opportunity"])
                and not is_non_performer_opportunity(item["opportunity"])):
            if not _is_immediate_access_user(user) and opportunity_id not in released:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This match is outside your current free top three. Premium gives you full access.",
                )
            return opportunity_detail(item, legacy_application=not verified_application)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opportunity not found.")


def _prepare_admin_opportunity(item: dict[str, Any], reference_url: str = "") -> dict[str, Any]:
    """Use exactly the application destination displayed in the admin editor.

    Legacy discoveries may retain their only application link as listing_url.
    Reading remains non-mutating; a later explicit save persists this candidate.
    """
    from opportunity_quality import application_from_fields, normalize_application_url
    opportunity = prepare_publication(item["opportunity"], reference_url)
    if application_from_fields(opportunity) or opportunity.get("stageviva_admin", {}).get("application_edited"):
        return opportunity
    # Do not silently replace an explicit, invalid application destination.
    current = str(field_value(opportunity, "application", "application_url") or "").strip()
    if current.casefold() not in {"", "unknown", "not specified", "n/a"}:
        return opportunity
    link = normalize_application_url(item.get("listing_url", ""))
    if not (safe_application_url(link) or safe_official_website(link)):
        return opportunity
    existing = opportunity.setdefault("application", {}).get("application_url")
    opportunity["application"]["application_url"] = {**(existing if isinstance(existing, dict) else {}), "value": link}
    return prepare_publication(opportunity)


def _admin_opportunity_view(item: dict[str, Any], reference_url: str = "") -> dict[str, Any]:
    """Flatten the current structured record so every editable field is pre-filled."""
    opportunity = _prepare_admin_opportunity(item, reference_url)
    official_url = next((value for value in (
        field_value(opportunity, "application", "application_url"),
        field_value(opportunity, "source", "official_url"),
    ) if public_url(value)), "")
    return {
        "opportunity_id": item["id"],
        "title": item["title"],
        "organisation": field_value(opportunity, "identity", "organisation"),
        "role_summary": field_value(opportunity, "identity", "opportunity_type"),
        "location": field_value(opportunity, "location", "city"),
        "deadline": field_value(opportunity, "dates", "application_deadline"),
        "official_url": official_url,
        "listing_url": item["listing_url"] if public_url(item["listing_url"]) else "",
        "publication_issues": publication_issues(opportunity),
        "contract_type": field_value(opportunity, "contract_and_compensation", "contract_type"),
        "description": field_value(opportunity, "identity", "description"),
        "country": field_value(opportunity, "location", "country"),
        "venue": field_value(opportunity, "location", "venue"),
        "published": field_value(opportunity, "dates", "published"),
        "contract_start": field_value(opportunity, "dates", "contract_start"),
        "contract_end": field_value(opportunity, "dates", "contract_end"),
        "duration": field_value(opportunity, "contract_and_compensation", "duration"),
        "compensation": field_value(opportunity, "contract_and_compensation", "compensation"),
        "accommodation": field_value(opportunity, "contract_and_compensation", "accommodation"),
        "travel": field_value(opportunity, "contract_and_compensation", "travel"),
        "visa_support": field_value(opportunity, "contract_and_compensation", "visa_support"),
        "application_method": field_value(opportunity, "application", "method"),
        "application_email": field_value(opportunity, "application", "email"),
        "audition_fee": field_value(opportunity, "application", "audition_fee"),
        "track": opportunity_track(opportunity),
        "categories": opportunity_categories(opportunity),
        "opportunity": opportunity,
        "source": item["source_name"],
        "visible": item["visible"],
        "hidden_reason": item.get("hidden_reason"),
        "review_reason": review_reason(opportunity),
        "manual": item["category"] == "manual" or "manual" in item["source_name"].lower(),
        "created_at": item["created_at"],
        "updated_at": item["updated_at"],
    }


def _validate_admin_opportunity(
    opportunity: dict[str, Any], storage: StageVivaStorage, *, item: dict[str, Any], exclude_id: str | None = None,
) -> None:
    # Structured manual approval must never bypass the advertised-role policy.
    policy_document = {key: value for key, value in opportunity.items() if key != "stageviva_review"}
    if is_non_performer_opportunity(policy_document):
        raise HTTPException(status_code=422, detail="StageViva only lists performing and modelling roles, not management, teaching or backstage vacancies.")
    if is_school_or_training_opportunity(policy_document):
        raise HTTPException(status_code=422, detail="School, course and general training adverts cannot be published in StageViva.")
    if issues := publication_issues(opportunity):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail={"message": " ".join(issue["message"] for issue in issues), "issues": issues})
    if is_non_performer_opportunity(opportunity):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="StageViva only lists performing and modelling roles, not management, teaching or backstage vacancies.")
    if not is_current_opportunity(opportunity):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="This opportunity has an expired deadline or audition date and cannot be published.")
    if is_school_or_training_opportunity(opportunity):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="School, course and general training adverts cannot be published in StageViva.")
    if storage.deleted_duplicate_of({**item, "opportunity": opportunity}):
        raise HTTPException(status_code=409, detail="This announcement is in the bin. Restore the original listing before publishing it again.")
    duplicate = storage.duplicate_of({**item, "opportunity": opportunity}, exclude_id=exclude_id)
    if duplicate:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"This appears to duplicate {duplicate['title']} and cannot be published twice.")


def _institution_research_worker(stop: threading.Event) -> None:
    """Independent serial worker: research never delays imports or CV analysis."""
    research_first = True
    while not stop.is_set():
        worked = False
        try:
            # Alternate research and backfill in one serial background lane.
            # Company baselines must not wait behind the entire old catalogue.
            if research_first:
                worked = institution_research.process_next_research(DATABASE_PATH)
                if not worked:
                    worked = scoring_backfill.process_next(DATABASE_PATH, _latest_cv_path)
            else:
                worked = scoring_backfill.process_next(DATABASE_PATH, _latest_cv_path)
                if not worked:
                    worked = institution_research.process_next_research(DATABASE_PATH)
            research_first = not research_first
        except Exception as error:
            logger.warning("Institution research worker deferred (%s)", type(error).__name__)
        stop.wait(2 if worked else 15)


def _run_import_worker(stop: threading.Event) -> None:
    try:
        while not stop.is_set():
            storage = StageVivaStorage(DATABASE_PATH)
            worked = False
            try:
                queue = ImportQueue(storage, IMPORTS_DIR)
                queue.recover()

                def authorised(owner_id):
                    user = storage.get_user(owner_id)
                    return bool(user and _is_admin_user(user))

                job = queue.claim()
                if job:
                    queue.process(job, authorised)
                    worked = True
                else:
                    queue.reconcile_reviews(authorised)
                    def matcher(oid, opportunity, db):
                        result = _match_opportunity_against_registered_artists(oid, opportunity, db, max_new_matches=1)
                        if result.get("queued_notifications"):
                            _deliver_queued_push_notifications(db)
                        return result
                    import numeric_matching_jobs
                    worked = (numeric_matching_jobs.process_one(storage, lambda artist_id, dna, db: _match_artist_against_catalogue(artist_id, dna, db, numeric_only=True))
                              or queue.match_saved_one(authorised, matcher) or queue.match_one(authorised, matcher))
            except Exception:
                logger.exception("Opportunity import worker could not finish its iteration")
            finally:
                storage.close()
            stop.wait(0.1 if worked else 3)
    finally:
        import_worker_lock.release()


def _start_import_worker(stop: threading.Event | None = None) -> threading.Thread | None:
    if import_worker_lock.acquire(blocking=False):
        worker = threading.Thread(target=_run_import_worker, args=(stop or threading.Event(),), daemon=True)
        try:
            worker.start()
        except Exception:
            import_worker_lock.release()
            raise
        return worker
    return None


class ImportRetryRequest(BaseModel):
    caption: str = Field(default="", max_length=20_000)
    source_complete: bool = False
    reference_url: str | None = Field(default=None, max_length=2048)


@app.get("/admin/opportunity-imports")
def admin_list_imports(admin: AdminUser, storage: Storage) -> list[dict[str, Any]]:
    return ImportQueue(storage, IMPORTS_DIR).list(admin["id"])


@app.get("/admin/opportunity-import-notifications")
def admin_import_notifications(admin: AdminUser, storage: Storage) -> list[dict[str, Any]]:
    return ImportQueue(storage, IMPORTS_DIR).notifications(admin["id"])


@app.post("/admin/opportunity-import-notifications/{job_id}/read")
def admin_read_import_notification(job_id: str, admin: AdminUser, storage: Storage) -> dict[str, bool]:
    if not ImportQueue(storage, IMPORTS_DIR).mark_notification_read(admin["id"], job_id):
        raise HTTPException(status_code=404, detail="Import update not found.")
    return {"ok": True}


@app.post("/admin/opportunity-imports", status_code=202)
async def admin_create_import(
    admin: AdminUser, storage: Storage,
    request_id: Annotated[str, Form(max_length=100)],
    source_url: Annotated[str, Form(max_length=2048)] = "",
    reference_url: Annotated[str, Form(max_length=2048)] = "",
    caption: Annotated[str, Form(max_length=20_000)] = "",
    source_complete: Annotated[bool, Form()] = False,
    screenshots: list[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    try:
        if len(screenshots) > MAX_IMAGES:
            raise ImportInputError("Attach up to five screenshots per post.")
        images = []
        total = 0
        for image in screenshots:
            data = await image.read(MAX_IMAGE_BYTES + 1)
            total += len(data)
            if len(data) > MAX_IMAGE_BYTES or total > MAX_TOTAL_BYTES:
                raise ImportInputError("Each screenshot must be under 8 MB, and the total under 20 MB.")
            images.append(data)
        result = ImportQueue(storage, IMPORTS_DIR).enqueue(admin["id"], request_id, source_url, caption, source_complete, images, reference_url)
    except ImportInputError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    finally:
        for image in screenshots:
            await image.close()
    _start_import_worker()
    return result


@app.post("/admin/opportunity-imports/{job_id}/retry", status_code=202)
def admin_retry_import(job_id: str, payload: ImportRetryRequest, admin: AdminUser, storage: Storage) -> dict[str, Any]:
    try:
        result = ImportQueue(storage, IMPORTS_DIR).retry(job_id, admin["id"], payload.caption, payload.source_complete, payload.reference_url)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Import not found.") from error
    except ImportInputError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    _start_import_worker()
    return result


@app.post("/admin/opportunity-imports/{job_id}/screenshots/{index}/check")
def admin_check_screenshot(job_id: str, index: int, admin: AdminUser, storage: Storage) -> dict:
    """Owner-scoped local OCR only: no AI extraction, publication or matching."""
    from opportunity_screenshots import ScreenshotReadError, read_screenshot
    job = ImportQueue(storage, IMPORTS_DIR).get(job_id, admin["id"])
    images = json.loads(job["images_json"]) if job else []
    if index < 0 or index >= len(images):
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    path = Path(images[index]).resolve()
    if path.parent != (IMPORTS_DIR / job_id).resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    try:
        text = read_screenshot(path, 12_000, timeout=60)
        return {"status": "read", "text": text, "message": "Screenshot read successfully. No AI analysis was run and nothing was published."}
    except ScreenshotReadError as error:
        return {"status": "failed", "code": error.code, "message": str(error), "text": ""}
    except Exception:
        return {"status": "failed", "code": "screenshot_reader_error", "message": "The screenshot reader could not finish. The saved image has not been changed.", "text": ""}


@app.get("/admin/opportunity-imports/{job_id}/screenshots/{index}")
def admin_import_screenshot(job_id: str, index: int, admin: AdminUser, storage: Storage) -> FileResponse:
    job = ImportQueue(storage, IMPORTS_DIR).get(job_id, admin["id"])
    images = json.loads(job["images_json"]) if job else []
    if index < 0 or index >= len(images):
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    path = Path(images[index]).resolve()
    if path.parent != (IMPORTS_DIR / job_id).resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    return FileResponse(path, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/admin/opportunities")
def admin_list_opportunities(admin: AdminUser, storage: Storage, include_deleted: bool = False) -> list[dict[str, Any]]:
    """Moderation queue, including hidden listings and all editable details."""
    ImportQueue(storage, IMPORTS_DIR)
    references = {row["opportunity_id"]: row["reference_url"] for row in storage.connection.execute(
        "SELECT opportunity_id, reference_url FROM opportunity_imports WHERE opportunity_id IS NOT NULL AND reference_url != '' ORDER BY created_at"
    ).fetchall()}
    return [_admin_opportunity_view(item, references.get(item["id"], "")) for item in storage.list_all_opportunities() if include_deleted or not item["opportunity"].get("stageviva_admin", {}).get("deleted")]


@app.get("/admin/operations")
def admin_operations(admin: AdminUser, storage: Storage) -> dict[str, Any]:
    """Owner-only operational status for the daily import and rolling backups."""
    from instagram_discovery import instagram_is_configured

    now = datetime.now(timezone.utc)
    scans_enabled = os.getenv("STAGEVIVA_SOURCE_SCANS_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    ai_enabled = os.getenv("STAGEVIVA_AI_REQUESTS_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    instagram_configured = instagram_is_configured()
    recent_runs = storage.list_source_runs(limit=200)
    latest_by_source: dict[str, dict[str, Any]] = {}
    for run in recent_runs:
        latest_by_source.setdefault(str(run["source_name"]), run)
    source_health = []
    for source in get_active_sources():
        latest = latest_by_source.get(source.name)
        result = latest.get("result", {}) if latest else {}
        status_label = "not_run" if latest is None else "healthy"
        stale = False
        if latest:
            try:
                completed = datetime.fromisoformat(str(latest["completed_at"]).replace("Z", "+00:00"))
                completed = completed.replace(tzinfo=timezone.utc) if completed.tzinfo is None else completed
                stale = now - completed > timedelta(days=7)
            except (ValueError, TypeError):
                stale = True
        if latest and (latest["status"] == "failed" or result.get("failures")):
            status_label = "failed"
        elif latest and (stale or int(result.get("discovered", 0) or 0) == 0):
            status_label = "warning"
        source_health.append({
            "source": source.name,
            "status": status_label,
            "last_run_at": latest.get("completed_at") if latest else None,
            "discovered": int(result.get("discovered", 0) or 0),
            "new_opportunities": int(result.get("stored_opportunities", 0) or 0),
            "error": latest.get("error") if latest else None,
            "analysis_attempts": int(result.get("analysis_attempts", result.get("analysed", 0)) or 0),
            "stale": stale,
            "automation_ready": source.automation_ready,
            "requires_instagram_configuration": source.source_type == "instagram" and not instagram_configured,
        })
    return {
        "sources": source_health, "backups": list_database_backups(DATABASE_PATH),
        "configuration": {
            "source_scans_enabled": scans_enabled, "ai_requests_enabled": ai_enabled,
            "instagram_configured": instagram_configured,
            "daily_source_limit": os.getenv("STAGEVIVA_DAILY_SOURCE_LIMIT", "1"),
            "daily_total_analysis_limit": os.getenv("STAGEVIVA_DAILY_TOTAL_ANALYSIS_LIMIT", "5"),
        },
    }


class NumericStyleRow(BaseModel):
    primary: bool | None = None
    style: str = Field(min_length=1, max_length=80)
    score: int | None = Field(default=None, ge=1, le=100, strict=True)
    confidence: Literal["limited", "moderate", "strong", "unknown"]
    importance: Literal["essential", "preferred", "not_applicable", "unknown"]
    reason: str = Field(min_length=1, max_length=1000)
    evidence: list[str] = Field(max_length=3)


class NumericStyleUpdate(BaseModel):
    styles: list[NumericStyleRow] = Field(max_length=24)
    calculation_signature: str | None = None


class NumericStyleComparison(BaseModel):
    user_id: str
    opportunity_id: str


def _numeric_assessment_document(kind: str, entity_id: str, storage: StageVivaStorage) -> dict:
    if kind == "artist":
        entity = storage.get_artist_for_user(entity_id)
        document = entity["dna"] if entity else None
    elif kind == "opportunity":
        entity = storage.get_opportunity_for_admin(entity_id)
        document = entity["opportunity"] if entity else None
    else:
        raise HTTPException(status_code=404, detail="Assessment type not found.")
    if document is None:
        raise HTTPException(status_code=404, detail="Profile or opportunity not found.")
    return document


@app.get("/admin/style-assessments/{kind}/{entity_id}")
def admin_numeric_assessment(kind: str, entity_id: str, admin: OwnerUser, storage: Storage) -> dict:
    document = _numeric_assessment_document(kind, entity_id, storage)
    result = storage.get_evidence_assessment(kind, entity_id, document)
    if result["status"] == "current" and result.get("version") == "career-dna-v1":
        # Owner inspection can pick up repaired source verification and new
        # company cache identities without paying to re-extract the CV/listing.
        for name, style in institution_research.research_pairs(result.get("facts", {})):
            storage.enqueue_institution_research(name, style, require_context=True, require_company_score=institution_research.requires_company_score(result.get("facts", {}), name, style), priority=2)
        storage.connection.commit()
    scoring_backfill.setup(storage)
    row = storage.connection.execute("SELECT status FROM scoring_backfill_jobs WHERE kind=? AND entity_id=? AND priority=1", (kind, entity_id)).fetchone()
    result["refresh_status"] = row[0] if row else None
    saved = storage.connection.execute("SELECT json_extract(facts_json,'$.engine_version') FROM evidence_assessments WHERE kind=? AND entity_id=?", (kind, entity_id)).fetchone()
    result["source_refresh_requires_ai"] = bool(saved and saved[0] == "career-dna-v1")
    result["source_refresh_available"] = kind != "artist" or _latest_cv_path(entity_id) is not None
    result["confirmation_questions"] = profile_fact_questions(result.get("facts", {}))[:5] if kind == "artist" and result["status"] == "current" else []
    return result


class AdminFactAnswers(BaseModel):
    calculation_signature: str
    answers: list[dict[str, str]] = Field(min_length=1, max_length=5)


@app.post("/admin/style-assessments/artist/{entity_id}/answers")
def admin_record_artist_fact_answers(entity_id: str, payload: AdminFactAnswers, owner: OwnerUser, storage: Storage) -> dict:
    # Serialise the revision check and write: two owner tabs cannot confirm
    # against the same snapshot and silently overwrite each other's answers.
    storage.connection.execute("BEGIN IMMEDIATE")
    try:
        document = _numeric_assessment_document("artist", entity_id, storage)
        current = storage.get_evidence_assessment("artist", entity_id, document, repair=False)
        if current["status"] != "current" or current["calculation_signature"] != payload.calculation_signature:
            raise HTTPException(409, "The CV evidence changed. Reload before recording the answer.")
        try:
            facts, applied = apply_fact_answers(current["facts"], payload.answers)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if not applied:
            raise HTTPException(422, "Choose an answer to a current missing-information question.")
        facts["confirmation_audit"] = [*facts.get("confirmation_audit", []), {"actor": owner["id"], "at": datetime.now(timezone.utc).isoformat(), "answers": payload.answers, "source": "Owner recorded performer confirmation"}][-20:]
        storage.save_scoring_facts("artist", entity_id, facts, document)
        storage.connection.commit()
    except Exception:
        storage.connection.rollback()
        raise
    return admin_numeric_assessment("artist", entity_id, owner, storage)


@app.post("/admin/style-assessments/artist/{entity_id}/refresh-source")
def admin_refresh_artist_scoring_evidence(entity_id: str, owner: OwnerUser, storage: Storage) -> dict:
    document = _numeric_assessment_document("artist", entity_id, storage)
    if _latest_cv_path(entity_id) is None:
        raise HTTPException(status_code=422, detail="No saved CV is available for this profile.")
    scoring_backfill.enqueue_source_repair(storage, entity_id)
    return {**storage.get_evidence_assessment("artist", entity_id, document), "refresh_status": "queued"}


@app.get("/admin/style-assessments/artist/{entity_id}/source")
def admin_artist_scoring_source(entity_id: str, owner: OwnerUser, storage: Storage) -> dict:
    document = _numeric_assessment_document("artist", entity_id, storage)
    source, source_kind = scoring_backfill.source_for(storage, "artist", entity_id, document, _latest_cv_path)
    return {"source_kind": source_kind, "text": source}


@app.post("/admin/style-assessments/opportunity/{entity_id}/refresh-source")
def admin_refresh_saved_scoring_evidence(entity_id: str, owner: OwnerUser, storage: Storage) -> dict:
    from evidence_scoring import facts_from_saved_opportunity_evidence
    document = _numeric_assessment_document("opportunity", entity_id, storage)
    saved = storage.connection.execute("SELECT json_extract(facts_json,'$.engine_version') FROM evidence_assessments WHERE kind='opportunity' AND entity_id=?", (entity_id,)).fetchone()
    if saved and saved[0] == "career-dna-v1":
        raise HTTPException(status_code=422, detail="Use Analyse saved announcement to refresh the career rubric and its conditions together.")
    try:
        facts = facts_from_saved_opportunity_evidence(document)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    storage.save_scoring_facts("opportunity", entity_id, facts, document)
    storage.connection.commit()
    return storage.get_evidence_assessment("opportunity", entity_id, document)


@app.post("/admin/style-assessments/opportunity/{entity_id}/reanalyse")
def admin_reanalyse_opportunity_scoring(entity_id: str, owner: OwnerUser, storage: Storage) -> dict:
    document = _numeric_assessment_document("opportunity", entity_id, storage)
    scoring_backfill.enqueue_source_repair(storage, entity_id, "opportunity")
    return {**storage.get_evidence_assessment("opportunity", entity_id, document), "refresh_status": "queued"}


@app.put("/admin/style-assessments/{kind}/{entity_id}")
def admin_correct_numeric_assessment(kind: str, entity_id: str, payload: NumericStyleUpdate, admin: OwnerUser, storage: Storage) -> dict:
    document = _numeric_assessment_document(kind, entity_id, storage)
    current = storage.get_evidence_assessment(kind, entity_id, document)
    if payload.calculation_signature is not None and payload.calculation_signature != current["calculation_signature"]:
        raise HTTPException(status_code=409, detail="The evidence or institution ratings changed. Reload the assessment before saving your correction.")
    for row in payload.styles:
        if not row.reason.strip() or not row.style.strip():
            raise HTTPException(status_code=422, detail="Each style needs a name and a reason.")
        if row.score is not None and (row.confidence == "unknown" or not any(quote.strip() for quote in row.evidence)):
            raise HTTPException(status_code=422, detail="Each scored style needs evidence and a confidence level.")
    if len({style_key(row.style) for row in payload.styles}) != len(payload.styles):
        raise HTTPException(status_code=422, detail="Each style must appear only once.")
    return storage.correct_evidence_assessment(kind, entity_id, [row.model_dump() for row in payload.styles], document, actor=admin["id"])


@app.post("/admin/style-assessments/compare")
def admin_compare_numeric_assessments(payload: NumericStyleComparison, admin: OwnerUser, storage: Storage) -> dict:
    artist = _numeric_assessment_document("artist", payload.user_id, storage)
    opportunity = _numeric_assessment_document("opportunity", payload.opportunity_id, storage)
    a = storage.get_evidence_assessment("artist", payload.user_id, artist)
    o = storage.get_evidence_assessment("opportunity", payload.opportunity_id, opportunity)
    if a.get("version") == "career-dna-v1" and o.get("version") == "career-dna-v1":
        from career_matching import compare
        result = compare(a if a["status"] == "current" else {}, o if o["status"] == "current" else {}, artist, opportunity)
    else:
        result = compare_assessments(a if a["status"] == "current" else {}, o if o["status"] == "current" else {})
    result.update(artist_status=a["status"], opportunity_status=o["status"])
    result["current_live_match_score"] = storage.saved_match_score_for_user(payload.user_id, payload.opportunity_id)
    return result


class ScoringInstitutionUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=600)
    aliases: list[str] = Field(default_factory=list, max_length=30)
    tiers: dict[str, Literal["A", "B", "C", "Unreviewed"]] = Field(default_factory=dict, max_length=24)
    company_scores: dict[str, Annotated[int, Field(strict=True, ge=1, le=100)] | None] = Field(default_factory=dict, max_length=24)
    training_depths: dict[str, Literal["none", "introductory", "complementary", "substantial", "specialist", "unknown"]] = Field(default_factory=dict, max_length=24)
    primary_styles: list[str] | None = Field(default=None, max_length=9)


@app.get("/admin/scoring-institutions")
def admin_scoring_institutions(owner: OwnerUser, storage: Storage) -> list[dict]:
    return storage.list_scoring_institutions()


@app.get("/admin/scoring-institutions/pending")
def admin_unreviewed_scoring_institutions(owner: OwnerUser, storage: Storage) -> list[dict]:
    return storage.unreviewed_scoring_institutions()


@app.get("/admin/scoring-institutions/research")
def admin_institution_research_status(owner: OwnerUser, storage: Storage) -> dict:
    ready = True
    try:
        require_ai_requests_enabled(institution_research.MODEL)
    except AIRequestsDisabledError:
        ready = False
    return {"enabled": institution_research.enabled(), "model_ready": ready,
            "model": institution_research.MODEL, **institution_research.research_limits(), "jobs": storage.institution_research_jobs()}


@app.get("/admin/scoring-backfill")
def admin_scoring_backfill_status(owner: OwnerUser, storage: Storage) -> dict:
    from ai_safety import ai_usage_summary
    return {**scoring_backfill.status(storage), "ai_usage": ai_usage_summary()}


@app.get("/admin/career-matching")
def admin_career_matching_status(owner: OwnerUser, storage: Storage) -> dict:
    enabled = bool(storage.connection.execute("SELECT 1 FROM app_settings WHERE key='career-numeric-matching' AND value='true'").fetchone())
    counts = dict(storage.connection.execute("SELECT kind,COUNT(*) FROM evidence_assessments WHERE json_extract(facts_json,'$.engine_version')='career-dna-v1' GROUP BY kind").fetchall())
    import numeric_matching_jobs
    return {"enabled": enabled, "version": "stageviva-career-v2", "v2_enabled": bool(storage.connection.execute("SELECT 1 FROM app_settings WHERE key='career-v2-matching' AND value='true'").fetchone()), "updated_records": counts, "numeric_refresh_jobs": numeric_matching_jobs.status(storage)}


@app.get("/admin/career-matching/readiness")
def admin_matching_readiness(owner: OwnerUser, storage: Storage) -> dict:
    from matching_readiness import audit
    return audit(storage)


class CareerMatchingSwitch(BaseModel):
    enabled: bool
    rubric: str | None = None


@app.put("/admin/career-matching")
def admin_career_matching_switch(payload: CareerMatchingSwitch, owner: OwnerUser, storage: Storage) -> dict:
    previously_enabled = storage.career_v2_matching_enabled()
    if payload.rubric == "stageviva-career-v2":
        storage.connection.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES ('career-v2-matching',?)", ("true" if payload.enabled else "false",))
    storage.connection.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES ('career-numeric-matching',?)", ("true" if payload.enabled else "false",))
    storage.connection.commit()
    if storage.career_v2_matching_enabled() and not previously_enabled:
        import numeric_matching_jobs
        numeric_matching_jobs.enqueue_all(storage)
    return admin_career_matching_status(owner, storage)


@app.post("/admin/scoring-backfill")
def admin_start_scoring_backfill(owner: OwnerUser, storage: Storage) -> dict:
    return scoring_backfill.enqueue_all(storage)


@app.post("/admin/scoring-backfill/{action}")
def admin_control_scoring_backfill(action: str, owner: OwnerUser, storage: Storage) -> dict:
    if action not in {"pause", "resume"}:
        raise HTTPException(status_code=404, detail="Unknown scoring action.")
    storage.connection.execute("INSERT OR REPLACE INTO app_settings(key,value) VALUES ('scoring-backfill-paused',?)", ("true" if action == "pause" else "false",))
    storage.connection.commit()
    return scoring_backfill.status(storage)


@app.put("/admin/scoring-institutions")
def admin_save_scoring_institution(payload: ScoringInstitutionUpdate, owner: OwnerUser, storage: Storage) -> dict:
    if not name_key(payload.name) or any(not name_key(a) or len(a) > 160 for a in payload.aliases):
        raise HTTPException(status_code=422, detail="Use a school/company name and valid aliases.")
    tiers = {style_key(k): v for k, v in payload.tiers.items()}
    scores = {style_key(k): v for k, v in payload.company_scores.items()}
    if any(not k or k == "unknown" for k in set(tiers) | set(scores)) or len(tiers) != len(payload.tiers) or len(scores) != len(payload.company_scores):
        raise HTTPException(status_code=422, detail="Choose distinct named styles for the institution ratings.")
    try:
        return storage.save_scoring_institution(payload.name, payload.aliases, tiers, owner["id"], company_scores=scores,
                   training_depths={style_key(k): v for k, v in payload.training_depths.items()}, primary_styles=payload.primary_styles)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.get("/admin/performers")
def admin_list_performers(admin: AdminUser, storage: Storage) -> list[dict[str, Any]]:
    """Private creator overview. It exposes profiles, never passwords or CV files."""
    performers = storage.list_performers_for_admin()
    for performer in performers:
        performer["membership_tier"] = _membership_tier(performer)
    return performers


@app.get("/admin/performers/{user_id}/cv")
def admin_get_performer_cv(user_id: str, owner: OwnerUser, storage: Storage) -> FileResponse:
    """Let the founder review an uploaded CV during private beta support.

    This deliberately remains owner-only: collaborators who can moderate
    opportunities never receive access to performers' original documents.
    """
    if not storage.get_user(user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Performer not found.")
    cv_path = _latest_cv_path(user_id)
    if cv_path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This performer has not uploaded a CV.")
    media_types = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".txt": "text/plain; charset=utf-8",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }
    return FileResponse(
        cv_path,
        media_type=media_types.get(cv_path.suffix.lower(), "application/octet-stream"),
        filename=f"stageviva-performer-cv{cv_path.suffix.lower()}",
        headers={"Cache-Control": "private, no-store"},
    )


@app.patch("/admin/performers/{user_id}/membership")
def admin_update_performer_membership(
    user_id: str, payload: AdminMembershipUpdateRequest, admin: OwnerUser, storage: Storage,
) -> dict[str, Any]:
    updated = storage.update_membership_tier(user_id, payload.membership_tier)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Performer not found.")
    return {
        "id": updated["id"], "email": updated["email"], "display_name": updated["display_name"],
        "membership_tier": _membership_tier(updated), "access": _access_for_user(updated),
    }


@app.delete("/admin/performers/{user_id}")
def admin_delete_performer(
    user_id: str, admin: AdminUser, storage: Storage,
) -> dict[str, bool]:
    """Allow approved administrators to remove a violating performer account."""
    if user_id == admin["id"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Use your own account settings to delete your account.")
    target = storage.get_user(user_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Performer not found.")
    if _is_owner_email(target["email"]):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="The founder account cannot be deleted by an administrator.")
    _cancel_billing_before_account_deletion(target, storage)
    try:
        _delete_private_uploads(user_id)
    except OSError as error:
        logger.exception("Could not remove uploads for administrator account deletion")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail="This account could not be deleted yet. Please try again.") from error
    storage.delete_user_account(user_id)
    return {"ok": True}


@app.delete("/admin/opportunities/{opportunity_id}")
def admin_bin_opportunity(opportunity_id: str, admin: AdminUser, storage: Storage) -> dict:
    ImportQueue(storage, IMPORTS_DIR)
    if not storage.bin_opportunity(opportunity_id):
        raise HTTPException(status_code=404, detail="Opportunity not found.")
    return {"ok": True}


@app.post("/admin/opportunities/{opportunity_id}/restore")
def admin_restore_opportunity(opportunity_id: str, admin: AdminUser, storage: Storage) -> dict:
    ImportQueue(storage, IMPORTS_DIR)
    if not storage.bin_opportunity(opportunity_id, restore=True):
        raise HTTPException(status_code=404, detail="Opportunity not found.")
    return {"ok": True, "message": "Restored as a draft. Open it to publish."}


@app.post("/admin/opportunities/{opportunity_id}/preview")
def admin_preview_opportunity(opportunity_id: str, payload: AdminOpportunityUpdateRequest, admin: AdminUser, storage: Storage) -> dict:
    existing = storage.get_opportunity_for_admin(opportunity_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Opportunity not found.")
    fields = payload.model_dump(exclude={"visible"}, exclude_none=True)
    candidate = _prepare_admin_opportunity({**existing, "opportunity": merge_opportunity_updates(existing["opportunity"], fields)})
    return opportunity_detail({"opportunity_id": opportunity_id, "opportunity": candidate, "match": {}, "listing_url": existing["listing_url"]})


@app.patch("/admin/opportunities/{opportunity_id}")
def admin_update_opportunity(
    opportunity_id: str, payload: AdminOpportunityUpdateRequest, admin: AdminUser, storage: Storage,
) -> dict[str, Any]:
    from opportunity_quality import normalize_application_url
    if payload.official_url is not None:
        payload.official_url = normalize_application_url(payload.official_url)
    changed = False
    existing = storage.get_opportunity_for_admin(opportunity_id)
    if not existing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opportunity not found.")
    if existing["opportunity"].get("stageviva_admin", {}).get("deleted"):
        raise HTTPException(status_code=409, detail="Restore this opportunity from the bin before editing or publishing.")
    fields = {
        key: value.strip() if isinstance(value, str) else value
        for key, value in payload.model_dump(exclude={"visible"}, exclude_none=True).items()
    }
    if payload.categories is not None and any(value not in OPPORTUNITY_CATEGORIES for value in payload.categories):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="One or more opportunity filters are not supported.")
    if payload.official_url and not (safe_application_url(payload.official_url.strip()) or safe_official_website(payload.official_url.strip())):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Use the official http(s) listing URL.")
    ImportQueue(storage, IMPORTS_DIR)
    reference = storage.connection.execute("SELECT reference_url FROM opportunity_imports WHERE opportunity_id=? AND reference_url != '' ORDER BY created_at DESC LIMIT 1", (opportunity_id,)).fetchone()
    candidate = _prepare_admin_opportunity({**existing, "opportunity": merge_opportunity_updates(existing["opportunity"], fields)}, reference["reference_url"] if reference else "")
    # Persist exactly the document that passed validation, including a recovered website.
    fields["opportunity"] = candidate
    effective_visible = payload.visible if payload.visible is not None else existing["visible"]
    if effective_visible:
        _validate_admin_opportunity(candidate, storage, item=existing, exclude_id=opportunity_id)
    updated_opportunity = storage.update_opportunity_details(opportunity_id, fields) if fields else None
    if updated_opportunity is not None:
        changed = True
    if payload.visible is not None:
        changed = storage.set_opportunity_visibility(opportunity_id, payload.visible) or changed
    matching = effective_visible and changed
    if matching:
        ImportQueue(storage, IMPORTS_DIR).queue_saved_match(opportunity_id, admin["id"])
        _start_import_worker()
    return {"ok": True, "matched_artists": 0, "queued_notifications": 0,
            "matching_status": "pending" if matching else "not_needed", "notification_delivery": {}}


@app.post("/admin/opportunities/analyse-url")
def admin_analyse_opportunity_url(
    payload: AdminOpportunityUrlRequest, admin: AdminUser,
) -> dict[str, Any]:
    """Turn an official public listing URL into a creator-reviewable draft.

    Nothing is published here: the creator sees the extracted fields first and
    can correct them before saving the opportunity and matching performers.
    """
    url = payload.official_url.strip()
    if not url.startswith(("https://", "http://")):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Use the public http(s) link to the opportunity.")
    try:
        opportunity = analyse_opportunity(url, DiscoveryContext(
            source_name="StageViva creator URL", source_url=url, category="manual",
        ))
    except (OpportunityFetchError, RuntimeError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"StageViva could not analyse that page: {error}") from error

    city = field_value(opportunity, "location", "city")
    country = field_value(opportunity, "location", "country")
    location = ", ".join(part for part in (city, country) if part and part.lower() != "unknown")
    extracted_url = (
        field_value(opportunity, "application", "application_url")
        or field_value(opportunity, "source", "official_url")
        or url
    )
    draft_item = {
        "id": "draft", "title": field_value(opportunity, "identity", "title"),
        "listing_url": url, "source_name": "StageViva creator URL", "source_url": url,
        "category": "manual", "visible": False, "hidden_reason": None,
        "created_at": None, "updated_at": None, "opportunity": opportunity,
    }
    result = _admin_opportunity_view(draft_item)
    result.update({
        "title": field_value(opportunity, "identity", "title"),
        "organisation": field_value(opportunity, "identity", "organisation"),
        "role_summary": field_value(opportunity, "identity", "opportunity_type"),
        "location": location,
        "deadline": field_value(opportunity, "dates", "application_deadline"),
        "official_url": extracted_url,
        "contract_type": field_value(opportunity, "contract_and_compensation", "contract_type"),
        "description": field_value(opportunity, "identity", "description"),
        "opportunity": opportunity,
        "can_publish": (review_reason(opportunity) is None and is_current_opportunity(opportunity)
                        and not is_school_or_training_opportunity(opportunity)
                        and not is_non_performer_opportunity(opportunity)),
    })
    return result


@app.post("/admin/opportunities", status_code=status.HTTP_201_CREATED)
def admin_add_opportunity(
    payload: AdminManualOpportunityRequest, admin: AdminUser, storage: Storage,
) -> dict[str, Any]:
    from opportunity_quality import normalize_application_url
    payload.official_url = normalize_application_url(payload.official_url)
    if payload.official_url.strip() and not (safe_application_url(payload.official_url.strip()) or safe_official_website(payload.official_url.strip())):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Use the official http(s) listing URL.")
    opportunity = payload.opportunity or {
        "identity": {
            "title": {"value": payload.title.strip()},
            "organisation": {"value": payload.organisation.strip()},
            "opportunity_type": {"value": payload.role_summary.strip()},
            "description": {"value": payload.description.strip()},
        },
        "location": {"city": {"value": payload.location.strip()}, "country": {"value": payload.country.strip()}},
        "dates": {"application_deadline": {"value": payload.deadline.strip()}, "audition_dates": {"value": []}},
        "contract_and_compensation": {"contract_type": {"value": payload.contract_type.strip()}},
        "application": {"application_url": {"value": payload.official_url.strip()}},
        "source": {"official_url": {"value": payload.official_url.strip()}},
    }
    opportunity = merge_opportunity_updates(opportunity, {
        "title": payload.title.strip(), "organisation": payload.organisation.strip(),
        "role_summary": payload.role_summary.strip(), "location": payload.location.strip(),
        "country": payload.country.strip(), "deadline": payload.deadline.strip(),
        "official_url": payload.official_url.strip(), "contract_type": payload.contract_type.strip(),
        "description": payload.description.strip(), "track": payload.track,
        "categories": payload.categories, "application_email": payload.application_email if "application_email" in payload.model_fields_set else field_value(opportunity, "application", "email"),
        "review_confirmed": payload.review_confirmed,
    })
    if not opportunity.get("stageviva_review"):
        from opportunity_quality import VALID, application_from_fields
        opportunity["stageviva_review"] = {"decision": VALID, "required_content_version": "complete-opportunity-v1", "ready_for_publication": True, "pathway": application_from_fields(opportunity)}
    listing_identity = payload.official_url.strip() or f"stageviva-manual://{uuid.uuid4()}"
    item = DiscoveredOpportunity(
        payload.title.strip(), listing_identity, "StageViva manual review",
        payload.official_url.strip(), "manual", description=payload.description.strip(),
    )
    if any(value not in OPPORTUNITY_CATEGORIES for value in payload.categories):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="One or more opportunity filters are not supported.")
    if payload.visible:
        _validate_admin_opportunity(opportunity, storage, item={
            "id": "draft", "listing_url": payload.official_url.strip(), "title": payload.title.strip(),
            "source_name": "StageViva manual review", "visible": True,
        })
    opportunity_id = storage.upsert_opportunity(item, opportunity, hidden_reason=None if payload.visible else "manual")
    if not payload.visible:
        return {"id": opportunity_id, "matched_artists": 0, "queued_notifications": 0, "notification_delivery": {}}
    ImportQueue(storage, IMPORTS_DIR).queue_saved_match(opportunity_id, admin["id"])
    _start_import_worker()
    return {"id": opportunity_id, "matched_artists": 0, "queued_notifications": 0,
            "matching_status": "pending", "notification_delivery": {}}


def _tracked_opportunity_payload(item: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    deadline = opportunity_deadline(item["opportunity"])
    premium = _is_immediate_access_user(user)
    return {
        "opportunity_id": item["opportunity_id"],
        "application_status": item["application_status"],
        "reminder_days": item["reminder_days"],
        "audition_at": item["audition_at"],
        "audition_location": item["audition_location"],
        "notes": item["notes"],
        "saved_at": item["created_at"],
        "updated_at": item["updated_at"],
        "card": opportunity_card(item),
        "deadline_date": deadline.isoformat() if deadline else None,
        "premium_features": {
            "reminders_locked": not premium,
            "calendar_locked": not premium,
            "deadline_supports_reminders": deadline is not None and deadline >= date.today(),
        },
    }


@app.get("/me/opportunity-tracker")
def list_tracked_opportunities(user: CurrentUser, storage: Storage) -> list[dict[str, Any]]:
    """Return the performer's private saved/application workflow."""
    return [_tracked_opportunity_payload(item, user) for item in storage.list_tracked_opportunities(user["id"])]


@app.put("/me/opportunity-tracker/{opportunity_id}")
def save_or_update_tracked_opportunity(
    opportunity_id: str, payload: OpportunityTrackerRequest, user: CurrentUser, storage: Storage,
) -> dict[str, Any]:
    current = storage.tracked_opportunity(user["id"], opportunity_id)
    if current is None:
        # Reuse the recommendation's access check so a guessed ID cannot
        # reveal an unreleased Basic match through the tracker response.
        get_opportunity(opportunity_id, user, storage)
    fields = payload.model_fields_set
    application_status = (
        payload.application_status if "application_status" in fields and payload.application_status
        else (current["application_status"] if current else "saved")
    )
    reminder_days = list(dict.fromkeys(
        (payload.reminder_days or []) if "reminder_days" in fields
        else (current["reminder_days"] if current else [])
    ))
    audition_at = (
        payload.audition_at if "audition_at" in fields
        else (current.get("audition_at") if current else None)
    )
    audition_location = (
        payload.audition_location if "audition_location" in fields
        else (current.get("audition_location") if current else None)
    )
    notes = payload.notes if "notes" in fields else (current.get("notes") if current else None)
    if any(value not in {0, 2, 3} for value in reminder_days):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Choose deadline day, 2 days before, or 3 days before.")
    uses_premium_tools = (
        ("reminder_days" in fields and bool(reminder_days))
        or ("audition_at" in fields and bool(audition_at))
        or ("audition_location" in fields and bool(audition_location))
    )
    if uses_premium_tools and not _is_immediate_access_user(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={
            "code": "premium_required",
            "message": "Deadline reminders and calendar tools are included with StageViva Premium.",
        })
    if audition_at:
        try:
            datetime.fromisoformat(audition_at.replace("Z", "+00:00"))
        except ValueError as error:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="Use a valid audition date and time.") from error
    existing = storage.get_opportunity_for_admin(opportunity_id)
    if reminder_days and (not existing or opportunity_deadline(existing["opportunity"]) is None):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="This opportunity has no reliable deadline for reminders.")
    if application_status in {"applied", "audition_booked", "callback", "offer", "not_selected", "withdrawn"}:
        reminder_days = []
    saved = storage.track_opportunity(
        user["id"], opportunity_id, application_status=application_status,
        reminder_days=reminder_days, audition_at=audition_at,
        audition_location=(audition_location or "").strip() or None,
        notes=(notes or "").strip() or None,
    )
    if not saved:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opportunity not found.")
    return _tracked_opportunity_payload(saved, user)


@app.delete("/me/opportunity-tracker/{opportunity_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_tracked_opportunity(opportunity_id: str, user: CurrentUser, storage: Storage) -> Response:
    if not storage.untrack_opportunity(user["id"], opportunity_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved opportunity not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _ics_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


@app.get("/me/opportunity-tracker/{opportunity_id}/calendar.ics")
def tracked_opportunity_calendar(
    opportunity_id: str, user: CurrentUser, storage: Storage,
) -> Response:
    if not _is_immediate_access_user(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={
            "code": "premium_required",
            "message": "Calendar tools are included with StageViva Premium.",
        })
    item = storage.tracked_opportunity(user["id"], opportunity_id)
    if not item or not item.get("audition_at"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Add your booked audition date and time first.")
    start = datetime.fromisoformat(str(item["audition_at"]).replace("Z", "+00:00"))
    end = start + timedelta(hours=1)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    start_value = start.strftime("%Y%m%dT%H%M%S")
    end_value = end.strftime("%Y%m%dT%H%M%S")
    title = _ics_escape(f"StageViva audition — {item['title']}")
    location = _ics_escape(str(item.get("audition_location") or ""))
    notes = _ics_escape(str(item.get("notes") or ""))
    calendar = "\r\n".join((
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//StageViva//Opportunity Tracker//EN",
        "BEGIN:VEVENT", f"UID:stageviva-{user['id']}-{opportunity_id}", f"DTSTAMP:{stamp}",
        f"DTSTART:{start_value}", f"DTEND:{end_value}", f"SUMMARY:{title}",
        f"LOCATION:{location}", f"DESCRIPTION:{notes}", "END:VEVENT", "END:VCALENDAR", "",
    ))
    return Response(calendar, media_type="text/calendar; charset=utf-8", headers={
        "Content-Disposition": 'attachment; filename="stageviva-audition.ics"',
        "Cache-Control": "private, no-store",
    })


@app.get("/notifications")
def list_notifications(user: CurrentUser, storage: Storage) -> list[dict[str, Any]]:
    storage.materialize_due_deadline_reminders()
    notifications = [
        item for item in storage.list_notifications_for_user(user["id"])
        if _is_actionable_match(item["match"])
    ]
    deadline_reminders = [{
        "id": item["id"], "status": "deadline_reminder", "created_at": item["created_at"],
        "read_at": item.get("read_at"), "opportunity_id": item["opportunity_id"],
        "title": (f"{item['title']} closes today" if int(item["days_before"]) == 0
                  else f"{item['title']} closes in {item['days_before']} days"),
        "opportunity_title": item["title"], "locked": False, "kind": "deadline_reminder",
    } for item in storage.list_deadline_reminders_for_user(user["id"])]
    if _is_immediate_access_user(user):
        return deadline_reminders + notifications
    current_matches = _apply_current_location_guards(user, storage, storage.list_matches_for_user(user["id"]))
    released = _released_match_ids(user, storage, current_matches)
    return [{**item, "locked": False} if str(item["opportunity_id"]) in released
            else _generic_basic_notification(item) for item in notifications]


@app.post("/notifications/{notification_id}/read")
def mark_notification_read(notification_id: str, user: CurrentUser, storage: Storage) -> dict[str, bool]:
    if not (storage.mark_notification_read(user["id"], notification_id)
            or storage.mark_deadline_reminder_read(user["id"], notification_id)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found.")
    return {"ok": True}


@app.put("/me/notification-preferences")
def update_notification_preferences(
    payload: NotificationPreferencesRequest, user: CurrentUser, storage: Storage,
) -> dict[str, Any]:
    updated = storage.update_notification_preferences(
        user["id"], email=payload.email_notifications, in_app=payload.in_app_notifications,
    )
    return _public_user(updated)["notification_preferences"]


@app.get("/me/push/public-key")
def get_push_public_key(user: CurrentUser, storage: Storage) -> dict[str, str]:
    """Give the installed app the public VAPID key needed to subscribe."""
    return {"public_key": public_vapid_key(storage)}


@app.post("/me/push-subscriptions", status_code=status.HTTP_204_NO_CONTENT)
def save_push_subscription(payload: PushSubscriptionRequest, user: CurrentUser, storage: Storage) -> None:
    if not payload.keys.get("p256dh") or not payload.keys.get("auth"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="A browser push subscription needs p256dh and auth keys.")
    storage.upsert_push_subscription(user["id"], payload.model_dump())


@app.delete("/me/push-subscriptions", status_code=status.HTTP_204_NO_CONTENT)
def remove_push_subscription(payload: PushSubscriptionRequest, user: CurrentUser, storage: Storage) -> None:
    storage.remove_push_subscription(user["id"], payload.endpoint)


@app.post("/me/push-subscriptions/test")
def test_push_subscription(user: CurrentUser, storage: Storage) -> dict[str, int]:
    return send_test_push_notification(storage, user["id"])


@app.post("/me/native-push-tokens", status_code=status.HTTP_204_NO_CONTENT)
def save_native_push_token(payload: NativePushTokenRequest, user: CurrentUser, storage: Storage) -> None:
    """Save the APNs device token received by the installed iPhone app."""
    storage.upsert_native_push_token(user["id"], payload.token, platform=payload.platform)


@app.delete("/me/native-push-tokens", status_code=status.HTTP_204_NO_CONTENT)
def remove_native_push_token(payload: NativePushTokenRequest, user: CurrentUser, storage: Storage) -> None:
    storage.remove_native_push_token(user["id"], payload.token)


@app.post("/me/native-push-tokens/test")
def test_native_push_token(user: CurrentUser, storage: Storage) -> dict[str, int]:
    # A push sent while the user is still looking at Settings is intentionally
    # quiet on iOS. Delay the test so the person can lock their phone and see
    # the same presentation that a real daily match will use.
    if not storage.list_native_push_tokens_for_user(user["id"]):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="No iPhone notification token is registered yet.")

    def deliver_after_lock_screen() -> None:
        time.sleep(5)
        background_storage = StageVivaStorage(DATABASE_PATH)
        try:
            result = send_test_native_push_notification(background_storage, user["id"])
            logger.info("Native notification test delivered for %s: %s", user["id"], result)
        except Exception:
            logger.exception("Native notification test failed for %s", user["id"])
        finally:
            background_storage.close()

    threading.Thread(target=deliver_after_lock_screen, daemon=True).start()
    return {"scheduled": 1}


@app.post("/me/native-push-tokens/test-now")
def test_native_push_token_now(user: CurrentUser, storage: Storage) -> dict[str, int]:
    """Diagnostic endpoint for server-side use; the Settings button uses the delayed test."""
    try:
        return send_test_native_push_notification(storage, user["id"])
    except (NativePushConfigurationError, NativePushDeliveryError) as error:
        logger.warning("Native notification test failed for %s: %s", user["id"], error)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from error


from opportunity_workspace_api import register as register_opportunity_workspace
save_opportunity_workspace = register_opportunity_workspace(app, OwnerUser, Storage, _admin_opportunity_view, IMPORTS_DIR)

from research_access import register as register_research_access
register_research_access(app, CurrentUser, OwnerUser, Storage, lambda: IMPORTS_DIR, _is_owner_email, save_opportunity_workspace)


# Manual onboarding shares the stored profile, research queue and matching worker.
import questionnaire_profile
questionnaire_profile.register(app, CurrentUser, Storage)
