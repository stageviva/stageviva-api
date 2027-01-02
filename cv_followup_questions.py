"""Missing-only CV follow-ups. No catalogue scan, network or model call."""
import copy
import math
import re

from profile_setup import STYLE_NAMES, nationalities, language_names, limit_questions, values
from profile_fact_rules import cv_style_evidence, role_styles, credit_label
from evidence_scoring import profile_fact_questions, event_token
from career_dna import discipline

SPECIALITIES = ["Pointe", "Partnering", "Improvisation", "Heels", "Hip hop", "Breaking", "House", "Popping", "Singing harmony", "Aerial work", "Stage combat"]


def height_cm(raw):
    if isinstance(raw, dict):
        raw = raw.get("value")
    text = str(raw or "").strip().lower()
    text = re.sub(r"^height\s*[:=]?\s*", "", text)
    text = text.replace("’", "'").replace("′", "'").replace("”", '"').replace("″", '"')
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(cm|m)?", text)
    if match:
        amount = float(match[1]) * (100 if match[2] == "m" else 1)
        return amount if 50 <= amount <= 250 else None
    match = re.fullmatch(r"(\d)\s*(?:ft|feet|')\s*(\d{1,2}(?:\.\d+)?)?\s*(?:in|inches|\")?", text)
    if match and float(match[2] or 0) < 12:
        amount = (int(match[1]) * 12 + float(match[2] or 0)) * 2.54
        return round(amount, 1) if 50 <= amount <= 250 else None
    return None


def known_specialities(dna, facts):
    names = [row.get("name", "") for row in facts.get("abilities", []) if row.get("present") is True and row.get("evidence")]
    names += values(dna.get("confirmed_specialities", []))
    disciplines = {name.casefold() for name in STYLE_NAMES} | set(STYLE_NAMES.values())
    return list(dict.fromkeys(name.strip() for name in names if isinstance(name, str) and name.strip() and name.casefold() not in disciplines))


def questions(dna, assessment):
    facts = assessment.get("facts", {})
    # Vocational uncertainty takes precedence over optional short courses.
    ordered = copy.deepcopy(facts)
    ordered["events"] = sorted(ordered.get("events", []), key=lambda row: row.get("kind") not in {"vocational", "trainee"})
    events = {event_token(row): row for row in ordered["events"]}
    result = []
    for question in profile_fact_questions(ordered):
        field = question["id"].rsplit(":", 1)[-1]
        event = events.get(question["id"].split(":")[1], {})
        if field == "paid" and event.get("kind") in {"professional", "soloist", "principal"}:
            continue  # Professional work need not disclose pay to count as work.
        if event.get("self_reported") or (field in {"training_stage", "institution", "programme"} and event.get("kind") not in {"vocational", "trainee"}):
            continue
        if field == "training_stage":
            question = {**question, "question": f"Have you graduated from {credit_label(event)}?",
                        "options": ["Graduated", "Still studying — initial stage", "Still studying — advanced stage", "Left before completing", "Prefer not to say"]}
        result.append(question)
    identity, physical = dna.get("identity", {}), dna.get("physical", {})
    missing = lambda v: str(v or "").strip().casefold() in {"", "unknown", "not specified", "n/a", "none"}
    if missing(identity.get("location")):
        result.append({"id": "current_location", "question": "Where are you currently based?", "type": "location"})
    if height_cm(physical.get("height")) is None:
        result.append({"id": "height", "question": "How tall are you?", "type": "height"})
    if not nationalities(identity):
        result.append({"id": "nationality", "question": "Which nationalities do you hold?", "type": "country_select"})
    if not language_names(dna):
        result.append({"id": "languages", "question": "Which languages do you speak?", "type": "language_select"})
    duration = assessment.get("experience", {})
    reported = dna.get("professional_experience_years_confirmed")
    unclear_experience = (duration.get("incomplete") or not duration.get("has_period"))
    if unclear_experience and facts.get("no_professional_experience") is not True and not (type(reported) in {int, float} and math.isfinite(reported)):
        result.append({"id": "professional_experience", "question": "How many years of professional performing experience do you have?", "type": "experience"})
    known = set(cv_style_evidence(facts))
    known.update(discipline(row.get("discipline")) for row in dna.get("disciplines", []) if isinstance(row, dict))
    known.update(row.get("style") for row in assessment.get("styles", []) if row.get("score") is not None)
    known.update(style for event in facts.get("events", []) for style in role_styles(event))
    if not dna.get("disciplines_reviewed") and set(STYLE_NAMES.values()) - known:
        result.append({"id": "all_disciplines", "question": "Which styles do you feel comfortable performing in?", "type": "multi_select",
                       "options": list(STYLE_NAMES), "selected_options": [name for name, style in STYLE_NAMES.items() if style in known], "preserve_selected": True})
    if not dna.get("specialities_reviewed"):
        selected = known_specialities(dna, facts)
        result.append({"id": "specialities", "question": "Do you have any additional techniques or specialities?", "type": "speciality_select",
                       "options": list(dict.fromkeys([*selected, *SPECIALITIES])), "selected_options": selected})
    deferred = set(dna.get("profile_question_deferred", []))
    return limit_questions([row for row in result if row["id"] not in deferred], dna)
