"""One publication policy for fresh extractions and previously held imports."""

import copy
import re
from urllib.parse import urlsplit

from opportunity_quality import VALID, REVIEW, application_pathway, review_reason, safe_official_website, supported_excerpt, unwrap_source_urls, valid_application_email, value_at
from opportunity_source_facts import complete_source_facts
from opportunity_lifecycle import is_current_opportunity
from opportunity_policy import is_non_performer_opportunity, is_school_or_training_opportunity

PUBLICATION_POLICY = "career-opportunity-v9"


def _recover_source_identity(result: dict) -> None:
    """Repair omitted copy/role quotes only from an explicit recruitment source.

    A model's empty citation is different from contradictory evidence. Keep
    conflicts, rejected role quotes and uncertain classifications held.
    """
    review = result.get("stageviva_review", {})
    if (review.get("decision") not in {VALID, REVIEW}
            or review.get("extraction_decision") != VALID
            or review.get("conflicts") or review.get("blocking_reasons")
            or review.get("rejected_decision_evidence")):
        return
    text = "\n".join(str(s.get("text", "")) for s in review.get("sources", []) if isinstance(s, dict))
    identity = result.get("identity", {})
    organisation = identity.get("organisation", {})
    if (not isinstance(organisation, dict)
            or str(organisation.get("value", "")).casefold() in {"", "unknown", "not specified", "n/a"}
            or not any(supported_excerpt(str(q), text) for q in organisation.get("evidence", []))):
        return
    candidate = None
    for source in review.get("sources", []):
        if not isinstance(source, dict):
            continue
        source_text = str(source.get("text", ""))
        if not supported_excerpt(str(organisation["value"]), source_text):
            continue
        for match in re.finditer(r"\b(?:seeking|looking\s+for|recruiting|hiring|casting\s+for)\b[^.!?]{0,100}?\b(?:dancers?|dance\s+artists?)\b", source_text, re.I):
            prefix = source_text[max(0, match.start()-55):match.start()]
            if re.search(r"\b(?:not(?:\s+(?:currently|actively|presently))?|never|no\s+longer)\s*$", prefix, re.I) or re.search(r"\b(?:no|not)\b", match.group(), re.I):
                continue
            if re.search(r"\b(?:teachers?|managers?|directors?|choreographers?|staff|assistants?)\b", match.group(), re.I):
                continue
            candidate = match.group()
            break
        if candidate:
            break
    if not candidate:
        return
    title = identity.get("title", {})
    if not isinstance(title, dict):
        return
    if str(title.get("value", "")).casefold() in {"", "unknown", "not specified", "n/a"}:
        # Keep only context literally present in the supported role statement.
        lower = candidate.casefold()
        title_text = ("Cruise production dancers" if "cruise" in lower else
                      "Contemporary dancers" if "contemporary" in lower else
                      "Ballet dancers" if "ballet" in lower else
                      "Jazz dancers" if "jazz" in lower else "Dancers")
        identity["title"] = {"value": title_text, "evidence": [candidate], "confidence": "high"}
    elif not any(supported_excerpt(str(q), text) for q in title.get("evidence", [])):
        return
    description = identity.get("description", {})
    if isinstance(description, dict) and str(description.get("value", "")).casefold() in {"", "unknown", "not specified", "n/a"}:
        name = str(organisation["value"]).strip()
        role = str(identity["title"]["value"]).strip()
        identity["description"] = {"value": f"{name} is recruiting {role[:1].lower() + role[1:]}. See the application instructions and requirements below.", "evidence": [candidate, *organisation["evidence"][:1]], "confidence": "high"}
    if review.get("decision") == REVIEW and not review.get("evidence"):
        review.update(decision=VALID, evidence=[candidate], role_evidence_recovered_from_source=True)


def _recover_role_evidence(result: dict) -> None:
    """Reuse verified recruitment facts when the model omitted its role quote."""
    review = result.get("stageviva_review", {})
    if (review.get("decision") != REVIEW or review.get("extraction_decision") != VALID
            or review.get("evidence") or review.get("rejected_decision_evidence")
            or review.get("conflicts") or review.get("blocking_reasons")):
        return
    sources = review.get("sources") or []
    text = "\n".join(str(source.get("text", "")) for source in sources if isinstance(source, dict))
    identity = result.get("identity", {})
    for key in ("title", "organisation"):
        field = identity.get(key, {})
        if (not isinstance(field, dict) or str(field.get("value", "")).strip().casefold() in {"", "unknown", "not specified", "n/a"}
                or not any(supported_excerpt(str(quote), text) for quote in field.get("evidence", []))):
            return
    for key in ("title", "description", "opportunity_type"):
        field = identity.get(key, {})
        for quote in field.get("evidence", []) if isinstance(field, dict) else []:
            if not isinstance(quote, str) or not supported_excerpt(quote, text):
                continue
            if re.search(r"\b(?:seeking|looking\s+for|recruiting|hiring)\b.{0,100}\b(?:dancers?|dance\s+artists?)\b", " ".join(quote.split()), re.I):
                review.update(decision=VALID, evidence=[quote], role_evidence_recovered_from_fields=True)
                return


def _resolved_application(result: dict, *, recovered: bool = False) -> dict:
    review = result.get("stageviva_review", {})
    blockers = review.get("blocking_reasons") or []
    if (review.get("decision") == VALID and application_pathway(result)
            and ("application_missing" in blockers or recovered
                 or (review.get("required_content_version") == "complete-opportunity-v1"
                     and "ready_for_publication" in review and not blockers))):
        review["blocking_reasons"] = [reason for reason in blockers if reason != "application_missing"]
        if "application_missing" in blockers:
            review["resolved_blockers"] = list(dict.fromkeys([*(review.get("resolved_blockers") or []), "application_missing"]))
        if recovered:
            review["application_recovered_from_source"] = True
        required_identity = ("title", "opportunity_type", "description") if review.get("required_content_version") == "complete-opportunity-v1" else ("title", "organisation")
        if (not review["blocking_reasons"] and not review.get("conflicts")
                and all(str(value_at(result, "identity", key) or "").strip().casefold() not in {"", "unknown", "not specified", "n/a"} for key in required_identity)):
            review["ready_for_publication"] = True
    return result


def _application_emails(text):
    from opportunity_quality import normalize_ocr_emails
    text = normalize_ocr_emails(text)
    matches = []
    for match in re.finditer(r"[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", text):
        prefix = text[max(0, match.start() - 160):match.start()]
        if re.search(r"\b(?:questions|enquiries|inquiries|tickets|press|contact)\b", prefix[-80:], re.I):
            continue
        if re.search(r"\b(?:send|submit)\s+(?:your\s+)?applications?\b[^.!?]{0,100}$|\bapply\b[^.!?]{0,100}$|\bapplications?\s*(?:(?:by|via)\s+e-?mail\s*)?(?:to|:)[^\w@]{0,15}$|\b(?:e-?mail|cv|resume|showreel)\s*(?:to\s*)?:?\s*$", prefix, re.I):
            matches.append((match, prefix))
    return matches


def _prepare_publication_legacy(opportunity: dict, reference_url: str = "") -> dict:
    result = copy.deepcopy(complete_source_facts(opportunity))
    from opportunity_quality import normalize_application_fields, normalize_application_url, application_from_fields
    normalize_application_fields(result)
    reference_url = normalize_application_url(reference_url)
    # Retain a supplied website even when the role still needs an admin decision.
    if reference_url and safe_official_website(reference_url) and not safe_official_website(str(value_at(result, "source", "official_url") or "")):
        result.setdefault("source", {})["official_url"] = {"value": reference_url, "evidence": ["Website supplied with announcement: " + reference_url], "confidence": "high"}
    if result.get("stageviva_admin", {}).get("application_edited") and result.get("stageviva_review", {}).get("decision") == VALID:
        from opportunity_quality import application_from_fields
        result["stageviva_review"]["pathway"] = application_from_fields(result)
        return _resolved_application(result, recovered=bool(application_pathway(result)))
    _recover_role_evidence(result)
    _recover_source_identity(result)
    review = result.get("stageviva_review", {})
    if review.get("decision") != VALID:
        return _resolved_application(result)
    review = result["stageviva_review"]
    # A usable extracted application field is already part of this source's result.
    # Do not demand a second admin confirmation solely because pathway was omitted.
    if not application_pathway(result):
        pathway = application_from_fields(result)
        if pathway:
            review["pathway"] = pathway
            result = _resolved_application(result, recovered=True)
    sources = review.get("sources") or []
    text = "\n".join(str(source.get("text", "")) for source in sources if isinstance(source, dict))
    # A missed literal email can be recovered from application instructions,
    # never from an arbitrary contact/footer address.
    candidates = _application_emails(text)
    for match, prefix in candidates:
        if valid_application_email(match.group()):
            if len({candidate.group().casefold() for candidate, _ in candidates}) != 1:
                break
            quote = prefix.strip() + " " + match.group()
            if not application_pathway(result):
                review["pathway"] = {"kind": "email", "target": match.group(), "evidence": [quote]}
            result.setdefault("application", {})["email"] = {"value": match.group(), "evidence": [quote], "confidence": "high"}
            break
    # Employer-website fallback must be explicitly supplied and actually
    # retrieved. A directory or arbitrary first link is not promoted.
    normalized = unwrap_source_urls(text)
    normalized = re.sub(r"(\b(?:website|official\s+site)\s*:?\s*)(?!https?://|www\.)([A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,63}(?:/[^\s<>\"']*)?)", r"\1https://\2", normalized, flags=re.I)
    normalized = unwrap_source_urls(normalized)
    labelled = {url.rstrip(".,;:!?)") for url in re.findall(r"\b(?:official\s+(?:website|site)|website)\s*:?\s*(https?://[^\s<>\"']+)", normalized, re.I)}
    # A URL printed in the uploaded announcement is an explicitly supplied
    # destination too, even when it has no literal "Website:" label.
    for source in sources:
        if isinstance(source, dict) and source.get("type") == "caption":
            for url in re.findall(r"(?:https?://|www\.)[^\s<>\"']+", unwrap_source_urls(str(source.get("text", "")))):
                labelled.add(("https://" + url if url.startswith("www.") else url).rstrip(".,;:!?)"))
    if reference_url:
        labelled.add(reference_url)
    # The supplied company website remains useful even when its server blocks
    # automated reading. It is a website fallback, never a verified apply form.
    supplied = {url for url in labelled if safe_official_website(url)}
    if len(supplied) == 1:
        url = next(iter(supplied))
        result.setdefault("source", {})["official_url"] = {"value": url, "evidence": ["Website supplied with announcement: " + url], "confidence": "high"}
    if application_pathway(result):
        return _resolved_application(result, recovered=bool(candidates))
    for source in sources:
        if not isinstance(source, dict):
            continue
        url = source.get("url", "")
        if source.get("type") == "caption" or not safe_official_website(url):
            continue
        def same_site_path(left, right):
            first, second = urlsplit(left), urlsplit(right)
            return ((first.hostname or "").lower().removeprefix("www."), first.path.rstrip("/"), first.query) == ((second.hostname or "").lower().removeprefix("www."), second.path.rstrip("/"), second.query)
        if source.get("requested_url") not in labelled and not any(same_site_path(url, labelled_url) for labelled_url in labelled):
            continue
        quote = str(source.get("text", ""))[:250].strip()
        if not quote:
            continue
        review["pathway"] = {"kind": "official_website", "target": url, "evidence": [quote]}
        result.setdefault("source", {})["official_url"] = {"value": url, "evidence": [quote], "confidence": "high"}
        break
    if not application_pathway(result) and len(supplied) == 1:
        url = next(iter(supplied))
        review["pathway"] = {"kind": "official_website", "target": url, "evidence": ["Website supplied with announcement: " + url]}
        result.setdefault("source", {})["official_url"] = {"value": url, "evidence": ["Website supplied with announcement: " + url], "confidence": "high"}
    return _resolved_application(result, recovered=bool(application_pathway(result)))


def publication_reason(opportunity: dict) -> str | None:
    if opportunity.get("stageviva_workflow", {}).get("version"):
        from opportunity_workspace import essentials, invalid_reason
        invalid = invalid_reason(opportunity)
        if invalid: return "expired" if "Expired" in invalid else "non_dancer_opportunity"
        if opportunity.get("stageviva_review", {}).get("conflicts"): return "source_conflict"
        missing = [c["code"] for c in essentials(opportunity) if not c["complete"]]
        return "missing_" + missing[0] if missing else None
    review = opportunity.get("stageviva_review", {})
    if review.get("required_content_version") == "complete-opportunity-v1":
        for key in ("title", "opportunity_type", "description"):
            if str(value_at(opportunity, "identity", key) or "").strip().casefold() in {"", "unknown", "not specified", "n/a"}:
                return "missing_" + key
    reason = review_reason(opportunity)
    if review.get("decision") != VALID:
        return reason or "needs_verification"
    if review.get("conflicts"):
        return "source_conflict"
    if review.get("ready_for_publication") is False or review.get("blocking_reasons"):
        return "needs_information"
    if reason:
        return reason
    if is_non_performer_opportunity(opportunity):
        return "non_dancer_opportunity"
    if not is_current_opportunity(opportunity):
        return "expired"
    if is_school_or_training_opportunity(opportunity):
        return "school"
    # Older AI results have no readiness field. Keep low-confidence core
    # facts held, but do not confuse optional missing fields with readiness.
    if "ready_for_publication" not in review:
        core = opportunity.get("identity", {})
        if opportunity.get("overall_confidence") not in {"high", "very_high"} and not all(
            isinstance(core.get(key), dict) and core[key].get("confidence") in {"high", "very_high"} and core[key].get("evidence")
            for key in ("title", "organisation")
        ):
            return "needs_information"
    return None


def prepare_publication(opportunity: dict, reference_url: str = "", *, institutions=None) -> dict:
    result = _prepare_publication_legacy(opportunity, reference_url)
    if "contract_types" in result.get("classification", {}) or result.get("stageviva_workflow", {}).get("version"):
        from opportunity_workspace import decorate
        result = decorate(result, institutions=institutions)
    return result
