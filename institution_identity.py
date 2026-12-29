"""Conservative programme-title equivalences, shared by research and cache lookup."""
import re
import unicodedata


def text_key(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"\s+", " ", value).strip()


def qualification_terms(value):
    text = text_key(value)
    for abbreviation, full in (("bfa", "bachelor of fine arts"), ("mfa", "master of fine arts"),
                               ("ba", "bachelor of arts"), ("ma", "master of arts"),
                               ("bsc", "bachelor of science"), ("msc", "master of science")):
        text = re.sub(r"\b" + full + r"\b", abbreviation, text)
        text = re.sub(r"\b" + r"\.?\s*".join(abbreviation) + r"\.?\b", abbreviation, text)
    for number, word in enumerate(("zero", "one", "two", "three", "four", "five", "six", "seven", "eight")):
        text = re.sub(r"\b" + word + r"\b", str(number), text)
    text = re.sub(r"\b(\d+)\s*[-–—]?\s*(?:years?|yrs?)\b", r"\1 year", text)
    text = re.sub(r"\b(honours|honors|hons)\b", "honours", text)
    text = re.sub(r"\blevel\s*(\d+)\b", r"level \1", text)
    text = re.sub(r"\b(full|part)[-\s]*time\b", r"\1 time", text)
    # These words do not identify a different curriculum. Formal award names,
    # awarding bodies and numbered qualification levels remain distinguishing.
    terms = set(re.findall(r"\w+", text)) - {"in", "the", "of", "and", "for", "at", "a", "an"}
    if not terms & {"ba", "bfa", "bsc", "ma", "mfa", "msc", "level", "btec", "hnd", "certificate", "foundation", "associate", "trinity"}:
        terms -= {"diploma", "course", "programme", "program"}
    return terms


def reference_key(value):
    text = text_key(value)
    institution = re.sub(r"[^\w]+", " ", text.split("[", 1)[0]).strip()
    qualifiers = re.findall(r"(programme|campus|cohort|production):\s*([^;\]]+)", text)
    return institution, tuple(sorted((kind, tuple(sorted(qualification_terms(title))) if kind == "programme"
                                     else tuple(re.findall(r"\w+", title))) for kind, title in qualifiers))
