"""Evidence and publication rules shared by extraction, review and presentation."""

import re
import unicodedata
from urllib.parse import parse_qsl, urlsplit

from public_source import public_url


VALID = "VALID_DANCER_OPPORTUNITY"
INVALID = "INVALID_NON_DANCER_OPPORTUNITY"
REVIEW = "NEEDS_VERIFICATION"
PATHWAY_LABELS = {
    "direct_form": "Apply Now",
    "official_announcement": "View Official Audition",
    "email": "Apply by Email",
    "relevant_listing": "View Application Instructions",
    "official_website": "Visit official website",
}


def value_at(document: dict, *keys: str):
    for key in keys:
        if not isinstance(document, dict):
            return None
        document = document.get(key)
    return document.get("value") if isinstance(document, dict) else document


def normalize_application_url(value: str) -> str:
    value = str(value or "").strip()
    if re.match(r"^(?:www\.)?[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,63}(?:[/?#]|$)", value) and "://" not in value:
        value = "https://" + value
    return value


def normalize_application_fields(document: dict) -> None:
    for section, key in (("application", "application_url"), ("application", "form_url"), ("source", "official_url")):
        field = document.get(section, {}).get(key)
        if isinstance(field, dict) and isinstance(field.get("value"), str):
            field["value"] = normalize_application_url(field["value"])
        elif isinstance(field, str):
            document[section][key] = normalize_application_url(field)


def safe_application_url(url: str) -> bool:
    if not public_url(url):
        return False
    target = urlsplit(url)
    path = target.path.strip("/").casefold()
    if path in {"", "login", "signin", "sign-in", "register", "contact", "shop"}:
        return False
    if any(key.casefold() in {"aff", "affiliate", "aff_id"} for key, _ in parse_qsl(target.query)):
        return False
    return True


def valid_application_email(address: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", address))


def normalize_ocr_emails(text: str) -> str:
    """Repair spacing at email delimiters only; never guess missing characters."""
    text = unicodedata.normalize("NFKC", text)
    # Formatting-only invisible characters can split a faithfully read address.
    text = re.sub(r"[\u200b\u200c\u200d\ufeff\u00ad]", "", text)
    pattern = r"(?<![A-Za-z0-9._+%-])[A-Za-z0-9._+%-]+\s*@\s*[A-Za-z0-9-]+(?:\s*\.\s*[A-Za-z0-9-]+)*\s*\.\s*[A-Za-z]{2,63}(?![A-Za-z0-9-])"
    def compact(match):
        raw = match.group()
        if re.search(r"\n[ \t]*\r?\n", raw):
            return raw  # Never manufacture an address across paragraphs.
        for boundary in re.finditer(r"\.\s+(?=[A-Z][a-z]{2,}\b)", raw):
            prefix = re.sub(r"\s+", "", raw[:boundary.start()])
            if valid_application_email(prefix):
                return prefix + raw[boundary.start():]
        return re.sub(r"\s+", "", raw)
    return re.sub(pattern, compact, text)


def email_in_source(address: str, text: str) -> bool:
    if not valid_application_email(address):
        return False
    found = re.findall(r"(?<![A-Za-z0-9._+%-])[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}(?![A-Za-z0-9_-]|\.[A-Za-z0-9-])", normalize_ocr_emails(text))
    return address.casefold() in {item.casefold() for item in found}


def unwrap_source_urls(text: str) -> str:
    """Join a URL wrapped at a delimiter, preserving a genuine path hyphen."""
    return re.sub(r"((?:https?://|www\.)[^\s<>\"']*[-/?=&])\r?\n[ \t]*([A-Za-z0-9][A-Za-z0-9._~%/?=&+#-]*)[ \t]*(?=\r?$|\n)", r"\1\2", text, flags=re.M)


def safe_official_website(url: str) -> bool:
    if not public_url(url):
        return False
    target = urlsplit(url)
    host = (target.hostname or "").lower().removeprefix("www.")
    if any(key.casefold() in {"aff", "affiliate", "aff_id"} for key, _ in parse_qsl(target.query)):
        return False
    if target.path.strip("/").casefold() in {"privacy", "privacy-policy", "terms", "terms-and-conditions", "cookies"}:
        return False
    return (host not in {"instagram.com", "facebook.com", "balletplaces.com", "danceeurope.net", "ballee.co", "allcasting.com", "entertainersworldwidejobs.com"}
            and (not target.path.strip("/") or safe_application_url(url)))


def supported_excerpt(excerpt: str, source_text: str) -> bool:
    # Typography and OCR line wrapping can differ without changing the words.
    # Retain punctuation (including negation/numbers); never fuzzy-match claims.
    punctuation = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "−": "-"})
    normalize = lambda value: " ".join(unwrap_source_urls(normalize_ocr_emails(value).translate(punctuation)).casefold().split())
    quote = normalize(excerpt)
    return len(quote) >= 4 and quote in normalize(source_text)


def validate_shape(value, schema: dict) -> bool:
    """Validate the subset used by the strict extraction schema locally."""
    kind = schema["type"]
    if isinstance(kind, list):
        return any(validate_shape(value, {**schema, "type": option}) for option in kind)
    if kind == "null":
        return value is None
    if kind == "object":
        properties = schema["properties"]
        return (isinstance(value, dict) and value.keys() == properties.keys()
                and all(validate_shape(value[key], rule) for key, rule in properties.items()))
    if kind == "array":
        return isinstance(value, list) and all(validate_shape(item, schema["items"]) for item in value)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return type(value) is int and schema.get("minimum", value) <= value <= schema.get("maximum", value)
    return isinstance(value, str) and ("enum" not in schema or value in schema["enum"])


def apply_source_evidence(opportunity: dict, text: str, _path: str = "") -> list[dict]:
    """Clear extracted facts that have no source excerpt. Preserve their field shape."""
    rejected = []
    for key, field in opportunity.items():
        path = f"{_path}.{key}".lstrip(".")
        if isinstance(field, list):
            for item in field:
                if isinstance(item, dict) and "value" in item and "evidence" in item:
                    rejected.extend(apply_source_evidence({"item": item}, text, path))
            continue
        if not isinstance(field, dict):
            continue
        if "evidence" not in field:
            rejected.extend(apply_source_evidence(field, text, path))
            continue
        original_evidence = list(field["evidence"])
        field["evidence"] = [quote for quote in original_evidence if supported_excerpt(quote, text)]
        if field["evidence"]:
            continue
        if original_evidence:
            rejected.append({"field": path, "reason": "unmatched_evidence", "proposed_value": str(field.get("value", field.get("required_level", "")))[:500], "evidence": [str(quote)[:500] for quote in original_evidence[:3]]})
        field["confidence"] = "unknown"
        if "required_level" in field:
            field.update(required_level="unknown", assessment_basis="not_specified")
        elif "value" in field:
            original = field["value"]
            field["value"] = [] if isinstance(original, list) else None if isinstance(original, bool) else "unknown"
    return rejected[:30]


def application_pathway(opportunity: dict) -> dict:
    review = opportunity.get("stageviva_review", {})
    pathway = review.get("pathway", {})
    kind = pathway.get("kind")
    target = pathway.get("target", "")
    if kind == "email" and isinstance(target, str) and valid_application_email(target):
        return pathway
    if kind == "official_website" and isinstance(target, str) and safe_official_website(target):
        return pathway
    if kind in PATHWAY_LABELS and kind not in {"email", "official_website"} and isinstance(target, str) and safe_application_url(target):
        return pathway
    return {}


def review_reason(opportunity: dict) -> str | None:
    """A legacy record has no structured decision and keeps its legacy policy."""
    review = opportunity.get("stageviva_review")
    if not isinstance(review, dict):
        return None
    decision = review.get("decision")
    if decision == INVALID:
        return "non_dancer_opportunity"
    if decision != VALID:
        return "needs_verification"
    if (review.get("ready_for_publication") is False or review.get("blocking_reasons")) and not review.get("editor_confirmed"):
        return "needs_verification"
    if not application_pathway(opportunity):
        return "unverified_application"
    required_identity = ("title", "opportunity_type", "description") if review.get("required_content_version") == "complete-opportunity-v1" else ("title", "organisation")
    if any(str(value_at(opportunity, "identity", key) or "").strip().casefold() in {"", "unknown", "not specified", "n/a"}
           for key in required_identity):
        return "needs_verification"
    return None


def confirm_editorial_review(opportunity: dict) -> None:
    """Record the administrator's explicit confirmation of role and application."""
    pathway = application_from_fields(opportunity)
    review = opportunity.setdefault("stageviva_review", {})
    review.setdefault("original_decision", review.get("decision"))
    review.setdefault("original_pathway", review.get("pathway"))
    review.update(decision=VALID, pathway=pathway, editor_confirmed=True, ready_for_publication=True, blocking_reasons=[])


def application_from_fields(opportunity: dict) -> dict:
    """Use an application email, apply URL, or supplied company website."""
    email = str(value_at(opportunity, "application", "email") or "").strip()
    url = str(value_at(opportunity, "application", "application_url") or "").strip()
    if not (safe_application_url(url) or safe_official_website(url)):
        url = str(value_at(opportunity, "source", "official_url") or "").strip()
    # Keep a valid website fallback instead of erasing it on confirmation.
    previous = application_pathway(opportunity)
    pathway = previous if previous.get("kind") == "official_website" and previous.get("target") == url else {}
    if valid_application_email(email):
        pathway = {"kind": "email", "target": email}
    elif safe_application_url(url) and not pathway:
        pathway = {"kind": "relevant_listing", "target": url}
    elif not pathway and safe_official_website(url):
        pathway = {"kind": "official_website", "target": url}
    return pathway
