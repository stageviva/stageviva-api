"""Private, evidence-grounded 1–100 estimates. Shadow mode never changes live ranking."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from typing import Any

VERSION = "style-100-v1"
FIELD = "numeric_style_assessment"
ENABLED = os.getenv("STAGEVIVA_NUMERIC_STYLE_ASSESSMENTS_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
ROW_PROPERTIES = {
    "style": {"type": "string"},
    "score": {"type": ["integer", "null"], "minimum": 1, "maximum": 100},
    "confidence": {"type": "string", "enum": ["limited", "moderate", "strong", "unknown"]},
    "importance": {"type": "string", "enum": ["essential", "preferred", "not_applicable", "unknown"]},
    "reason": {"type": "string"},
    "evidence": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
}
ASSESSMENT_SCHEMA = {"type": "array", "maxItems": 10, "items": {
    "type": "object", "properties": ROW_PROPERTIES, "required": list(ROW_PROPERTIES), "additionalProperties": False,
}}
# Kept only for reading historical estimates and admin corrections. New model
# responses extract facts; they never assign numerical ability scores.
ASSESSMENT_FIELDS = {}
INSTRUCTIONS = """
PRIVATE NUMERIC STYLE ASSESSMENT (shadow mode, separate from existing low/medium/high fields):
Return numeric_style_assessment with an individual integer from 1 through 100
for every relevant dance/performance style, or null when evidence is insufficient.
Use all integers, not four bands or a conversion from existing level labels.
Estimate technical/artistic ability for a dancer and the ability needed to be
competitive for this specific audition role for an opportunity, on the SAME scale.
Reference anchors only:30 basic developing technique,50 solid technique with
developing demanding work,70 strong consistent demanding work,90 exceptional
sustained demanding performance. Any integer between anchors is valid.
A recent graduate with substantial advanced training can be around75 without
professional employment. Assess the individual's training intensity, duration,
recency, summer programmes, actual competition achievements (participation alone
is weak evidence), repertoire and responsibilities. Never grant a score merely
for a school/company name. Do not invent institutional prestige or research.
Keep professional employment history and eligibility separate from technique.
Do not use age, sex/gender, nationality, appearance or wealth to score ability.
Each style needs its OWN evidence; ballet does not imply contemporary proficiency.
For auditions use actual role, techniques, repertoire and official source text;
explicit requirements outrank company-level generalisations. Only include styles
supported by the supplied sources; do not score every style for every company.
For opportunities mark essential vs preferred only when supported; otherwise unknown.
For artists importance=not_applicable. Give brief reasoning (max240 characters)
and1–3 exact short source quotations (max200 characters each), with confidence
limited/moderate/strong. Unsupported score=null, confidence=unknown. Do not browse
or claim that external sources were checked when they were not supplied.
""" if ENABLED else ""


def style_key(value: Any) -> str:
    key = re.sub(r"[^\w]+", "_", str(value or "").casefold()).strip("_")
    return {"ballet": "classical_ballet", "classical": "classical_ballet", "musical_theater": "musical_theatre"}.get(key, key)


def assessment_fingerprint(document: dict, kind: str) -> str:
    keys = ("disciplines", "capabilities", "training", "career", "repertoire", "achievements") if kind == "artist" else ("identity", "requirements")
    content = {key: document.get(key) for key in keys}
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def normalise_assessment(rows: Any, source_text: str | None = None) -> list[dict]:
    if not isinstance(rows, list):
        return []
    source = re.sub(r"\s+", " ", source_text or "").casefold()
    result, seen = [], set()
    for row in rows[:10]:
        if not isinstance(row, dict):
            continue
        key = style_key(row.get("style"))
        if not key or key in seen:
            continue
        seen.add(key)
        score = row.get("score")
        valid = type(score) is int and 1 <= score <= 100
        evidence = [str(item).strip()[:500] for item in row.get("evidence", []) if isinstance(item, str) and item.strip()][:3] if isinstance(row.get("evidence"), list) else []
        if source_text is not None:
            evidence = [quote for quote in evidence if len(quote) >= 8 and re.sub(r"\s+", " ", quote).casefold() in source]
        confidence = row.get("confidence")
        supported = valid and bool(evidence) and bool(str(row.get("reason") or "").strip()) and confidence in {"limited", "moderate", "strong"}
        result.append({"style": key, "score": score if supported else None,
                       "confidence": confidence if supported else "unknown",
                       "importance": row.get("importance") if row.get("importance") in {"essential", "preferred", "not_applicable"} else "unknown",
                       "reason": str(row.get("reason") or "")[:1000], "primary": row.get("primary") if type(row.get("primary")) is bool else None, "evidence": evidence})
    return result


def take_assessment(document: dict, source_text: str) -> dict:
    result = copy.deepcopy(document)
    if FIELD in result:
        result[FIELD] = normalise_assessment(result[FIELD], source_text)
    return result


def shadow_comparison(artist_rows: list[dict], opportunity_rows: list[dict]) -> dict:
    artist = {style_key(row["style"]): row for row in artist_rows}
    comparisons = []
    for requirement in opportunity_rows:
        actual = artist.get(style_key(requirement["style"]), {})
        have, need = actual.get("score"), requirement.get("score")
        gap = have - need if type(have) is int and type(need) is int else None
        comparisons.append({"style": requirement["style"], "artist_score": have, "required_score": need,
                            "difference": gap, "importance": requirement["importance"],
                            "confidence": "unknown" if gap is None else "limited" if "limited" in {actual.get("confidence"), requirement.get("confidence")} else "strong" if actual.get("confidence") == requirement.get("confidence") == "strong" else "moderate",
                            "interpretation": "insufficient_evidence" if gap is None else "meets_estimate" if gap >= 0 else "stretch" if gap >= -10 else "substantial_gap"})
    return {"mode": "shadow", "version": VERSION, "styles": comparisons,
            "note": "Technical comparison only. Experience and eligibility remain separate; live matching is unchanged."}
