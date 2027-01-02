"""Shared, pure curriculum-reference resolution for real Artist DNA.

No networking, research jobs, profile writes or matching activation. Stored source
facts remain separate from the canonical calculation view and its provenance.
"""
import copy
import hashlib
import json
import re
import unicodedata
from datetime import date

from career_dna import STYLES, assess_artist, research_reference
from institution_identity import qualification_terms, reference_key
from programme_reference_data import ACTIVE_IDS, REFERENCES, PLANNED_REFERENCES


def key(value):
    value = unicodedata.normalize("NFKD", str(value or "")).casefold()
    return " ".join(re.findall(r"\w+", "".join(c for c in value if not unicodedata.combining(c))))


def library():
    return copy.deepcopy([r for r in REFERENCES if r["id"] in ACTIVE_IDS])


def planned_library():
    return copy.deepcopy(PLANNED_REFERENCES)


def library_revision():
    return hashlib.sha256(json.dumps(library(), sort_keys=True).encode()).hexdigest()


def reference_for(event, references=None):
    candidates = []
    for base in references if references is not None else library():
        common = {k: v for k, v in base.items() if k != "variants"}
        candidates.append(common)
        for variant in base.get("variants", []):
            candidates.append({**common, **variant})
    for item in candidates:
        if item.get("calculation_enabled") is False:
            continue
        if event.get("kind") not in item.get("accepted_kinds", ["vocational"]):
            continue
        if event.get("kind") == "trainee" and event.get("paid") is True:
            continue  # A paid engagement must not be silently reclassified.
        if key(event.get("institution")) not in {key(a) for a in item["school_aliases"]}:
            continue
        programme = qualification_terms(event.get("programme"))
        if not programme or programme not in [qualification_terms(a) for a in item["programme_aliases"]]:
            continue
        if key(event.get("campus")) not in {key(a) for a in item["campus_aliases"]}:
            continue
        lo, hi = item["years"]
        cohort = str(event.get("cohort") or "")
        if key(cohort) not in {"", "unknown", "not specified"}:
            years = [int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", cohort)]
            for start, end in re.findall(r"\b((?:19|20)\d{2})\s*[/–-]\s*(\d{2})\b", cohort):
                y = int(start) // 100 * 100 + int(end)
                years.append(y + (100 if y < int(start) else 0))
            if not years or any(y < lo or y > hi for y in years):
                continue
        end = re.match(r"^(\d{4})(?:-|$)", str(event.get("end_date") or ""))
        start = re.match(r"^(\d{4})(?:-|$)", str(event.get("start_date") or ""))
        if item.get("requires_dated_evidence") and not end and key(cohort) in {"", "unknown", "not specified"}:
            continue
        if end and not lo <= int(end[1]) <= hi:
            continue
        if start and int(start[1]) > hi:
            continue
        if start and end and int(start[1]) > int(end[1]):
            continue
        if item.get("minimum_completion_years") and event.get("training_stage") == "graduated":
            if start and end and int(end[1]) - int(start[1]) < item["minimum_completion_years"]:
                continue  # Do not bind a contradictory shorter course to a three-year diploma.
        # Unknown dates do not establish a new historical/future cohort. They
        # permit only the limited-confidence common reference, with scope shown.
        return item
    return None


def reference_from_name(name, references, context=None):
    raw = str(name or "")
    fields = dict(re.findall(r"(programme|campus|cohort):\s*([^;\]]+)", raw))
    if context and "cohort" not in fields:
        cohort = context.get("cohort")
        if key(cohort) in {"", "unknown", "not specified"}:
            cohort = str(context.get("end_date") or "")[:4]
        if re.match(r"^\d{4}", str(cohort or "")):
            fields["cohort"] = cohort
    return reference_for({"kind": "vocational", "institution": raw.split("[", 1)[0].strip(), **fields}, references)


def relevant_institutions(facts, institutions):
    references = library()
    wanted = {reference_key(e.get("institution")) for e in facts.get("events", [])} | {reference_key(research_reference(e)) for e in facts.get("events", [])}
    matched = [(e, r) for e in facts.get("events", []) if (r := reference_for(e, references))]
    selected = []
    for inst in institutions:
        names = [inst["name"], *inst.get("aliases", [])]
        if wanted & {reference_key(n) for n in names} or any(reference_from_name(n, [ref], event) for n in names for event, ref in matched):
            selected.append(inst)
    return selected


def curriculum_only_quote(quote):
    return bool(re.search(r"\b(?:curriculum|syllabus|programme|program|course|school)\b.{0,70}\b(?:includes?|covers?|offers?|teaches?|taught)\b|\bstudents (?:study|train|learn)\b", quote, re.I)) and not re.search(r"\b(?:I|my)\b", quote, re.I)


def audit(facts, references, today=None):
    prepared, issues = copy.deepcopy(facts), []
    for event in prepared.get("events", []):
        ref = reference_for(event, references)
        if not ref:
            continue
        quotes = event.get("evidence", [])
        jazz = [q for q in quotes if re.search(r"\bjazz\b", q, re.I)]
        if key(event.get("style")) == "jazz" and jazz and all(curriculum_only_quote(q) for q in jazz):
            event["style"] = "unknown"
            issues.append({"event_id": event.get("id"), "field": "style", "reason": "curriculum_is_not_individual_evidence"})
        if "training_stage" in event.get("confirmed_fields", []):
            event.pop("stage_conflict", None)
            continue  # Recorded performer confirmation takes precedence.
        text = " ".join(quotes)
        incomplete = bool(re.search(r"not (?:yet )?(?:graduated|completed)|currently (?:in|studying|enrolled)|(?:first|second)[- ]year student|(?:programme|diploma) (?:is )?not yet completed", text, re.I))
        positive = re.sub(r"not (?:yet )?(?:graduated|completed)", "", text, flags=re.I)
        complete = bool(re.search(r"\bgraduated\b|\bcompleted (?:the )?(?:Trinity Level 6 Diploma|Level 6 Diploma in Professional Dance)\b", positive, re.I))
        stage = event.get("training_stage")
        end = str(event.get("end_date") or "")
        future_completion = False
        if today and stage == "graduated" and re.fullmatch(r"\d{4}(?:-\d{2})?(?:-\d{2})?", end):
            try:
                future_completion = date.fromisoformat((end + "-01-01")[:10]) > today
            except ValueError:
                pass
        impossible_award = (stage == "graduated" and ref.get("first_graduation_year")
                            and re.match(r"^\d{4}", end) and int(end[:4]) < ref["first_graduation_year"])
        if impossible_award or future_completion or (stage == "graduated" and incomplete) or (stage in {"initial", "advanced"} and complete) or (complete and incomplete):
            event["training_stage"] = "unknown"
            event["stage_conflict"] = {"proposed_stage": stage, "evidence": list(quotes)}
            issues.append({"event_id": event.get("id"), "field": "training_stage", "reason": "award_before_first_cohort" if impossible_award else "future_completion" if future_completion else "source_stage_conflict"})
    return prepared, issues


def record_for(ref, event, cached):
    name = research_reference(event)
    record = {"name": name, "aliases": [], "tiers": {}, "style_metadata": {}}
    for style in STYLES:
        band = ref["graduate_ranges"].get(style)
        pending = ref["pending_styles"].get(style)
        depth = ref.get("training_depths", {}).get(style, "specialist" if style in ref["primary_styles"] else "substantial" if band else "complementary" if pending else "unknown")
        confirmed = depth != "unknown"
        meta = {"origin": "programme_reference", "programme_reference_id": ref["id"],
                "confidence": ref["confidence"], "locked": False, "context_confirmed": confirmed,
                "training_depth": depth, "primary_styles": ref["primary_styles"],
                "graduate_range": band, "graduation_range_pending": bool(pending) or (not ref["terminal_award_verified"] and not ref.get("completion_based_ranges")),
                "sources": ref["sources"], "scope": ref["note"],
                "verification": {"method": "curated_dot_programme_reference"}}
        meta["allowed_training_stages"] = ref.get("subject_stages", {}).get(style)
        meta["suppress_student_ranges"] = ref.get("suppress_student_ranges", False)
        meta["explicit_student_ranges"] = "student_ranges" in ref
        meta["student_ranges"] = ref.get("student_ranges", {}).get(style, {})
        meta["confidence"] = ref.get("style_confidence", {}).get(style, ref["confidence"])
        meta["completion_not_before"] = ref.get("style_completion_not_before", {}).get(style)
        record["tiers"][style] = "B" if band else "Unreviewed"
        record["style_metadata"][style] = meta
        # Equivalent exact diploma reports can carry owner corrections; never
        # borrow locks from another programme, campus or explicitly different cohort.
        candidates = []
        for inst in cached:
            for candidate in [inst["name"], *inst.get("aliases", [])]:
                candidate_ref = reference_from_name(candidate, [ref], event)
                if candidate_ref and candidate_ref["id"] == ref["id"] and candidate_ref.get("variant") == ref.get("variant"):
                    raw_cohort = re.search(r"cohort:\s*([^;\]]+)", candidate)
                    if raw_cohort and key(raw_cohort[1]) != key(event.get("cohort")):
                        continue
                    owner = inst.get("style_metadata", {}).get(style, {})
                    if owner.get("locked"):
                        candidates.append((inst.get("updated_at", ""), inst, owner))
        if candidates:
            _, chosen, owner = max(candidates, key=lambda c: c[0])
            record["style_metadata"][style] = copy.deepcopy(owner)
            record["tiers"][style] = chosen.get("tiers", {}).get(style, "Unreviewed")
    return record


def prepare(facts, institutions, references=None, today=None):
    references = references if references is not None else library()
    audited, issues = audit(facts, references, today)
    calculated = copy.deepcopy(audited)
    if any(reference_for(e, references) for e in calculated.get("events", [])):
        for ability in calculated.get("abilities", []):
            ability["evidence"] = [q for q in ability.get("evidence", []) if not curriculum_only_quote(q)]
    events, records, seen, used = [], {}, {}, []
    for event in calculated.get("events", []):
        ref = reference_for(event, references)
        if not ref or not event.get("evidence"):
            events.append(event)
            continue
        original = copy.deepcopy(event)
        event.update(institution=ref["school"], programme=ref["programme"], campus=ref["campus"])
        if ref.get("requires_dated_evidence") and key(event.get("cohort")) in {"", "unknown", "not specified"}:
            # Keep historical curriculum versions distinct in report/cache keys.
            event["cohort"] = str(event.get("end_date", ""))[:4]
        if event.get("kind") == "trainee":
            event["kind"] = "vocational"  # Finishing-course context, not employment.
            event["performing"] = False
        event["programme_reference_id"] = ref["id"]
        event["reference_trace"] = [original]
        canonical = research_reference(event)
        records.setdefault(canonical, record_for(ref, event, institutions))
        trace = {"event_id": event.get("id"), "reference_id": ref["id"], "canonical_reference": canonical,
                 "variant": ref.get("variant"),
                 "original_reference": research_reference(original), "source_period": ref["years"],
                 "source_report": ref.get("source_report"), "source_report_sha256": ref.get("source_report_sha256"),
                 "pending_styles": ref["pending_styles"], "scope": ref["note"], "sources": ref["sources"]}
        used.append(trace)
        comparable = {k: v for k, v in event.items() if k not in {"id", "evidence", "evidence_sources", "reference_trace"}}
        identity = json.dumps(comparable, sort_keys=True)
        complete = all(key(event.get(k)) not in {"", "unknown", "not specified"} for k in ("start_date", "end_date", "training_stage"))
        previous = seen.get(identity) if complete else None
        if previous is not None:
            previous["evidence"] = list(dict.fromkeys([*previous["evidence"], *event["evidence"]]))
            previous["reference_trace"].append(original)
        else:
            events.append(event)
            if complete:
                seen[identity] = event
    calculated["events"] = events
    # Supersede stale AI curriculum for these exact programmes; owner metadata
    # was carried across above. Other employers/programmes keep their reports.
    used_ids = {u["reference_id"] for u in used}
    contexts = [(e, r) for e in events if (r := reference_for(e, references)) and r["id"] in used_ids]
    cache = [i for i in institutions if not any(reference_from_name(n, [ref], event)
             for n in [i["name"], *i.get("aliases", [])] for event, ref in contexts)]
    return calculated, audited, [*cache, *records.values()], used, issues


def assess(facts, institutions, today):
    calculated, audited, reports, used, issues = prepare(facts, institutions, today=today)
    result = assess_artist(calculated, reports, today)
    result.update(programme_references=used, programme_reference_checks=issues,
                  programme_library_revision=library_revision())
    # Only unresolved source-stage conflicts affect the confirmation view.
    # Canonical aliases and filtered curriculum mentions never overwrite CV facts.
    confirmation = copy.deepcopy(facts)
    for original, checked in zip(confirmation.get("events", []), audited.get("events", [])):
        if checked.get("training_stage") == "unknown" and checked.get("stage_conflict"):
            original.update(training_stage="unknown", stage_conflict=checked["stage_conflict"])
    result["confirmation_facts"] = confirmation
    return result
