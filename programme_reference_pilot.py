"""KS common-curriculum pilot: pure reference binding and fictional profiles.

Not registered in production profile assessment, research cache or matching.
The read-only routes expose only these predefined fictional cases. No CV input,
account identifier, network requests, provider calls or storage writes accepted.
"""
import copy
import json
import re
import unicodedata
from datetime import date

from career_dna import VERSION, assess_artist, bounded_score, research_reference, training_range

REFERENCE_ID = "ks-dance-trinity-level-6-common-v1"
REFERENCE_NAME = "KS Dance [programme: Trinity Level 6 Diploma in Professional Dance; campus: Warrington]"
SCHOOL_ALIASES = ("KS Dance", "KS Dance Ltd", "KSDance Warrington", "Kate Simmons Dance")
PROGRAMME_ALIASES = ("Trinity Level 6 Diploma in Professional Dance", "Trinity Level 6 Diploma", "Level 6 Diploma in Professional Dance")
CAMPUS_ALIASES = ("", "unknown", "Warrington", "Warrington UK", "Warrington United Kingdom")
RANGES = {"classical_ballet": [60, 70], "contemporary": [55, 65], "jazz": [40, 55]}
SOURCES = [{"url": "https://files.ofsted.gov.uk/v1/file/50188361",
          "quote": "a relevant core curriculum of classical ballet, contemporary and jazz dance",
          "source_period": "18–20 May 2022", "retrieval": "direct_document"},
           {"url": "https://ksd-online.co.uk/wp-content/uploads/2022/05/COURSE-DESCRIPTION-21-22.pdf",
            "quote": "Key + Supporting Skills in the 3 main dance genres: Classical Ballet, Jazz and Contemporary",
            "source_period": "2021/22", "retrieval": "submitted_in_dot_report"},
           {"url": "https://ksd-online.co.uk/level-6-performers-course/",
            "quote": "Students major and minor in the 3 main genre; Ballet, Jazz and Contemporary",
            "source_period": "2026 indexed offer", "retrieval": "indexed_only_in_dot_report"}]
ROUNDING_POLICY = "Nearest integer, ties to even (Python round): 44.5 → 44; 45.5 → 46. Scores above 90 first use the career rubric's existing soft ceiling."


def key(value):
    value = unicodedata.normalize("NFKD", str(value or "")).casefold()
    value = "".join(c for c in value if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", value))


def matches_reference(event):
    if event.get("kind") != "vocational":
        return False
    if key(event.get("institution")) not in {key(a) for a in SCHOOL_ALIASES}:
        return False
    if key(event.get("programme")) not in {key(a) for a in PROGRAMME_ALIASES}:
        return False
    if key(event.get("campus")) not in {key(a) for a in CAMPUS_ALIASES}:
        return False
    # This pilot is scoped to the cited historic/current research window. Do not
    # silently project the same curriculum onto an explicitly different cohort.
    cohort = str(event.get("cohort") or "").strip()
    if key(cohort) not in {"", "unknown"}:
        years = [int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", cohort)]
        for start, end in re.findall(r"\b((?:19|20)\d{2})\s*[/–-]\s*(\d{2})\b", cohort):
            inferred = int(start) // 100 * 100 + int(end)
            years.append(inferred + (100 if inferred < int(start) else 0))
        if not years or any(y < 2021 or y > 2026 for y in years):
            return False
    for field in ("start_date", "end_date"):
        match = re.match(r"^(\d{4})(?:-|$)", str(event.get(field) or ""))
        if match and not 2021 <= int(match[1]) <= 2026:
            return False
    return True


def reference_record(name=REFERENCE_NAME, aliases=()):
    return {"name": name, "aliases": list(aliases), "tiers": {s: "B" for s in RANGES},
            "style_metadata": {s: {
                "origin": "programme_reference", "programme_reference_id": REFERENCE_ID,
                "context_confirmed": True, "locked": False, "confidence": "limited",
                "primary_styles": ["classical_ballet"],
                "training_depth": "specialist" if s == "classical_ballet" else "substantial",
                "graduate_range": list(band), "sources": copy.deepcopy(SOURCES),
                "verification": {"method": "dot_research_pilot"},
            } for s, band in RANGES.items()}}


def bind_reference(facts):
    """Bind exact diploma aliases; deduplicate only provably identical periods.

    Separate attendance periods, stages and cohorts never collapse. Original
    events/evidence remain in the trace; the source facts are not mutated.
    """
    prepared = copy.deepcopy(facts)
    bound, reports, duplicate_keys = [], {}, {}
    for event in prepared.get("events", []):
        if not event.get("evidence") or not matches_reference(event):
            bound.append(event)
            continue
        original = copy.deepcopy(event)
        event.update(institution="KS Dance", programme=PROGRAMME_ALIASES[0], campus="Warrington")
        event["programme_reference_id"] = REFERENCE_ID
        event["reference_trace"] = [original]
        reference = research_reference(event)
        report = reports.setdefault(reference, reference_record(reference))
        original_ref = research_reference(original)
        if original_ref not in report["aliases"]:
            report["aliases"].append(original_ref)
        # Unknown dates/stage do not prove that two credits are duplicates.
        period = tuple(str(event.get(k) or "").strip() for k in ("start_date", "end_date", "training_stage"))
        complete = all(key(v) not in {"", "unknown", "not specified"} for v in period)
        comparable = {k: v for k, v in event.items() if k not in {"id", "evidence", "evidence_sources", "reference_trace"}}
        identity = (REFERENCE_ID, json.dumps(comparable, sort_keys=True))
        previous = duplicate_keys.get(identity) if complete else None
        if previous is not None:
            previous["reference_trace"].append(original)
            previous["evidence"] = list(dict.fromkeys([*previous["evidence"], *event["evidence"]]))
        else:
            bound.append(event)
            if complete:
                duplicate_keys[identity] = event
    prepared["events"] = bound
    return prepared, list(reports.values())


def curriculum_only_quote(quote):
    return bool(re.search(r"\b(?:curriculum|syllabus|programme|program|course|school)\b.{0,70}\b(?:includes?|covers?|offers?|teaches?|taught)\b|\bstudents (?:study|train|learn)\b", quote, re.I)) and not re.search(r"\b(?:I|my)\b", quote, re.I)


def audit_pilot_inputs(facts):
    """Conservative pilot checks of explicit source/field contradictions.

    These checks are NOT a complete CV text interpreter or an extraction test.
    They do not run against saved user profiles. Ambiguity is held for a question
    rather than treating a contradictory structured graduation field as proof.
    """
    prepared = copy.deepcopy(facts)
    issues = []
    for event in prepared.get("events", []):
        jazz_quotes = [q for q in event.get("evidence", []) if re.search(r"\bjazz\b", q, re.I)]
        if key(event.get("style")) == "jazz" and jazz_quotes and all(curriculum_only_quote(q) for q in jazz_quotes):
            event["style"] = "unknown"
            issues.append({"event_id": event.get("id"), "field": "style", "reason": "curriculum_is_not_individual_evidence", "action": "use_shared_curriculum_only"})
        if not matches_reference(event):
            continue
        text = " ".join(event.get("evidence", []))
        # Explicit educational statements only; completing year one is not
        # completing the diploma. Neither a title nor a syllabus proves graduation.
        incomplete = bool(re.search(r"not (?:yet )?(?:graduated|completed)|currently (?:in|studying|enrolled)|(?:first|second)[- ]year student|(?:programme|diploma) (?:is )?not yet completed", text, re.I))
        without_negations = re.sub(r"not (?:yet )?(?:graduated|completed)", "", text, flags=re.I)
        complete = bool(re.search(r"\bgraduated\b|\bcompleted (?:the )?(?:Trinity Level 6 Diploma|Level 6 Diploma in Professional Dance)\b", without_negations, re.I))
        stage = event.get("training_stage")
        if ((stage == "graduated" and incomplete) or (stage in {"initial", "advanced"} and complete)
                or (complete and incomplete)):
            event["training_stage"] = "unknown"
            event["stage_conflict"] = {"proposed_stage": stage, "evidence": list(event.get("evidence", []))}
            issues.append({"event_id": event.get("id"), "field": "training_stage", "reason": "source_stage_conflict", "action": "ask_for_confirmation"})
    abilities = []
    for ability in prepared.get("abilities", []):
        quotes = [q for q in ability.get("evidence", []) if isinstance(q, str) and q.strip()]
        personal = [q for q in quotes if not curriculum_only_quote(q)]
        if quotes and not personal:
            issues.append({"ability": ability.get("name"), "reason": "curriculum_is_not_individual_evidence", "action": "use_shared_curriculum_only"})
        else:
            abilities.append({**ability, "evidence": personal})
    prepared["abilities"] = abilities
    return prepared, issues


def evaluate(facts, today, institutions=()):
    audited, issues = audit_pilot_inputs(facts)
    prepared, references = bind_reference(audited)
    # The same production arithmetic is exercised with isolated reference data.
    # Existing owner-locked reports, if explicitly supplied to a local test, win.
    result = assess_artist(prepared, [*institutions, *references], today)
    result["rounding_policy"] = ROUNDING_POLICY
    result["input_checks"] = issues
    return {"assessment": result, "facts": prepared, "references": references, "input_checks": issues}


def fictional_training(**changes):
    event = {"id": "fictional-diploma", "kind": "vocational", "style": "unknown",
            "institution": "KS Dance", "programme": "Trinity Level 6 Diploma",
            "campus": "unknown", "cohort": "unknown", "training_stage": "graduated",
            "start_date": "2021-09-01", "end_date": "2024-07-01", "performing": False,
            "paid": False, "specialisation": "unknown", "role_responsibility": "unknown",
            **changes}
    if "evidence" not in changes:
        programme, institution = event["programme"], event["institution"]
        stage = event["training_stage"]
        if stage == "initial":
            quote = f"Fictional dancer completed the first year of {programme} at {institution}; not yet graduated."
            if "end_date" not in changes:
                event["end_date"] = "2022-07-01"
        elif stage == "advanced":
            quote = f"Fictional dancer completed the advanced second year of {programme} at {institution}; programme not yet completed."
            if "end_date" not in changes:
                event["end_date"] = "2023-07-01"
        else:
            quote = f"Fictional dancer graduated from {programme} at {institution}, 2021–2024."
        event["evidence"] = [quote]
    return event


def fictional_facts(events, abilities=()):
    return {"engine_version": VERSION, "provenance": "source_checked", "events": events,
            "abilities": list(abilities), "conditions": []}


def pilot_report():
    """Run fixed fictional cases, returning calculations AND explicit checks."""
    today = date(2027, 1, 1)  # Reproducible; no real user or current-date dependence.
    cases = []

    def run(identifier, title, facts):
        result = evaluate(facts, today)
        rows = {r["style"]: r for r in result["assessment"]["styles"]}
        item = {"id": identifier, "title": title, "checks": [], "input": facts, **result}
        cases.append(item)
        return item, rows

    def check(case, name, passed):
        case["checks"].append({"name": name, "passed": bool(passed)})

    a, rows = run("graduate", "Graduate without major/minor", fictional_facts([fictional_training()]))
    for style, band in RANGES.items():
        check(a, f"{style}: shared graduate range {band[0]}–{band[1]}",
              band[0] <= rows[style]["score"] <= band[1]
              and rows[style]["breakdown"]["evidence_bases"][0]["range"] == band)
    check(a, "Major/minor is not requested", not any(re.search(r"major|minor", str(q), re.I) for q in a["assessment"]["questions"]))
    check(a, "Rounding is documented: 44.5 → 44; 45.5 → 46", bounded_score(44.5) == 44 and bounded_score(45.5) == 46)

    aliases = [fictional_training(evidence_sources=[{"id": "fictional-cv", "type": "cv"}]),
               fictional_training(id="fictional-alias", institution="Kate Simmons Dance", programme=PROGRAMME_ALIASES[0], campus="Warrington, UK",
                   evidence=["Fictional certificate: Kate Simmons Dance awarded the Trinity Level 6 Diploma in Professional Dance to this fictional dancer in July 2024."],
                   evidence_sources=[{"id": "fictional-certificate", "type": "qualification_certificate"}])]
    a, rows = run("aliases", "Equivalent diploma names, one training credit", fictional_facts(aliases))
    check(a, "Same canonical reference", len(a["references"]) == 1 and a["references"][0]["style_metadata"]["jazz"]["programme_reference_id"] == REFERENCE_ID)
    check(a, "One credit; both source events preserved", len(a["facts"]["events"]) == 1 and len(a["facts"]["events"][0]["reference_trace"]) == 2)
    numbers = lambda result: {r["style"]: r["score"] for r in result["styles"]}
    check(a, "Same scores as one diploma", numbers(a["assessment"]) == numbers(cases[0]["assessment"]))
    trace = a["facts"]["events"][0]["reference_trace"]
    check(a, "Different source documents and quotations preserved", trace[0]["evidence"] != trace[1]["evidence"] and trace[0]["evidence_sources"] != trace[1]["evidence_sources"])

    jazz = {"name": "jazz", "present": True, "evidence": ["Fictional dancer performed a Jazz solo in the student showcase and attended weekly Jazz classes outside the diploma."]}
    a, rows = run("individual-jazz", "Graduate with individual Jazz evidence", fictional_facts([fictional_training()], [jazz]))
    check(a, "Individual Jazz uses 50–70", 50 <= rows["jazz"]["score"] <= 70 and rows["jazz"]["breakdown"]["evidence_bases"][0]["range"] == [50, 70])
    base_jazz = next(r for r in cases[0]["assessment"]["styles"] if r["style"] == "jazz")
    check(a, "School alone did not use 50–70", base_jazz["breakdown"]["evidence_bases"][0]["range"] == [40, 55])

    for stage in ("initial", "advanced"):
        a, rows = run(stage, f"Student: {stage}", fictional_facts([fictional_training(training_stage=stage)]))
        inst = a["references"][0]
        for style in RANGES:
            expected = training_range(fictional_training(training_stage=stage), style, inst)
            check(a, f"{style}: existing {stage} student rule", rows[style]["breakdown"]["evidence_bases"][0]["range"] == list(expected) and expected != tuple(RANGES[style]))

    excluded = [fictional_training(id="fictional-dde", programme="ISTD Level 4 Diploma in Dance Education", kind="teaching", evidence=["Fictional dancer studied the ISTD Level 4 Diploma in Dance Education as teacher training at KS Dance."]),
                fictional_training(id="fictional-junior", programme="Junior School", training_stage="initial", evidence=["Fictional dancer attended KS Dance Junior School; not the professional diploma."]),
                fictional_training(id="fictional-allegrodance", institution="Allegrodance Touring Company", programme="Student tour", kind="student", style="classical_ballet", performing=True, evidence=["Fictional dancer performed with Allegrodance on a student tour during college training, not under a professional contract."])]
    a, rows = run("non-equivalent", "DDE, junior school and student Allegrodance tour", fictional_facts(excluded))
    check(a, "None becomes the Level 6 diploma", not a["references"] and not any(e.get("programme_reference_id") for e in a["facts"]["events"]))
    check(a, "No invented graduate scores", all(r["score"] is None for r in rows.values()))
    check(a, "No professional performing time", a["assessment"]["experience"]["years"] == 0)

    for identifier, stage, quote in (
        ("conflict-graduate", "graduated", "Fictional dancer is currently in the first year of Trinity Level 6 Diploma at KS Dance; not yet graduated."),
        ("conflict-student", "initial", "Fictional dancer graduated from Trinity Level 6 Diploma at KS Dance in July 2024."),
    ):
        a, rows = run(identifier, "Contradictory CV evidence and stage: " + stage, fictional_facts([fictional_training(training_stage=stage, evidence=[quote])]))
        check(a, "Contradiction is held for confirmation", a["facts"]["events"][0]["training_stage"] == "unknown" and bool(a["input_checks"]))
        check(a, "No unsupported graduate or student scores", all(r["score"] is None for r in rows.values()))
        check(a, "One targeted training-stage question", any(str(q.get("id", "")).startswith("training_stage:") for q in a["assessment"]["questions"]))

    curriculum = {"name": "jazz", "present": True, "evidence": ["KS Dance curriculum includes Jazz.", "The school teaches Jazz as part of its course."]}
    a, rows = run("curriculum-only-jazz", "Repeated curriculum wording is not individual Jazz evidence", fictional_facts([fictional_training()], [curriculum]))
    check(a, "Shared Jazz range remains 40–55", rows["jazz"]["breakdown"]["evidence_bases"][0]["range"] == [40, 55] and rows["jazz"]["score"] == 44)
    check(a, "Curriculum evidence is flagged, not promoted to personal proficiency", any(i["reason"] == "curriculum_is_not_individual_evidence" for i in a["input_checks"]))

    for case in cases:
        case["passed"] = all(c["passed"] for c in case["checks"])
        case["scores"] = [{"style": r["style"], "score": r["score"], "confidence": r["confidence"],
                           "breakdown": r["breakdown"]} for r in case["assessment"]["styles"] if r["score"] is not None]
    from programme_reference_data import ACTIVE_IDS
    return {"pilot": REFERENCE_ID, "pilot_revision": 2, "synthetic_only": True, "production_enabled": False,
            "reference_active_in_private_dna": REFERENCE_ID in ACTIVE_IDS,
            "proposal_status": "pending_review", "reference": reference_record(),
            "source_periods": ["2021/22 course description", "May 2022 inspection", "2026 indexed offer"],
            "scope_note": "Proposed curriculum ranges, limited confidence. No real profiles, ratings, proposals or matching changed.",
            "rounding_policy": ROUNDING_POLICY,
            "as_of": today.isoformat(), "cases": cases, "passed": all(c["passed"] for c in cases)}


def register(app, Reader, OwnerUser):
    from fastapi.responses import JSONResponse

    def response():
        return JSONResponse(pilot_report(), headers={"Cache-Control": "private, no-store"})

    @app.get("/research/scoring-pilots/ks-dance")
    def research_pilot(user: Reader):
        return response()

    @app.get("/admin/scoring-pilots/ks-dance")
    def owner_pilot(owner: OwnerUser):
        return response()
