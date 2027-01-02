"""Date-scoped MiBE/Moorland training; no invented graduate qualification."""


def references(entry):
    current = entry(
        "mibe-elite-vocational-burnley-v1", "Mentors in Ballet Education", "Elite Classical Ballet Course",
        ["MiBE", "MIBE Ballet", "Mentors In Ballet Education (MiBE)"],
        ["Elite Vocational", "Elite Vocational Ballet Course"],
        ["Burnley", "Burnley UK", "Queens Mill Burnley"], [2026, 2027], {},
        [{"url": "https://balleteducation.co.uk/elite-vocational/",
          "summary": "Daily, audition-based classical ballet training at Queens Mill. Repertoire and solo coaching are included; no terminal professional award is identified on this page.",
          "source_period": "Current course checked January 2027", "retrieval": "direct_page"},
         {"url": "https://www.burnley.ac.uk/about/sports-enrichment/",
          "summary": "Burnley College identifies MiBE as formerly Moorland International Ballet. Institutional continuity does not prove identical programmes or qualifications.",
          "source_period": "Current page checked January 2027", "retrieval": "direct_page"}],
        terminal_award_verified=False,
        pending_styles={"classical_ballet": "Full-time ballet student stages supported; a completed graduate-level professional award/base is not verified.",
                        "contemporary": "Not confirmed in this current course specification; older EV2 descriptions are not assumed to apply.",
                        "jazz": "Not confirmed; no ballet-graduate Jazz prior without verified graduate scope."},
        training_depths={"classical_ballet": "specialist", "contemporary": "unknown", "jazz": "unknown"},
        note="MiBE, institutional successor to Moorland International Ballet. Current Elite full-time route only, not Elevate Flexi, associates, DDE, summer or all Burnley College courses. Student stage must come from CV evidence; course completion is not automatically a Level6 diploma. Current page has differing age labels; do not infer a dancer's age or training stage from those labels.")
    historical = entry(
        "moorland-professional-vocational-historical-v1", "Moorland International Ballet Academy", "Professional Vocational Course (Years 12–13)",
        ["Moorland International Ballet", "Moorland Ballet", "Moorland School"],
        ["Professional Vocational Course", "Professional Vocational Course (Level 4)", "Professional Vocational Course Level 4 Years 12-13"],
        ["Clitheroe", "Clitheroe UK", "Moorland School Clitheroe"], [2020, 2021], {},
        [{"url": "https://moorlandschool.co.uk/pressrelease/Moorland%20School%20-%20Ballet%20Application%20Doc%20-%20Video%20Requirements.pdf",
          "summary": "The 2020/21 admissions document distinguishes the Years12–13 Professional Vocational Course from younger programmes and the separate DDE. Its internal course Level4 is not proof of an RQF Level4 qualification.",
          "source_period": "2020/21 admissions document", "retrieval": "direct_document"}],
        terminal_award_verified=False,
        pending_styles={"classical_ballet": "Professional vocational student scope confirmed; terminal graduate award and graduate base unverified.",
                        "contemporary": "Graduate depth unverified in this historical source.", "jazz": "Unknown; no graduate Jazz prior inferred."},
        training_depths={"classical_ballet": "specialist", "contemporary": "unknown", "jazz": "unknown"},
        note="Historical Moorland/Clitheroe programme, retained for old CVs. MiBE is the successor institution, not proof that the current Burnley course is identical. Programme Level4 is an internal stage label, not an accredited Level4 or Level6 diploma. Other cohorts need their own evidence. Do not count student shows as employment.")
    for item in (current, historical):
        item["source_report"] = "reference_sources/uk-school-identities-mibe-sculpture.md"
        item["source_report_sha256"] = "6a43767aa1ea95a8bd3210497085a2f2a96b9ae74ac339bf307bc4f3f3da23b9"
    return [current, historical]
