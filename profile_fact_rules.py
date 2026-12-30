"""Source-led profile question catalogue. Never infers a performer's level."""
import re

STYLE_OPTIONS = ["Ballet", "Contemporary", "Jazz", "Commercial", "Urban dance", "Ballroom and Latin", "Tap", "Acting", "Singing", "Acrobatics"]
TRAINING_OPTIONS = ["Recreational/basic", "Intermediate classes", "Initial professional stage", "Advanced professional stage", "Graduated"]
KIND_OPTIONS = ["Paid professional performance", "Unpaid professional performance", "Student performance", "Teaching / non-performing work"]


def cv_style_evidence(facts):
    from career_dna import discipline
    found = {}
    for ability in facts.get("abilities", []):
        style = discipline(ability.get("name"))
        quotes = [q for q in ability.get("evidence", []) if isinstance(q, str) and q.strip()]
        if not style or ability.get("present") is not True or not quotes:
            continue
        name = str(ability.get("name", "")).replace("_", " ")
        pattern = r"(?:classical\s+)?ballet" if style == "classical_ballet" else re.escape(name)
        starred = any(re.search(r"\b" + pattern + r"\s*\*", q, re.I) for q in quotes)
        # A visual specialism positions a score inside a supported training range;
        # listing or starring a skill never creates an ability base by itself.
        found[style] = {"id": "cv-style:"+style, "kind": "listed", "style": style,
                        "institution": "unknown", "evidence": quotes[:3],
                        "specialisation": "visual" if starred else "unknown"}
    return found


def role_styles(event):
    from career_dna import discipline
    direct = discipline(event.get("style"))
    styles = {direct} if direct else set()
    if event.get("kind") not in {"professional", "soloist", "principal", "student", "featured"}:
        return styles
    wording = " ".join(str(q) for q in event.get("evidence", []))
    if re.search(r"\b(?:solo|lead|backing|ensemble|featured)\s+(?:singer|vocalist)\b|(?:^|[,;:]\s*|\bas\s+)(?:singer|vocalist)\b", wording, re.I):
        styles.add("singing")
    if re.search(r"\b(?:lead|supporting|featured)\s+(?:actor|actress)\b|(?:^|[,;:]\s*|\bas\s+)(?:actor|actress)\b", wording, re.I):
        styles.add("acting")
    return styles


def credit_label(event):
    def clean(value):
        value = str(value or "").strip()
        if value.casefold() in {"", "unknown", "none", "n/a", "not specified"}:
            return ""
        value = re.sub(r"^college credits?:\s*", "", value, flags=re.I)
        return value[:65].strip()
    if event.get("kind") in {"vocational", "trainee", "short_course", "teaching"}:
        return clean(event.get("institution")) or "this training"
    return clean(event.get("production")) or clean(event.get("programme")) or clean(event.get("institution")) or "this credit"


def needs_credit_styles(event):
    from career_dna import discipline
    if discipline(event.get("style")):
        return False
    kind = event.get("kind")
    if kind in {"vocational", "trainee", "teaching", "award", "listed"}:
        return False
    known = role_styles(event)
    wording = " ".join(event.get("evidence", []))
    # A singer/actor role is already identified. A mixed dance + singing role
    # may still need its dance genre, without asking about singing again.
    return not known or bool(re.search(r"\bdanc(?:e|er|ers|ing)\b", wording, re.I))


def question(field, event):
    label = credit_label(event)
    rules = {
        "training_stage": (f"What training have you completed in {str(event.get('style', '')).replace('_', ' ')}?" if event.get("kind") == "listed" else f"Which stage did you complete at {label}?", "single_select", TRAINING_OPTIONS),
        "institution": ("Where did you complete this training?", "text", None),
        "programme": (f"Which course did you attend at {label}?", "text", None),
        "kind": (f"Was your work in {label} paid?", "single_select", ["Yes", "No"]),
        "style": (f"Which {'dance styles' if role_styles(event) else 'styles'} did you perform in {label}?", "multi_select", STYLE_OPTIONS[:7] if role_styles(event) else STYLE_OPTIONS),
        "paid": (f"Was your work in {label} paid?", "single_select", ["Yes", "No"]),
        "performing": (f"Did you perform on stage or screen in {label}?", "single_select", ["Yes", "No"]),
        "start_date": (f"When did your work in {label} start?", "date", None),
        "end_date": (f"When did your work in {label} end?", "text", None),
    }
    text, kind, options = rules[field]
    return {"question": text, "type": kind, **({"options": options if field in {"kind", "paid"} else [*options, "Prefer not to say"]} if options else {})}
