# Private evidence scoring

This implementation is a private owner preview. It does not replace live AI
matching, eligibility checks, Premium gates or the weekly three free matches.
Review old and new results before switching ranking in a later release.

## Calculation

`scoring_config.json` owns point values, caps, requirement mappings and weights.
Version `evidence-scoring-v1` uses vocational base 58, so A-rated full-time
training is 70 for that style. Only Royal Ballet School's ballet A rating is
seeded. Contemporary is assessed separately by automatic institutional research;
its ballet rating never transfers to another discipline.

Use the highest supported base plus institution bonus, not a sum of school
names. Then add paid professional performing years (2 per full year, cap 10),
featured responsibility once (+4), and distinct relevant awards (+3, cap 6).
Award participation alone earns no award bonus. Scores cap at 100. Source
classification remains an extraction judgement and can require confirmation.

Paid performing intervals are unioned globally for experience and separately
per style for year bonuses. Overlapping contracts and the same job recorded
under multiple styles are never counted twice. Full calendar anniversaries
handle leap years. Missing paid status or precise dates makes total experience
unknown; known intervals still provide a lower bound. Teaching, student credits
and future periods do not add professional time. As-of date is explicit in the
private response; ongoing work can gain experience over time.

Company tiers are per style. Explicit source level wording uses the configured
wording mapping, taking precedence over the tier baseline/role adjustment.
These are wording-based numerical interpretations, not a literal numerical
requirement stated by the employer. Without wording use tier and source-backed
role; unreviewed defaults to 65, low confidence. Source-backed trainee/member/
soloist/principal defaults apply to experience, with explicit stated years or
no-experience-required taking precedence. Styles receive equal weights summing
to one; the model never chooses weights. Alternative weighting needs an agreed
configuration change and regression examples.

The private comparison implements 70% styles / 30% experience and the /30
shortfall formula. Unknowns are excluded and weights rebalance. It always shows
partial status, missing fields, confidence and assessed/required style counts.
No assessable style means no match number. Meeting a zero experience requirement
does not require a known dancer experience value. Exceeding a requirement never
lowers the result. Eligibility remains separate; this preview never means
permission to apply or guaranteed selection.

## Extraction, storage and privacy

Existing CV extraction/audit and opportunity analysis calls return
`private_scoring_facts`. They never return a new numerical style assessment.
Each event is style-specific and carries original evidence. Evidence quotations
are checked against supplied sources; website citation references are resolved
first. Literal evidence checks cannot prove a model interpreted every statement
correctly. Live extraction still needs testing with representative real uploads.

Facts are removed before public Artist DNA/opportunity storage and held in
`evidence_assessments`, keyed by authenticated user ID or opportunity ID, never
display name. Historical numerical estimates remain archived in their original
table. Current historical admin overrides are preserved; old model-generated
numbers are not converted into deterministic facts.

All scoring and institution routes require the founder allow-list, not merely
admin or Premium membership. Performer writes cannot set private facts or
scores. Profile responses contain factual follow-up questions only. Those
questions ask missing job styles/status/dates in small batches and support
Prefer not to say. Answers stay scoped to the user's own evidence and do not
call AI. Confirmed professional/student credits update the public career bucket
when their evidence matches. Existing factual questions remain supported.

Institution aliases match exactly after normalisation. Ambiguous names cannot
receive a guessed bonus; alias collisions are rejected. Unfamiliar institutions
are queued for automatic public-web research and per-style ratings; no approval
is needed. The owner can inspect source links, quotes, confidence and reasoning,
and correct a rating. Changes are audited in `scoring_institution_history`.
Private calculations are refreshed on read. Each correction is per style, audited and checked against a
calculation signature to reject stale edits. Other styles keep recalculating.

Material training/career/requirements edits invalidate old extraction facts and
overrides. Headshot/contact/availability changes do not invalidate skill facts.
A newly self-listed style receives 20 without inheriting another style's level.
Older profiles provide listed-only baselines, not fabricated school/job facts.
Older opportunity requirements use explicit existing evidence and conservative
company defaults. The UI distinguishes these legacy records. Re-upload/reanalyse
to obtain detailed new facts, or make an explicit owner correction. Do not
silently run a paid catalogue-wide backfill. Account deletion removes private
user facts and corrections.

## Review locations

- Members: Open profile summary -> Private style assessment.
- Opportunities: Edit a saved opportunity -> Private style assessment.
- Both pages: School and company ratings, including Automatic research progress.
- A member assessment: compare with a saved opportunity to see the cached live
  match alongside the new private preview, without an AI call.

## Validation and release boundary

Fictional tests cover style isolation, aliases, overlapping work, calendar years,
unknown dates, award deduplication/caps, source grounding, role/wording precedence,
partial comparisons, per-style corrections, stale edits, cross-user isolation,
founder-only access, performer injection and question answers without AI.
Existing upload, import, publication, profile and account deletion checks must
also pass. A green mocked suite is not a real-provider end-to-end validation.

No rollout of the new public ranking, new eligibility UI or full extracted-fact
confirmation screen is included. No production data was backfilled, and no real
CV/import analysis was requested as a test. Private Admin preview is separate
from activating the new public ranking. Review representative comparisons with
the owner before switching live matching.

## Automatic institutional research

`institution_research.py` uses hosted Responses `web_search` with a separate
configurable model (`STAGEVIVA_INSTITUTION_RESEARCH_MODEL`, default
`gpt-5.4-mini`). This model supports web search and Structured Outputs in the
[official model documentation](https://developers.openai.com/api/docs/models/gpt-5.4-mini).
Unlike CV extraction, this dedicated research step may estimate institutional
A/B/C tiers. The dancer/opportunity numerical calculations still use fixed code.

The model must be present in `STAGEVIVA_ALLOWED_AI_MODELS`, and the existing
global AI enable flag/allowance must permit the call. Do not silently widen that
allow-list or raise the global daily limit. The current model needs a one-time
Render environment configuration if not already allowed. No new API key is
required. `STAGEVIVA_INSTITUTION_RESEARCH_ENABLED=false` pauses the worker.

An independent serial worker researches up to six styles of one institution per
request, with at most two hosted search calls and four bounded public HTML
retrievals. A database lease prevents duplicate concurrent research across
processes and survives restarts. Only institution names and relevant style names
are sent, never whole CVs, private applicant details or account IDs. Newly saved
facts schedule unknown institutions automatically. Startup also queues existing
institution names once; this does not assert which style the dancer trained in
and does not reanalyse their CV.

Only URLs actually returned by the hosted search tool can supply evidence.
Quoted text must be verified on pages fetched through the existing pinned,
public-address-only URL fetcher. A/B estimates need corroboration from official
and independent sources on different domains. Unconfirmed identities, missing
style evidence and unverified quotes stay Unreviewed, with low confidence.
Uncertainty never blocks a profile, listing publication or existing matches.

Ratings and evidence are cached per institution/style, so later CVs reuse them.
Owner changes lock the changed styles; delayed AI results cannot overwrite them.
Already-known styles are skipped. Uncertain research is checked again after 30
days. Failures back off; three failures switch to a longer recheck interval.
Allowance exhaustion pauses until the following day. Research has a separate
100-request daily cap (`STAGEVIVA_INSTITUTION_RESEARCH_DAILY_LIMIT`) inside the
existing global budget, rather than a larger global allowance. Current CVs and
opportunity imports take priority; once 20 total investigations have run that day,
older-record research stops, protecting the remaining 80 slots. The last 30 global
operations are also available only for current records, not older research.
Quota-paused research resumes when allowance becomes available without resetting
the usage ledger or bypassing failed-source/provider backoffs. Hosted search
also carries provider tool charges, bounded to two calls per research request.

Source pages are fetched outside database transactions. Scores refresh from
cached ratings without another model call. Ordinary profile reads use lean
rating metadata rather than loading every institution's source text. Admin
screens poll private research results and preserve the original draft signature
so a background update cannot silently turn a stale edit into a current one.

No live paid research call is part of the offline test suite. Validate one real
institution through the configured service before claiming end-to-end live
research is confirmed. Public match ranking remains on the existing system.
# Company baselines and existing-record migration

Calibration hold (v3): bulk migration is paused while founder test cases are
checked. A listed skill alone now has unknown ability, not an automatic 20.
Source CV audit jobs have priority over that paused bulk queue, run serially,
and reserve `cv_scoring_evidence_repair` (20/day within the global ledger).
They only update private facts, preserve current overrides/answers and never
consume an upload or rewrite public DNA. New CVs whose private extraction omitted
all training events enqueue a focused evidence audit automatically.
The founder can request the same audit using the saved original CV.

Opportunity requirements can be rebuilt from literal saved field evidence with
no AI call. Source-level wording and experience durations support the tested
English/Italian forms (plus common French/Spanish/German duration forms).
Three stated professional years map to 70 on the existing experience scale.
Title-only edits preserve current facts; material requirements edits still
invalidate them. Unverified institution defaults are labelled as provisional.

Company research now stores a continuous `company_score` (1–100) for each
evidenced style, independently of school A/B/C tiers. It estimates the typical
company-member requirement, not a match percentage or an individual dancer's
ability. Both verified official and independent source domains are required.
Schools alone cannot supply a company score. Uncertain research stays null.
An audition uses the cached numerical baseline plus its evidenced role
adjustment, unless explicit source level wording supplies the requirement.
Legacy tiers remain a labelled fallback. Owner corrections are locked and audited.

`POST /admin/scoring-backfill` queues existing registered profiles and non-deleted
opportunities; `GET` shows progress and the read-only global AI allowance. Both
are founder-only. Current source assessments skip a paid call. Other records
use one facts-only extraction, preferring original CVs and archived announcement
text. Saved-profile/listing fallbacks are labelled as limited archived evidence.
No public JSON, membership, upload allowance, live ranking or publication state
is rewritten. Explicit factual answers and numeric overrides survive.

The persistent queue uses a single leased job, source rechecks, expired-lease
recovery and no automatic paid retry after a normal failure. Background work
retains at least 30 global operations for users and has its own 100/day ceiling.
Research retains its existing 20/day ceiling. Both use the existing global
ledger; budget exhaustion leaves jobs queued across UTC resets. A provider
authentication/permission failure pauses research instead of draining the
queue. No usage reset, global-limit increase or public numeric-ranking activation
is part of this migration. Account deletion also removes queued private jobs.
