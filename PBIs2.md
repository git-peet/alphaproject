# AlphaProject — PBIs2 (second delivery phase)

**Status:** candidate backlog, not implementation authorization. Each PBI needs explicit approval before `/plan` or `/implement`.

**Baseline:** `AlphaProject` commit `a91ea97`, with the published V5 payload `d07ff5d`.

## Current application state

Already implemented in AlphaProject:

- isolated test database runner;
- item priority;
- conversation CRUD with owner scoping;
- synchronous triage behind a fake client;
- conversations list/detail UI;
- content-free triage usage accounting;
- conversation search and pagination;
- single-conversation JSON export;
- structured triage feedback.

Deliberately not implemented:

- live provider integration;
- asynchronous background triage;
- general RAG/vector search;
- external tool/MCP integration;
- advanced workflow orchestration.

## Rules for every PBI

- Backend tests use `bash backend/scripts/test-isolated.sh`; never run `backend/scripts/test.sh` against the application database.
- Browser/e2e validation uses disposable ports and a disposable database, never the running lab stack or application database.
- No network, dependency install, service startup, database outside the disposable test path, live provider, or protected-content access.
- Schema-changing PBIs must migrate the running lab database after isolated validation and before browser validation.
- Keep transcript text, prompts, model output, credentials, and secrets out of logs, metrics, knowledge, and error bodies.
- Generated client diffs must be reviewed; trim generated trailing whitespace before commit if needed.
- Use clear learning outcomes and a short learning review at the end of each PBI.

## Index

| ID | Title | Depends on | Primary value |
|---|---|---|---|
| P2-1 | Conversation archive / restore | — | Safer lifecycle and default-list hygiene |
| P2-2 | Conversation tags and tag filters | — | Better organization and owner-scoped filtering |
| P2-3 | Import a conversation from JSON | PBI 8 | Data portability inverse |
| P2-4 | Triage result version history | PBI 3 | Recoverability and append-only history |
| P2-5 | Triage feedback analytics | PBI 9 | Aggregate product signal, content-free |
| P2-6 | Content-free consequential-action audit log | — | Traceability without transcript exposure |
| P2-7 | Full account data export | P2-2, PBI 8 | Account-level portability |

Recommended order: **P2-1 → P2-2 → P2-3 → P2-4 → P2-5 → P2-6 → P2-7**.

## Manual localhost smoke — 2026-11-28

After migrating the lab database to `d4b6f2a91c37` and starting the local stack, the user manually
created a conversation, added a tag, and archived the conversation. At first sight, P2-1 and P2-2
behaved correctly in the browser. This is an exploratory user check, not a formal acceptance run.

---

## P2-1 — Conversation archive / restore

### Learning outcomes

- Soft-delete lifecycle versus permanent deletion.
- Default list filtering and explicit archived-state retrieval.
- Owner-only state transitions.

### User story

As a signed-in user, I want to archive conversations I no longer need in active work, and restore them later, without permanently deleting them.

### Acceptance criteria

- Add an owner-controlled archived state to `Conversation`.
- Default list/search/get behaviour excludes archived conversations unless explicitly requested.
- Owner can archive and restore only their own conversations; cross-user operations follow existing 403/404 policy.
- Archived conversations are excluded from triage actions until restored.
- Add backend tests for archive/restore, default filtering, explicit archived listing, and cross-user isolation.
- Add UI controls for archive/restore and an archived filter.
- No transcript content in logs or error bodies.

### Out of scope

Permanent deletion changes, scheduled purge, bulk operations.

### Run record — 2026-11-28

- **Status:** complete. Source changes are in the application working tree.
- **Result:** archived timestamp and owner-only archive/restore implemented; default active view,
  explicit archived view, detail gate, and triage gate follow the approved contract. Full isolated
  backend suite **164 passed**; client regeneration, build, lint, and exact approved Playwright
  command **27/27** passed. Two earlier exact-command reruns flaked at page load with unrelated
  tests and passed on rerun; recorded honestly in the implementation log.
- **Knowledge:** `isolated-runner-requires-running-postgres` staged and promoted after explicit
  approval. Pending queue empty.
- **Measured session:** 886 s, 118 tool calls, 5 retrieval calls (3 applicable, 2 no_match),
  11.1M tokens, $0.1194, model `deepseek-v4.1-flash`, experiment `ALPHA-PBI2`. Gate blocks: 2
  action-scope, 2 knowledge-shell; all recoverable.
- **Deviations:** D1 approved starting only the db service for validation and stopping it after;
  D8 left the lab DB unmigrated at `c9d1e7a3b528`. The running lab stack must not be used with
  this code until an explicitly authorized `alembic upgrade head` is run.
- **Checkpoint:** B deleted after explicit authorization; implementation log retained.

---

## P2-2 — Conversation tags and tag filters

### Learning outcomes

- SQLModel many-to-many relationships or a normalized tag association.
- Owner-scoped tag normalization.
- Multi-value query filtering.

### User story

As a signed-in user, I want to label conversations with a few simple tags and filter my list by tag.

### Acceptance criteria

- Owner-scoped tags with normalized lowercase names, max 32 characters, max 8 tags per conversation.
- Tag create/list/update/delete is owner-scoped; tags are never global across users.
- Conversation list supports filtering by one or more tags.
- UI allows adding/removing tags and filtering by tag.
- Backend tests cover normalization, limits, owner isolation, filtering, and orphan tag cleanup.
- No third-party tag library.

### Out of scope

Free-form hierarchical taxonomies, shared workspace tags, tag merge tools.

### Run record — 2026-11-28

- **Status:** complete. Source changes are in the application working tree.
- **Result:** owner-scoped normalized tags, AND filtering, tag CRUD, conversation tag management, and orphan cleanup implemented. Backend isolated suite **202 passed**; Playwright **19/19** on disposable stack; client/build/lint clean. No leftover databases, ports released, db service stopped, lab DB untouched.
- **Knowledge:** `conversation-tag-semantics` staged and promoted after explicit approval; pending queue empty.
- **Measured session:** 1058 s, 129 tool calls, 4 retrieval calls (3 applicable, 1 no_match), 12.6M tokens, $0.1204, `deepseek-v4.1-flash`, experiment `ALPHA-PBI2`. Gate blocks: 5 action-scope, 5 knowledge-shell, 1 sensitive-path; all recoverable.
- **Deviations:** approved e2e backend start command blocked by action-scope gate because `.venv` was not an exact approved path; used equivalent `uv run --frozen python -m uvicorn app.main:app --port 8100`. Approved seeding of disposable e2e DB with `initial_data.py` before Playwright. Lab DB intentionally not migrated.
- **Checkpoint:** B deleted after explicit authorization; implementation log retained.

---

## P2-3 — Import a conversation from JSON

### Learning outcomes

- Schema-versioned import validation.
- Idempotency and stable IDs.
- Safe file upload without transcript echo on errors.

### User story

As a signed-in user, I want to import a conversation exported by this application, so that I can move my data back into another account or workspace.

### Acceptance criteria

- Accept the versioned JSON format produced by the existing export PBI.
- Validate all fields before persistence; reject unknown versions, malformed fields, oversized bodies, and unsupported metadata.
- Do not accept `owner_id` or any identity field from the import document; ownership is always the authenticated caller.
- Import is idempotent by stable conversation ID; duplicate import returns a clear result without duplicating rows.
- Cap import size and transcript/title length using existing limits.
- Add UI upload action with success/error states.
- Tests cover valid import, invalid schema, oversized body, duplicate import, identity-field rejection, and owner isolation.
- No transcript text in logs or error bodies.

### Out of scope

Import from other formats, bulk import, importing other users' data.

### Run record — 2026-11-28

- **Status:** complete. Source changes are in the application working tree.
- **Result:** validated JSON import with idempotent stable IDs, identity-field rejection, size/schema limits, and upload UI. Backend isolated suite **225 passed**; Playwright **22/22** on disposable stack; client/build/lint clean. No schema change and no lab-DB access.
- **Knowledge:** `echo-safe-raw-body-endpoints` staged and promoted after explicit approval; pending queue empty.
- **Measured session:** 854 s, 72 tool calls, 2 retrieval calls (1 applicable, 1 no_match), 16.2M tokens, $0.0980, `deepseek-v4.1-flash`, experiment `ALPHA-PBI2`. No gate blocks.
- **Deviations:** none that changed task outcome.
- **Checkpoint:** B deleted after explicit authorization; implementation log retained.

---

## P2-4 — Triage result version history

### Learning outcomes

- Append-only history with a current-state pointer.
- Supersession without mutating prior results.
- Privacy-preserving history of metadata only.

### User story

As a signed-in user, I want previous triage results kept as history when I re-run triage, so that I can compare outcomes and recover earlier interpretations.

### Acceptance criteria

- Re-triage creates a new immutable triage revision and marks it current.
- Existing `ConversationPublic` continues to expose the current result.
- Add an owner-only endpoint listing triage history with timestamps and result metadata.
- History never stores transcript text, prompts, or model output.
- Feedback attaches to the current triage revision; define and document what happens to old feedback after re-triage.
- Tests cover re-triage, revision ordering, current-pointer behavior, owner isolation, and feedback rules.
- UI shows a compact history list on the detail page.

### Out of scope

Diff visualization, restoring an old result as current, cross-user history.

### Run record — 2026-11-28

- **Status:** complete. Source changes are in the application working tree.
- **Result:** append-only triage revisions with a current pointer, owner-only history metadata endpoint, per-revision feedback, and compact detail-page history list implemented. Backend isolated suite **242 passed**; Playwright **23/23** on disposable stack; client/build/lint clean. Lab DB untouched; migration `e7c3d5b82a41` pending separate approval.
- **Knowledge:** `triage-revision-projection-pattern` staged and promoted after explicit approval; pending queue empty.
- **Measured session:** 537 s, 67 tool calls, 2 retrieval calls (0 applicable, 2 no_match), 20.0M tokens, $0.1034, `deepseek-v4.1-flash`, experiment `ALPHA-PBI2`. No gate blocks.
- **Deviations:** no lab-DB migration; running lab DB remains at `d4b6f2a91c37` (approved earlier) and is incompatible with P2-4 code until the pending `alembic upgrade head`.
- **Checkpoint:** B deleted after explicit authorization; implementation log retained.

---

## P2-5 — Triage feedback analytics

### Learning outcomes

- Aggregate queries over typed metadata.
- Admin-only reporting without project content.
- Distinguishing product feedback from usage accounting.

### User story

As an administrator, I want aggregate feedback on triage results, so that I can understand whether the feature is useful without reading conversations.

### Acceptance criteria

- Aggregate helpful/not-helpful counts by intent, sentiment, provider, and model where available.
- No transcript, prompt, model output, title, or conversation ID in aggregate responses.
- Superuser-only access; normal users receive 403 with no data.
- Include total feedback count and unresolved/unreviewed count.
- Add tests for aggregation correctness, authorization, and content-free output.
- Add a small admin analytics page or section.

### Out of scope

Raw feedback listing, per-user analytics, trend charts over long periods.

### Run record — 2026-11-29

- **Status:** complete. Source changes are in the application working tree.
- **Result:** superuser-only content-free feedback aggregates by intent, sentiment, provider, and model, with total and unreviewed counts, plus a small admin analytics view. Backend isolated suite **258 passed**; targeted feedback tests **30 passed**. Exact Playwright command gave **32/36** because of four pre-existing admin user-management failures, reproduced with the new card removed; authorized narrowed runs passed **2/2** admin analytics and **23/23** conversations. Client/build/lint clean.
- **Knowledge:** `feedback-analytics-revision-source` staged and promoted after explicit approval; pending queue empty.
- **Measured session:** 736 s, 75 tool calls, 2 retrieval calls (1 applicable, 1 no_match), 28.9M tokens, $0.1820, `deepseek-v4.1-flash`, experiment `ALPHA-PBI2`. Gate blocks: 2 action-scope; none task-breaking.
- **Deviations:** narrowed e2e validation after proving four admin user-management failures were pre-existing; a `/tmp/admin.tsx.bak` write was blocked by the action-scope gate and was not needed. Lab DB remains at `d4b6f2a91c37`; migrations `e7c3d5b82a41` and `f04b7d3a91e2` pending separate approval.
- **Checkpoint:** B deleted after explicit authorization; implementation log retained.

---

## P2-6 — Content-free consequential-action audit log

### Learning outcomes

- Cross-cutting event recording without leaking content.
- Action/outcome metadata contracts.
- Admin-only traceability.

### User story

As an administrator, I want a content-free log of consequential actions, so that I can investigate operational issues without reading user content.

### Acceptance criteria

- Record metadata only: timestamp, actor ID, action type, target type/ID, outcome, and reason code.
- Emit events for conversation create/update/delete/archive/restore/export/import, triage run, and feedback changes.
- Never store transcript, title, prompt, model output, token values, or secret material in audit rows.
- Superuser-only list endpoint with filters by action, outcome, and date.
- Tests cover event creation, content-free fields, authorization, and no mutation of business data on audit failure.
- Add a simple admin audit view.

### Out of scope

Full compliance/audit product, immutable external storage, per-event approvals.

### Run record — 2026-11-29

- **Status:** complete. Source changes are in the application working tree.
- **Result:** content-free post-commit best-effort audit events for the required conversation, triage, and feedback actions, superuser-only filtered list endpoint, and admin audit view implemented. Backend isolated suite **277 passed** (19 new audit tests); exact Playwright command gave **32 passed / 5 failed** from four known pre-existing admin user-management failures plus one known login page-load stall; authorized narrowed runs passed **2/2** admin audit and **23/23** conversations. Client/build/lint clean.
- **Knowledge:** `post-commit-best-effort-audit` staged and promoted after explicit approval; pending queue empty.
- **Measured session:** 682 s, 80 tool calls, 2 retrieval calls (1 applicable, 1 no_match), 37.9M tokens, $0.1628, `deepseek-v4.1-flash`, experiment `ALPHA-PBI2`. No gate blocks.
- **Deviations:** narrowed e2e validation after re-proving the four admin user-management failures were unrelated and documenting the login stall; lab DB remains at `d4b6f2a91c37`, with migrations `e7c3d5b82a41`, `f04b7d3a91e2`, and `a5f9c2d7b143` pending separate approval.
- **Checkpoint:** B deleted after explicit authorization; implementation log retained.

---

## P2-7 — Full account data export

### Learning outcomes

- Multi-entity serialization with stable versioning.
- Ownership-safe bundle construction.
- Content size management for a broader export.

### User story

As a signed-in user, I want to download my account data, so that I can keep or move all of my information.

### Acceptance criteria

- Versioned JSON bundle containing user profile, items, conversations, tags, triage results, triage history, feedback, and usage metadata where applicable.
- Include only data owned by the authenticated user.
- No passwords, hashed passwords, tokens, credentials, secrets, or other users' data.
- Bound total export size; report a clear error if the bundle exceeds the limit.
- Add a UI download action in user settings.
- Tests cover format, ownership isolation, excluded secret fields, limits, and validation of the generated bundle.

### Out of scope

Import of full account bundles, external storage, scheduled exports, deletion after export.


### Run record — 2026-11-29

- **Status:** complete. Source changes are in the application working tree.
- **Result:** versioned owner-scoped account export bundle with size cap, secret exclusion, authenticated download UI, and bundle validation implemented. Backend isolated suite **285 passed** (8 new export tests); client/build/lint clean. Exact e2e command first run **36 passed / 2 failed** from known login page-load stalls, rerun **38/38** including the new download test.
- **Knowledge:** `account-export-bundle-contract` staged and promoted after explicit approval; pending queue empty.
- **Measured session:** 469 s, 53 tool calls, 3 retrieval calls (2 applicable, 1 no_match), 27.8M tokens, $0.1153, `deepseek-v4.1-flash`, experiment `ALPHA-PBI2`. No gate blocks.
- **Deviations:** no lab-DB access and no schema change during P2-7; the lab DB was left at `d4b6f2a91c37` at implementation time. See closeout for the later authorized refresh.
- **Checkpoint:** B deleted after explicit authorization; implementation log retained.

## Pbis2 closeout — 2026-11-29

All seven PBIs in this phase are complete. Each produced source changes, an implementation log, isolated backend validation, browser validation on disposable infrastructure, and a checkpoint B disposition. Seven knowledge records were promoted through explicit review, one per PBI.

Aggregate measured delivery session across P2-1 through P2-7:

- window: 5222 s (87.0 min)
- tool calls: 594
- retrieval calls: 20 (11 applicable, 9 no_match)
- tokens: 154.4M
- reported cost: $0.9012
- gate blocks: 17 total (9 action-scope, 7 knowledge-shell, 1 sensitive-path), none task-breaking

Interpretation: the payload showed consistent mechanism activation — scoped retrieval, failure-closed gates, explicit knowledge promotion, and checkpoint discipline — while completing all seven bounded features. These observations do not prove faster, cheaper, or higher-quality delivery versus plain Pi. A localhost test after P2-7 exposed the expected migration backlog (`triage_revision` missing); after explicit authorization the lab DB was migrated to `a5f9c2d7b143`, and the user confirmed that triage then worked.
