# Private evidence scoring

This implementation is a private owner preview. It does not replace live AI
matching, eligibility checks, Premium gates or the weekly three free matches.
Review old and new results before switching ranking in a later release.

## Calculation

`scoring_config.json` owns point values, caps, requirement mappings and weights.
Version `evidence-scoring-v1` uses vocational base 58, so A-rated full-time
training is 70 for that style. Only Royal Ballet School's ballet A rating is
seeded. Contemporary is unreviewed until the owner rates it separately.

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
receive a guessed bonus; alias collisions are rejected. The owner has a pending
institution queue and separate ratings for each style. Changes are audited in
`scoring_institution_history`. Private calculations are refreshed on read, with
no paid backfill. Each correction is per style, audited and checked against a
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
- Both pages: School and company ratings, including Awaiting your rating.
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
