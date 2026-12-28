"""Small, reversible ranking adjustments for confirmed onboarding preferences.

No AI calls, geographic guesses or new eligibility exclusions.
"""
import re

from opportunity_presentation import opportunity_categories, opportunity_track, field_value
from opportunity_lifecycle import _parse_date


def norm(value):
    return re.sub(r'\s+', ' ', str(value or '').strip().casefold())


def country(value):
    raw = norm(value)
    aliases = {'uk': 'united kingdom', 'u.k.': 'united kingdom', 'england': 'united kingdom',
        'scotland': 'united kingdom', 'wales': 'united kingdom', 'great britain': 'united kingdom',
        'usa': 'united states', 'us': 'united states', 'united states of america': 'united states',
        'czechia': 'czech republic', 'holland': 'netherlands', 'espana': 'spain', 'españa': 'spain'}
    return '' if raw in {'', 'unknown', 'not specified', 'n/a'} else aliases.get(raw, raw)


def home_place(artist):
    location = artist.get('identity', {}).get('location', '')
    if isinstance(location, dict):
        return norm(location.get('city')), country(location.get('country'))
    parts = [p.strip() for p in str(location).split(',') if p.strip()]
    # A bare city never establishes a country or work rights.
    return (norm(parts[0]), country(parts[-1])) if len(parts) > 1 else ('', '')


def preference_checks(artist, opportunity):
    prefs = artist.get('preferences', {})
    checks = []
    def add(factor, mismatch, penalty, description):
        checks.append({'factor': factor, 'mismatch': mismatch, 'penalty': penalty if mismatch else 0,
                       'description': description})
    scope = prefs.get('work_location_scope')
    if scope in {'near_home', 'current_country'}:
        home_city, home_country = home_place(artist)
        target_country = country(field_value(opportunity, 'location', 'country'))
        target_city = norm(field_value(opportunity, 'location', 'city'))
        if home_country and target_country:
            foreign = home_country != target_country
            elsewhere = bool(scope == 'near_home' and home_city and target_city and home_city != target_city)
            add('Preferred work location', foreign or elsewhere, 8 if foreign else 3,
                'This opportunity is outside your preferred area. It remains available for you to consider.')
    if prefs.get('work_types_confirmed'):
        from profile_setup import WORK_TYPES
        aliases = {norm(label): label for label in WORK_TYPES}
        aliases.update({'paid company contract':'Company contracts', 'cruise/resort contract':'Cruise & resort contracts',
                        'commercial or screen work':'Commercial & screen work', 'apprenticeship or trainee role':'Apprenticeships / trainee positions'})
        chosen = {aliases[norm(label)] for label in (prefs.get('contract_preferences') or []) if norm(label) in aliases}
        if chosen and "I'm open to different options" not in chosen:
            categories, track = set(opportunity_categories(opportunity)), opportunity_track(opportunity)
            kinds = set()
            if track == 'agency': kinds.add('Agency representation')
            elif track == 'apprenticeship': kinds.add('Apprenticeships / trainee positions')
            else:
                if 'musical_theatre' in categories: kinds.add('Musical theatre')
                if categories & {'commercial', 'modelling'}: kinds.add('Commercial & screen work')
                if 'cruise' in categories: kinds.add('Cruise & resort contracts')
                if not kinds and categories & {'ballet', 'contemporary'}: kinds.add('Company contracts')
            if kinds:
                add('Preferred work type', not bool(chosen & kinds), 5,
                    'This is a different type of work from the options you selected.')
    available = _parse_date(str(prefs.get('availability', '')))
    starts = _parse_date(field_value(opportunity, 'dates', 'contract_start'))
    if available and starts and prefs.get('onboarding_preferences_version') == 1:
        add('Preferred start date', starts < available, 8,
            'The stated contract starts before your availability. Check whether a later start is possible.')
    return checks


def apply_preference_guards(artist, opportunity, result):
    checks = preference_checks(artist, opportunity)
    overall = result.setdefault('overall', {})
    score = overall.get('match_score')
    penalty = min(15, sum(c['penalty'] for c in checks))
    result['onboarding_preferences'] = {'checks': checks, 'penalty': penalty}
    if type(score) not in {int, float} or overall.get('recommendation') == 'not_recommended':
        return result
    overall['match_score'] = max(0, round(score - penalty))
    if penalty and overall.get('recommendation') in {'strong_match', 'good_match'}:
        adjusted = overall['match_score']
        overall['match_level'] = 'strong' if adjusted >= 85 else 'moderate' if adjusted >= 55 else 'weak'
        overall['recommendation'] = 'strong_match' if adjusted >= 85 else 'good_match' if adjusted >= 70 else 'possible_match'
    for check in checks:
        if check['mismatch']:
            result.setdefault('gaps', []).append({'factor': check['factor'], 'description': check['description'], 'evidence': [], 'severity': 'minor'})
    return result
