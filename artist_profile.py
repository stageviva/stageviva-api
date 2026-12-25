"""Source-grounded profile cleanup. No provider calls or inferred demographics."""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import date
from typing import Any

from dateutil.parser import parse

GENDERS = {
    "male": "male", "man": "male", "men": "male", "m": "male",
    "female": "female", "woman": "female", "women": "female", "f": "female",
    "non_binary": "non_binary", "non-binary": "non_binary", "nonbinary": "non_binary",
    "non binary": "non_binary", "prefer not to say": "unknown", "unknown": "unknown",
}


def normalise_gender(value: Any) -> str:
    return GENDERS.get(str(value or "").strip().lower(), "unknown")


def birth_date(value: Any, today: date | None = None) -> date | None:
    raw = str(value or "").strip()
    if not re.fullmatch(r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{1,2}\s+[A-Za-z]+\s+\d{4}|[A-Za-z]+\s+\d{1,2},?\s+\d{4})", raw):
        return None
    try:
        born = parse(raw, dayfirst=not bool(re.match(r"\d{4}-", raw)), fuzzy=False).date()
    except (ValueError, OverflowError, TypeError):
        return None
    current = today or date.today()
    return born if born <= current and current.year - born.year <= 110 else None


def age_from_birth(value: Any, today: date | None = None) -> str | None:
    current = today or date.today()
    born = birth_date(value, current)
    return str(current.year - born.year - ((current.month, current.day) < (born.month, born.day))) if born else None


def known_age(value: Any) -> bool:
    return bool(re.fullmatch(r"(?:[1-9]\d?|10\d|110)(?:\s*(?:years? old|years?))?", str(value or "").strip(), re.I))


def normalise_rights(values: Any) -> list[str]:
    if not isinstance(values, list):
        values = [values] if isinstance(values, str) else []
    result = []
    clauses = [part.strip() for value in values for part in re.split(r";|,\s*(?=(?:no|not|without|need)\b)|\bbut\b", str(value or ""), flags=re.I)]
    for value in clauses:
        text = str(value or "").strip()
        # Negative or conditional statements are evidence, never a grant.
        negative = re.search(r"\b(no|not|without|needs?|requires?|sponsor(?:ship|ed)?|subject to|apply for)\b", text, re.I)
        if negative:
            continue
        regions = [label for label, pattern in [("United Kingdom", r"\b(united kingdom|uk|great britain)\b"), ("European Union", r"\b(european union|eu)\b"), ("United States", r"\b(united states|usa|us)\b")] if re.search(pattern, text, re.I)]
        if regions:
            result.extend(region for region in regions if region not in result)
            continue
        if text and text.lower() not in {"unknown", "not specified", "n/a"} and text not in result:
            result.append(text)
    return result


def experience_id(entry: dict[str, Any]) -> str:
    fields = [entry.get(key, "") for key in ("organisation", "role", "start_date", "end_date", "location", "evidence")]
    return hashlib.sha256("|".join(str(v).strip().lower() for v in fields).encode()).hexdigest()[:16]


def performer_skill_edits(existing: Any, submitted: Any, name_field: str) -> list[dict[str, Any]]:
    """Edit style/skill membership without accepting performer-assigned assessments."""
    def key(value: Any) -> str:
        return re.sub(r"[\W_]+", " ", str(value or "").lower()).strip()
    prior = {key(row.get(name_field)): row for row in (existing or []) if isinstance(row, dict)}
    result, seen = [], set()
    for row in submitted if isinstance(submitted, list) else []:
        if not isinstance(row, dict):
            continue
        name = str(row.get(name_field) or "").strip()[:120]
        identifier = key(name)
        if not identifier or identifier in seen:
            continue
        seen.add(identifier)
        if identifier in prior:
            result.append(copy.deepcopy(prior[identifier]))
        else:
            result.append({name_field: name, "level": "unknown", "evidence": [], "confidence": "unknown"})
    return result


def _experience_bucket(entry: dict[str, Any], bucket: str, schools: list[str], no_professional: bool) -> str:
    if entry.get("classification_confirmed") in {"professional", "student"}:
        return str(entry["classification_confirmed"])
    text = " ".join(str(entry.get(key) or "") for key in ("organisation", "role", "experience_type", "evidence")).lower()
    student = re.search(r"\b(student|educational|school production|college production|assessed|graduation show|university production)\b", text)
    explicit_job = re.search(r"\b(professional (?:company |dance )?(?:contract|employment|dancer)|paid (?:company |dance )?contract|employed|guest (?:teacher|artist)|freelance contract)\b", text)
    if explicit_job and re.search(r"\b(?:no|not|without)\s+(?:a\s+)?$", text[:explicit_job.start()]):
        explicit_job = None
    if student and not explicit_job:
        return "student"
    if explicit_job:
        return "professional"
    organisation = str(entry.get("organisation") or "").strip().lower()
    school = organisation and (any(organisation == name for name in schools) or re.search(r"\b(school|college|university|academy|conservatoire|conservatory)\b", organisation))
    if school and not re.search(r"\b(teacher|lecturer|choreographer|director)\b", str(entry.get("role", "")), re.I):
        return "student"
    if no_professional and bucket == "professional":
        return "student" if student or school else "unclassified"
    return bucket


def normalise_profile(artist: dict[str, Any], cv_text: str | None = None, today: date | None = None) -> dict[str, Any]:
    result = copy.deepcopy(artist)
    for section in ("identity", "eligibility", "career"):
        if not isinstance(result.get(section), dict):
            result[section] = {}
    if not isinstance(result.get("training"), list):
        result["training"] = []
    if not isinstance(result.get("preferences"), dict):
        result["preferences"] = {}
    preferences = result["preferences"]
    if not any(str(value).strip().lower() not in {"", "unknown", "not specified", "n/a"} for value in (preferences.get("contract_preferences") or [])):
        target_roles = preferences.get("target_roles") or []
        preferences["contract_preferences"] = [role for role in target_roles if isinstance(role, str) and re.search(r"\b(apprentice\w*|trainee\w*|internship\w*|contract\w*|freelance|cruise|commercial|screen work)\b", role, re.I)]
    identity = result.setdefault("identity", {})
    identity["gender"] = normalise_gender(identity.get("gender"))
    from profile_setup import nationalities
    if "nationalities" in identity:
        identity["nationalities"] = nationalities(identity)
        identity["nationality"] = ", ".join(identity["nationalities"])
    if cv_text is not None:
        # Read labelled source facts after AI extraction, rather than trusting an inferred age.
        match = re.search(r"\b(?:date\s+of\s+birth|birth\s*date|d\.?o\.?b\.?|born)\s*[:\-]?\s*([^\n|;]+)", cv_text, re.I)
        born = None
        if match:
            candidate = re.split(r"\s{2,}|\b(?:gender|nationality|height|email)\b", match.group(1), flags=re.I)[0].strip()
            token = re.match(r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{1,2}\s+[A-Za-z]+\s+\d{4}|[A-Za-z]+\s+\d{1,2},?\s+\d{4})", candidate)
            if token:
                candidate = token.group(0)
            born = birth_date(candidate, today)
        if born:
            identity["date_of_birth"] = born.isoformat()
            identity["age"] = age_from_birth(born.isoformat(), today)
        else:
            explicit_age = re.search(r"\bage\s*[:\-]?\s*(\d{1,3})\b|\b(\d{1,3})\s*(?:years? old|years? of age)\b", cv_text, re.I)
            if explicit_age and known_age(explicit_age.group(1) or explicit_age.group(2)):
                identity["age"] = explicit_age.group(1) or explicit_age.group(2)
            elif not birth_date(identity.get("date_of_birth"), today):
                identity["age"] = "unknown"
        gender = re.search(r"\b(?:gender(?:\s*/\s*height)?|sex)\s*[:\-]?\s*(female|male|non[-_ ]binary|prefer not to say)\b", cv_text, re.I)
        if gender:
            identity["gender"] = normalise_gender(gender.group(1))
    calculated = age_from_birth(identity.get("date_of_birth"), today)
    if calculated is not None:
        identity["age"] = calculated
    elif identity.get("date_of_birth"):
        identity["date_of_birth"] = "unknown"
    eligibility = result.setdefault("eligibility", {})
    raw_rights = eligibility.get("work_rights", [])
    notes = [str(value) for value in (raw_rights if isinstance(raw_rights, list) else [raw_rights]) if re.search(r"\b(no|not|without|needs?|requires?|sponsor(?:ship|ed)?|subject to)\b", str(value), re.I)]
    if notes:
        existing_notes = eligibility.get("work_rights_notes") or []
        if not isinstance(existing_notes, list):
            existing_notes = [str(existing_notes)]
        eligibility["work_rights_notes"] = list(dict.fromkeys([*existing_notes, *notes]))
    eligibility["work_rights"] = normalise_rights(eligibility.get("work_rights", []))
    career = result.setdefault("career", {})
    schools = [str(item.get("institution") or "").strip().lower() for item in result.get("training", []) if isinstance(item, dict)]
    no_professional = bool(cv_text and re.search(r"\bno (?:paid )?professional (?:dance )?(?:experience|employment|contracts)\b", cv_text, re.I))
    buckets: dict[str, list[dict[str, Any]]] = {"professional": [], "student": [], "unclassified": []}
    seen = set()
    for bucket, field in [("professional", "professional_experience"), ("student", "student_performances"), ("unclassified", "unclassified_performances")]:
        for entry in (career.get(field) or []):
            if not isinstance(entry, dict):
                continue
            identifier = experience_id(entry)
            if identifier in seen:
                continue
            seen.add(identifier)
            target = _experience_bucket(entry, bucket, schools, no_professional)
            buckets[target].append(entry)
    career["professional_experience"] = buckets["professional"]
    career["student_performances"] = buckets["student"]
    career["unclassified_performances"] = buckets["unclassified"]
    if buckets["student"] and not buckets["professional"] and not buckets["unclassified"]:
        career["current_stage"] = "student"
        if str(career.get("current_company", "")).lower() in schools:
            career["current_company"] = "unknown"
    for training in result.get("training", []):
        if not isinstance(training, dict):
            continue
        qualification = str(training.get("qualification") or "")
        if re.search(r"\b(expected|graduat(?:ion|ing)|enrolled)\b", qualification, re.I):
            award = re.search(r"\b(?:BA|BFA|BSc|MA|MFA|Diploma)(?:\s*\(Hons\))?(?!\w)", str(training.get("programme", "")), re.I)
            training["qualification"] = award.group(0) if award else "unknown"
            training["status"] = "currently enrolled"
    return result
