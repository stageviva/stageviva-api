"""Deterministic repairs of source-checked facts; never assigns ability scores."""
import copy
import re


def normalise(facts):
    result = copy.deepcopy(facts)
    if result.get("engine_version") != "career-dna-v1" or result.get("provenance") != "source_checked":
        return result
    notes = result.setdefault("normalisation_notes", [])
    for event in result.get("events", []):
        programme = str(event.get("programme", "")).strip()
        evidence = " ".join(event.get("evidence", [])).casefold()
        if (event.get("kind") == "listed" and programme.casefold() in evidence
                and re.search(r"\b(diploma|degree|bachelor|master|licenciatura|grado)\b", programme, re.I)):
            event["extraction_kind"] = "listed"
            event["kind"] = "teaching" if re.search(r"\b(teaching|teacher)\b", evidence) else "vocational"
            notes.append("Formal qualification classified separately from a skill listing: " + str(event.get("id", "")))
    conditions, dates = [], result.setdefault("non_employment_dates", [])
    from evidence_scoring import stated_experience_years
    for condition in result.get("conditions", []):
        item = copy.deepcopy(condition)
        text = " ".join(item.get("evidence", []))
        name = str(item.get("name", ""))
        date_marker = re.search(r"deadline|application date|audition date|fecha.{0,12}audici|fecha l[ií]mite|date.{0,12}audition", name, re.I)
        source_marker = re.search(r"deadline|candidatur|audition|audizion|audici[oó]n", text, re.I)
        employment_marker = re.search(r"contract|employment|start work|available from|contratto|inizio.{0,10}lavor", name + " " + text, re.I)
        if item.get("category") == "availability" and (date_marker or (source_marker and not employment_marker)):
            dates.append(item)
            notes.append("Application/audition date is not employment availability: " + str(item.get("id", "")))
            continue
        if item.get("category") == "experience":
            years = stated_experience_years(item.get("evidence", []))
            values = item.get("values", [])
            match = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(?:years?|yrs?|anni|anno|años?|ans?|jahren?)?\s*", str(values[0]), re.I) if len(values) == 1 else None
            if match and years is not None and float(match[1].replace(",", ".")) == years:
                item["values"] = [str(int(years)) if years.is_integer() else str(years)]
                if item.get("operator") == "unknown" and re.search(r"at least|almeno|minimum|minimo|mínimo|au moins|al menos|mindestens", text, re.I):
                    item["operator"] = "minimum"
        conditions.append(item)
    result["conditions"] = conditions
    result["normalisation_notes"] = list(dict.fromkeys(notes))
    return result
