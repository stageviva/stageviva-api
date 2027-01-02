"""Optional CV intake, bounded follow-ups and lossless multi-value profile facts."""
import copy
import json
import math
import re
from datetime import date, datetime, timezone

BASIC_IDS = {"all_disciplines", "nationality", "languages", "date_of_birth", "availability", "contract_preferences", "work_location_scope", "gender"}
WORK_TYPES = {"Company contracts", "Musical theatre", "Commercial & screen work", "Cruise & resort contracts", "Apprenticeships / trainee positions", "Agency representation", "I'm open to different options"}
LOCATION_SCOPES = {"near_home": "Prefer work near my current location", "current_country": "Prefer work in my current country", "anywhere": "Open to working abroad"}
STYLE_NAMES = {"Ballet": "classical_ballet", "Contemporary": "contemporary", "Jazz": "jazz", "Commercial": "commercial", "Urban dance": "urban_dance", "Ballroom and Latin": "ballroom_latin", "Tap": "tap", "Acting": "acting", "Singing": "singing", "Acrobatics": "acrobatics"}


def values(raw, field=None):
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            raw = parsed if isinstance(parsed, list) else raw
        except (ValueError, TypeError):
            pass
        if isinstance(raw, str):
            raw = raw.split(",")
    if not isinstance(raw, list):
        return []
    result, seen = [], set()
    for item in raw:
        if isinstance(item, dict):
            item = item.get(field or "value", "")
        text = str(item or "").strip()
        if text.casefold() in {"", "unknown", "not specified", "n/a", "none"}:
            continue
        if text.casefold() not in seen:
            result.append(text)
            seen.add(text.casefold())
    return result


def nationalities(identity):
    return values(identity["nationalities"]) if "nationalities" in identity else values(identity.get("nationality"))


def language_names(document):
    return values(document.get("languages", []), "language")


def language_rows(names, existing):
    prior = {str(r.get("language", "")).casefold(): r for r in existing or [] if isinstance(r, dict)}
    return [copy.deepcopy(prior.get(name.casefold(), {"language": name, "proficiency": "unknown", "evidence": "Performer confirmed language"})) for name in values(names)]


def apply_basic(document, identifier, raw):
    """Use explicit answers; never infer skill scores, fluency or work rights."""
    result = copy.deepcopy(document)
    identity = result.setdefault("identity", {})
    if identifier == "height":
        try:
            measurement = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else raw
            if isinstance(measurement, dict):
                if measurement.get("unit") == "ft_in":
                    feet, inches = float(measurement.get("feet") or 0), float(measurement.get("inches") or 0)
                    if feet < 0 or not feet.is_integer() or not 0 <= inches < 12:
                        raise ValueError()
                    height = (feet * 12 + inches) * 2.54
                elif measurement.get("unit") == "cm":
                    height = float(measurement["value"])
                else:
                    raise ValueError()
            else:
                height = float(re.sub(r"\s*cm$", "", str(measurement).strip(), flags=re.I))
            if not math.isfinite(height) or not 50 <= height <= 250:
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise ValueError("Please enter a valid height in centimetres or feet and inches.")
        result.setdefault("physical", {})["height"] = f"{round(height, 1):g} cm"
        result["matching_facts"] = {key: val for key, val in result.get("matching_facts", {}).items() if not key.startswith("height:")}
    elif identifier == "current_location":
        try:
            location = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else raw
        except ValueError:
            raise ValueError("Please choose your country and enter your current city.")
        if isinstance(location, dict):
            city, country = str(location.get("city", "")).strip(), str(location.get("country", "")).strip()
            if not 1 <= len(city) <= 120 or not 2 <= len(country) <= 120:
                raise ValueError("Please choose your country and enter your current city.")
            identity.update(location=f"{city}, {country}", location_city=city, location_country=country)
        elif isinstance(location, str) and 2 <= len(location.strip()) <= 240:
            identity["location"] = location.strip()
        else:
            raise ValueError("Please choose your country and enter your current city.")
        result["matching_facts"] = {key: val for key, val in result.get("matching_facts", {}).items() if not key.startswith("residence:")}
    elif identifier == "professional_experience":
        try:
            period = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else raw
            if isinstance(period, dict):
                years, months = float(period.get("years") or 0), float(period.get("months") or 0)
                if years < 0 or not 0 <= months < 12 or not years.is_integer() or not months.is_integer():
                    raise ValueError()
                duration = years + months / 12
            else:
                duration = float(period)
            if not math.isfinite(duration) or not 0 <= duration <= 80:
                raise ValueError()
        except (ValueError, TypeError):
            raise ValueError("Enter valid years and months of professional performing experience.")
        result["professional_experience_years_confirmed"] = duration
    elif identifier == "specialities":
        selected = values(raw)
        if len(selected) > 40 or any(len(item) > 120 for item in selected):
            raise ValueError("Please keep your specialities short and specific.")
        result["confirmed_specialities"] = selected
        result["specialities_reviewed"] = True
    elif identifier == "nationality":
        identity["nationalities"] = values(raw)
        identity["nationality"] = ", ".join(identity["nationalities"])
        result["matching_facts"] = {key: value for key, value in result.get("matching_facts", {}).items() if not key.startswith("citizenship:")}
    elif identifier == "gender":
        from artist_profile import normalise_gender
        if str(raw).strip().casefold() not in {"male", "female", "non-binary", "prefer not to say"}:
            raise ValueError("Choose one of the listed gender options.")
        identity["gender"] = normalise_gender(raw)
        deferred = set(result.get("profile_question_deferred", []))
        if str(raw).strip().casefold() == "prefer not to say":
            deferred.add("gender")
        else:
            deferred.discard("gender")
        result["profile_question_deferred"] = sorted(deferred)
    elif identifier == "languages":
        result["languages"] = language_rows(values(raw), result.get("languages"))
    elif identifier == "date_of_birth":
        from artist_profile import birth_date, age_from_birth
        born = birth_date(raw)
        if born is None:
            raise ValueError("Please enter a valid date of birth.")
        identity["date_of_birth"] = born.isoformat()
        identity["age"] = age_from_birth(born.isoformat())
    elif identifier == "availability":
        value = str(raw).strip()
        if value.startswith("20"):
            try:
                available = date.fromisoformat(value)
            except ValueError:
                raise ValueError("Please choose a valid start date.")
            if available < date.today():
                raise ValueError("Please choose today or a future start date.")
        result.setdefault("preferences", {}).update(availability=value, availability_confirmed_at=date.today().isoformat(), onboarding_preferences_version=1)
    elif identifier == "contract_preferences":
        selected = values(raw)
        if not selected or any(item not in WORK_TYPES for item in selected):
            raise ValueError("Choose one or more listed work types.")
        if "I'm open to different options" in selected and len(selected) > 1:
            raise ValueError("Choose specific work types or the open option, not both.")
        result.setdefault("preferences", {}).update(contract_preferences=selected, work_types_confirmed=True, onboarding_preferences_version=1)
    elif identifier == "work_location_scope":
        if raw not in LOCATION_SCOPES:
            raise ValueError("Choose one of the listed work locations.")
        preferences = result.setdefault("preferences", {})
        preferences.update(work_location_scope=raw, relocation_preferences=LOCATION_SCOPES[raw], location_priority="flexible", onboarding_preferences_version=1)
        preferences.pop("preferred_locations", None)
        preferences["preferred_countries"] = ["Worldwide"] if raw == "anywhere" else []
    elif identifier == "all_disciplines":
        from career_dna import discipline
        existing = {discipline(r.get("discipline")) for r in result.get("disciplines", []) if isinstance(r, dict)}
        selected = values(raw)
        if "No other styles" in selected and len(selected) > 1:
            raise ValueError("Select styles or No other styles, not both.")
        for name in selected:
            style = STYLE_NAMES.get(name)
            if name == "No other styles":
                continue
            if not style:
                raise ValueError("Choose one or more listed styles.")
            if style not in existing:
                result.setdefault("disciplines", []).append({"discipline": style, "level": "unknown", "confidence": "unknown", "evidence": ["Performer-confirmed discipline; preparation not yet assessed"]})
                existing.add(style)
                reported = result.setdefault("self_reported_disciplines", [])
                if style not in reported:
                    reported.append(style)
        result["disciplines_reviewed"] = True
    else:
        raise ValueError("Unsupported basic profile question.")
    return result


def intake_suggestions(document):
    from artist_profile import birth_date
    identity = document.get("identity", {})
    result = {}
    if nationalities(identity):
        result["nationality"] = nationalities(identity)
    gender_labels = {"male":"Male", "female":"Female", "non_binary":"Non-binary"}
    if identity.get("gender") in gender_labels:
        result["gender"] = gender_labels[identity["gender"]]
    if born := birth_date(identity.get("date_of_birth")):
        result["date_of_birth"] = born.isoformat()
    availability = str(document.get("preferences", {}).get("availability", "")).strip()
    if availability.casefold() in {"available now", "immediately", "just exploring for now"}:
        result["availability"] = "Available now" if availability.casefold() in {"available now", "immediately"} else "Just exploring for now"
    else:
        try:
            if date.fromisoformat(availability) >= date.today():
                result["availability"] = availability
        except ValueError:
            pass
    return result


def limit_questions(questions, document):
    answered = set(document.get("profile_followup_answered", []))
    remaining = max(0, 5 - len(answered))
    chosen, used = [], set()
    credit = school = False
    for q in questions:
        identifier = q["id"]
        if identifier in answered or identifier in used:
            continue
        if identifier.startswith(("scoring_fact:", "performance_kind:")):
            field = identifier.rsplit(":", 1)[-1]
            is_credit = field in {"kind", "paid"} or identifier.startswith("performance_kind:")
            if is_credit:
                if credit or document.get("profile_credit_clarified"):
                    continue
                credit = True
            else:
                if field not in {"training_stage", "institution", "programme"} or school or document.get("profile_school_clarified"):
                    continue
                school = True
        used.add(identifier)
        chosen.append(q)
    return chosen[:remaining]


def record_followups(document, answers, allowed):
    accepted = {q["id"] for q in allowed}
    identifiers = [a.get("id") for a in answers if a.get("id") in accepted and str(a.get("answer", "")).strip()]
    document["profile_followup_answered"] = list(dict.fromkeys([*document.get("profile_followup_answered", []), *identifiers]))[:5]
    if any(i.startswith("performance_kind:") or i.startswith("scoring_fact:") and i.rsplit(":", 1)[-1] in {"kind", "paid"} for i in identifiers):
        document["profile_credit_clarified"] = True
    if any(i.startswith("scoring_fact:") and i.rsplit(":", 1)[-1] in {"training_stage", "institution", "programme"} for i in identifiers):
        document["profile_school_clarified"] = True


def intake_key(user_id):
    return "cv-profile-basics:" + user_id


def read_intake(storage, user_id):
    row = storage.connection.execute("SELECT value FROM app_settings WHERE key=?", (intake_key(user_id),)).fetchone()
    return json.loads(row[0]) if row else {}


def save_intake(storage, user_id, answers=None):
    """Serialised with profile writes, so answers survive early/late extraction.

    Readiness changes before the worker calls this again. Thus an answer that
    arrives in the small upsert/readiness interval is still consumed afterwards.
    """
    from artist_profile import normalise_profile
    storage.connection.execute("BEGIN IMMEDIATE")
    try:
        state = read_intake(storage, user_id)
        pending = state.setdefault("pending", {})
        saved = state.setdefault("saved", {})
        for answer in answers or []:
            identifier = answer.get("id")
            if identifier not in BASIC_IDS:
                raise ValueError("Choose a basic profile question.")
            raw = answer.get("answer", "")
            if not str(raw).strip():
                continue
            apply_basic({}, identifier, raw)  # validate before persisting
            saved[identifier] = raw
            pending[identifier] = raw
        job = storage.get_cv_analysis(user_id)
        artist = storage.get_artist_for_user(user_id)
        if artist and (not job or job["status"] != "processing") and pending:
            dna = artist["dna"]
            for identifier, raw in pending.items():
                dna = apply_basic(dna, identifier, raw)
            storage.connection.execute("UPDATE artists SET dna_json=?, updated_at=? WHERE id=?", (json.dumps(normalise_profile(dna), ensure_ascii=False), datetime.now(timezone.utc).isoformat(), artist["id"]))
            pending.clear()
        storage.connection.execute("INSERT INTO app_settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (intake_key(user_id), json.dumps(state)))
        storage.connection.commit()
        return saved
    except Exception:
        storage.connection.rollback()
        raise
