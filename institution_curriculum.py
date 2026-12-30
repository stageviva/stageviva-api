"""Conservative guard: planned provision does not establish completed training."""
import re
STYLE_TERMS = {
    "classical_ballet": r"ballet|danza classica", "contemporary": r"contemporary|contempor[aá]ne[oa]|modern dance",
    "jazz": r"jazz", "commercial": r"commercial|comercial", "urban_dance": r"urban|hip[- ]hop|breaking|popping",
    "ballroom_latin": r"ballroom|latin|salsa|bachata", "tap": r"\btap\b|claqu[eé]",
    "acting": r"acting|actor|drama", "singing": r"singing|vocal|voice|canto",
    "acrobatics": r"acrobat|\bacro\b|tumbling|gymnast|aerial|ariel hoop|cirque|circus",
}
PLANNED = r"\b(?:plan(?:s|ned|ning)? to|intend(?:s|ed)? to|will introduce|not yet (?:offer|provid|introduc)|need(?:s)? to|should introduce|recommend(?:ed|s)?(?: that)?)\b"
def planned_only(style, sources):
    """Only veto when all discipline-bearing passages describe future provision.

    This is no proof of historical study; programme/cohort checks still apply.
    Normal syllabus language such as 'students will study' is not a veto.
    """
    term = STYLE_TERMS.get(style)
    if not term:
        return False
    passages = [part for source in sources for part in re.split(r"[.!?]\s+", " ".join(str(source.get("quote") or source.get("summary") or "").split())) if re.search(term, part, re.I)]
    return bool(passages) and all(re.search(PLANNED, part, re.I) for part in passages)
