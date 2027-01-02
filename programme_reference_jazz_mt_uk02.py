"""Second Jazz/MT report: nineteen institutions, exact courses and dated versions.

Band syntax is initial/advanced/completed. P stays unknown; ~ retains an
unaccepted numerical hypothesis for admin without feeding the calculation.
"""
from programme_reference_jazz_mt_uk01 import reference_factory, CODES

SOURCE_REPORT = "reference_sources/jazz-mt-uk-baremo-02.md"
SOURCE_REPORT_SHA256 = "57ee2bf47946f782718fa225f7bc02454eaaaf69459f03caa6c91ca9c5904295"


def parse_bands(text):
    graduated, students, proposed = {}, {}, {}
    for part in filter(None, (p.strip() for p in text.split(';'))):
        style, bands = part.split('=',1)
        assert style in CODES
        values = []
        for index, raw in enumerate(bands.split('/')):
            provisional = raw.startswith('~')
            band = None if raw == 'P' else [int(n) for n in raw.lstrip('~').split('-')]
            if band:
                assert len(band) == 2 and 1 <= band[0] <= band[1] <= 100
            values.append(None if provisional else band)
            if index == 2 and provisional:
                proposed[style] = band
        assert len(values) == 3
        if values[2]:
            graduated[style] = values[2]
        if any(values[:2]):
            students[style] = values[:2]
    return graduated, students, proposed


def references(entry):
    base = reference_factory(entry, SOURCE_REPORT, SOURCE_REPORT_SHA256)

    def make(id, school, programme, aliases, titles, campuses, years, bands, primary, urls, note,
             pending=None, presence=(), **extra):
        g, ia, provisional = parse_bands(bands)
        return base(id, school, programme, aliases, titles, campuses, years, g, ia, primary,
                    urls, note, pending=pending, presence=presence, provisional=provisional, **extra)

    mt = "Trinity Level 6 Diploma in Professional Musical Theatre"
    dance = "Trinity Level 6 Diploma in Professional Dance"
    rows = [
        make("gsa-musical-theatre-ba-v1", "Guildford School of Acting", "BA (Hons) Musical Theatre",
             ["GSA", "GSA University of Surrey"], [], ["Guildford", "Guildford Surrey", "University of Surrey Guildford"], [2025,2027],
             "B=30-40/40-50/45-55;J=30-40/40-60/55-65;Com=P/35-45/40-50;T=30-40/40-50/50-60;A=35-45/45-60/60-70;S=35-45/45-60/60-70", ["A","S"],
             ["https://catalogue.surrey.ac.uk/2025-6/programme/URC13-3", "https://catalogue.surrey.ac.uk/2025-6/module/MUT1021", "https://catalogue.surrey.ac.uk/2025-6/module/MUT2022"],
             "Common BA MT core, not Actor-Musician, MA, foundation or early exit awards. Dance streaming does not select the highest group. Commercial begins in year2; social dance and Street exposure do not establish universal Ballroom/Latin or Urban levels. Combined dance hours are not per-style hours."),
        make("lipa-dance-ba-current-v1", "Liverpool Institute for Performing Arts", "BA (Hons) Dance",
             ["LIPA"], [], ["Liverpool", "Mount Street Liverpool"], [2025,2027],
             "B=30-40/40-55/50-60;C=30-40/40-60/55-65;J=30-40/40-60/~60-70;Com=30-40/40-60/55-65;T=30-40/40-50/45-55;A=25-35/35-45/40-50;S=25-35/35-45/40-50", ["C","J","Com"],
             ["https://lipa.ac.uk/media/2kkcnqpg/33342_dance_26-27.pdf", "https://www.lipa.ac.uk/courses/undergraduate-courses/ba-hons-dance/", "https://www.lipa.ac.uk/about-us/policy/information-for-ljmu-continuing-students/"],
             "Dance BA only. LJMU continuing awards and LIPA's own awards depend on entry cohort; no single universal validator asserted. Jazz completed60–70 is provisional. Aerial is not universal Acrobatics; Performance Company and student roles are not employment.", pending=dict(J="Completed Jazz60–70 proposed, not enabled pending calibration.")),
        make("lipa-acting-musical-theatre-ba-v1", "Liverpool Institute for Performing Arts", "BA (Hons) Acting (Musical Theatre)",
             ["LIPA"], [], ["Liverpool", "Mount Street Liverpool"], [2026,2027],
             "B=25-35/35-45/40-50;J=30-40/40-50/45-55;T=25-35/35-45/40-50;A=35-45/45-60/60-70;S=35-45/45-60/55-65", ["A","S"],
             ["https://lipa.ac.uk/courses/undergraduate-courses/ba-hons-acting-musical-theatre/", "https://www.lipa.ac.uk/about-us/programme-catalogue/"],
             "Distinct Acting(MT) programme; never inherits Dance BA. Current curriculum reference, not proof of an earlier title or first graduate year. Ballroom exposure does not establish Latin; stage combat is not Acrobatics. Awarding body and completion must agree with the individual's cohort."),
        make("emil-dale-musical-theatre-ba-core-pending-v1", "Emil Dale Academy", "BA (Hons) Musical Theatre",
             ["EDA", "Emil Dale's Performing Arts Academy", "Emil Dale’s Performing Arts Academy"], [], ["Letchworth", "Letchworth Garden City", "Broadway Letchworth"], [2025,2027],
             "B=P/P/~40-55;J=P/P/~55-65;T=P/P/~40-50;A=P/P/~50-60;S=P/P/~50-60", ["J","A","S"],
             ["https://www.emildale.co.uk/3-year-musical-theatre-course", "https://www.emildale.co.uk/faq"],
             "Bedfordshire BA. Separate mandatory degree core from optional15–18 private hours, including private1:1 Singing, Contemporary/Commercial and workshops. All numerical hypotheses are held until the mandatory minimum is verified by cohort. No package bonus or extra disciplines assigned automatically. Historic Hitchin needs its own version.", presence=["B","J","T","A","S"],
             optional_provision="Private vocational package is optional and not required for the BA; evidence of purchase/attendance is not inferred from institution name."),
        make("wilkes-musical-theatre-ba-v1", "Wilkes Academy", "BA (Hons) Musical Theatre",
             ["Wilkes Academy of Performing Arts", "Wilkes Academy Limited"], [], ["Swindon", "Swindon UK"], [2025,2027],
             "B=30-40/40-50/45-55;J=30-40/40-60/55-65;Com=30-40/40-55/50-60;T=25-35/35-45/40-50;A=35-45/45-60/55-65;S=35-45/45-60/55-65", ["J","A","S"],
             ["https://wilkesacademy.co.uk/wp-content/uploads/2025/03/Wilkes-Academy-Prospectus-2025_26.pdf", "https://wilkesacademy.co.uk/courses/ba-hons-musical-theatre/"],
             "Staffordshire BA core only, not junior Stoke, RSL Level3, Industry Year or unaccredited extra year. Contemporary musical repertoire is not Contemporary dance. No individual vocal1:1 or cruise/pantomime contract inferred."),
        make("brighton-musical-theatre-ba-common-v1", "The Brighton Academy", "BA (Hons) Musical Theatre",
             ["TBA", "Brighton Academy"], ["BA (Hons) Musical Theatre (Dancer/Singer)", "BA (Hons) Musical Theatre (Actor/Singer)"], ["Brighton", "Hove", "Brighton and Hove"], [2026,2027],
             "A=30-40/40-55/50-60;S=35-45/45-60/60-70", ["A","S"],
             ["https://www.thebrightonacademy.com/courses/musical-theatre-ba-hons", "https://www.thebrightonacademy.com/campuses"],
             "Common Dancer/Singer and Actor/Singer core, no default strongest pathway. Audition styles and combined dance credits do not establish each student's dance curriculum. Actor/Singer Acting55–65 uplift remains provisional. Bath Spa franchise/campus assignments must be cohort-specific; Nardone partner and one-year certificates are separate."),
        make("brighton-professional-dance-ba-common-v1", "The Brighton Academy", "BA (Hons) Professional Dance",
             ["TBA", "Brighton Academy"], [], ["Brighton", "Hove", "Brighton and Hove"], [2026,2027],
             "B=30-40/40-50/45-55;J=30-40/40-55/45-55;T=25-35/35-45/40-50", ["J"],
             ["https://www.thebrightonacademy.com/courses/professional-dance-ba-hons"],
             "Unspecified Dance route uses common core only. Classical Ballet and Professional Dance specialisms require explicit route evidence. Acting/Singing presence is not a specialist score; educational projects are not employment.", presence=["A","S"]),
        make("brighton-dance-ba-professional-route-v1", "The Brighton Academy", "BA (Hons) Professional Dance (Professional Dance Pathway)",
             ["TBA", "Brighton Academy"], ["BA (Hons) Professional Dance (Professional Pathway)"], ["Brighton", "Hove", "Brighton and Hove"], [2026,2027],
             "B=30-40/40-50/45-55;C=30-40/40-55/50-60;J=30-40/40-60/55-65;Com=30-40/40-55/55-65;T=25-35/35-45/40-50", ["J","Com"],
             ["https://www.thebrightonacademy.com/courses/professional-dance-ba-hons"],
             "Explicit Professional Dance pathway only. Common BA title without route resolves conservatively elsewhere. No strongest-route inference, Acting/Singing specialism or professional employment from productions.", presence=["A","S"]),
        make("brighton-dance-ba-classical-route-v1", "The Brighton Academy", "BA (Hons) Professional Dance (Classical Ballet Pathway)",
             ["TBA", "Brighton Academy"], ["BA (Hons) Professional Dance (Classical Ballet)"], ["Brighton", "Hove", "Brighton and Hove"], [2026,2027],
             "B=30-40/40-60/55-65;C=30-40/40-55/50-60;J=30-40/40-55/40-55;T=25-35/35-45/40-50", ["B"],
             ["https://www.thebrightonacademy.com/courses/professional-dance-ba-hons"],
             "Explicit Classical Ballet route within the Dance BA, not a generic Ballet BA inferred from audition labels. No Commercial or Acting/Singing depth borrowed from other routes.", presence=["A","S"]),
        make("rcs-musical-theatre-ba-v1", "Royal Conservatoire of Scotland", "BA Musical Theatre",
             ["RCS"], ["Bachelor of Arts Musical Theatre"], ["Glasgow", "Glasgow UK", "Renfrew Street Glasgow"], [2026,2027],
             "J=30-40/40-55/45-55;T=25-35/35-45/40-50;A=35-45/45-60/60-70;S=35-45/45-60/60-70", ["A","S"],
             ["https://www.rcs.ac.uk/courses/ba-musical-theatre/", "https://www.rcs.ac.uk/bio/charlie-allen/"],
             "MT BA distinct from Modern Ballet, music Jazz, MA and RSAMD historical programmes. Additional actor-musicianship or movement hours are not universal. Ballet shoes do not establish a Ballet curriculum. Future revalidation is not applied to old cohorts."),
        make("liverpool-theatre-mt-level6-v1", "Liverpool Theatre School", mt,
             ["LTS", "Liverpool Theatre School & College"], ["Level 6 Diploma in Professional Musical Theatre"], ["Liverpool", "Sefton Street Liverpool"], [2024,2026],
             "B=30-40/35-50/40-55;J=30-40/40-60/55-65;A=30-40/40-55/50-60;S=30-40/40-55/50-60", ["J","A","S"],
             ["https://liverpooltheatreschool.co.uk/diploma-in-professional-musical-theatre-level-6-three-year-course/", "https://files.ofsted.gov.uk/v1/file/50244914"],
             "MT Level6 only. Recent vocal/acting improvements do not rewrite the2019 curriculum. No dance styles borrowed from Dance awards; student shows and stage combat do not imply work or Acrobatics."),
        make("liverpool-theatre-dance-level6-v1", "Liverpool Theatre School", dance,
             ["LTS", "Liverpool Theatre School & College"], ["Level 6 Diploma in Professional Dance"], ["Liverpool", "Sefton Street Liverpool"], [2024,2026],
             "B=30-40/40-50/45-55;C=30-40/40-60/55-65;J=30-40/40-60/55-65;Com=25-35/35-50/45-55;T=25-35/35-50/40-55;S=25-35/35-50/45-55;Ac=25-35/35-45/40-50", ["C","J"],
             ["https://liverpooltheatreschool.co.uk/btec-level-3-extended-diploma-in-dance-or-musical-theatre-copy-2/", "https://files.ofsted.gov.uk/v1/file/50244914"],
             "Verified content is the three-year Level6 Dance course despite the reused BTEC URL. Acro class presence supports only general limited-confidence technique, not every apparatus/trick. MT and two-year Level5 stay separate."),
        make("liverpool-theatre-dance-level5-v1", "Liverpool Theatre School", "Trinity Level 5 Diploma in Professional Dance",
             ["LTS", "Liverpool Theatre School & College"], ["Level 5 Diploma in Professional Dance"], ["Liverpool", "Sefton Street Liverpool"], [2024,2026],
             "B=25-35/35-45/40-50;C=30-40/40-55/50-60;J=30-40/40-50/40-55;Com=25-35/35-45/40-50;T=25-35/35-45/40-50", ["C"],
             ["https://liverpooltheatreschool.co.uk/btec-level-3-extended-diploma-in-dance-or-musical-theatre-copy/"],
             "Completed two-year Level5, not Level6 or three-year graduate title. Only its own Contemporary-led curriculum; no other route's vocal or Acro training."),
        make("addict-dance-performance-ba-v1", "Addict Dance Academy", "BA (Hons) Dance Performance",
             ["Addict", "Addict Dance Studios"], [], ["Leicester", "Imperial House Leicester", "Haymarket Theatre Leicester"], [2026,2026],
             "B=30-40/40-50/45-55;C=30-40/40-55/50-60;J=30-40/40-60/60-70;Com=30-40/40-60/60-70;U=30-40/40-55/50-60;T=25-35/35-45/40-50;BL=P/P/~40-50", ["J","Com"],
             ["https://addictdanceacademy.co.uk/courses/fda-dance/", "https://addictdanceacademy.co.uk/wp-content/uploads/2026/03/Addict-Dance-Academy-Prospectus-2026.pdf"],
             "UWL full BA, not older HND/FdA or one-year top-up despite reused URL. Separate Jazz and Commercial modules support separate scores. Latin presence alone does not fix combined Ballroom/Latin depth; that hypothesis is held. Acting/Singing supporting exposure stays unrated.", presence=["A","S","BL"]),
        make("addict-musical-theatre-ba-v1", "Addict Dance Academy", "BA (Hons) Musical Theatre Performance",
             ["Addict", "Addict Dance Studios"], [], ["Leicester", "Imperial House Leicester", "Haymarket Theatre Leicester"], [2026,2026],
             "B=25-35/35-45/40-50;J=30-40/40-55/50-60;Com=25-35/35-50/45-55;U=25-35/35-45/40-50;T=25-35/35-45/40-50;A=35-45/45-55/55-65;S=35-45/45-55/55-65;BL=P/P/~40-50", ["A","S"],
             ["https://addictdanceacademy.co.uk/courses/fda-musical-theatre/", "https://addictdanceacademy.co.uk/wp-content/uploads/2026/03/Addict-Dance-Academy-Prospectus-2026.pdf"],
             "Full BA MT Performance, not Dance BA or top-up. Conflicting published module-credit totals are not normalised into style hours. Hip-hop supports limited Urban scope; Latin-only Ballroom/Latin range is held. No Contemporary inherited from Dance.", presence=["BL"]),
        make("dancebox-dance-mt-ba-v1", "Dancebox Studios & Theatre Works", "BA (Hons) Professional Dance & Musical Theatre",
             ["Dancebox", "Dancebox Studios and Theatre Works"], ["BA (Hons) Professional Dance and Musical Theatre"], ["Milton Keynes", "Regency Court Milton Keynes"], [2026,2026],
             "B=30-40/40-50/45-55;J=30-40/40-60/60-70;Com=30-40/40-60/55-65;T=25-35/35-50/40-55;A=30-40/40-55/50-60;S=30-40/40-55/50-60", ["J","Com"],
             ["https://www.danceboxstudios.co.uk/courses", "https://www.danceboxstudios.co.uk/degree-auditions-2026"],
             "BNU Dance/MT award only. Additional Professional Development/Enrichment is not degree credit or a professional contract. Lyrical is not independent Contemporary; individual career focus does not prove every elective."),
        make("dancebox-commercial-dance-ba-v1", "Dancebox Studios & Theatre Works", "BA (Hons) Professional Commercial Dance & Performance",
             ["Dancebox", "Dancebox Studios and Theatre Works"], ["BA (Hons) Professional Commercial Dance and Performance"], ["Milton Keynes", "Regency Court Milton Keynes"], [2026,2026],
             "B=30-40/40-50/40-55;J=30-40/40-60/50-60;Com=35-45/45-60/60-70", ["Com"],
             ["https://www.danceboxstudios.co.uk/courses", "https://www.ucas.com/explore/courses/143e3090-7f2d-4e54-854a-3b2dd6452e33/course"],
             "Commercial degree, not Dance/MT. Presenting is not Acting. Singing where applicable and project-based aerial/Acro/circus/fire are not universal; Latin exposure does not establish combined Ballroom/Latin depth. Future cruise/cabaret BA stays separate.", presence=["S","BL"]),
        make("leeds-conservatoire-musical-theatre-ba-v1", "Leeds Conservatoire", "BA (Hons) Musical Theatre",
             ["Leeds College of Music"], [], ["Leeds", "Quarry Hill Leeds", "Playhouse Square Leeds"], [2019,2026],
             "B=30-40/40-50/45-55;J=30-40/40-60/55-65;T=25-35/35-45/40-50;A=35-45/45-60/60-70;S=35-45/45-60/60-70", ["A","S"],
             ["https://www.leedsconservatoire.ac.uk/media/uzpfbxm2/dance-1-fundamentals-of-dance-24-25.pdf", "https://www.leedsconservatoire.ac.uk/media/zdzlt1ur/ba-hons-musical-theatre-v1.pdf", "https://www.leedsconservatoire.ac.uk/courses/undergraduate-courses/ba-hons-musical-theatre/"],
             "MT BA from2019; rename in2020 does not make music Jazz or other acting degrees equivalent. Contemporary Jazz is not Contemporary dance. Street/commercial Jazz complements are not independently quantified. Voice credits are not all singing hours.", presence=["Com","U"]),
        make("arden-musical-theatre-ba-v1", "The Arden School of Theatre", "BA (Hons) Musical Theatre",
             ["The Arden", "Arden School of Theatre", "UCEN Manchester - The Arden"], [], ["Manchester", "Manchester City Campus"], [2021,2026],
             "B=P/P/~45-55;J=30-40/40-60/55-65;T=25-35/35-50/40-55;A=35-45/45-60/60-70;S=35-45/45-60/60-70", ["A","S"],
             ["https://thearden.ucenmanchester.ac.uk/courses/musical-theatre/", "https://www.ucenmanchester.ac.uk/media/filer_public/6c/4b/6c4b9106-3e63-456a-95f5-700f6ba57a9b/the-arden-subject-area-guide-2021.pdf"],
             "Historic/current MT core; validator changes to UCEN-owned awards are cohort-dependent, not one universal award. Ballet numerical hypothesis held. Future2027 module list is not retrospectively assigned to older students."),
        make("arden-dance-performance-ba-historical-v1", "The Arden School of Theatre", "BA (Hons) Dance and Performance",
             ["The Arden", "Arden School of Theatre"], [], ["Manchester", "Manchester City Campus"], [2021,2026],
             "B=P/P/~40-55;C=30-40/40-60/55-65;J=30-40/40-60/55-65;Com=30-40/40-60/55-65", ["C","J","Com"],
             ["https://thearden.ucenmanchester.ac.uk/courses/dance-and-performance/", "https://www.ucenmanchester.ac.uk/media/filer_public/6c/4b/6c4b9106-3e63-456a-95f5-700f6ba57a9b/the-arden-subject-area-guide-2021.pdf"],
             "Previous Dance and Performance BA, not prospective Professional Dance. Dance specialism is not inferred; aerial is not universal Acrobatics and audition footwear is not a confirmed Ballet/Tap curriculum.", presence=["T"]),
        make("db-musical-theatre-diploma-pending-v1", "D&B School of Performing Arts", "D&B Diploma in Musical Theatre",
             ["D&B Academy of Performing Arts", "D and B School of Performing Arts"], [], ["Bromley", "Central Studios Bromley"], [2023,2026],
             "B=P/P/~40-50;A=P/P/~55-65;S=P/P/~55-65", ["A","S"],
             ["https://cdmt.org.uk/d-b-performing-arts/", "https://cdmt.org.uk/head-of-ballet-ballet-tutor-vacancy/"],
             "Private course identity only until official syllabus, title equivalence and awarding body are verified. No automatic graduate numerical level from CDMT membership, a tutor vacancy or audition. DDE, BTEC, juniors, screen-acting title and agency are separate.", presence=["B","A","S"], terminal_award_verified=False),
        make("mepa-musical-theatre-performing-arts-course-v1", "MEPA College", "Professional Musical Theatre & Performing Arts Programme",
             ["Mandy Ellen Performing Arts"], ["Professional Musical Theatre and Performing Arts Programme"], ["Maidstone", "Rocky Hill Maidstone"], [2025,2026],
             "B=30-40/40-50/45-55;C=P/P/~40-55;J=30-40/40-60/55-65;Com=P/P/~40-55;T=30-40/40-50/45-55;A=35-45/45-60/55-65;S=35-45/45-60/55-65", ["J","A","S"],
             ["https://www.mepacollege.com/courses/professional-musical-theatre-and-performing-arts-programme", "https://www.mepacollege.com/themes/mepa-college/assets/mepa-prospectus.pdf"],
             "Completed three-year private professional course can support technical baselines; external/RQF performance award remains unverified. Contemporary/Commercial extras held pending compulsory scope. No universal Acro/Hip-hop or private vocal1:1. Academy/Studios, Pearson awards and DDE are distinct.",
             presence=["C","Com","U"], terminal_award_verified=False, completion_based_ranges=True, minimum_completion_years=3, requires_dated_evidence=True),
        make("mepa-dance-teacher-training-course-v1", "MEPA College", "Professional Dance & Teacher Training Programme",
             ["Mandy Ellen Performing Arts"], ["Professional Dance and Teacher Training Programme"], ["Maidstone", "Rocky Hill Maidstone"], [2025,2026],
             "B=30-40/40-55/50-60;C=P/P/~50-60;J=30-40/40-60/55-65;Com=P/P/~50-60;T=30-40/40-55/50-60", ["J"],
             ["https://www.mepacollege.com/courses/professional-dance-and-teacher-training-programme", "https://www.mepacollege.com/themes/mepa-college/assets/mepa-prospectus.pdf"],
             "Three-year professional course completion is not automatic IDTA Level4 teaching award or a performance degree. Only supported common technical core is scored; extra subject scope held. Acting/Singing are not inherited from the MT course.",
             presence=["C","Com","U"], terminal_award_verified=False, completion_based_ranges=True, minimum_completion_years=3, requires_dated_evidence=True),
        make("millennium-worcester-musical-theatre-ba-v1", "Millennium Performing Arts", "BA (Hons) Musical Theatre",
             ["MPA", "Millennium Performing Arts College", "Millennium Performing Arts Ltd"], ["BA (Hons) Musical Theatre (University of Worcester)"], ["London", "The Factory London", "Hornsey Road London"], [2024,2026],
             "B=25-35/35-45/40-50;C=25-35/35-45/40-50;J=30-40/40-55/50-60;Com=25-35/35-45/40-50;A=35-45/45-55/55-65;S=35-45/45-55/55-65", ["A","S"],
             ["https://www2.worc.ac.uk/aqu/documents/BAMusicalTheatre2024-25.pdf", "https://www.worcester.ac.uk/courses/musical-theatre-ba-with-millennium-performing-arts-hons"],
             "Worcester BA specification2024/25 onwards. Historical UCA, Trinity and current Dance Levels3–5 are separate. Tap is not inherited from Diploma, tutorials do not prove vocal1:1, and combined Dance/fitness hours are not per-discipline hours.", requires_dated_evidence=True),
        make("millennium-dance-diploma-levels3-5-v1", "Millennium Performing Arts", "Professional Diploma in Dance Levels 3–5",
             ["MPA", "Millennium Performing Arts College"], ["Professional Diploma in Dance Levels 3-5"], ["London", "The Factory London", "Hornsey Road London"], [2026,2026],
             "B=30-40/40-50/45-55;C=30-40/40-55/50-60;J=30-40/40-60/55-65;Com=30-40/40-55/50-60;T=25-35/35-45/40-50", ["J"],
             ["https://www.mpacollege.co.uk/courses"],
             "Three-year private Dance course. Levels3–5 marketing is not proof of an external award, TrinityLevel6 or degree. Completion-based technical core only; vocal option, Acting depth and Hip-hop breadth are not quantified. ToTheCore intensive excluded.",
             presence=["A","S","U"], terminal_award_verified=False, completion_based_ranges=True, minimum_completion_years=3, requires_dated_evidence=True),
        make("lcpa-trinity-musical-theatre-pending-v1", "Leicester College of Performing Arts", mt,
             ["LCPA", "The Leicester College of Performing Arts"], ["Level 6 Diploma in Professional Musical Theatre"], ["Leicester", "Garden Street Leicester"], [2026,2026],
             "", ["A","S"], ["https://www.trinitycollege.com/qualifications/PPAD/level-6-musical-theatre"],
             "Trinity course identity and broad MT presence only. All numerical stages pending syllabus evidence; individual alumni success is not a college-wide score. Not Leicester College, London College of PA, HNC or BTEC.", presence=["A","S"]),
        make("lcpa-hnc-musical-theatre-pending-v1", "Leicester College of Performing Arts", "HNC Musical Theatre Level 4",
             ["LCPA", "The Leicester College of Performing Arts"], ["Level 4 HNC Musical Theatre"], ["Leicester", "Garden Street Leicester"], [2025,2026],
             "", ["A","S"], ["https://www.coventrycollege.ac.uk/courses/hnc-musical-theatre-lcpa/"],
             "One-year HNC in partnership with Coventry College, not a three-year BA or TrinityLevel6. Mandatory Jazz/Tap/Acting/Singing units establish presence, not a numerical level; awarding-body detail remains pending.", presence=["J","T","A","S"], terminal_award_verified=False),
        make("slp-professional-dance-level6-v1", "SLP College", dance,
             ["SLP", "SLP Performance College"], ["Level 6 Diploma in Professional Dance"], ["Garforth", "Garforth Leeds", "Leeds"], [2023,2026],
             "B=30-40/40-50/45-55;C=30-40/40-55/50-60;J=30-40/40-60/55-65;Com=30-40/40-55/50-60;A=25-35/35-45/40-50;S=25-35/35-45/40-50", ["J"],
             ["https://www.slpcollege.co.uk/courses/level-6-diploma-in-professional-dance", "https://files.ofsted.gov.uk/v1/file/50237738"],
             "Trinity Dance only. Acting/Singing modules introduced by2023; full-course completed bands require a compatible2026+ completion and are not applied to earlier graduates. No MT dance-genre selections or SLP Extra inherited.", style_completion_not_before=dict(acting=2026,singing=2026)),
        make("slp-musical-theatre-level6-v1", "SLP College", mt,
             ["SLP", "SLP Performance College"], ["Level 6 Diploma in Professional Musical Theatre"], ["Garforth", "Garforth Leeds", "Leeds"], [2025,2026],
             "A=30-40/40-55/50-60;S=35-45/45-60/55-65", ["A","S"],
             ["https://www.slpcollege.co.uk/courses/level-6-diploma-in-professional-musical-theatre"],
             "MT Diploma Singing key skill/Acting support. Two dance genres are chosen by the individual; no Ballet/Jazz/other dance grades inferred from an audition or from the Dance Diploma. Mandatory vocal provision is distinct from optional SLP Extra."),
        make("madd-trinity-musical-theatre-pending-v1", "MADD College", mt,
             ["MADD", "Midlands Academy of Dance & Drama", "Midlands Academy of Dance and Drama"], ["Level 6 Diploma in Professional Musical Theatre"], ["Nottingham", "Canal Street Nottingham"], [2026,2026],
             "", ["A","S"], ["https://www.maddcollege.co.uk/courses/diploma-in-professional-musical-theatre/", "https://www.maddcollege.co.uk/courses/musical-theatre-diploma/"],
             "One Trinity MT award reference. Alternate MT diploma marketing title needs matching cohort/award before consolidation, not a second qualification. All numerical stages pending a proper curriculum map.", presence=["A","S"]),
        make("madd-private-dance-diploma-v1", "MADD College", "3 Year Professional Dance Diploma",
             ["MADD", "Midlands Academy of Dance & Drama", "Midlands Academy of Dance and Drama"], ["Three Year Professional Dance Diploma", "Professional Dance Diploma"], ["Nottingham", "Canal Street Nottingham"], [2026,2026],
             "B=30-40/40-50/45-55;C=P/P/~45-55;J=30-40/40-60/55-65;BL=25-35/35-45/40-50;T=25-35/35-45/40-50;S=25-35/35-45/40-50", ["J"],
             ["https://www.maddcollege.co.uk/courses/professional-dance-diploma/"],
             "Completed three-year private Dance diploma; formal external award/RQF remains unverified, not TrinityLevel6 by default. Latin and Ballroom are both documented. Contemporary Lyrical alone does not fix separate Contemporary depth; its hypothesis is held. No Acting inherited from MT.",
             presence=["C"], terminal_award_verified=False, completion_based_ranges=True, minimum_completion_years=3, requires_dated_evidence=True),
        make("madd-musical-theatre-performance-ba-pending-v1", "MADD College", "BA (Hons) Musical Theatre Performance",
             ["MADD", "Midlands Academy of Dance & Drama", "Midlands Academy of Dance and Drama"], [], ["Nottingham", "Canal Street Nottingham"], [2026,2026],
             "", ["A","S"], ["https://www.maddcollege.co.uk/courses/ba-hons-in-musical-theatre-performance/"],
             "Bedfordshire BA distinct from private and Trinity diplomas. New offer without verified first graduate cohort or per-style curriculum; no numerical stage band is inferred. Foundation, top-up and external BA Acting are separate.", presence=["A","S"]),
        make("morea-dance-performing-arts-three-year-v1", "Morea Performing Arts", "3 Year Dance & Performing Arts Course",
             ["Morea"], ["3 year Diploma in Dance and Performing Arts", "3 years Dance & Performing Arts Diploma", "Dance & Performing Arts Diploma"], ["Cheltenham", "St George's Street Cheltenham", "Cheltenham UK"], [2024,2026],
             "B=30-40/40-50/45-55;C=30-40/40-55/55-65;J=30-40/40-60/55-65;Com=P/P/~45-55;T=25-35/35-45/40-50;A=25-35/35-45/45-55;S=25-35/35-45/45-55", ["C","J"],
             ["https://www.moreaperformingarts.com/courses?lang=es", "https://www.moreaperformingarts.com/_files/ugd/cae44f_63b5661c139341108c1cf875edc3b34b.pdf", "https://www.moreaperformingarts.com/qualifications"],
             "One completed three-year professional course across diploma-name variants. External awarding body is unverified: no TrinityLevel6/BA or automatic DDE claim. Course completion can support a limited-confidence technical baseline. Commercial Jazz does not independently establish Commercial45–55, which stays proposed. Associates Ballroom, folk/contact, tricks and virtuosity do not establish universal Ballroom/Latin or Acrobatics. Postal-code discrepancy is not a second campus.",
             presence=["Com"], terminal_award_verified=False, completion_based_ranges=True, minimum_completion_years=3, requires_dated_evidence=True),
    ]

    # The shared curriculum is documented across these courses; final awards stay distinct.
    smc_bands = "B=30-40/40-50/45-55;C=30-40/40-55/50-60;J=30-40/40-60/55-65;Com=25-35/35-50/45-55;T=25-35/35-50/40-55;A=30-40/40-55/50-60;S=30-40/40-55/50-60"
    for suffix, title, aliases in (("internal", "Performer’s Diploma", ["Performer's Diploma", "Performers Diploma"]),
                                    ("dance-l6", dance, ["Level 6 Diploma in Professional Dance"]),
                                    ("mt-l6", mt, ["Level 6 Diploma in Professional Musical Theatre"]),
                                    ("ba", "BA (Hons) Performing Arts", [])):
        internal = suffix == 'internal'
        rows.append(make(f"stella-mann-{suffix}-v1", "Stella Mann College of Performing Arts", title,
                         ["Stella Mann College", "Stella Mann", "SMC"], aliases, ["Bedford", "Linden Road Bedford"], [2022,2026], smc_bands, ["J"],
                         ["https://www.stellamanncollege.co.uk/our-courses/", "https://www.northampton.ac.uk/community/partners/uk-partners/stella-mann-college-of-performing-arts/", "https://files.ofsted.gov.uk/v1/file/50187585"],
                         "Common college curriculum across routes, not a bonus for choosing BA or external assessment. The2022 Ofsted sample was Trinity/DaDA, not HE; no universal inspection grade assigned. Internal Diploma, Trinity awards and Northampton BA stay distinct; Middlesex top-up and short certificates excluded. Paired awards in one attendance period must not create a second training period.",
                         terminal_award_verified=not internal, completion_based_ranges=internal,
                         minimum_completion_years=3 if internal else 0))
    for title, suffix in ((dance,"dance"),(mt,"mt")):
        rows.append(make(f"millennium-trinity-{suffix}-2019-v1", "Millennium Performing Arts", title,
                         ["MPA", "Millennium Performing Arts College"], [title.replace('Trinity ', '')], ["Woolwich", "Woolwich London", "London"], [2019,2019],
                         "J=P/P/~55-65", ["J"], ["https://files.ofsted.gov.uk/v1/file/50090383"],
                         "2019 Trinity award reference only, no numeric inference for other years or current Dance Levels3–5. Jazz55–65 remains provisional; observed Ballet/Singing/Acting do not establish universal depth. Woolwich/modern Hornsey campus transition is not silently merged.",
                         presence=["B","J","A","S"], requires_dated_evidence=True, status="historical"))
    rows.append(make("millennium-uca-musical-theatre-ba-historical-v1", "Millennium Performing Arts", "BA (Hons) Musical Theatre",
                     ["MPA", "Millennium Performing Arts College"], ["BA (Hons) Musical Theatre (UCA)", "BA (Hons) Musical Theatre (Dance Pathway)"],
                     ["Woolwich", "Woolwich London", "London"], [2015,2018], "", [],
                     ["https://www.qaa.ac.uk/docs/qaa/reports/millennium-performing-arts-her-ap-18.pdf"],
                     "Historical UCA BA introduced2015, Dance pathway approved2016. Identity only: no Worcester2024 numerical bands, modern campus or current diploma inherited. First introduction is not graduation; historical route/style depth remains pending.",
                     requires_dated_evidence=True, status="historical"))
    # Full HE awards retained as identities; no unsourced transfer of degree bands.
    for school, names, campus, prefix, specialisms, urls in (
        ("MEPA College", ["Mandy Ellen Performing Arts"], "Maidstone", "mepa", ["Musical Theatre and Dance"], ["https://www.mepacollege.com/courses/level-4-hnc-and-level-5-hnd-musical-theatre-and-dance"]),
        ("MADD College", ["MADD", "Midlands Academy of Dance & Drama", "Midlands Academy of Dance and Drama"], "Nottingham", "madd", ["Performing Arts (Dance)", "Performing Arts (Musical Theatre)"], ["https://www.maddcollege.co.uk/courses/hnc-in-professional-dance/", "https://www.maddcollege.co.uk/courses/hnc-in-performing-arts/"])):
        for level, award in ((4,"HNC"),(5,"HND")):
            for index, specialism in enumerate(specialisms):
                rows.append(make(f"{prefix}-{award.lower()}-{index}-pending-v1", school, f"Level {level} {award} in {specialism}",
                                 names, [f"{award} in {specialism}"], [campus], [2026,2026], "", [], urls,
                                 "Pearson Higher National identity, no numerical stage map verified. HNC is an independent Level4 award and HND Level5, not a three-year BA/Level6 or the private Diploma. Optional specialist units do not populate every style.", presence=["B","C","J"] if specialism == "Performing Arts (Dance)" else []))
    for row in rows:
        if not row["terminal_award_verified"]:
            row["style_confidence"] = {s: "limited" for s in CODES.values()}
    return rows


def planned_references(entry):
    base = reference_factory(entry, SOURCE_REPORT, SOURCE_REPORT_SHA256)
    candidates = [
        ("liverpool-theatre-new-mt", "Liverpool Theatre School", "BA (Hons) Musical Theatre", "Liverpool", "https://www.nscd.ac.uk/study/collaborative-partnerships/liverpool-theatre-school/"),
        ("liverpool-theatre-new-dance", "Liverpool Theatre School", "BA (Hons) Professional Dance", "Liverpool", "https://www.nscd.ac.uk/study/collaborative-partnerships/liverpool-theatre-school/"),
        ("liverpool-theatre-certhe", "Liverpool Theatre School", "CertHE Musical Theatre", "Liverpool", "https://www.nscd.ac.uk/study/collaborative-partnerships/liverpool-theatre-school/"),
        ("dancebox-new-dance", "Dancebox Studios & Theatre Works", "BA (Hons) Professional Dance Performance", "Milton Keynes", "https://www.danceboxstudios.co.uk/auditions"),
        ("arden-new-professional-dance", "The Arden School of Theatre", "BA (Hons) Professional Dance", "Manchester", "https://www.ucenmanchester.ac.uk/courses/professional-dance/"),
        ("slp-new-mt-performance", "SLP College", "BA (Hons) Musical Theatre (Performance)", "Garforth", "https://www.slpcollege.co.uk/courses/ba-hons-musical-theatre-performance"),
    ]
    return [base(f"{id}-2027-planned-v1", school, title, [], [], [campus], [2027,2030], {}, {}, [], [url],
                 "New/unverified offer, not evidence of an existing graduate or current course depth. Excluded from all Artist DNA calculations; no older awards replaced."
                 + (" SLP UCAS2026 versus current2027 entry remains unresolved." if school == "SLP College" else ""),
                 calculation_enabled=False, status="planned") for id, school, title, campus, url in candidates]
