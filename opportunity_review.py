"""Current, actionable publication blockers shared across admin screens."""
from opportunity_quality import VALID, application_pathway, application_from_fields, review_reason, value_at
from opportunity_lifecycle import is_current_opportunity
from opportunity_policy import is_non_performer_opportunity, is_school_or_training_opportunity


def publication_issues(opportunity: dict) -> list[dict]:
    if opportunity.get("stageviva_workflow",{}).get("version"):
        from opportunity_workspace import essentials, invalid_reason
        issues=[{"code":"missing_"+r["code"],"field":r["code"],"message":"Add "+r["label"]+"."} for r in essentials(opportunity) if not r["complete"]]
        if invalid_reason(opportunity): issues.append({"code":"invalid_opportunity","field":"title","message":invalid_reason(opportunity)})
        if opportunity.get("stageviva_review",{}).get("conflicts"): issues.append({"code":"source_conflict","field":"deadline","message":"Source details conflict; resolve the conflicting values before publishing."})
        return issues
    issues = []
    def add(code, field, message):
        issues.append({"code": code, "field": field, "message": message})
    review = opportunity.get("stageviva_review", {})
    required = ("title", "opportunity_type", "description") if review.get("required_content_version") == "complete-opportunity-v1" else ("title", "organisation")
    for key in required:
        if str(value_at(opportunity, "identity", key) or "").strip().casefold() in {"", "unknown", "not specified", "n/a"}:
            label = {"title": "a job title", "organisation": "the organisation name", "opportunity_type": "an opportunity type", "description": "a description"}[key]
            add("missing_" + key, {"opportunity_type": "role_summary"}.get(key, key), "Add " + label + ".")
    if review and not application_pathway(opportunity):
        if not application_from_fields(opportunity):
            add("application_missing", "official_url", "Add an application email OR an official application/company website. A website is not required when an application email is provided.")
        else:
            add("application_confirmation", "review_confirmed", "Confirm the application details against the source before publishing.")
    if review.get("conflicts") and not review.get("editor_confirmed"):
        add("source_conflict", "review_confirmed", "Check the conflicting source details: " + "; ".join(str(v) for v in review["conflicts"]) + ".")
    if review and review.get("decision") != VALID:
        add("role_review", "review_confirmed", "Confirm that this announcement is recruiting a performer, rather than advertising training or a non-performing job.")
    elif review_reason(opportunity) == "needs_verification" and not issues:
        blockers = [str(v).replace("_", " ") for v in review.get("blocking_reasons", []) if v != "application_missing"]
        add("source_review", "review_confirmed", "Check the source" + (": " + ", ".join(blockers) if blockers else " and confirm the extracted details") + ".")
    policy_document = {key: value for key, value in opportunity.items() if key != "stageviva_review"}
    if is_non_performer_opportunity(policy_document):
        add("non_performer", "role_summary", "Management, teaching and backstage vacancies cannot be published.")
    if not is_current_opportunity(opportunity):
        add("expired", "deadline", "The deadline or audition date has passed. Correct the date only if the source gives a current one.")
    if is_school_or_training_opportunity(policy_document):
        add("school", "role_summary", "School, course and general training adverts cannot be published.")
    return issues
