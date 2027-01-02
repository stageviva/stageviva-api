"""Versioned per-discipline career rubric. Pure calculations: no network or writes.

Research supplies sourced institutional context, never a performer's score.
Unknown facts remain unknown. Human corrections are applied by storage afterwards.
"""
from __future__ import annotations

import calendar
import copy
import math
import re
import unicodedata
from datetime import date

from style_assessment import style_key

VERSION = "career-dna-v1"
CALCULATION_POLICY = "curated-programme-references-v2-self-reported-baseline"
STYLES = ("classical_ballet", "contemporary", "jazz", "commercial", "urban_dance",
          "ballroom_latin", "tap", "acting", "singing", "acrobatics")
ALIASES = {"ballet": "classical_ballet", "ballet_clasico": "classical_ballet",
           "contemporaneo": "contemporary", "contemporary_dance": "contemporary", "contemporary_creation": "contemporary",
           "acting_character_work": "acting", "acting_and_character_work": "acting",
           "commercial_dance": "commercial", "hip_hop": "urban_dance", "hiphop": "urban_dance",
           "house": "urban_dance", "breaking": "urban_dance", "popping": "urban_dance",
           "ballroom": "ballroom_latin", "ballroom_and_latin": "ballroom_latin", "latin": "ballroom_latin", "salsa": "ballroom_latin",
           "actuar": "acting", "interpretacion": "acting", "canto": "singing", "vocal": "singing", "acro": "acrobatics", "acrobacias": "acrobatics", "gymnastics": "acrobatics", "tumbling": "acrobatics"}
UNKNOWN = {"", "unknown", "not specified", "none", "n/a"}
STAGES = {"recreational": (15, 25), "intermediate": (30, 40), "initial": (40, 50),
          "advanced": (50, 60)}
# Secondary graduation ranges are programme context, not transfers of prestige.
SECONDARY = {
    "classical_ballet": {"contemporary": (50, 70), "jazz": (40, 70)},
    "contemporary": {"classical_ballet": (40, 65), "jazz": (30, 60)},
    "musical_theatre": {"classical_ballet": (30, 60), "contemporary": (30, 60),
                         "jazz": (55, 75), "acting": (50, 75), "singing": (50, 75),
                         "commercial": (35, 65), "tap": (30, 65)},
    "jazz": {"classical_ballet": (35, 60), "contemporary": (40, 65), "commercial": (35, 65)},
}
YEAR_ANCHORS = ((0, 0), (.5, 1), (1, 3), (2, 5), (3, 7), (5, 10), (8, 12))


def norm(value):
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def discipline(value):
    value = "".join(c for c in unicodedata.normalize("NFKD", str(value or "")) if not unicodedata.combining(c))
    key = style_key(value)
    key = {"danzas_urbanas": "urban_dance", "ballroom_y_latinos": "ballroom_latin", "jazz_dance": "jazz"}.get(key, key)
    return ALIASES.get(key, key) if ALIASES.get(key, key) in STYLES else None


def research_reference(event):
    """Scope curricula by programme/campus; reuse company baselines per style.

    Productions and responsibilities stay on the individual credit. They do not
    require another institutional report for every role in the same company.
    """
    name = str(event.get("institution") or "").strip()
    if norm(name) in UNKNOWN:
        return ""
    fields = ("programme", "campus", "cohort") if event.get("kind") in {"vocational", "trainee", "short_course"} else ()
    context = [f"{key}: {str(event[key]).strip()}" for key in fields if norm(event.get(key)) not in UNKNOWN]
    return name + (" [" + "; ".join(context) + "]" if context else "")


def institution_for(reference, institutions):
    from institution_identity import reference_key
    found = [i for i in institutions if reference_key(reference) in {reference_key(i["name"]), *(reference_key(a) for a in i.get("aliases", []))}]
    if len(found) <= 1:
        return found[0] if found else None
    # Historic spellings of the SAME programme may coexist. Reuse substantiated
    # metadata per style; an owner correction always wins over an AI report.
    merged = {"name": reference, "aliases": [], "tiers": {}, "style_metadata": {}}
    for style in {s for i in found for s in i.get("tiers", {})}:
        def rank(institution):
            meta = institution.get("style_metadata", {}).get(style, {})
            usable = meta.get("context_confirmed") and (meta.get("training_depth") not in {None, "unknown", "none"} or type(meta.get("company_score")) is int)
            return bool(meta.get("locked")), bool(usable), norm(institution["name"]) == norm(reference), institution.get("updated_at", "")
        best = max(found, key=rank)
        merged["tiers"][style] = best.get("tiers", {}).get(style, "Unreviewed")
        merged["style_metadata"][style] = best.get("style_metadata", {}).get(style, {})
    return merged


def date_bounds(value, today):
    text = norm(value)
    if text in {"present", "current", "ongoing"}:
        return today, today
    try:
        if re.fullmatch(r"\d{4}", text):
            year = int(text)
            return date(year, 1, 1), date(year, 12, 31)
        if re.fullmatch(r"\d{4}-\d{2}", text):
            year, month = map(int, text.split("-"))
            return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
        parsed = date.fromisoformat(text)
        return parsed, parsed
    except (ValueError, TypeError):
        return None


def professional_duration(events, today):
    low, high, incomplete = [], [], False
    for e in events:
        if e.get("kind") not in {"professional", "soloist", "principal", "trainee"} or e.get("performing") is not True:
            continue
        start, end = date_bounds(e.get("start_date"), today), date_bounds(e.get("end_date"), today)
        if not start or not end:
            incomplete = True
            continue
        if start[0] > today:
            continue
        if end[1] < start[0]:
            incomplete = True
            continue
        incomplete |= start[0] != start[1] or end[0] != end[1]
        if min(end[0], today) > start[1]:
            low.append((start[1].toordinal(), min(end[0], today).toordinal()))
        high.append((start[0].toordinal(), min(end[1], today).toordinal()))
    def union(spans):
        merged = []
        for start, end in sorted(set(spans)):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            elif end >= start:
                merged.append((start, end))
        # A calendar-year contract should not lose a band through leap years.
        total = 0
        for start, end in merged:
            a, b = date.fromordinal(start), date.fromordinal(end)
            years = b.year - a.year
            anniversary = lambda y: date(y, a.month, min(a.day, calendar.monthrange(y, a.month)[1]))
            if anniversary(a.year + years) > b:
                years -= 1
            last, following = anniversary(a.year + years), anniversary(a.year + years + 1)
            total += years + (b-last).days / (following-last).days
        return round(total, 8)
    return {"years": union(low), "years_max": union(high), "incomplete": incomplete, "has_period": bool(high)}


def year_bonus(years):
    for (x1, y1), (x2, y2) in zip(YEAR_ANCHORS, YEAR_ANCHORS[1:]):
        if years <= x2:
            return y1 + max(0, years-x1)/(x2-x1)*(y2-y1)
    return 12


def bounded_score(raw):
    # Preserve differentiation near the ceiling; automatic estimates stop at 99.
    return max(1, min(99, round(raw if raw <= 90 else 90 + 10*(1-math.exp(-(raw-90)/10)))))


def responsibility_bonus(event, today):
    if event.get("kind") not in {"professional", "soloist", "principal"} or event.get("performing") is not True:
        return 0
    start = date_bounds(event.get("start_date"), today)
    if start and start[0] > today:
        return 0
    points = {"featured": 2, "soloist": 4, "principal": 6}.get(event.get("role_responsibility"), 4 if event.get("kind") == "soloist" else 6 if event.get("kind") == "principal" else 0)
    duration = professional_duration([event], today)
    return points if duration["years"] >= .5 else min(2, points)


def achievement_position(events):
    """Training achievements position a graduate inside a range, not above it."""
    seen, units = set(), 0
    if any(e.get("specialisation") == "declared" for e in events):
        units += 1
    elif any(e.get("specialisation") == "visual" for e in events):
        units += .5
    for e in events:
        key = norm(e.get("id")) if norm(e.get("id")) not in UNKNOWN else norm(" ".join(e.get("evidence", [])))
        if key in seen:
            continue
        seen.add(key)
        if e.get("kind") == "award":
                units += 2 if e.get("achievement_strength") in {"win", "exceptional"} else .5 if e.get("achievement_strength") == "participation" else 1
        elif e.get("kind") == "featured" or e.get("role_responsibility") in {"soloist", "principal"} and e.get("kind") == "student":
            units += 2 if e.get("role_responsibility") == "principal" else 1
        elif e.get("kind") == "short_course":
            units += .5
    return min(.9, .3 + units*.1)


def training_range(event, style, institution):
    if event.get("kind") == "short_course" and event.get("training_stage") in {"recreational", "intermediate"}:
        return STAGES[event["training_stage"]]
    meta = (institution or {}).get("style_metadata", {}).get(style, {})
    tier = (institution or {}).get("tiers", {}).get(style, "Unreviewed")
    from institution_curriculum import planned_only
    if not meta.get("locked") and planned_only(style, meta.get("sources", [])):
        return None
    if meta.get("origin") == "programme_reference" and not meta.get("locked"):
        if event.get("training_stage") == "graduated" and meta.get("completion_not_before"):
            completed = re.match(r"^(\d{4})", str(event.get("end_date") or ""))
            if not completed or int(completed[1]) < meta["completion_not_before"]:
                return None
        if meta.get("explicit_student_ranges") and event.get("training_stage") != "graduated":
            proposed = meta.get("student_ranges", {}).get(event.get("training_stage"))
            if (isinstance(proposed, list) and len(proposed) == 2
                    and all(type(n) is int for n in proposed) and 1 <= proposed[0] <= proposed[1] <= 100
                    and meta.get("context_confirmed")):
                return tuple(proposed)
            return None  # No generic fallback for an unverified subject/stage.
        allowed = meta.get("allowed_training_stages")
        if allowed is not None and event.get("training_stage") not in allowed:
            return None
        if meta.get("suppress_student_ranges") and event.get("training_stage") != "graduated":
            return None
    if (meta.get("origin") == "programme_reference" and not meta.get("locked")
            and event.get("training_stage") == "graduated" and meta.get("graduation_range_pending")):
        return None
    ballet = (institution or {}).get("style_metadata", {}).get("classical_ballet", {})
    if style == "jazz" and event.get("training_stage") == "graduated" and ballet.get("context_confirmed") and ballet.get("training_depth") == "specialist" and "classical_ballet" in ballet.get("primary_styles", []):
        if not meta.get("context_confirmed") or meta.get("training_depth") in {None, "unknown", "none"}:
            return (40, 40)  # Agreed limited-confidence ballet-graduate prior.
    if not institution or not (meta.get("context_confirmed") or meta.get("locked")):
        return None
    depth = meta.get("training_depth", "unknown")
    if style == "jazz" and event.get("training_stage") == "graduated" and "classical_ballet" in meta.get("primary_styles", []) and depth == "unknown":
        return (40, 40)  # Explicitly agreed provisional ballet-graduate prior.
    if depth in {"none", "unknown"}:
        return None
    stage = event.get("training_stage", "unknown")
    if stage in STAGES:
        lo, hi = STAGES[stage]
        if style == "jazz" and "classical_ballet" in meta.get("primary_styles", []):
            return {"initial": (30, 40), "advanced": (40, 60)}.get(stage, (lo, hi))
        offset = {"introductory": -15, "complementary": -10, "substantial": -5, "specialist": 0}[depth]
        return max(1, lo+offset), max(1, hi+offset)
    if stage != "graduated":
        return None
    # Explicit programme ranges are opt-in research references. They describe a
    # shared curriculum, independently of teaching depth or an individual major.
    # Existing reports and owner corrections retain their previous behaviour.
    proposed = meta.get("graduate_range")
    if (meta.get("origin") == "programme_reference" and meta.get("programme_reference_id")
            and not meta.get("locked") and isinstance(proposed, list) and len(proposed) == 2
            and all(type(n) is int for n in proposed) and 1 <= proposed[0] <= proposed[1] <= 100):
        return tuple(proposed)
    if depth == "specialist" or depth == "substantial" and style in meta.get("primary_styles", []):
        return {"A": (65, 75), "B": (60, 70), "C": (55, 65)}.get(tier)
    primary = meta.get("primary_styles", [])
    focus = "musical_theatre" if all(s in primary for s in ("jazz", "acting", "singing")) else primary[0] if len(primary) == 1 else None
    expected = SECONDARY.get(focus, {}).get(style)
    if focus == "classical_ballet" and style == "contemporary" and depth == "substantial":
        return {"C": (50, 60), "B": (55, 65), "A": (60, 70)}.get(tier)
    if focus == "classical_ballet" and style == "jazz":
        return (40, 55) if depth in {"introductory", "complementary"} else (50, 70)
    if depth in {"introductory", "complementary"}:
        return {"introductory": (10, 25), "complementary": (25, 40)}[depth]
    if expected:
        lo, hi = expected
        offset = {"C": 0, "B": 5, "A": 10}.get(tier)
        return (min(lo+offset, hi-5), min(hi, hi-10+offset)) if offset is not None else None
    return {"introductory": (10, 25), "complementary": (25, 40), "substantial": (40, 55)}.get(depth)


def ballet_programme(institution):
    """Programme context is not a declaration of the student's major/minor."""
    meta = (institution or {}).get("style_metadata", {}).get("classical_ballet", {})
    return bool((meta.get("context_confirmed") or meta.get("locked"))
                and meta.get("training_depth") == "specialist"
                and "classical_ballet" in meta.get("primary_styles", []))


def specialisation_basis(events):
    # Report personal focus separately from formal qualification/pathway. Neither
    # a researched school's focus nor its name establishes an individual's major.
    personal = [e for e in events if e.get("style_origin") == "cv"]
    if any(e.get("specialisation") == "declared" for e in personal):
        return "declared_cv_focus"
    if any(e.get("specialisation") == "visual" for e in personal):
        return "cv_emphasis"
    if any(e.get("kind") in {"professional", "soloist", "principal"} for e in personal):
        return "performing_evidence"
    if personal:
        return "cv_evidence"
    return "common_programme_curriculum"


def assess_artist(facts, institutions, today):
    from profile_fact_rules import cv_style_evidence, role_styles
    events = [copy.deepcopy(e) for e in facts.get("events", []) if e.get("evidence")]
    by_style, questions, pending = {s: [] for s in STYLES}, [], []
    for style, entry in cv_style_evidence(facts).items():
        by_style[style].append({**entry, "style_origin": "cv"})
    for event in events:
        direct = discipline(event.get("style"))
        for style in role_styles(event):
            by_style[style].append({**event, "style": style, "style_origin": "self_reported" if event.get("self_reported") else "cv"})
        ref = research_reference(event)
        institution = institution_for(ref, institutions) if ref else None
        if event.get("kind") in {"vocational", "trainee"}:
            if not institution:
                if ref:
                    pending.append({"name": ref, "style": direct or "programme"})
            else:
                supported = False
                for style in STYLES:
                    if style in STYLES and style != direct and training_range(event, style, institution):
                        by_style[style].append({**event, "style": style, "style_origin": "researched_programme", "specialisation": "unknown"})
                        supported = True
                if not supported and not direct:
                    pending.append({"name": ref, "style": "programme"})
            if event.get("training_stage", "unknown") == "unknown":
                questions.append({"id": "training_stage:"+str(event.get("id")), "question": "Did you complete this programme, or which stage did you reach?", "evidence": event["evidence"]})
        elif not role_styles(event) and event.get("kind") in {"professional", "soloist", "principal"}:
            # A company's repertoire does not prove the individual's disciplines.
            questions.append({"id": "credit_style:"+str(event.get("id")), "question": "Which disciplines did you actually perform in this credit?", "evidence": event["evidence"]})
    rows = []
    for style, own in sorted(by_style.items(), key=lambda pair: not bool(pair[1])):
        if not own:
            rows.append({"style":style,"score":None,"basis":"insufficient_evidence","importance":"not_applicable","confidence":"unknown","reason":"No confirmed training or performing evidence for this discipline.","evidence":[],"breakdown":{}})
            continue
        own = list({tuple(str(e.get(k, "")) for k in ("id", "kind", "institution", "programme", "production", "start_date", "end_date", "style", "style_origin")): e for e in own}.values())
        candidates, details, limited = [], [], False
        for e in own:
            ref = research_reference(e)
            inst = institution_for(ref, institutions) if ref else None
            meta = (inst or {}).get("style_metadata", {}).get(style, {})
            kind = e.get("kind")
            professional_trainee = kind == "trainee" and e.get("performing") is True and type(meta.get("company_score")) is int
            if kind in {"vocational", "trainee", "short_course"} and not professional_trainee:
                band = training_range(e, style, inst)
                if band:
                    mentioned_jazz = (style == "jazz" and e.get("training_stage") == "graduated"
                                      and ballet_programme(inst)
                                      and any(a.get("style_origin") == "cv" for a in own))
                    if mentioned_jazz:
                        band = (50, 70)
                    position = achievement_position([a for a in own if a.get("kind") not in {"professional", "soloist", "principal"}])
                    if mentioned_jazz and position == .3:
                        position = 0
                    base = band[0] + (band[1]-band[0])*position
                    candidates.append(base)
                    details.append({"basis": "training", "institution": ref, "range": list(band), "base": round(base, 2), "origin": e.get("style_origin"), "specialisation_basis": specialisation_basis(own), "formal_major_minor": "not_required", "research_method": meta.get("verification", {}).get("method", "direct_page")})
                    if meta.get("programme_reference_id"):
                        details[-1].update(programme_reference_id=meta["programme_reference_id"], curriculum_scope=meta.get("scope", ""))
                    limited |= band == (40, 40) or not meta.get("context_confirmed") or meta.get("confidence") in {"unknown", "limited"}
                elif ref:
                    pending.append({"name": ref, "style": style})
            elif kind in {"professional", "soloist", "principal", "trainee"} and e.get("performing") is True:
                start = date_bounds(e.get("start_date"), today)
                if start and start[0] > today:
                    continue
                company = meta.get("company_score")
                if professional_trainee and type(company) is int:
                    company = max(1, company-12)
                if type(company) is int and (meta.get("context_confirmed") or meta.get("locked")):
                    period = professional_duration([e], today)
                    exposure = min(1, period["years"])
                    # A brief credit cannot inherit a full sustained company level.
                    base = min(company, 45 + max(0, company-45)*(.25+.75*exposure))
                    if e.get("role_responsibility") == "background":
                        base = min(base, 40)
                    candidates.append(base)
                    details.append({"basis": "professional", "institution": ref, "company_level": company, "base": round(base, 2), "research_method": meta.get("verification", {}).get("method", "direct_page")})
                    limited |= period["incomplete"] or not period["has_period"] or meta.get("confidence") in {"limited", "unknown"}
                elif ref:
                    pending.append({"name": ref, "style": style})
        time = professional_duration([e for e in own if e.get("role_responsibility") != "background"], today)
        years = year_bonus(time["years"])
        responsibility = max((responsibility_bonus(e, today) for e in own), default=0)
        unresolved = any(p["style"] == "programme" for p in pending) or any(p["style"] == style for p in pending if p["name"] in {research_reference(e) for e in own})
        score = bounded_score(max(candidates)+years+responsibility) if candidates else None
        provisional = score is None and any(e.get("kind") == "listed" and e.get("self_reported") is True for e in own)
        if provisional:
            score = 40
            limited = True
            details.append({"basis": "self_reported", "base": 40, "verified": False})
        if not candidates and not unresolved and not provisional:
            questions.append({"id": "style_evidence:"+style, "question": f"What training or performing experience do you have in {style.replace('_', ' ')}?", "evidence": list(dict.fromkeys(q for e in own for q in e.get("evidence", [])))[:3]})
        rows.append({"style": style, "score": score, "basis": "self_reported" if provisional else "career_evidence" if score else "research_pending" if unresolved else "insufficient_evidence",
                     "importance": "not_applicable", "confidence": "unknown" if score is None else "limited" if limited or unresolved or time["incomplete"] else "moderate",
                     "reason": "Provisional 40: performer-confirmed comfort only; no technical level or professional experience verified." if provisional else f"Best substantiated base {round(max(candidates), 2) if candidates else 'unknown'}; relevant professional time +{years:.2f}; responsibility +{responsibility}.",
                     "evidence": list(dict.fromkeys(q for e in own for q in e.get("evidence", [])))[:3],
                     "breakdown": {"evidence_bases": details, "year_bonus": round(years, 2), "role_bonus": responsibility, "duration": time}})
    duration = professional_duration(events, today)
    return {"styles": rows, "experience": {"score": None, **duration}, "questions": questions,
            "research_pending": list({(p["name"], p["style"]): p for p in pending}.values()), "rubric_version": VERSION,
            "calculation_policy": CALCULATION_POLICY}
