"""Deterministic 65/15/10/10 matching. No network, writes or invented claims."""

from career_dna import discipline
from matching_policy import VERSION, WEIGHTS, discipline_fit, priority

LABELS = {
    "classical_ballet": "Ballet",
    "contemporary": "Contemporary",
    "jazz": "Jazz",
    "commercial": "Commercial",
    "urban_dance": "Urban dance",
    "ballroom_latin": "Ballroom & Latin",
    "tap": "Tap",
    "acting": "Acting",
    "singing": "Singing",
    "acrobatics": "Acrobatics",
}


def compare(a, o, artist=None, opportunity=None):
    from career_matching import (
        artist_fact,
        condition_fit,
        condition_question,
        preference_conflicts,
        key,
    )

    artist, opportunity = artist or {}, opportunity or {}
    conditions = o.get("facts", {}).get("conditions", [])
    groups = {r.get("role_group") for r in [*conditions, *o.get("styles", [])]} - {
        None,
        "",
        "all",
        "unknown",
    }
    if groups:
        results = []
        for group in sorted(groups):
            selected = {
                **o,
                "styles": [
                    {**r, "role_group": "all"}
                    for r in o.get("styles", [])
                    if r.get("role_group", "all") in {"all", "unknown", group}
                ],
                "facts": {
                    **o.get("facts", {}),
                    "conditions": [
                        {**r, "role_group": "all"}
                        for r in conditions
                        if r.get("role_group", "all") in {"all", "unknown", group}
                    ],
                },
            }
            results.append(
                {**compare(a, selected, artist, opportunity), "selected_role": group}
            )
        return max(
            results,
            key=lambda r: (
                r["eligibility"] == "eligible",
                r["eligibility"] != "ineligible",
                r["match_score"] is not None,
                r["match_score"] or 0,
            ),
        )
    available = {discipline(r.get("style")): r for r in a.get("styles", [])}
    rows, missing, questions, checks, factors = [], [], [], [], []
    for r in o.get("styles", []):
        style = discipline(r.get("style"))
        if not style:
            continue
        have, need = available.get(style, {}).get("score"), r.get("score")
        fit = discipline_fit(have, need)
        if fit is None:
            missing.append(style)
        rows.append(
            {
                "style": style,
                "artist_score": have,
                "required_score": need,
                "difference": have - need if fit is not None else None,
                "fit": fit,
                "priority": priority(r),
                "importance": r.get("importance", "unknown"),
                "interpretation": (
                    "insufficient_evidence"
                    if fit is None
                    else "meets_estimate" if have >= need else "stretch"
                ),
            }
        )
    primaries, secondaries = [r for r in rows if r["priority"] == "primary"], [
        r for r in rows if r["priority"] == "secondary"
    ]
    bad_priority = (
        not 1 <= len(primaries) <= 3
        or len(secondaries) > 3
        or (
            len(primaries) == 3
            and not o.get("facts", {}).get("equal_primary_disciplines", False)
        )
    )
    if bad_priority:
        missing.append("discipline_priorities")
    preferred, pending, failure, seen = [], False, False, set()
    grouped = {}
    plain = []
    for c in conditions:
        group = c.get("alternative_group")
        if group:
            grouped.setdefault((group, c.get("importance", "unknown")), []).append(c)
        else:
            plain.append(c)
    for (_, importance), alternatives in grouped.items():
        fits = [
            condition_fit(artist_fact(artist, a, c), c)
            for c in alternatives
            if c.get("evidence")
        ]
        if not fits:
            continue
        fit = 1.0 if 1 in fits else None if None in fits else max(fits)
        plain.append(
            {
                **alternatives[0],
                "name": " or ".join(c.get("name", "") for c in alternatives),
                "importance": importance,
                "_alternative_fit": fit,
                "_is_alternative": True,
                "_question": next(
                    (
                        row
                        for row in alternatives
                        if condition_fit(artist_fact(artist, a, row), row) is None
                    ),
                    alternatives[0],
                ),
            }
        )
    for c in sorted(
        plain,
        key=lambda c: {"mandatory": 0, "preferred": 1, "unknown": 2}.get(
            c.get("importance"), 2
        ),
    ):
        if not c.get("evidence"):
            continue
        token = (
            c.get("category"),
            key(c.get("name")),
            c.get("operator"),
            tuple(c.get("values", [])),
        )
        if token in seen:
            continue
        seen.add(token)
        fit = (
            c.get("_alternative_fit")
            if c.get("_is_alternative")
            else condition_fit(artist_fact(artist, a, c), c)
        )
        importance = c.get("importance", "unknown")
        checks.append(
            {
                "name": c.get("name", ""),
                "importance": importance,
                "fit": fit,
                "group": c.get("role_group", "all"),
            }
        )
        if importance == "mandatory":
            failure |= fit == 0
            pending |= fit is None
            if fit is None:
                missing.append("condition:" + key(c.get("name")))
                questions.append(condition_question(c.get("_question", c)))
        elif importance == "preferred":
            preferred.append(fit)
        if fit is not None and importance in {"mandatory", "preferred"}:
            factors.append(
                {
                    "positive": fit == 1,
                    "text": str(c.get("name", "Requirement"))[:95]
                    + (" · Required" if importance == "mandatory" else " · Preferred"),
                    "mandatory": importance == "mandatory",
                }
            )
    prefs = preference_conflicts(artist, opportunity)
    for p in prefs:
        if p.get("mandatory"):
            failure |= p.get("conflict") == 1
            pending |= p.get("conflict") is None
    weights = dict(WEIGHTS)
    if not secondaries:
        weights["primary"] += weights.pop("secondary")
    if not preferred:
        weights["primary"] += weights.pop("preferred")

    def average(items):
        return sum(r["fit"] or 0 for r in items) / len(items) / 100 if items else 0.0

    points = {
        "primary": average(primaries) * weights["primary"],
        "secondary": average(secondaries) * weights.get("secondary", 0),
        "preferred": (
            sum(v or 0 for v in preferred)
            / len(preferred)
            * weights.get("preferred", 0)
            if preferred
            else 0.0
        ),
    }
    dimensions = {"location": 5, "contract": 3, "start_date": 2}
    by_id = {p["id"]: p for p in prefs}
    # Explicitly open preferences count as compatible. Missing preferences do not earn invented points.
    preferences = artist.get("preferences", {})
    confirmations = {
        "location": bool(
            preferences.get("work_location_scope")
            or preferences.get("relocation_preferences")
            or preferences.get("preferred_countries")
        ),
        "contract": bool(preferences.get("contract_preferences")),
        "start_date": bool(preferences.get("availability")),
    }
    points["preferences"] = sum(
        (
            w * (1 - by_id[k]["conflict"])
            if k in by_id and by_id[k].get("conflict") is not None
            else w if k not in by_id and confirmations[k] else 0
        )
        for k, w in dimensions.items()
    )
    partial = bad_priority or any(r["fit"] is None for r in rows) or pending
    eligibility = "ineligible" if failure else "pending" if pending else "eligible"
    score = (
        None
        if partial or failure
        else min(100, max(0, int(sum(points.values()) + 0.5)))
    )
    for r in rows:
        if r["fit"] is not None:
            factors.append(
                {
                    "positive": r["difference"] >= 0,
                    "text": LABELS[r["style"]]
                    + (
                        " preparation meets this role"
                        if r["difference"] >= 0
                        else " preparation below this role’s estimate"
                    ),
                    "mandatory": False,
                }
            )
    factors.sort(
        key=lambda f: (not (f["mandatory"] and not f["positive"]), not f["positive"])
    )
    return {
        "mode": "shadow",
        "version": VERSION,
        "styles": rows,
        "match_score": score,
        "technical_score": (
            round(
                100
                * (points["primary"] + points["secondary"])
                / (weights["primary"] + weights.get("secondary", 0))
            )
            if not partial
            else None
        ),
        "score_range": (
            None
            if failure
            else (
                [round(sum(points.values())), round(sum(points.values()))]
                if not partial
                else None
            )
        ),
        "partial": partial,
        "eligibility": eligibility,
        "conditions": checks,
        "preferences": prefs,
        "questions": questions[:5],
        "missing": list(dict.fromkeys(missing)),
        "confidence": (
            "low" if partial or any(v is None for v in preferred) else "medium"
        ),
        "coverage": {
            "assessed_styles": sum(r["fit"] is not None for r in rows),
            "required_styles": len(rows),
        },
        "breakdown": {
            "weights": weights,
            "points": {k: round(v, 3) for k, v in points.items()},
        },
        "factors": factors[:5],
        "label": (
            "Mandatory requirement not met"
            if failure
            else (
                "Pending confirmation"
                if score is None
                else (
                    "Strong fit"
                    if score >= 85
                    else "Possible" if score >= 65 else "Stretch"
                )
            )
        ),
    }
