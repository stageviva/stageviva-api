# Dot browser access — phase one

Status: reader deployed and verified by Dot's first opportunity/company research trial. Optional proposal submissions are implemented separately and remain disabled unless the founder enables them. This is not a connected scheduler or a publishing integration.

## Owner setup

1. Choose an independent email/alias which receives mail. Create a normal StageViva account with display name `dot_reviewer`, using the usual browser authentication. The owner handles password creation and any email confirmation; never put credentials in chat.
2. Leave membership **Free**. Do not select Admin or use the founder's account.
3. Signed in as the founder, open Members, find that exact email, and open its profile summary. Under **Dot research access**, choose **Grant read-only research access**. **Revoke research access** removes the role on the next server request, including requests using an already-issued session token.
4. Dot signs in using its supported secure browser flow and opens `https://stageviva.com/content-review`. `/start` also sends this role to the research workspace.

The role is bound to the existing server account ID, not its name, a browser flag, or an arbitrary client claim. Grants/revocations have a persistent owner/time audit in StageViva's settings table. There is no new API credential to copy or permanent privileged token.

## Read-only scope

- `GET /research/access`
- `GET /research/opportunities?limit=50&offset=0`
- `GET /research/opportunities/{id}`
- `GET /research/opportunities/{id}/screenshots/{index}`
- `GET /research/institutions`
- `GET /research/queue`

Includes active catalogue records in all four workflow buckets, revision, blockers, original opportunity document, saved evidence and private opportunity levels, owner field locks, the real artist presentation (without a fabricated dancer match), linked import captions/read text/screenshots, and shared institution reports and queue status. Deleted catalogue records and their screenshots are unavailable. Screenshot paths are checked against the exact saved import directory; filesystem paths and account/audit identities are removed from responses. Responses use private/no-store caching.

Research dependencies enforce SQLite query-only mode. Assessment reads disable the legacy repair/queue side effects. These routes never run AI, modify opportunity data, add investigations, submit proposals, publish, schedule, or access artist CVs/members/payment records. Authentication itself retains the existing StageViva login/session behavior.

Initial limitation: the catalogue starts with saved opportunity records. Failed or pending imports which never produced an opportunity are not exposed in this first read-only workspace. During the first read-only trial findings were returned in Dot's conversation; the optional proposal workflow below is a separate permission.

## Optional proposal trial (separate permission)

The founder can enable **saving research proposals** in Members → the independent Dot account → Dot research access. The existing read-only grant does not gain this permission automatically. Disabling proposal submissions preserves read access; revoking research access removes both scopes.

Once enabled, Dot can open an opportunity or school/company report and choose **Prepare research proposal**. Corrections/ranges, exact source URLs/excerpts, confidence and unresolved items are saved through `POST /research/proposals`, bound to the exact source revision. Stale input is rejected with 409; duplicate submission is idempotent. Public source URL validation, bounded field lengths and separate server-side `research:propose` checks apply.

Proposals persist in StageViva, appear under the reader's **Proposals** tab and the owner's Opportunities → Schools & companies → **Research proposals**. They are explicitly pending, not independently verified, and not applied. The stored actor/time audit is server-side; reader responses omit actor IDs. The proposal operation never updates an opportunity, a school/company rating, the research queue, Artist DNA or matching, and never invokes AI. There is intentionally no automatic apply/publish action in this first proposal trial. Reusing an approved proposal as scoring knowledge is a later, separate step.

## Joint test

Choose one saved opportunity in Missing essentials and one pending school/company. Dot reads existing evidence, investigates legitimate accessible sources, and returns verified differences, source URLs/quotes, confidence, suggested corrections and unresolved blockers. No opportunity or institution writes, paid extraction, final matching calculation, or scheduling. Only after this test do we implement the separate creation/source-upload/analysis workflow and test automatic publication against the same server essentials and duplicate controls as manual imports.

Do not mark Dot connected or turn on public V2 matching merely because this reader account exists.

## Draft-only creation trial

The founder can enable **opportunity draft creation** for the separate account in Members → Dot research access. It is an independent `opportunities:draft:create` scope. Toggling it preserves proposal access; disabling all research access revokes both optional scopes immediately. Existing accounts do not gain draft creation automatically.

Dot opens **Drafts → New opportunity draft**, fills the opportunity fields using its own researched evidence, and saves the original text, links and/or up to five PNG/JPEG/WebP screenshots (8 MB each, 20 MB total). This first step does **not** make StageViva read screenshots or browse the links again: Dot supplies the researched fields. It performs no additional paid extraction or matching. Date fields are distinct; unknown data and discipline levels may remain blank. A proposed 1–100 level requires supporting evidence. Use at most two primary styles (three only if explicitly equally central) and three secondary styles, and at most two contract types.

- `POST /research/drafts` accepts multipart `payload` (strict JSON fields) and optional `screenshots`; no publish/visibility/catalogue-ID fields are accepted.
- `GET /research/drafts` and `GET /research/drafts/{id}` provide the saved draft and the same artist-facing detail presentation in preview mode.
- Screenshot URLs require the research role and are confined to the exact draft's persistent private directory.
- Owner reads are `GET /admin/research-drafts` and `GET /admin/research-drafts/{id}`, with protected screenshot routes. The owner inbox is under Opportunities → Schools & companies → Opportunity drafts.

Draft input, proposed document, actor/time, source attachments and missing essentials persist separately under the research-draft namespace. There is deliberately **no** production opportunities row, import job, scoring assessment/cache update, research job or matching notification. Status is always `draft`, `visible=false`, `published=false`, even when every publication essential is present. Existing import/background publication routines cannot select these records. There is no edit/promote/publish endpoint in this trial. Identical retries return the same draft; matching existing titles/specific source URLs produce warnings without overwriting existing listings. There is no owner-write fallback that silently uses founder privileges.

For the first real trial, Dot should choose one genuine announcement not already in the catalogue, save exactly one draft, reopen it to verify its fields and sources, and report its title, draft status and any duplicate/missing-info warnings. Then the founder verifies it in the read-only owner inbox and confirms the live catalogue has no new listing. Do not copy the existing Skopje record just to produce a new trial entry. Publication, converting a draft into catalogue content, editing existing opportunities and using pending institution proposals in matching remain separate future steps.
