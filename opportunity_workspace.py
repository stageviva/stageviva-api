"""Canonical opportunity classification and operator workflow. No AI or I/O."""

import copy
import hashlib
import json
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

VERSION = "opportunity-workspace-v2"
CONTRACTS = {
    "long_term": "Long-term",
    "season": "Season",
    "project": "Project",
    "short_production": "Short production",
    "agency": "Agency",
    "apprenticeship": "Apprenticeship / Trainee",
}
UNKNOWN = {"", "unknown", "not specified", "not_specified", "n/a", "none", "not found"}


def value(d, *path):
    for k in path:
        d = d.get(k) if isinstance(d, dict) else None
    return d.get("value") if isinstance(d, dict) and "value" in d else d


def known(v):
    return isinstance(v, str) and v.strip().casefold() not in UNKNOWN


def iso_date(v):
    if not isinstance(v, str):
        return None
    v = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", v.strip())
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(v[:10] if fmt == "%Y-%m-%d" else v, fmt).date()
        except ValueError:
            pass
    return None


def infer_contracts(d):
    classification = d.get("classification", {})
    explicit = classification.get("contract_types")
    if isinstance(explicit, list) and explicit:
        return list(dict.fromkeys(t for t in explicit if t in CONTRACTS))[:2]
    text = " ".join(
        str(value(d, *path) or "")
        for path in [
            ("contract_and_compensation", "contract_type"),
            ("contract_and_compensation", "duration"),
            ("identity", "opportunity_type"),
            ("identity", "description"),
        ]
    ).casefold()
    duration = str(value(d, "contract_and_compensation", "duration") or "").casefold()
    start, end = iso_date(value(d, "dates", "contract_start")), iso_date(
        value(d, "dates", "contract_end")
    )
    days = (end - start).days + 1 if start and end and end >= start else None
    months = re.search(r"(\d+(?:\.\d+)?)\s*months?", duration)
    weeks = re.search(r"(\d+)\s*weeks?", duration)
    daily = re.search(r"(\d+)\s*days?", duration)
    long_term = (
        bool(re.search(r"\b(permanent|indefinite|open-ended)\b", text))
        or bool(months and float(months[1]) >= 6)
        or bool(re.search(r"\b(?:one|1|two|2)\s*(?:year|years)\b", duration))
    )
    if start and end:
        end = end + timedelta(days=1)
        threshold = (start.year * 12 + start.month - 1) + 6
        long_term |= (
            (end.year * 12 + end.month - 1) > threshold
            or (end.year * 12 + end.month - 1) == threshold
            and end.day >= start.day
        )
    season = bool(
        re.search(
            r"\b(?:season|seasonal|summer programme|christmas production|winter programme)\b",
            text,
        )
    )
    if classification.get("track") == "agency" or re.search(
        r"\b(?:representation|join our (?:agency|roster)|open our books|talent roster)\b",
        text,
    ):
        return ["agency"]
    if classification.get("track") == "apprenticeship" or re.search(
        r"\b(?:apprentice(?:ship)?|trainee(?:ship)?|internship)\b", text
    ):
        return ["apprenticeship"] + (
            ["season"] if season else ["long_term"] if long_term else []
        )
    if season:
        return ["season"] + (["long_term"] if long_term else [])
    if long_term:
        return ["long_term"]
    if days is None:
        days = (
            int(daily[1])
            if daily
            else (
                int(weeks[1]) * 7
                if weeks
                else round(float(months[1]) * 30) if months else None
            )
        )
    if days is not None:
        return ["short_production" if 1 <= days <= 7 else "project"] if days > 0 else []
    if re.search(
        r"\b(?:one.day|single.day|one performance|one-off performance)\b", text
    ):
        return ["short_production"]
    if re.search(r"\b(?:project-based|project contract|specific production)\b", text):
        return ["project"]
    return []


def decorate(document, assessment=None, institutions=None):
    d = copy.deepcopy(document)
    c = d.setdefault("classification", {})
    c["contract_types"] = infer_contracts(d)
    c.setdefault("payment_status", "not_specified")
    pay = str(value(d, "contract_and_compensation", "compensation") or "")
    if c["payment_status"] == "not_specified" and known(pay):
        if re.search(r"\bunpaid\b|\bno (?:pay|salary|remuneration)\b", pay, re.I):
            c["payment_status"] = "unpaid"
        elif re.search(r"[€£$]\s*\d|\d\s*(?:EUR|GBP|USD)|\bpaid\b", pay, re.I):
            c["payment_status"] = "paid"
    if c.get("call_type") not in {"open", "private"}:
        c["call_type"] = "unknown"
    if c["call_type"] == "unknown":
        text = " ".join(
            str(value(d, *p) or "")
            for p in [("identity", "description"), ("application", "method")]
        )
        if re.search(
            r"invitation only|by invitation|pre.?selection|selected applicants|invited to audition",
            text,
            re.I,
        ):
            c["call_type"] = "private"
        elif re.search(r"open (?:call|audition)|walk.?in", text, re.I):
            c["call_type"] = "open"
    workflow = d.setdefault("stageviva_workflow", {})
    workflow["version"] = VERSION
    workflow.setdefault("completion", "missing_info")
    if assessment is None and d.get("private_scoring_facts"):
        from evidence_scoring import assess_opportunity

        assessment = assess_opportunity(d["private_scoring_facts"], institutions or [])
    if assessment is not None:
        workflow["styles"] = copy.deepcopy(assessment.get("styles", []))
        workflow["equal_primary_disciplines"] = bool(
            assessment.get("facts", d.get("private_scoring_facts", {})).get(
                "equal_primary_disciplines"
            )
        )
    return d


def essentials(d):
    from career_dna import discipline
    from matching_policy import priority
    from opportunity_quality import (
        normalize_application_url,
        safe_application_url,
        safe_official_website,
        valid_application_email,
    )

    c = d.get("classification", {})
    title = value(d, "identity", "title")
    dates = [
        value(d, "dates", "application_deadline"),
        *(value(d, "dates", "audition_dates") or []),
    ]
    urls = [
        value(d, "application", "form_url"),
        value(d, "application", "application_url"),
        value(d, "source", "official_url"),
    ]
    url = any(
        (
            safe_application_url(normalize_application_url(u))
            or safe_official_website(normalize_application_url(u))
        )
        for u in urls
        if isinstance(u, str)
    )
    primary = [
        r
        for r in d.get("stageviva_workflow", {}).get("styles", [])
        if priority(r) == "primary" and discipline(r.get("style"))
    ]
    checks = [
        ("title", "Title", known(title)),
        (
            "contract",
            "Type of contract",
            bool(c.get("contract_types"))
            and all(t in CONTRACTS for t in c.get("contract_types", [])),
        ),
        ("date", "Audition date or deadline", any(iso_date(v) for v in dates)),
        (
            "application",
            "Website, form or email",
            bool(
                url
                or valid_application_email(str(value(d, "application", "email") or ""))
            ),
        ),
        (
            "primary_level",
            "Scored primary discipline",
            any(
                type(r.get("score")) is int and 1 <= r["score"] <= 100 for r in primary
            ),
        ),
    ]
    return [
        {"code": code, "label": label, "complete": bool(done)}
        for code, label, done in checks
    ]


def invalid_reason(d):
    from opportunity_lifecycle import is_current_opportunity
    from opportunity_policy import (
        is_non_performer_opportunity,
        is_school_or_training_opportunity,
    )

    if (
        d.get("stageviva_review", {}).get("decision")
        == "INVALID_NON_DANCER_OPPORTUNITY"
    ):
        return "Not a performing opportunity"
    if d.get("stageviva_admin", {}).get("deleted"):
        return "Removed from catalogue"
    if is_non_performer_opportunity(d):
        return "Not a performing opportunity"
    if is_school_or_training_opportunity(d) and "apprenticeship" not in d.get(
        "classification", {}
    ).get("contract_types", []):
        return "Training course, not a performing role"
    if not is_current_opportunity(d):
        return "Expired or cancelled"
    return None


def workspace_record(item, assessment=None):
    d = decorate(item["opportunity"], assessment)
    checks = essentials(d)
    invalid = invalid_reason(d)
    live = bool(item.get("visible")) and not invalid
    completion = d["stageviva_workflow"].get("completion", "missing_info")
    bucket = (
        ("complete" if completion == "complete" else "missing_info")
        if live
        else "not_valid" if invalid else "missing_essentials" if any(not r["complete"] for r in checks) else "ready_to_publish"
    )
    return {
        "bucket": bucket,
        "live": live,
        "essentials": checks,
        "missing_essentials": [r["label"] for r in checks if not r["complete"]],
        "invalid_reason": invalid,
        "completion": completion,
        "version": VERSION,
        "revision": hashlib.sha256(
            json.dumps(item["opportunity"], sort_keys=True).encode()
        ).hexdigest(),
        "opportunity": d,
    }
