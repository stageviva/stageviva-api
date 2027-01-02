"""Dot Jazz/MT batch: programme-specific ranges, not institution-wide grades.

Short keys mirror the source report. Every unconfirmed subject/stage remains
unknown, including provisional graduate ranges retained only for admin review.
"""
SOURCE_REPORT = "reference_sources/jazz-mt-uk-baremo-01.md"
SOURCE_REPORT_SHA256 = "d8bd528a963c6a3de9710dc63ce2cde92de5867a1895227278363591f96ed02c"
CODES = dict(B="classical_ballet", C="contemporary", J="jazz", Com="commercial",
             U="urban_dance", BL="ballroom_latin", T="tap", A="acting", S="singing", Ac="acrobatics")


def expand(values):
    return {CODES[k]: v for k, v in values.items()}


def reference_factory(entry, report=SOURCE_REPORT, report_sha256=SOURCE_REPORT_SHA256):
    def make(id, school, programme, aliases, titles, campuses, years, g, ia, primary, urls,
             note, pending=None, presence=(), provisional=None, **extra):
        ranges = expand(g)
        students = {CODES[k]: {stage: list(band) for stage, band in zip(("initial", "advanced"), pairs) if band}
                    for k, pairs in ia.items()}
        present = {CODES[k] for k in presence} | set(ranges) | set(students)
        main = [CODES[k] for k in primary]
        depths = {style: ("specialist" if style in main else "substantial" if style in ranges and ranges[style][0] >= 50
                          else "complementary") if style in present else "unknown" for style in CODES.values()}
        unresolved = {style: "Presence or numerical depth is unverified for this exact programme; unknown, not zero."
                      for style in CODES.values() if style not in ranges}
        unresolved.update(expand(pending or {}))
        row = entry(id, school, programme, aliases, titles, campuses, years, ranges,
                    [{"url": url, "summary": f"Programme/curriculum evidence supplied in Dot report: {school}, {programme}. See the preserved report for excerpts, period and limitations.",
                      "source_period": f"Report checked January2027; programme scope {years[0]}–{years[1]}",
                      "retrieval": "submitted_in_dot_report"} for url in urls],
                    primary_styles=main, training_depths=depths, student_ranges=students,
                    pending_styles=unresolved, proposed_graduate_ranges=expand(provisional or {}),
                    style_confidence={s: "medium" if s in main and s in ranges else "limited" for s in CODES.values()},
                    source_report=report, source_report_sha256=report_sha256,
                    note=note, **extra)
        return row

    return make


def references(entry):
    make = reference_factory(entry)

    mt = "Trinity Level 6 Diploma in Professional Musical Theatre"
    rows = [
        make("laine-trinity-mt-diploma-v1", "Laine Theatre Arts", mt,
             ["Laine", "LTA", "Laine Theatre Arts Ltd"], ["Three-Year Professional Diploma in Musical Theatre", "Level 6 Diploma in Professional Musical Theatre"],
             ["Epsom", "Epsom Surrey", "Epsom UK"], [2023, 2026],
             dict(B=[45,55], J=[55,65], A=[55,65], S=[50,60]),
             dict(B=([30,40],[40,50]), J=([30,40],[40,60]), A=([35,45],[45,55]), S=([30,40],[40,55])), ["J","A","S"],
             ["https://www.laine-theatre-arts.co.uk/full-time-courses/3-year-ba-hons-degree-diploma/", "https://files.ofsted.gov.uk/v1/file/50234855", "https://www.laine-theatre-arts.co.uk/wp-content/uploads/2024/09/Assessment-Policy.pdf"],
             "Diploma only, not BA, top-up, foundation, DDE or junior. MTA/MTB assessment choices do not establish a personal major or that every optional subject was studied. Student productions/pantomime are not employment without individual contract evidence.",
             pending=dict(C="Contemporary presence documented but proposed40–50 is provisional.", T="Tap presence documented but proposed40–50 is provisional.", Ac="Historic male gymnastics is not universal Acrobatics."),
             presence=["C","T"], provisional=dict(C=[40,50],T=[40,50])),
        make("laine-musical-theatre-ba-2025-v1", "Laine Theatre Arts", "BA (Hons) Musical Theatre",
             ["Laine", "LTA"], ["BA (Hons) Musical Theatre - University of Portsmouth"], ["Epsom", "Epsom Surrey", "Epsom UK"], [2025, 2027], {},
             dict(A=([35,45],[45,55]), S=([30,40],[40,55])), ["A","S"],
             ["https://www.laine-theatre-arts.co.uk/3Yr-Ba(Hons)Musical-Theatre-Course-Specification.pdf", "https://www.laine-theatre-arts.co.uk/full-time-courses/3-year-ba-hons-degree-diploma/"],
             "New three-year Portsmouth BA from September2025; first ordinary full-route graduation cannot precede2028. Acting/Singing student core only. Graduate hypotheses are not applied. Historical Diploma and one-year BA top-ups are separate.",
             pending=dict(A="No verified graduate cohort yet; proposed55–65 held.", S="No verified graduate cohort yet; proposed50–60 held."),
             provisional=dict(A=[55,65], S=[50,60]), first_graduation_year=2028),
        make("bird-professional-dance-mt-ba-pre2027-v1", "Bird College", "BA (Hons) Professional Dance and Musical Theatre",
             ["BIRD Conservatoire", "Doreen Bird College", "Doreen Bird College of Performing Arts Ltd"], ["BA (Hons) in Professional Dance and Musical Theatre"],
             ["Sidcup", "Sidcup UK", "Alma Road Sidcup"], [2018, 2026],
             dict(B=[45,55], C=[50,60], J=[60,70], Com=[55,65], T=[45,55], A=[55,65], S=[55,65]),
             dict(B=([30,40],[40,50]), C=([30,40],[40,55]), J=([30,40],[40,60]), Com=([30,40],[40,55]), T=([30,40],[40,50]), A=([35,45],[45,55]), S=([35,45],[45,60])), ["J","Com","A","S"],
             ["https://birdcollege.co.uk/courses/ba-hons-in-professional-dance-and-musical-theatre/", "https://www.gre.ac.uk/partner-colleges/bird-college.html", "https://www.bird-college.com/wp-content/uploads/2024/11/Student-Protection-Plan.pdf"],
             "Historical combined Greenwich BA, not Diploma, older Dance and Theatre Performance award or three new2027 degrees. Combined contact hours are not per-style hours. Alternative Dance/MT projects and DDE are not attributed to everyone.", requires_dated_evidence=True),
        make("bird-trinity-mt-diploma-2024-v1", "Bird College", mt,
             ["BIRD Conservatoire", "Doreen Bird College"], ["Level 6 Diploma in Professional Musical Theatre"], ["Sidcup", "Sidcup UK"], [2024,2024], {}, {}, ["A","S"],
             ["https://files.ofsted.gov.uk/v1/file/50241574", "https://www.trinitycollege.com/qualifications/PPAD/level-6-musical-theatre"],
             "Separate Diploma inspection evidence, not the combined BA. Dance genres and stage depth are not inherited from BA. Proposed Acting/Singing60–70 remains provisional.",
             presence=["A","S"], provisional=dict(A=[60,70],S=[60,70]), requires_dated_evidence=True),
        make("artsed-musical-theatre-ba-v1", "ArtsEd", "BA (Hons) Musical Theatre",
             ["Arts Educational Schools", "ArtsEd London"], ["BA (Hons) Musical Theatre - City St George's"], ["London", "Chiswick", "Chiswick London"], [2024,2026],
             dict(B=[40,55], J=[55,65], T=[40,55], A=[60,70], S=[60,70]),
             dict(B=([30,40],[40,50]), J=([35,45],[45,60]), T=([30,40],[40,50]), A=([35,45],[45,60]), S=([35,45],[45,60])), ["A","S"],
             ["https://artsed.co.uk/wp-content/uploads/2024/09/BA-MT-Module-Specs-2024-25-for-Web.pdf", "https://artsed.co.uk/course/undergraduate-musical-theatre/"],
             "BA Musical Theatre only. Acting/Singing specialist core is distinct from dance complements; combined Dance hours cannot establish every technique's hours. Foundation, CertHE, BA Acting, MA and younger school excluded. Y3 published credit discrepancy is not used as a style uplift.",
             pending=dict(C="Complement presence confirmed; proposed40–50 held pending depth.", BL="Introductory Ballroom does not establish the combined Ballroom/Latin discipline level."),
             presence=["C","BL"], provisional=dict(C=[40,50])),
        make("urdang-pdmt-ba-common-v1", "Urdang", "BA (Hons) Professional Dance and Musical Theatre",
             ["Urdang Academy", "The Urdang Academy"], ["BA (Hons) Professional Dance and Musical Theatre - City University of London"],
             ["London", "Old Finsbury Town Hall", "Northampton Square", "London UK"], [2022,2026],
             dict(B=[40,55], C=[40,55], J=[45,55], T=[40,55], A=[45,55], S=[45,55]),
             dict(B=([30,40],[40,50]), C=([30,40],[40,50]), J=([30,40],[40,50]), T=([30,40],[40,50]), A=([30,40],[40,50]), S=([30,40],[40,50])), ["J","A","S"],
             ["https://www.citystgeorges.ac.uk/__data/assets/pdf_file/0019/684100/USPDMT-BA-Professional-Dance-and-Musical-Theatre.pdf", "https://urdang.citystgeorges.ac.uk/professional-dance-musical-theatre/"],
             "Common core when TrackA/B/C is absent. No major/minor question needed for this conservative base. Track-specific Jazz/Acting/Singing uplifts remain provisional even if a track is named. Old Diploma, Commercial Dance BA and Foundation are separate. Street/Commercial is not counted twice; inconsistent Y3 credits are not converted to style hours.",
             pending=dict(Com="Street/Commercial is a combined unit; separate depth unverified.", U="Same combined Street/Commercial evidence; no independent second score."), presence=["Com","U"],
             proposed_track_ranges={"A":expand(dict(J=[55,65],A=[55,65],S=[55,65])), "B":expand(dict(J=[60,70],A=[40,50],S=[40,50])), "C":expand(dict(J=[40,50],A=[60,70],S=[60,70]))}),
        make("performers-mt-dance-ba-v1", "Performers College", "BA (Hons) Musical Theatre and Dance",
             ["Performers College Essex", "Performers College Birmingham"], [], ["Essex", "Corringham", "Corringham Essex", "Birmingham"], [2023,2026],
             dict(B=[40,55], C=[50,60], J=[55,65], T=[40,55], A=[50,60], S=[50,60]),
             dict(B=([30,40],[35,50]), C=([30,40],[40,55]), J=([30,40],[40,60]), T=([25,35],[35,50]), A=([30,40],[40,55]), S=([30,40],[40,55])), ["J","A","S"],
             ["https://performerscollege.ac.uk/courses/ba-hons-musical-theatre-dance/", "https://performerscollege.ac.uk/wp-content/uploads/2023/05/Performers-College-UndergraduateCourse-Overviews-2324.pdf"],
             "BIMM BA MT and Dance in Essex/Birmingham only, not BA MT, Northern Ballet School Manchester, ICTheatre history, Brighton or Rayleigh. Elective work-based learning and combined credits are not employment or individual style hours."),
        make("performers-trinity-mt-diploma-v1", "Performers College", mt,
             ["Performers College Essex"], ["Level 6 Diploma in Professional Musical Theatre"], ["Essex", "Corringham", "Corringham Essex"], [2023,2026],
             dict(B=[40,55], C=[50,60], J=[55,65], T=[40,55], A=[50,60], S=[50,60]),
             dict(B=([30,40],[35,50]), C=([30,40],[40,55]), J=([30,40],[40,60]), T=([25,35],[35,50]), A=([30,40],[40,55]), S=([30,40],[40,55])), ["J","A","S"],
             ["https://performerscollege.ac.uk/wp-content/uploads/2023/01/PC-Trinity-Diploma-Course-Overview-2324.pdf", "https://performerscollege.ac.uk/courses/professional-performing-arts-diploma/"],
             "Trinity final MT award, Essex only. Combined course marketing can lead to Dance or MT awards; exact final award required. No personal Key Skill/Supporting Skill bonus inferred. Current Commercial provision is retained as pending for historical cohorts; basic gymnastics is not Acrobatics.",
             pending=dict(Com="Current Commercial support proposed40–55 requires cohort-specific confirmation; not inherited from BA."), provisional=dict(Com=[40,55])),
        make("italia-conti-musical-theatre-ba-common-v1", "Italia Conti", "BA (Hons) Musical Theatre",
             ["Italia Conti Academy of Theatre Arts", "Italia Conti Arts Centre"], [], ["Woking", "Woking Surrey", "Henry Plaza Woking"], [2024,2026],
             dict(B=[40,55], J=[55,65], Com=[45,55], T=[40,50], A=[50,60], S=[50,65]),
             dict(B=([30,40],[35,50]), J=([30,40],[40,60]), Com=([25,35],[35,50]), T=([25,35],[35,45]), A=([30,40],[40,55]), S=([30,40],[40,60])), ["J","A","S"],
             ["https://www.italiaconti.com/wp-content/uploads/2026/06/Programme-Descriptor-BA-Hons-Musical-Theatre.pdf", "https://www.italiaconti.com/wp-content/uploads/2024/10/COURSE-SPECIFICATION-BA-Hons-Musical-Theatre-2024-25.pdf", "https://www.italiaconti.com/course/ba-hons-musical-theatre/"],
             "Common TT/DP core without assuming either route or asking major/minor. No numerical pathway bonus without discipline evidence. UEL/Chichester transition is cohort-dependent and not asserted as one universal validator. Historic London/Guildford, Diploma, Acting, Dance and Foundation are separate.",
             pending=dict(C="Year3 Contemporary depth unconfirmed; proposed50–60 held."), presence=["C"], provisional=dict(C=[50,60])),
        make("italia-conti-trinity-mt-diploma-v1", "Italia Conti", mt,
             ["Italia Conti Academy of Theatre Arts", "Italia Conti Arts Centre"], ["Level 6 Diploma in Professional Musical Theatre"], ["Woking", "Woking Surrey"], [2026,2026], {}, {}, ["A","S"],
             ["https://www.italiaconti.com/course/level-6-diploma-in-professional-musical-theatre/"],
             "Distinct Trinity Diploma with TT/DP and individual singing provision. BA hours, credits and proposed BA bands are not inherited; Diploma-specific numerical depth remains pending.", presence=["A","S"], requires_dated_evidence=True),
        make("lsc-jazz-commercial-ba-v1", "London Studio Centre", "BA (Hons) Professional Dance Performance (Jazz & Commercial Dance)",
             ["LSC"], ["BA (Hons) Professional Dance Performance (Jazz and Commercial Dance)"], ["London", "North Finchley London", "London UK"], [2024,2026],
             dict(B=[40,55], C=[50,60], J=[60,70], Com=[60,70], U=[50,60], T=[40,55]),
             dict(B=([30,40],[40,50]), C=([30,40],[40,55]), J=([30,40],[40,60]), Com=([30,40],[40,60]), U=([30,40],[40,50]), T=([25,35],[35,50])), ["J","Com"],
             ["https://www.londonstudiocentre.org/wp-content/uploads/2021/08/BAPDP-Programme-Specification-2024.pdf", "https://www.londonstudiocentre.org/specialisms/jazz-commercial-dance/"],
             "Explicit Jazz/Commercial BA route. Hip-hop supports Urban context, not every Urban technique. Ballet/MT routes, historical Theatre Dance, FdA, top-up, CertHE and MA stay separate. JazzCo is educational; no employment or all lead roles inferred. Kent2027 specification is not applied to old cohorts.",
             pending=dict(A="Drama complement confirmed; numerical depth pending.", S="Singing complement confirmed; one-to-one tuition and depth not established."), presence=["A","S"]),
        make("lsc-musical-theatre-ba-v1", "London Studio Centre", "BA (Hons) Professional Dance Performance (Musical Theatre)",
             ["LSC"], [], ["London", "North Finchley London", "London UK"], [2024,2026],
             dict(B=[40,55], C=[40,55], J=[55,65], T=[40,55], A=[60,70], S=[60,70]),
             dict(B=([30,40],[40,50]), C=([25,35],[35,45]), J=([30,40],[40,60]), T=([30,40],[40,50]), A=([35,45],[45,60]), S=([35,45],[45,60])), ["A","S"],
             ["https://www.londonstudiocentre.org/wp-content/uploads/2021/08/BAPDP-Programme-Specification-2024.pdf", "https://www.londonstudiocentre.org/specialisms/musical-theatre/"],
             "Explicit MT route, not Jazz/Commercial or Ballet. Weekly private singing supports separate vocal depth. Seedtime musicals remain educational absent a personal employment contract. Generic BA without a route does not choose this specialism; older Theatre Dance and future Kent validation require their own scope."),
        make("hammond-musical-theatre-diploma-v1", "The Hammond", mt,
             ["The Hammond School", "The Hammond College"], ["Professional Diploma: Musical Theatre", "Trinity Level 6 Professional Diploma in Musical Theatre"], ["Chester", "Chester UK", "Hoole Bank House Chester"], [2024,2026],
             dict(B=[45,55], C=[40,50], J=[55,65], Com=[45,55], T=[45,55], A=[60,70], S=[60,70]),
             dict(B=([30,40],[40,50]), C=([25,35],[35,45]), J=([30,40],[40,60]), Com=([30,40],[40,50]), T=([30,40],[40,50]), A=([35,45],[45,60]), S=([35,45],[45,60])), ["A","S"],
             ["https://www.thehammond.co.uk/college-professional-diploma-musical-theatre", "https://files.ofsted.gov.uk/v1/file/50245890"],
             "MT Diploma common core, separate from the active Dance reference, BA, younger school, DDE and optional LAMDA/LCM. Contemporary listed in years1/3, no assumed continuous year2 provision. Showcase and student dance captain roles are not professional employment."),
        make("hammond-musical-theatre-performance-ba-v1", "The Hammond", "BA (Hons) Musical Theatre Performance",
             ["The Hammond School", "The Hammond College"], [], ["Chester", "Chester UK"], [2022,2026], {}, {}, ["A","S"],
             ["https://www.thehammond.co.uk/degree-ba-hons-musical-theatre", "https://www.thehammond.co.uk/s/Parents-Handbook-2022-23.pdf"],
             "University of Chester BA, not the Trinity Diploma. Acting/Singing presence is supported but proposed55–65 is provisional; dance styles and student ranges are not inherited. Contemporary/Golden Age/PopRock singing genres are not Contemporary dance.",
             presence=["A","S"], provisional=dict(A=[55,65],S=[55,65])),
        make("mountview-performance-mt-ba-v1", "Mountview", "BA (Hons) Performance (Musical Theatre)",
             ["Mountview Academy of Theatre Arts"], [], ["London", "Peckham", "Peckham London"], [2025,2026],
             dict(B=[40,50], C=[40,50], J=[45,55], Com=[40,50], T=[40,50], A=[60,70], S=[60,70]),
             dict(B=([25,35],[35,45]), C=([25,35],[35,45]), J=([30,40],[40,50]), Com=([25,35],[35,45]), T=([25,35],[35,45]), A=([35,45],[45,60]), S=([35,45],[45,60])), ["A","S"],
             ["https://www.mountview.org.uk/wp-content/uploads/2026/06/BA-Hons-Performance-Module-Specifications-2026-27.pdf", "https://www.mountview.org.uk/wp-content/uploads/2025/07/BA-Hons-Performance-Module-Specifications-2025-26.pdf", "https://www.mountview.org.uk/courses/course/ba-hons-performance-musical-theatre/"],
             "UEA Performance(MT) BA, not Acting, Actor Musicianship, CertHE, diploma, MA or summer courses. Combined Dance/Movement hours are not per-style hours. Social dance in another course and spoken voice do not establish Ballroom/Latin or Singing. Peckham evidence is not automatically retroactive to earlier campuses."),
    ]
    for year in (2016, 2022):
        for title in ("Professional Dance", "Professional Musical Theatre"):
            rows.append(make(f"bodywork-{year}-{'dance' if title == 'Professional Dance' else 'mt'}-diploma-v1",
                             "Bodywork Company Performing Arts Cambridge", f"Trinity Level 6 Diploma in {title}",
                             ["Bodywork Company", "Bodywork", "Cambridge Performing Arts"], [f"Level 6 Diploma in {title}"],
                             ["Cambridge", "Cambridge UK", "Glisson Road Cambridge"], [year, year], {}, {}, ["J","C"],
                             [f"https://files.ofsted.gov.uk/v1/file/{'2542286' if year == 2016 else '50190972'}", "https://reports.ofsted.gov.uk/provider/38/50009"],
                             f"Closed historical provider: {year} inspection only, no projection onto other cohorts or current studios. Dance/MT awards are separate even where teaching overlaps. No completed-student score inferred from school-wide inspection. Student showreels/shows are not employment.",
                             presence=["B","C","J","A","S"] + (["T"] if year == 2022 else []),
                             provisional=dict(J=[60,70], C=[55,65]) if year == 2016 else {},
                             requires_dated_evidence=True, status="historical_closed"))
    for row in rows:
        if row["id"] == "urdang-pdmt-ba-common-v1":
            row["programme_aliases"].extend(f"BA (Hons) Professional Dance and Musical Theatre (Track {track})" for track in ("A", "B", "C"))
        if row["id"] == "italia-conti-musical-theatre-ba-common-v1":
            row["programme_aliases"].extend(f"BA (Hons) Musical Theatre ({track})" for track in ("Triple Threat", "Dance Performance"))
    return rows


def planned_references(entry):
    rows = []
    for suffix, title, path in (("triple-threat", "BA (Hons) Musical Theatre: Triple Threat", "ba-hons-in-musical-theatre-triple-threat"),
                                ("singer-actor", "BA (Hons) Musical Theatre: Singer-Actor", "ba-hons-in-musical-theatre-singer-actor"),
                                ("dance-performance", "BA (Hons) Professional Dance and Performance", "ba-hons-in-professional-dance-and-performance")):
        rows.append(entry(f"bird-{suffix}-2027-planned-v1", "Bird College", title,
                          ["BIRD Conservatoire", "Doreen Bird College"], [], ["Sidcup", "Sidcup UK"], [2027,2030], {},
                          [{"url": f"https://www.bird.ac.uk/courses/{path}/", "summary": "Separate degree advertised for September2027; not evidence of older students' curricula or of a completed cohort.", "source_period": "September2027 planned entry", "retrieval": "submitted_in_dot_report"}],
                          primary_styles=[], student_ranges={}, calculation_enabled=False,
                          status="planned", first_graduation_year=2030,
                          pending_styles={s: "Planned curriculum; numerical stage/graduate level not enabled." for s in CODES.values()},
                          note="Prospective programme only; excluded from Artist DNA calculations. Do not re-label graduates of the older combined BA.",
                          source_report=SOURCE_REPORT, source_report_sha256=SOURCE_REPORT_SHA256))
    return rows
