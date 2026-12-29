"""Public presentation adapter; never exposes private per-style ability numbers."""
import copy
from career_matching import compare, compare_legacy
from matching_policy import VERSION


def numeric_match(artist, opportunity, artist_assessment, opportunity_assessment, existing=None, *, rubric=VERSION):
    result = copy.deepcopy(existing or {})
    preview = (compare if rubric==VERSION else compare_legacy)(artist_assessment, opportunity_assessment, artist, opportunity)
    score = preview["match_score"]
    result["overall"] = {
        "match_score": score,
        "match_level": "unknown" if score is None else "strong" if score >= 85 else "moderate" if score >= 65 else "weak",
        "recommendation": "not_recommended" if preview["eligibility"] == "ineligible" else "unknown" if score is None else "strong_match" if score >= 85 else "good_match" if score >= 65 else "possible_match",
        "summary": "A stated mandatory requirement is not met." if preview["eligibility"] == "ineligible" else "Complete the remaining profile details to confirm this match." if score is None else "Your documented disciplines, experience and preferences were compared with this role.",
    }
    result["match_reasons"] = [{"factor": r["style"].replace("_", " ").capitalize(),
                                "reason": "Your documented preparation meets this role's estimated level.",
                                "evidence": []} for r in preview["styles"] if r["difference"] is not None and r["difference"] >= 0]
    result["gaps"] = [{"factor": "Profile detail to confirm", "description": q["question"], "evidence": [], "severity": "moderate"} for q in preview["questions"]]
    result["eligibility"] = {"status": "ineligible" if preview["eligibility"] == "ineligible" else "eligible" if preview["eligibility"] == "eligible" else "unknown"}
    # This stores only the percentage/coverage, never a private ability score,
    # fact quotation, school rating, role score or research metadata.
    result["match_factors"] = preview.get("factors", [])
    result["career_match"] = {"version": rubric, "status": preview["eligibility"], "partial": preview["partial"],
                              "score_range": preview["score_range"], "coverage": preview["coverage"]}
    result.pop("stageviva_assessment", None)
    return result
