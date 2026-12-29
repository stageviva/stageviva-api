# StageViva career and opportunity system — agreed implementation

Status: implemented; offline checks passed; owner acceptance tests pending. Dot is NOT connected. No mass paid reanalysis or destructive cleanup is authorised by a test run.

## Accepted product contract

- Six contract types: long_term (>=6 calendar months/permanent), season, project (8 days to <6 months, non-seasonal), short_production (1–7 days including rehearsals), agency (representation), apprenticeship. One main, at most one supported second type.
- Pay independent: paid/unpaid/not_specified. No inference that apprenticeships are unpaid or that a casting agency is offering representation.
- Ten independent scored families: classical_ballet, contemporary, jazz, commercial, urban_dance, ballroom_latin, tap, acting, singing, acrobatics. Aliases retain specific techniques (hip hop is urban dance + hip hop capability).
- All ten artist fields exist. Unknown ability is null, never 1 or 0. Techniques are yes/no only when evidenced/confirmed; otherwise unknown. Primary ability never implies every sub-technique.
- Opportunity: 1–2 primary disciplines; three only where equal importance is evidenced; <=3 secondary. Scores 1–100 with company/programme/source basis; no generic 65.
- Requirements: mandatory/preferred/unknown, alternatives and separate role groups preserved. Confirmed mandatory failures exclude; missing mandatory facts stay pending. Preferred unknown does not block.
- Matching weights: primary 65, secondary 15, preferred 10, artist preferences 10 (location 5, work type 3, start 2). Absent opportunity groups transfer to primary, not to an artist's missing claims.
- Style fit curve: differences -30/-25/-20/-15/-10/-5/0/+5/+10 map to 0/20/40/60/75/85/90/95/100, interpolated and bounded. No overqualification penalty. Percent means estimated fit, not hiring probability.
- Artist training ranges: recreational15–25/intermediate30–40/initial40–50/advanced50–60/graduate C55–65 B60–70 A65–75. Programme-specific secondary ranges retained; awards/student roles/courses position within range. Best supported training or professional base wins, then relevant duration (0.5y+1,1+3,2+5,3+7,5+10,8+12) and role (featured+2,soloist+4,principal+6). Diminishing increments >90; overlapping years deduplicated.
- Institution research: exact entity/programme/campus/cohort; per-family curriculum depth, sources, confidence, range/company reference. Shared queue/cache; no repeat research by Dot and StageViva. School freshness12mo/company6mo; contradiction refresh; manual locks win. Unknowns isolated by discipline.
- Card: proper employer/production name large, role small, call type (open green/private orange only when known), large animated fit, contract tags, deadline (<30 days countdown, <7 red brief bounce; reduced motion), location with country flag. Tours/cruises use audition location with explicit label.
- Detail: header; personal match box <=5 concise confirmed positive/negative lines; essentials only when known; very brief audition/company description; concise apply instructions and distinct website/form/mailto actions. Hide absent fields, zero/unknown fee. No separate work/requirements blocks; complete internal facts retained. No private scores exposed to performers.
- Publication essentials: title, classified contract, audition/deadline date, usable URL/email, at least one scored primary. Validity/expiry/performer scope also required. Contract start is not an audition/deadline. No invented data.
- Admin Opportunities: Live -> Missing info / Complete; Not live -> Missing essentials / Not valid. Complete means best available research finished, not 100% field coverage. Exact missing essentials and research history visible.
- Admin same artist card with 1–100 button replacing fit; panel edits primary/secondary scores and mandatory/preferred conditions. Real detail preview editable through metadata-preserving patches. Save and keep Missing info / Save and switch to Complete; publish variants for held opportunities. Optimistic concurrency, audit, admin locks.
- Invalid queue cleanup: remove from catalogue/recommendations, dedup tombstone, preserve user application history; physical destructive cleanup remains disabled until retention/restore behaviour is tested and approved.
- Dot daily workflow contract/prompt: missing essentials first, then live missing info; source grounding, locks, concurrency, retry bounds, no credentials supplied. Require Dot to report actual tools/access and Admin changes needed before connecting.

## Verification gates

- Offline unit and API integration tests; no provider/network fixtures for deterministic scoring.
- TS build and mobile UI preview; operator can test saved profiles and opportunities without new AI calls.
- Keep production numeric activation as an explicit owner control; never silently mass-rewrite stored results.
- Confirm existing Premium access (top3 automatic Basic; Premium list10 only) and saved links unchanged.
- Final delivery includes implementation coverage, test evidence, operator test checklist and Dot briefing. Do not mark the conditional reminder complete before actual end-to-end verification and Dot integration.

## Owner test sequence before activating V2 or connecting Dot

1. Open Admin Opportunities. Confirm four buckets and the real shared cards. Try search, discipline and sort; open a card and 1–100 separately.
2. Edit one existing opportunity inline; confirm sources/evidence remain. Save as Missing info, then Complete. A stale browser must receive 409 rather than overwrite new edits.
3. Test a new screenshot + text + optional official URL import. Check extracted URLs/emails, contract, audition/deadline and scored primary. It must either publish with all five essentials, or name precisely which essentials are missing. Close the app during processing, then return to progress.
4. Check an email-only opportunity, a company-homepage-only opportunity and one with form + email + website. Check six-day deadlines, cruise audition location, fee hiding and no unknown rows.
5. In Members, compare at least three saved CVs against three real opportunities. Review private discipline ranges, professional company/time/roles, mandatory gates and source evidence. Do not re-extract unchanged records just to run deterministic comparisons.
6. Production V2 is a separate owner switch (career-v2-matching), OFF by default. Existing numeric/legacy rollout remains separate. Only enable V2 after the real examples pass. No automatic mass paid backfill is triggered by deployment.
7. Give Dot its briefing, collect its capability/missing-tool report, agree least-privilege integration and test read-only before enabling writes or scheduling. Dot is currently disconnected.

Physical purge is intentionally not exposed; the bin preserves restoration, tombstones and user history. Hidden/legacy records are not mass-deleted or silently migrated by a page read.
