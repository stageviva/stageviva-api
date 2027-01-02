"""Deterministic 80/20 matching, preference penalties and independent hard gates."""
from __future__ import annotations

import re
from datetime import date
from career_dna import VERSION, discipline, norm


def key(value):
    text = re.sub(r"[^\w]+", "_", norm(value)).strip("_")
    return {"partner": "partnering", "pointe_work": "pointe", "improvisational": "improvisation"}.get(text, text)


def territory(text):
    normalized = norm(text)
    return {"uk": "united kingdom", "u.k.": "united kingdom", "great britain": "united kingdom",
            "us": "united states", "usa": "united states", "united states of america": "united states",
            "españa": "spain", "espana": "spain", "francia": "france", "alemania": "germany",
            "italia": "italy", "reino unido": "united kingdom", "irlanda": "ireland", "irish": "ireland", "british": "united kingdom", "spanish": "spain", "american": "united states"}.get(normalized, normalized)


def fact_key(category, name):
    fixed = {"height": "height_cm", "age": "age_years", "gender": "casting", "availability": "available_from"}
    return fixed.get(category, key(territory(name)) if category in {"work_rights", "residence", "citizenship"} else discipline(name) or key(name))


def value(document, *path):
    for part in path:
        document = document.get(part) if isinstance(document, dict) else None
    return document.get("value") if isinstance(document, dict) and "value" in document else document


def artist_fact(artist, assessment, condition):
    category, name = condition["category"], fact_key(condition["category"], condition["name"])
    confirmed = artist.get("matching_facts", {}).get(f"{category}:{name}")
    if confirmed is not None:
        return confirmed
    if category == "capability":
        if any(key(name) == key(condition["name"]) for name in artist.get("confirmed_specialities", [])):
            return True
        rows = [r for r in assessment.get("facts", {}).get("abilities", []) if key(r.get("name")) == name and r.get("evidence")]
        answers = {r.get("present") for r in rows if type(r.get("present")) is bool}
        if len(answers) == 1:
            return answers.pop()
        return None
    if category == "language":
        languages=value(artist,"languages") or []
        for row in languages:
            language=row.get("language") if isinstance(row,dict) else row
            if norm(language)==norm(condition["name"]): return True
        # An incomplete language list does not prove that the artist cannot speak it.
        return None
    if category == "experience":
        style = discipline(condition.get("name"))
        if assessment.get("facts", {}).get("no_professional_experience") is True:
            return 0
        row = next((r for r in assessment.get("styles", []) if discipline(r.get("style")) == style), {}) if style else {}
        exp = row.get("breakdown", {}).get("duration", {}) if style else assessment.get("experience", {})
        reported = artist.get("professional_experience_years_confirmed")
        if not style and type(reported) in {int, float} and 0 <= reported <= 80 and (exp.get("incomplete") or not exp.get("has_period")):
            return max(float(reported), float(exp.get("years") or 0))
        if not exp.get("has_period"):
            return None
        return (exp["years"], exp.get("years_max", exp["years"])) if exp.get("incomplete") else exp.get("years")
    if category == "height":
        from cv_followup_questions import height_cm
        text = str(value(artist, "physical", "height") or "")
        return height_cm(text)
    if category == "gender":
        gender = norm(value(artist, "identity", "gender"))
        return gender if gender in {"male", "female", "non-binary", "non_binary"} else None
    if category == "age":
        age = value(artist, "identity", "age")
        if isinstance(age, str) and age.isdigit():
            age = int(age)
        return age if type(age) in {int, float} and 0 < age < 120 else None
    if category == "residence":
        location = value(artist, "identity", "location")
        return location.split(",")[-1].strip() if isinstance(location, str) and norm(location) not in {"unknown", "not specified", ""} else None
    if category == "citizenship":
        country = value(artist, "identity", "citizenship") or value(artist, "identity", "nationalities")
        return country if country else None
    if category == "work_rights":
        rights = value(artist, "eligibility", "work_rights")
        if isinstance(rights, list) and any(norm(r) == norm(condition["name"]) for r in rights):
            return True
        return None
    if category == "availability":
        text = value(artist, "preferences", "availability")
        if norm(text) == "available now":
            return date.today().isoformat()
        return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(text or "")) else None
    return None


def condition_fit(actual, condition):
    if actual is None:
        return None
    if isinstance(actual, tuple) and len(actual) == 2:
        lower, upper = condition_fit(actual[0], condition), condition_fit(actual[1], condition)
        return lower if lower == upper else None
    op, vals = condition.get("operator"), condition.get("values", [])
    try:
        if op == "present":
            return float(actual) if type(actual) is bool else None
        if op == "one_of":
            actuals = actual if isinstance(actual, list) else [actual]
            return float(any(territory(a) in {territory(v) for v in vals} for a in actuals))
        if op in {"minimum", "maximum", "range"}:
            if type(actual) not in {int, float}:
                return None
            numbers = [float(v) for v in vals]
            if op == "minimum" and len(numbers) == 1:
                if condition.get("importance") == "preferred" and condition.get("category") == "experience":
                    return min(1., max(0., actual/numbers[0])) if numbers[0] > 0 else 1.
                return float(actual >= numbers[0])
            if op == "maximum" and len(numbers) == 1:
                return float(actual <= numbers[0])
            if op == "range" and len(numbers) == 2 and numbers[0] <= numbers[1]:
                return float(numbers[0] <= actual <= numbers[1])
        if op == "before" and len(vals) == 1:
            return float(date.fromisoformat(str(actual)) <= date.fromisoformat(vals[0]))
    except (ValueError, TypeError, ZeroDivisionError):
        pass
    return None


def condition_question(c):
    identifier = f"match_fact:{c['category']}:{fact_key(c['category'], c['name'])}"
    if c["category"] in {"capability", "work_rights"}:
        return {"id": identifier, "question": f"Do you have {c['name']}?" if c["category"] == "capability" else f"Do you have the right to work in {c['name']}?", "type": "single_select", "options": ["Yes", "No", "Prefer not to say"]}
    return {"id": identifier, "question": {"height": "What is your height in centimetres?", "age": "What is your current age?", "residence": "Which country are you currently based in?", "citizenship": "Which citizenships do you hold?", "experience": "How many years of relevant professional performing experience have you completed?", "gender": "Which casting gender categories should we match for you?", "availability": "What date are you available to start? Use YYYY-MM-DD."}.get(c["category"], f"Please confirm: {c['name']}"), "type": "text"}


def preference_conflicts(artist, opportunity):
    prefs = artist.get("preferences", {})
    checks = []
    from onboarding_preferences import preference_checks
    identifiers = {"Preferred work location": "location", "Preferred work type": "contract", "Preferred start date": "start_date"}
    for check in preference_checks(artist, opportunity):
        checks.append({"id": identifiers[check["factor"]], "conflict": float(check["mismatch"]),
                       "weight": 2 if check["factor"] == "Preferred work location" else 1, "mandatory": False})
    regions = prefs.get("preferred_countries", [])
    country = value(opportunity, "location", "country")
    mobility = norm(prefs.get("relocation_preferences"))
    if regions and not prefs.get("work_location_scope"):
        permitted = {territory(r) for r in regions}
        known = country and norm(country) not in {"unknown", "not specified"}
        conflict = float(territory(country) not in permitted) if known else None
        if conflict and prefs.get("location_priority") not in {"strong", "non_negotiable"}:
            conflict = .5
        if "worldwide" in permitted:
            conflict = 0.
        checks.append({"id": "location", "conflict": conflict, "weight": 2,
                       "mandatory": prefs.get("location_priority") == "non_negotiable"})
    elif not prefs.get("work_location_scope") and ("within my region" in mobility or mobility == "no"):
        checks.append({"id": "location", "conflict": None, "weight": 2, "mandatory": False})
    contracts = prefs.get("contract_preferences", [])
    # Only structured canonical values are compared. Free-text labels are not
    # treated as a confirmed mismatch (e.g. Paid company contract vs Contract).
    canonical = {"contract", "apprenticeship", "agency"}
    aliases = {"paid company contract": "contract", "freelance/project work": "contract", "apprenticeship or trainee role": "apprenticeship", "trainee/apprenticeship": "apprenticeship"}
    chosen = {aliases.get(norm(c), norm(c)) for c in contracts} & canonical
    track = value(opportunity, "classification", "track")
    if chosen and track in canonical and not prefs.get("work_types_confirmed"):
        checks.append({"id": "contract", "conflict": float(track not in chosen), "weight": 1,
                       "mandatory": prefs.get("contract_priority") == "non_negotiable"})
    return checks


def compare_legacy(artist_assessment, opportunity_assessment, artist=None, opportunity=None):
    artist, opportunity = artist or {}, opportunity or {}
    raw_conditions = opportunity_assessment.get("facts", {}).get("conditions", [])
    groups = {r.get("role_group") for r in [*raw_conditions, *opportunity_assessment.get("styles", [])]} - {None, "", "unknown", "all"}
    if groups:
        results = []
        for group in sorted(groups):
            assessment = {**opportunity_assessment,
                "styles": [{**r, "role_group": "all"} for r in opportunity_assessment.get("styles", []) if r.get("role_group", "all") in {"all", "unknown", group}],
                "facts": {**opportunity_assessment.get("facts", {}), "conditions": [{**r, "role_group": "all"} for r in raw_conditions if r.get("role_group", "all") in {"all", "unknown", group}]}}
            result = compare_legacy(artist_assessment, assessment, artist, opportunity)
            results.append({**result, "selected_role": group})
        return max(results, key=lambda r: (r["eligibility"] == "eligible", r["match_score"] is not None, r["eligibility"] != "ineligible", r["match_score"] if r["match_score"] is not None else (r["score_range"] or [0, 0])[1]))
    available = {discipline(r.get("style")): r for r in artist_assessment.get("styles", [])}
    comparisons, missing, questions = [], [], []
    weighted_low = weighted_high = weight_sum = 0.
    for r in opportunity_assessment.get("styles", []):
        style = discipline(r.get("style"))
        if not style:
            continue
        have, need = available.get(style, {}).get("score"), r.get("score")
        valid = type(have) is int and type(need) is int
        weight = 2 if r.get("importance") == "essential" else 1
        fit = max(0., 1-max(0, need-have)/40) if valid else None
        weighted_low += (fit or 0)*weight
        weighted_high += (fit if fit is not None else 1)*weight
        weight_sum += weight
        if not valid:
            missing.append(style)
        comparisons.append({"style": style, "artist_score": have, "required_score": need,
                            "difference": have-need if valid else None, "importance": r.get("importance", "unknown"),
                            "interpretation": "insufficient_evidence" if not valid else "meets_estimate" if have >= need else "stretch"})
    low, high = (weighted_low/weight_sum, weighted_high/weight_sum) if weight_sum else (0., 1.)
    conditions = opportunity_assessment.get("facts", {}).get("conditions", [])
    mandatory, preferred, seen = {}, [], set()
    unclear_conditions = False
    evaluated = []
    for c in sorted(conditions, key=lambda c: {"mandatory": 0, "preferred": 1, "unknown": 2}.get(c.get("importance"), 2)):
        if not c.get("evidence"):
            continue
        token = (c.get("category"), key(c.get("name")), c.get("operator"), tuple(c.get("values", [])), c.get("role_group", "all"))
        if token in seen:
            continue
        seen.add(token)
        fit = condition_fit(artist_fact(artist, artist_assessment, c), c)
        importance = c.get("importance", "unknown")
        unclear_conditions |= importance == "unknown"
        evaluated.append({"name": c["name"], "importance": importance, "fit": fit, "group": c.get("role_group", "all")})
        if importance == "mandatory":
            mandatory.setdefault(c.get("role_group", "all"), []).append(fit)
        elif importance == "preferred":
            preferred.append(fit)
        if fit is None and c.get("operator") != "unknown" and importance != "unknown":
            missing.append("condition:"+key(c["name"]))
            q = condition_question(c)
            if not any(x["id"] == q["id"] for x in questions):
                questions.append(q)
    def gate(values):
        return False if 0 in values else None if None in values else True
    shared = gate(mandatory.pop("all", []))
    branches = [gate(v) for v in mandatory.values()]
    branch_gate = True if not branches or True in branches else None if None in branches else False
    eligibility = "ineligible" if shared is False or branch_gate is False else "pending" if shared is None or branch_gate is None else "eligible"
    # Unknown conditions in an irrelevant alternative branch must not block an
    # already fulfilled role. Remove them from material completeness below.
    mandatory_pending = eligibility == "pending"
    if preferred:
        low = .8*low + .2*sum(v or 0 for v in preferred)/len(preferred)
        high = .8*high + .2*sum(v if v is not None else 1 for v in preferred)/len(preferred)
    preference_checks = preference_conflicts(artist, opportunity)
    pref_weight = sum(c["weight"] for c in preference_checks)
    p_low = sum((c["conflict"] or 0)*c["weight"] for c in preference_checks)/pref_weight if pref_weight else 0
    p_high = sum((c["conflict"] if c["conflict"] is not None else 1)*c["weight"] for c in preference_checks)/pref_weight if pref_weight else 0
    for c in preference_checks:
        if c["conflict"] is None:
            missing.append("preference:"+c["id"])
        if c["mandatory"] and c["conflict"] == 1:
            eligibility = "ineligible"
        elif c["mandatory"] and c["conflict"] is None and eligibility != "ineligible":
            eligibility = "pending"
    lower, upper = round(100*low*(1-.25*p_high)), round(100*high*(1-.25*p_low))
    required_styles_pending = any(c["difference"] is None for c in comparisons)
    partial = not comparisons or required_styles_pending or mandatory_pending or unclear_conditions or lower != upper or eligibility == "pending"
    score = lower if comparisons and not partial and eligibility == "eligible" else None
    return {"mode": "shadow", "version": VERSION, "styles": comparisons, "match_score": score,
            "technical_score": round(100*weighted_low/weight_sum) if weight_sum and not required_styles_pending else None,
            "score_range": [lower, upper] if comparisons and eligibility != "ineligible" else None, "partial": partial,
            "eligibility": eligibility, "conditions": evaluated, "preferences": preference_checks,
            "questions": questions, "missing": list(dict.fromkeys(missing)),
            "confidence": "low" if partial else "medium", "coverage": {"assessed_styles": sum(c["difference"] is not None for c in comparisons), "required_styles": len(comparisons)},
            "label": "Mandatory requirement not met" if eligibility == "ineligible" else "Pending confirmation" if score is None else "Strong fit" if score >= 85 else "Possible" if score >= 65 else "Stretch"}

# The agreed v2 calculation is shared by the private preview and live adapter.
from career_matching_v2 import compare
