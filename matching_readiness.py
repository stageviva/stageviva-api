"""Owner-only, read-only audit of saved numerical opportunity evidence."""
from collections import Counter
from datetime import datetime, timezone

from career_dna import discipline
from matching_policy import priority
from opportunity_workspace import workspace_record


def inspect(item, assessment):
    record = workspace_record(item, assessment)
    blockers = []
    warnings = []
    if assessment.get("status") != "current":
        blockers.append("Scoring evidence is outdated")
    if assessment.get("version") != "career-dna-v1":
        blockers.append("New scoring evidence is unavailable")
    if record["invalid_reason"]:
        blockers.append(record["invalid_reason"])
    if not record["live"]:
        blockers.append("Not live")
    if item.get("hidden_reason"):
        blockers.append("Hidden: " + str(item["hidden_reason"]))
    blockers += ["Missing: " + label for label in record["missing_essentials"]]
    facts = assessment.get("facts", {})
    styles = assessment.get("styles", [])
    groups = {r.get("role_group") for r in [*styles, *facts.get("conditions", [])]} - {None, "", "all", "unknown"}
    for group in sorted(groups) if groups else ["all"]:
        rows = [r for r in styles if r.get("role_group", "all") in {"all", "unknown", group}]
        primary = [r for r in rows if priority(r) == "primary"]
        secondary = [r for r in rows if priority(r) == "secondary"]
        if not 1 <= len(primary) <= 3 or len(secondary) > 3 or (len(primary) == 3 and not facts.get("equal_primary_disciplines")):
            blockers.append(f"Invalid primary/secondary allocation ({group})")
        for r in rows:
            if not discipline(r.get("style")) or type(r.get("score")) not in {int, float} or not 1 <= r["score"] <= 100:
                blockers.append(f"Missing valid level: {r.get('style', 'unknown')} ({group})")
    for c in facts.get("conditions", []):
        if c.get("importance") not in {"mandatory", "preferred"}:
            warnings.append("Unclassified requirement: " + c.get("name", "unknown"))
            continue
        # Probe only whether the stored rule can be evaluated, not artist eligibility.
        from career_matching import condition_fit
        op, vals = c.get("operator"), c.get("values", [])
        probe = True if op == "present" else "2000-01-01" if op == "before" else vals[0] if op == "one_of" and vals else 0
        if not c.get("evidence") or condition_fit(probe, c) is None:
            blockers.append("Incomplete matching requirement: " + c.get("name", "unknown"))
    conflicts = item["opportunity"].get("stageviva_review", {}).get("conflicts", [])
    if conflicts:
        blockers.append("Unresolved source conflicts")
    if assessment.get("unreviewed_institutions"):
        warnings.append("Some company/style research remains unreviewed; existing scores need calibration review")
    blockers = list(dict.fromkeys(blockers))
    return {"id": item["id"], "title": item.get("title", ""), "ready": not blockers,
            "live": record["live"], "bucket": record["bucket"], "blockers": blockers,
            "warnings": warnings, "styles": [{k: r.get(k) for k in ("style", "score", "priority", "primary", "importance", "role_group", "origin")} for r in styles],
            "conditions": facts.get("conditions", []), "conflicts": conflicts}


def audit(storage):
    ids = [r[0] for r in storage.connection.execute("SELECT entity_id FROM evidence_assessments WHERE kind='opportunity' AND json_extract(facts_json,'$.engine_version')='career-dna-v1' ORDER BY entity_id")]
    institutions = storage.list_scoring_institutions(include_sources=False)
    rows = []
    for identifier in ids:
        item = storage.get_opportunity_for_admin(identifier)
        if not item:
            rows.append({"id": identifier, "title": "Record no longer exists", "ready": False, "live": False, "blockers": ["Opportunity record missing"], "warnings": []})
            continue
        assessment = storage.get_evidence_assessment("opportunity", identifier, item["opportunity"], repair=False, institutions=institutions)
        rows.append(inspect(item, assessment))
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "total": len(rows),
            "ready": sum(r["ready"] for r in rows), "blocked": sum(not r["ready"] for r in rows),
            "blocker_counts": dict(Counter(b for r in rows for b in r["blockers"])), "items": rows,
            "scope": "Technical readiness only; does not certify source accuracy or dancer eligibility. No writes, AI calls, publication or matching activation."}
