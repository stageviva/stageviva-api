"""Versioned curriculum references curated from Dot's January 2027 batch.

Ranges are proposed training baselines, not measured individual ability. Optional
subjects and incomplete research are deliberately not promoted to common training.
"""
SOURCE_REPORT = "reference_sources/ballet-programmes-baremo-01.md"
SOURCE_REPORT_SHA256 = "a5c7833d8744a3968453170e4b86be5301e793a79a3c47f765e9aa6c94a87526"


def source(url, quote, period, retrieval="submitted_in_dot_report"):
    return {"url": url, "summary" if "Dot summary" in period else "quote": quote, "source_period": period, "retrieval": retrieval}


def entry(id, school, programme, aliases, programmes, campuses, years, ranges, sources, **extra):
    return {"id": id, "school": school, "programme": programme,
            "school_aliases": [school, *aliases], "programme_aliases": [programme, *programmes],
            "campus": campuses[0], "campus_aliases": ["", "unknown", *campuses],
            "years": years, "graduate_ranges": ranges, "sources": sources,
            "primary_styles": ["classical_ballet"], "confidence": "limited",
            "pending_styles": {}, "terminal_award_verified": True, **extra}


REFERENCES = [
    entry("ks-dance-trinity-level-6-common-v1", "Sculpture Dance Arts", "Trinity Level 6 Diploma in Professional Dance",
          ["KS Dance", "KS", "KS Dance Ltd", "KSDance Warrington", "KS Dance Warrington", "Kate Simmons Dance", "Kate Simmons", "Sculpture", "Sculpture Dance", "Sculpture Dance Arts Ltd", "Sculture", "Sculture Dance Arts"],
          ["Trinity Level 6 Diploma", "Level 6 Diploma in Professional Dance"],
          ["Warrington", "Warrington UK", "Warrington United Kingdom"], [2021, 2026],
          {"classical_ballet": [60, 70], "contemporary": [55, 65], "jazz": [40, 55]},
          [source("https://files.ofsted.gov.uk/v1/file/50188361", "a relevant core curriculum of classical ballet, contemporary and jazz dance", "May 2022", "direct_document"),
           source("https://ksd-online.co.uk/wp-content/uploads/2022/05/COURSE-DESCRIPTION-21-22.pdf", "Key + Supporting Skills in the 3 main dance genres: Classical Ballet, Jazz and Contemporary", "2021/22"),
           source("https://ksd-online.co.uk/level-6-performers-course/", "Students major and minor in the 3 main genre; Ballet, Jazz and Contemporary", "2026 indexed offer", "indexed_only_in_dot_report"),
           {"url": "https://sculpturedancearts.co.uk/courses.html", "summary": "Current Sculpture course identifies the three-year Trinity Level6 professional dancer diploma with Ballet, Contemporary and Jazz core; DDE and postgraduate provision are separate.", "source_period": "Current programme checked January2027; not retroactive proof of optional subjects", "retrieval": "direct_page"}],
          note="Sculpture Dance Arts, formerly KS Dance / Kate Simmons Dance (continuity confirmed by the owner). One institution, not additional training. Historic 2021–2026 Level6 common core only; DDE, junior, BA top-up, postgraduate and Allegrodance are separate. Optional vocal/MT provision is not universal training. Current curriculum is not applied retroactively to add optional styles.",
          source_revision="926b2360a130e074892a5212e04d4bdccacf17502012988739da7662913f273a"),
    entry("pepa-flores-professional-classical-v1", "Conservatorio Profesional de Danza Pepa Flores", "Enseñanzas Profesionales de Danza - Danza Clásica",
          ["Conservatorio Profesional de Danza", "CPD Pepa Flores", "CPD Málaga"],
          ["Enseñanzas Profesionales de Danza, especialidad Danza Clásica", "Professional Dance Training - Classical Ballet", "Danza Clásica"],
          ["Málaga", "Málaga Spain", "Málaga España"], [2025, 2026],
          {"classical_ballet": [55, 65]},
          [source("https://cpdmalaga.org/oferta-educativa/", "Título de Enseñanzas Profesionales de Danza", "2026/27"),
           source("https://cpdmalaga.org/wp-content/uploads/2025/12/Plan-de-centro-25-26.pdf", "Danza Clásica; contemporáneo 1,5 a 2 horas semanales", "2025/26; Dot summary")],
          pending_styles={"contemporary": "Regular subject confirmed; substantial depth needed for proposed 50–60 is unverified."},
          note="Six-course professional classical speciality. Not the generic triple Jazz/Ballet/Contemporary title, CDT Málaga or the other specialities."),
    entry("john-cranko-state-ballet-academy-v1", "John Cranko School", "State Ballet Academy",
          ["John Cranko Schule", "John-Cranko-Schule"],
          ["Staatliche Ballettakademie", "State Ballet Academy (Vocational School)", "Staatliche Ballettakademie / Berufsfachschule", "Vocational School"],
          ["Stuttgart", "Stuttgart Germany", "Stuttgart Deutschland"], [2025, 2026],
          {"classical_ballet": [65, 75]},
          [source("https://www.john-cranko-schule.de/en/schooling/state-ballet-academy-vocational-school/", "state-certified classical dancers", "2026"),
           source("https://www.stuttgart-ballet.de/download/55287/25_02_28_personnel_changes_at_the_john_cranko_school.pdf", "School graduates comprise about 70% of the company, not a cohort employment rate", "February 2025; Dot summary")],
          pending_styles={"contemporary": "Regular subject confirmed, depth and hours unresolved; 50–60 remains provisional."},
          note="Two-year vocational academy only. Younger Ballet School and formative company appearances are not this award or employment."),
    entry("cary-professional-training-programme-v1", "Cary Ballet Conservatory", "Professional Training Program",
          [], ["Professional Training Programme", "PTP"], ["Cary", "Cary NC", "Cary NC USA", "Cary North Carolina"], [2027, 2028],
          {}, [source("https://caryballet.com/ptp-details", "5–6 hours of weekday training", "2027/28"),
               source("https://caryballet.com/auditions", "Admission is for a specific school year.", "2027/28")],
          terminal_award_verified=False, training_depths={"classical_ballet": "specialist", "contemporary": "substantial"},
          pending_styles={"classical_ballet": "55–65 is a hypothetical terminal baseline; no equivalent terminal award verified.", "contemporary": "50–60 is hypothetical; no terminal award verified.", "jazz": "Only a historical 2024/25 secondary listing; current provision unconfirmed."},
          note="Annual PTP, not Studio Program, summer school or professional employment. Student stages can be used; annual attendance never proves graduation."),
    entry("joffrey-nyc-ballet-trainee-v1", "Joffrey Ballet School - NY", "New York Ballet Trainee Program",
          ["Joffrey Ballet School NYC", "Joffrey Ballet School", "American Ballet Center"],
          ["Ballet Trainee Program", "Ballet Trainee Program (Ballet Concentration)", "New York Ballet Trainee Program (Ballet Concentration)"],
          ["New York", "NYC", "New York NY", "New York USA"], [2020, 2026],
          {"classical_ballet": [60, 70], "contemporary": [55, 65], "jazz": [40, 55]},
          [source("https://www.joffreyballetschool.com/wp-content/uploads/2021/02/2020-2021-Joffrey-Ballet-School-Trainee-Course-Catalog.pdf", "Certificate of Dance; Contemporary, Contemporary Ballet and Jazz.", "2020/21; Dot summary"),
           source("https://www.joffreyballetschool.com/trainee-program/new-york/", "New York Ballet Trainee Program, Ballet Concentration", "2025/26; Dot summary")],
          note="Historic curriculum with limited confidence. Not Chicago, Jazz & Contemporary Trainee or optional concurrent Akron BFA. Combined subject hours stay combined."),
    entry("elmhurst-upper-classical-v1", "Elmhurst Ballet School", "Upper School Classical Ballet",
          ["Elmhurst School for Dance"], ["Upper School - Classical Ballet Strand", "Classical Ballet Strand", "Trinity Level 6 Diploma in Professional Dance - Classical Ballet"],
          ["Birmingham", "Birmingham UK", "Edgbaston Birmingham"], [2023, 2026],
          {"classical_ballet": [65, 75], "contemporary": [55, 65], "jazz": [40, 55]},
          [source("https://files.ofsted.gov.uk/v1/file/50233776", "Students specialise in classical ballet with contemporary dance, jazz dance and choreography as subsidiary subjects.", "October 2023"),
           source("https://elmhurstballetschool.org/en/dance/courses", "Classical Ballet Strand", "2026")],
          note="Classical route only. Lower School, Level5 and new Contemporary Ballet route are separate; no retroactive urban/commercial/Release techniques."),
    entry("kings-professional-dancers-v1", "Kings International Ballet Academy", "Professional Dancers Course",
          ["Kings International Ballet", "Kings Ballet Academy"], ["Professional Dancers Diploma"],
          ["Barwell", "Barwell UK", "Leicestershire", "Barwell Leicestershire"], [2018, 2026],
          {"classical_ballet": [55, 65], "jazz": [40, 55]},
          [source("https://www.kingsinternationalballetacademy.co.uk/frequently-asked-questions", "We cover all forms of Classical Ballet, Jazz, Contemporary and Choreography within the timetable", "2026"),
           source("https://www.seeingdance.com/kings-international-ballet-nutcracker-251211/", "three-year vocational pathway where the focus is very much on classical ballet", "2025")],
          pending_styles={"contemporary": "Regular complementary subject; substantial depth needed for proposed 50–60 is unconfirmed."},
          note="Not Foundation, postgraduate, teaching awards or Jeune Ballet Company. No invented Trinity/RQF equivalence or optional singing."),
    entry("rambert-ba-ballet-contemporary-v1", "Rambert School of Ballet and Contemporary Dance", "BA (Hons) Ballet and Contemporary Dance",
          ["Rambert School"], ["BA (Hons) Ballet and Contemporary Dance (Top-Up)", "FD + BA (Hons) Ballet and Contemporary Dance", "Ballet and Contemporary Dance BA (Hons)"],
          ["Twickenham", "Twickenham UK", "St Margarets Twickenham", "London"], [2026, 2027],
          {"classical_ballet": [60, 70], "contemporary": [60, 70]},
          [source("https://www.rambertschool.org.uk/undergraduate-about-the-programme/", "equal emphasis on Ballet and Contemporary Dance", "2026/27", "direct_page"),
           source("https://www.rambertschool.org.uk/wp-content/uploads/2025/09/prog-spec-BA2.pdf", "Ballet 175 25 / Contemporary Dance 175 25", "2026/27 provisional specification")],
          primary_styles=["classical_ballet", "contemporary"],
          note="Both styles primary. FD alone is not BA; Kent historic validation and RCM from2026/27 kept separate. Provisional hours do not assert prior-cohort hours."),
    entry("royal-ballet-upper-school-v1", "Royal Ballet School", "BA (Hons) Classical Ballet and Dance Performance",
          ["The Royal Ballet School"], ["Upper School Vocational + Pre-professional", "Upper School - Pre-professional Programme", "Classical Ballet and Dance Performance BA (Hons)"],
          ["London", "London UK", "Covent Garden London"], [2017, 2026],
          {"classical_ballet": [65, 75], "contemporary": [55, 65]},
          [source("https://www.royalballetschool.org.uk/discover/academic-boarding/life-at-upper-school/degree-course-classical-ballet-and-dance-performance/", "Contemporary Dance Technique", "Degree programme from2017; current page"),
           source("https://www.royalballetschool.org.uk/wp-content/uploads/2026/01/Royal-Ballet-School-ISI-Report-November-2025.pdf", "Ballet classes are led by leading practitioners who teach with high levels of expertise.", "November 2025")],
          note="Upper School full vocational/preprofessional award only; no White Lodge, Associates, FD-only or intensives. Jazz prior40 is not proof of regular Jazz teaching."),
]

from programme_reference_uk_batch02 import references as uk_batch02

for reference in uk_batch02(entry, source):
    reference["source_report_sha256"] = "e04205a311eccafec4b00b8759a294cf6fa78769e4792096ef7bdd5ac4d4c4e1"
    REFERENCES.append(reference)

from programme_reference_uk_identities import references as uk_identities

REFERENCES.extend(uk_identities(entry))

from programme_reference_jazz_mt_uk01 import references as jazz_mt_uk01, planned_references

REFERENCES.extend(jazz_mt_uk01(entry))
PLANNED_REFERENCES = planned_references(entry)

from programme_reference_jazz_mt_uk02 import references as jazz_mt_uk02, planned_references as planned_uk02

REFERENCES.extend(jazz_mt_uk02(entry))
PLANNED_REFERENCES.extend(planned_uk02(entry))

# Verified programme references; prospective programmes remain outside the active resolver.
ACTIVE_IDS = {reference["id"] for reference in REFERENCES}
for reference in REFERENCES:
    reference.setdefault("source_report", SOURCE_REPORT)
    reference.setdefault("source_report_sha256", SOURCE_REPORT_SHA256)
