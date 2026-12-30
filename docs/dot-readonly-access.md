# Dot browser access — phase one

Status: implementation prepared; account provisioning and the live joint test are still required. This is not a connected scheduler or a publishing integration.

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

Initial limitation: the catalogue starts with saved opportunity records. Failed or pending imports which never produced an opportunity are not exposed in this first read-only workspace. Proposal storage and write scopes have deliberately not been enabled; findings are returned in Dot's conversation during the first trial.

## Joint test

Choose one saved opportunity in Missing essentials and one pending school/company. Dot reads existing evidence, investigates legitimate accessible sources, and returns verified differences, source URLs/quotes, confidence, suggested corrections and unresolved blockers. No opportunity or institution writes, paid extraction, final matching calculation, or scheduling. Only after this test do we implement the separate creation/source-upload/analysis workflow and test automatic publication against the same server essentials and duplicate controls as manual imports.

Do not mark Dot connected or turn on public V2 matching merely because this reader account exists.
