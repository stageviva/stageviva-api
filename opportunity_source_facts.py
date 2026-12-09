"""Recover explicit labelled facts from retained evidence without paid analysis.

This is a narrow completeness backstop, not a substitute for extraction. It
never estimates technique from employer reputation or invents a missing year.
"""

import copy
import re
from datetime import datetime

from dateutil import parser

from opportunity_quality import value_at
from applicant_eligibility import us_restriction

MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE = rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTH}\s*,?\s*20\d{{2}}|{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\s*,?\s*20\d{{2}})"
DEADLINE = re.compile(rf"\b(?:application\s+deadline|deadline|apply\s+(?:by|before)|applications?\s+(?:close|closing))\b[^\w\d]{{0,30}}(?P<date>{DATE})", re.I)
CONTRACT_RANGE = re.compile(rf"\b(?:contracts?(?:\s+(?:dates|period|duration))?|employment(?:\s+period)?|full[- ]time\s+contracts?)\s*:?\s*[^\w\d]{{0,20}}(?:[A-Za-z]\s+)?(?P<start>{DATE})\s*(?:–|—|-|to|until|through)\s*(?P<end>{DATE})", re.I)
LEVELS = {"excellent": "high", "advanced": "high", "strong": "high", "exceptional": "very_high", "outstanding": "very_high", "intermediate": "medium", "basic": "low"}
DISCIPLINES = {"classical": "classical_ballet", "classical ballet": "classical_ballet", "ballet": "classical_ballet", "contemporary": "contemporary", "jazz": "jazz", "improvisation": "improvisation", "tap": "tap", "partnering": "partnering", "acrobatics": "acrobatics"}
NAMES = r"(?:classical(?:\s+ballet)?|ballet|contemporary|jazz|improvisation|tap|partnering|acrobatics)\b"
GROUP = rf"{NAMES}(?:\s*(?:and|/|&|,)\s*{NAMES})*"
TECHNIQUE = re.compile(rf"\b(?P<level>{'|'.join(LEVELS)})\s+(?:(?:foundation|background|base)\s+in\s+(?:both\s+)?)?(?:(?:technique|skills?)\s*\(\s*(?P<bracket>{GROUP})\s*\)|(?P<plain>{GROUP})(?:\s+(?:techniques?|skills?))?)", re.I)


def known(value):
    return str(value or "").strip().casefold() not in {"", "unknown", "not specified", "n/a"}


# Deliberately conservative: cities such as London, Birmingham and Paris have
# common namesakes. Do not turn a guessed country into a visa requirement.
_CITY_COUNTRIES = {
    "prague": "Czech Republic", "praha": "Czech Republic",
    "rotterdam": "Netherlands", "amsterdam": "Netherlands",
    "svendborg": "Denmark", "copenhagen": "Denmark", "københavn": "Denmark",
    "helsinki": "Finland", "reykjavik": "Iceland", "reykjavík": "Iceland",
    "budapest": "Hungary", "bratislava": "Slovakia", "ljubljana": "Slovenia",
    "zagreb": "Croatia", "vilnius": "Lithuania", "tallinn": "Estonia",
    "warsaw": "Poland", "warszawa": "Poland", "wrocław": "Poland",
    "gothenburg": "Sweden", "göteborg": "Sweden", "antwerp": "Belgium",
    "barcelona": "Spain", "lisbon": "Portugal", "lisboa": "Portugal",
}


def complete_location(opportunity: dict) -> dict:
    city = value_at(opportunity, "location", "city")
    if known(value_at(opportunity, "location", "country")):
        return opportunity
    country = _CITY_COUNTRIES.get(" ".join(str(city or "").split()).casefold())
    if not country:
        return opportunity
    result = copy.deepcopy(opportunity)
    result.setdefault("location", {})["country"] = {
        "value": country, "confidence": "medium", "evidence": [],
        "assessment_basis": "geographic_inference_from_city",
    }
    return result


def complete_source_facts(opportunity: dict, text: str | None = None) -> dict:
    """Return a copy; persisted records and editorial changes are never rewritten."""
    opportunity = complete_location(opportunity)
    if text is None:
        sources = opportunity.get("stageviva_review", {}).get("sources", [])
        text = "\n\n".join(str(source.get("text", "")) for source in sources if isinstance(source, dict))
    if not text:
        return opportunity
    result = copy.deepcopy(opportunity)
    review = result.setdefault("stageviva_review", {})
    conflicts = list(review.get("conflicts") or [])
    dates = {}
    for match in DEADLINE.finditer(text):
        try:
            parsed = parser.parse(match["date"], default=datetime(2001, 1, 1)).date()
        except (ValueError, OverflowError):
            continue
        dates[parsed.isoformat()] = match.group()
    current = value_at(result, "dates", "application_deadline")
    if not known(current) and len(dates) == 1:
        value, quote = next(iter(dates.items()))
        result.setdefault("dates", {})["application_deadline"] = {"value": value, "evidence": [quote], "confidence": "high"}
    if len(dates) > 1:
        conflicts.append("Retained sources state different application deadlines.")
    flat = " ".join(text.split())
    # Recover explicit restrictions retained in older screenshot imports too.
    # Do not overwrite an administrator's existing requirement.
    if not known(value_at(result, "requirements", "work_rights_or_visa")):
        restricted = [sentence.strip() for sentence in re.split(r"[\n;!?]|(?<=[a-z])\.\s+", text)
                      if us_restriction(sentence)]
        if restricted:
            result.setdefault("requirements", {})["work_rights_or_visa"] = {
                "value": "; ".join(restricted), "evidence": restricted, "confidence": "high",
            }
    ranges = {}
    for match in CONTRACT_RANGE.finditer(flat):
        try:
            start, end = (parser.parse(match[key], default=datetime(2001, 1, 1)).date().isoformat() for key in ("start", "end"))
        except (ValueError, OverflowError):
            continue
        if start <= end:
            ranges[(start, end)] = match.group()
    if len(ranges) == 1:
        (start, end), quote = next(iter(ranges.items()))
        for key, value in (("contract_start", start), ("contract_end", end)):
            if not known(value_at(result, "dates", key)):
                result.setdefault("dates", {})[key] = {"value": value, "confidence": "high", "evidence": [quote]}
    elif len(ranges) > 1:
        conflicts.append("Retained sources state different contract periods.")
    for phrase in re.finditer(r"\b(?:(?:strong|distinctive|individual)\s+(?:creative|artistic)\s+(?:signature|voice)|(?:refined|strong|mature)\s+artistry|improvisational\s+(?:playfulness|skills?|ability))\b", flat, re.I):
        prefix = flat[max(0, phrase.start() - 160):phrase.start()]
        if not re.search(r"\b(requirements?|require[ds]?|seeking|must|with)\b", prefix, re.I):
            continue
        criteria = result.setdefault("requirements", {}).setdefault("experience", {}).setdefault("criteria", [])
        quote = phrase.group()
        if not any(quote.casefold() in str(item.get("value", "")).casefold() for item in criteria if isinstance(item, dict)):
            criteria.append({"value": quote[0].upper() + quote[1:], "evidence": [quote], "confidence": "high"})
    enrollment = re.search(rf"\b(?:still|must\s+(?:be|remain))\s+enroll?ed\b.{{0,100}}?\bgraduating\s+in\s+{MONTH}\s+20\d{{2}}", flat, re.I)
    if enrollment:
        criteria = result.setdefault("requirements", {}).setdefault("experience", {}).setdefault("criteria", [])
        quote = enrollment.group()
        if not any(quote.casefold() in str(item.get("value", "")).casefold() for item in criteria if isinstance(item, dict)):
            criteria.append({"value": quote[0].upper() + quote[1:], "evidence": [quote], "confidence": "high"})
    for match in TECHNIQUE.finditer(flat):
        prefix = flat[max(0, match.start() - 140):match.start()]
        suffix = flat[match.end():match.end() + 50]
        if not re.search(r"\b(requirements?|require[ds]?|seeking|must|with|looking for)\b", prefix, re.I):
            continue
        if re.search(r"\b(not required|not necessary|do not require|preferred|desirable|optional)\b", prefix[-65:] + " " + suffix[:25], re.I):
            continue
        # Do not turn alternatives into two mandatory disciplines.
        if re.match(rf"\s+or\s+{NAMES}", suffix, re.I):
            continue
        requirements = result.setdefault("requirements", {}).setdefault("discipline_requirements", {})
        for name in re.finditer(NAMES, match["bracket"] or match["plain"], re.I):
            discipline = DISCIPLINES[name.group().lower()]
            if not known(requirements.get(discipline, {}).get("required_level")):
                requirements[discipline] = {"required_level": LEVELS[match["level"].lower()], "evidence": [match.group()], "confidence": "high", "assessment_basis": "explicit"}
            styles = result["requirements"].setdefault("styles", {"value": [], "evidence": [], "confidence": "unknown"})
            if isinstance(styles, dict):
                values = styles.get("value") if isinstance(styles.get("value"), list) else []
                if not any(DISCIPLINES.get(str(value).casefold()) == discipline for value in values):
                    labels = {"classical_ballet": "Classical ballet"}
                    styles["value"] = [*values, labels.get(discipline, discipline.capitalize())]
                    styles["evidence"] = list(dict.fromkeys([*(styles.get("evidence") or []), match.group()]))
                    styles["confidence"] = "high"
    if conflicts:
        review["conflicts"] = list(dict.fromkeys(conflicts))
    return result
