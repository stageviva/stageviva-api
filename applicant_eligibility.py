"""Conservative gates for explicit US-only applicant requirements.

Work permission, citizenship and residence are distinct. Unknown information
does not prove ineligibility, but cannot unlock a restricted recommendation.
No provider requests or inference from a performer's name or appearance.
"""
import re

US = r"(?:US|USA|U\.S\.(?:A\.)?|United States(?: of America)?)"


def _value(value):
    if isinstance(value, dict):
        value = value.get("value", "")
    if isinstance(value, list):
        return " ; ".join(str(part) for part in value)
    return str(value or "")


def us_restriction(text):
    """Recognise affirmative mandatory wording, never an inferred US location."""
    text = " ".join(str(text or "").split())
    if re.search(rf"\b(?:not|no longer)\s+(?:(?:limited|restricted)\s+to\s+)?{US}\s+(?:applicants?|citizens?|residents?)\s+only\b", text, re.I):
        return None
    if re.search(rf"\b{US}\s+citizens?\s+only\b|\bonly\s+{US}\s+citizens?\b|\bmust\s+be\s+(?:an?\s+)?{US}\s+citizen\b", text, re.I):
        return "citizenship"
    if re.search(rf"\b{US}\s+residents?\s+only\b|\bonly\s+{US}\s+residents?\b|\b{US}[- ]based\s+(?:applicants?|dancers?|performers?)\s+only\b|\bmust\s+(?:be\s+)?(?:reside|live|be based)\s+in\s+(?:the\s+)?{US}\b", text, re.I):
        return "residence"
    if re.search(rf"\bmust\s+(?:already\s+)?(?:have\s+(?:the\s+)?(?:right|authorization|permission)\s+to\s+work|be\s+(?:authorized|authorised|eligible)\s+to\s+work)\s+in\s+(?:the\s+)?{US}\b", text, re.I):
        return "work_rights"
    if re.search(rf"\b{US}\s+(?:applicants?|applications?|candidates?|performers?|dancers?)\s+only\b|\bonly\s+(?:accepting\s+)?(?:applicants?|applications?|candidates?)\s+from\s+(?:the\s+)?{US}\b", text, re.I):
        return "applicants"
    return None


def _us(text):
    return bool(re.search(rf"\b{US}(?=$|[\s,;/)])", text, re.I))


def apply_us_applicant_guard(artist, opportunity, result):
    result.pop("applicant_access", None)
    requirements = opportunity.get("requirements", {})
    texts = [_value(requirements.get("work_rights_or_visa")),
             _value(requirements.get("physical", {}).get("other_requirements")),
             _value(opportunity.get("identity", {}).get("description"))]
    texts += [_value(item) for item in requirements.get("experience", {}).get("criteria", [])]
    restrictions = {kind for text in texts if (kind := us_restriction(text))}
    if not restrictions:
        return result
    identity = artist.get("identity", {})
    nationality = _value(identity.get("nationality"))
    citizen = (_us(nationality) or bool(re.fullmatch(r"American", nationality.strip(), re.I))) and not re.search(r"\b(?:not|no|without)\b", nationality, re.I)
    residence = _us(_value(identity.get("location")))
    rights_text = _value(artist.get("eligibility", {}).get("work_rights"))
    rights = _us(rights_text) and not re.search(r"\b(?:no|not|without|need|require)\b", rights_text, re.I)
    confirmed = {"citizenship": citizen, "residence": residence,
                 "work_rights": citizen or rights, "applicants": citizen or residence or rights}
    if all(confirmed[kind] for kind in restrictions):
        result["applicant_access"] = "confirmed"
        return result
    result["applicant_access"] = "unconfirmed"
    result.setdefault("eligibility", {})["status"] = "possible_issue"
    result["eligibility"]["work_rights"] = {"status": "possible_issue", "evidence": texts}
    return result
