"""StageViva's central discovery-to-notification pipeline.

This module coordinates existing intelligence modules; it does not contain
matching rules or hand-tuned scores.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from match_service import match_artist_to_opportunity
from match_engine import match_input_signature
from opportunity_discovery import (
    DiscoveredOpportunity,
    discover_balletplaces,
    discover_ballee,
    discover_allcasting,
    discover_aida_casting,
    discover_dance_europe,
    discover_entertainers_worldwide,
    discover_celebrity_cruises,
    discover_from_source,
    discover_taylor_made_global,
)
from instagram_discovery import discover_instagram_source
from opportunity_intelligence import DiscoveryContext, analyse_opportunity
from opportunity_lifecycle import is_current_opportunity
from opportunity_policy import is_school_or_training_opportunity, is_non_performer_opportunity
from opportunity_quality import review_reason
from source_registry import Source, get_active_sources
from storage import StageVivaStorage


@dataclass(frozen=True)
class NotificationPolicy:
    """Product policy for creating notification jobs, separate from matching."""

    eligible_recommendations: frozenset[str] = frozenset({
        "strong_match", "good_match",
    })

    def should_notify(self, match: dict[str, Any]) -> bool:
        return match.get("overall", {}).get("recommendation") in self.eligible_recommendations


@dataclass(frozen=True)
class PipelineResult:
    discovered: int
    analysed: int
    stored_opportunities: int
    stored_matches: int
    queued_notifications: int
    skipped_existing: int
    failures: tuple[str, ...]
    skipped_expired: int = 0
    skipped_ineligible: int = 0
    analysis_attempts: int = 0


def _discovery_context(item: DiscoveredOpportunity) -> DiscoveryContext:
    return DiscoveryContext(item.source_name, item.source_url, item.category, item.title)


def discover_for_source(source: Source) -> list[DiscoveredOpportunity]:
    """Route a source to its tested adapter, with a generic fallback."""

    if source.source_type == "instagram":
        return discover_instagram_source(source)
    if source.name == "BalletPlaces":
        return discover_balletplaces()
    if source.name == "Dance Europe":
        return discover_dance_europe()
    if source.name == "Ballee":
        return discover_ballee()
    if source.name == "Entertainers Worldwide":
        return discover_entertainers_worldwide()
    if source.name == "AllCasting":
        return discover_allcasting()
    if source.name == "Celebrity Cruises Entertainment":
        return discover_celebrity_cruises()
    if source.name == "AIDA Casting":
        return discover_aida_casting()
    if source.name == "Taylor Made Global":
        return discover_taylor_made_global()
    return discover_from_source(source)


def run_pipeline(
    source: Source,
    artists: Iterable[dict[str, Any]] | None,
    storage: StageVivaStorage,
    *,
    limit: int | None = None,
    discover: Callable[[Source], list[DiscoveredOpportunity]] = discover_for_source,
    analyse: Callable[[str, DiscoveryContext], dict[str, Any]] | None = None,
    match: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] = match_artist_to_opportunity,
    notification_policy: NotificationPolicy = NotificationPolicy(),
) -> PipelineResult:
    """Discover, analyse, store, match, and queue notifications for one source."""

    artist_records = (
        storage.list_registered_artists()
        if artists is None
        else [(storage.upsert_artist(artist), artist) for artist in artists]
    )
    items = discover(source)

    analysed = stored_opportunities = stored_matches = queued = skipped = skipped_expired = skipped_ineligible = 0
    analysis_attempts = 0
    failures: list[str] = []

    for item in items:
        # Every analysis attempt consumes the budget, including expired,
        # duplicate, school and failed listings. Already-seen URLs are free.
        if limit is not None and analysis_attempts >= limit:
            break

        existing = storage.opportunity_by_listing_url(item.listing_url)
        # Major employers sometimes replace the roles and requirements on one
        # permanent casting page.  Re-read that page on each scan so an
        # existing URL never freezes its previous information in StageViva.
        # All ordinary sources still use strict URL deduplication.
        if storage.listing_seen(item.listing_url) and not source.refresh_existing:
            skipped += 1
            continue
        try:
            analysis_attempts += 1
            opportunity = (
                analyse_opportunity(item.listing_url, _discovery_context(item), listing_text=item.description,
                                    previous=existing["opportunity"] if existing else None)
                if analyse is None
                else analyse(item.listing_url, _discovery_context(item))
            )
            if existing and opportunity is existing["opportunity"]:
                skipped += 1
                continue
            if "stageviva_review" in opportunity:
                reason = "expired" if not is_current_opportunity(opportunity) else review_reason(opportunity)
                if reason:
                    if existing and existing["visible"] and opportunity["stageviva_review"].get("research_error"):
                        failures.append(f"{item.listing_url}: linked source unavailable during verification")
                        continue
                    storage.upsert_opportunity(item, opportunity, hidden_reason=reason)
                    if reason == "expired":
                        skipped_expired += 1
                    else:
                        skipped_ineligible += 1
                    continue
            if not is_current_opportunity(opportunity):
                if existing:
                    storage.hide_opportunity(existing["id"], reason="expired")
                storage.reject_listing(item.listing_url, item.source_name, "expired")
                skipped_expired += 1
                continue
            if is_school_or_training_opportunity(opportunity):
                if existing:
                    storage.hide_opportunity(existing["id"], reason="school_or_training")
                storage.reject_listing(item.listing_url, item.source_name, "school_or_training")
                skipped_ineligible += 1
                continue
            if is_non_performer_opportunity(opportunity):
                if existing:
                    storage.hide_opportunity(existing["id"], reason="non_performer_role")
                storage.reject_listing(item.listing_url, item.source_name, "non_performer_role")
                skipped_ineligible += 1
                continue
            candidate = {
                "id": existing["id"] if existing else "candidate", "listing_url": item.listing_url,
                "title": item.title, "source_name": item.source_name, "visible": True,
                "opportunity": opportunity,
            }
            duplicate = storage.duplicate_of(candidate, exclude_id=existing["id"] if existing else None)
            if duplicate:
                if "stageviva_review" in opportunity:
                    opportunity["stageviva_review"]["duplicate_of"] = duplicate["id"]
                    storage.upsert_opportunity(item, opportunity, hidden_reason="duplicate")
                else:
                    storage.reject_listing(item.listing_url, item.source_name, "duplicate")
                skipped_ineligible += 1
                continue
            # Optional details can be missing. The structured review above
            # requires a verified application route before publication.
            opportunity_id = storage.upsert_opportunity(item, opportunity)
            analysed += 1
            stored_opportunities += 1
            if not storage.opportunity_by_listing_url(item.listing_url)["visible"]:
                continue
            for artist_id, artist in artist_records:
                if storage.career_v2_matching_enabled():
                    account = storage.connection.execute("SELECT id FROM users WHERE artist_id=?", (artist_id,)).fetchone()
                    result = storage.career_match(account[0], opportunity_id) if account else None
                    if result is None:
                        # No legacy AI comparisons in the numerical rollout,
                        # including imports from the scheduled discovery lane.
                        continue
                else:
                    if storage.cached_match(artist_id, opportunity_id, match_input_signature(artist, opportunity)) is not None:
                        continue
                    result = match(artist, opportunity)
                storage.upsert_match(artist_id, opportunity_id, result)
                stored_matches += 1
                if notification_policy.should_notify(result) and storage.queue_notification(
                    artist_id, opportunity_id, result,
                ):
                    queued += 1
        except Exception as error:
            failures.append(f"{item.listing_url}: {error}")

    return PipelineResult(
        len(items), analysed, stored_opportunities,
        stored_matches, queued, skipped, tuple(failures), skipped_expired, skipped_ineligible,
        analysis_attempts,
    )


def _load_artist(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def _find_source(name: str) -> Source:
    for source in get_active_sources():
        if source.name.lower() == name.lower():
            return source
    raise ValueError(f"Unknown active source: {name}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run StageViva's central pipeline for one source.")
    parser.add_argument("--source", default="BalletPlaces")
    parser.add_argument("--artist", action="append")
    parser.add_argument("--database", default="stageviva.db")
    parser.add_argument(
        "--limit", type=int,
        help="Optional safety cap for a manual run. Omit to analyse every new listing discovered.",
    )
    args = parser.parse_args()

    storage = StageVivaStorage(args.database)
    try:
        result = run_pipeline(
            _find_source(args.source),
            ([_load_artist(Path(path)) for path in args.artist] if args.artist else None),
            storage,
            limit=args.limit,
        )
    finally:
        storage.close()
    print(json.dumps(asdict(result), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
