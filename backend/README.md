# FastAPI Project - Backend

## Requirements

* [Docker](https://www.docker.com/).
* [uv](https://docs.astral.sh/uv/) for Python package and environment management.

## Local Development

Run the backend locally and connect it to PostgreSQL in Docker Compose.

From the project root, start PostgreSQL and Mailpit:

```console
$ docker compose up -d db mailpit
```

Then, from `./backend/`, install the dependencies, prepare the database, and start the development server:

```console
$ uv sync
$ uv run bash scripts/prestart.sh
$ uv run fastapi dev
```

The API is available at `http://localhost:8000`, with automatic interactive docs at `http://localhost:8000/docs`.

## General Workflow

Run backend commands from `./backend/` with `uv run`. Make sure your editor uses the Python interpreter at `.venv/bin/python` in the project root.

Modify or add SQLModel models for data and SQL tables in `./backend/app/models.py`, API endpoints in `./backend/app/api/`, CRUD (Create, Read, Update, Delete) utils in `./backend/app/crud.py`.

## VS Code

There are already configurations in place to run the backend through the VS Code debugger, so that you can use breakpoints, pause and explore variables, etc.

The setup is also already configured so you can run the tests through the VS Code Python tests tab.

## Full Stack with Docker Compose

To run the backend and built frontend in Docker Compose:

```console
$ docker compose run --rm backend bash scripts/prestart.sh
$ docker compose watch
```

The application is available at `http://localhost:8000`.

### Docker Compose Override

The `compose.override.yml` file contains local settings for published ports, source synchronization, automatic image rebuilds, and backend reloads. Docker Compose applies it automatically when you run `docker compose` without an explicit file list.

To open a shell in the backend container:

```console
$ docker compose exec backend bash
```

## Backend Tests

To test the backend from the `backend` directory, run:

```console
$ uv run bash scripts/test.sh
```

The tests run with Pytest. Modify existing tests or add new ones in `./backend/tests/`.

For an isolated run that never touches the application database, use the disposable-database runner from the project root: `bash backend/scripts/test-isolated.sh`. It creates a database named `app_test_<suffix>` derived from the configured application database name, applies `alembic upgrade head`, runs `pytest tests/`, and drops the database on success, failure, or interrupt. It refuses to run if the target name lacks `test` or equals the application database; `TEST_DB_NAME` exists only to exercise that guard. Extra arguments are forwarded to pytest. It requires a healthy Compose `db` service and never prints credentials.

If you use GitHub Actions, the tests will run automatically.

### Test a Running Stack

If your stack is already up and you just want to run the tests, you can use:

```bash
docker compose exec backend bash scripts/tests-start.sh
```

The `/app/backend/scripts/tests-start.sh` script calls `pytest`. If you need to pass extra arguments to `pytest`, you can pass them to that command and they will be forwarded.

For example, to stop on first error:

```bash
docker compose exec backend bash scripts/tests-start.sh -x
```

### Test Coverage

When the tests run, they generate `htmlcov/index.html`. Open it in your browser to inspect the test coverage.

## Migrations

Make sure you create a revision of your models and upgrade the database with that revision every time you change them. From the `backend` directory, use `uv` to run Alembic against the PostgreSQL container:

* Alembic is already configured to import your SQLModel models from `./backend/app/models.py`.

* After changing a model (for example, adding a column), create a revision:

```console
$ uv run alembic revision --autogenerate -m "Add column last_name to User model"
```

* Commit to the git repository the files generated in the alembic directory.

* After creating the revision, run the migration in the database (this is what will actually change the database):

```console
$ uv run alembic upgrade head
```

If you don't want to use migrations at all, uncomment the lines in the file at `./backend/app/core/db.py` that end in:

```python
SQLModel.metadata.create_all(engine)
```

and comment the line in the file `scripts/prestart.sh` that contains:

```console
$ alembic upgrade head
```

If you don't want to start with the default models and want to remove them / modify them, from the beginning, without having any previous revision, you can remove the revision files (`.py` Python files) under `./backend/app/alembic/versions/`. And then create a first migration as described above.

## Conversation List Filters

`GET /api/v1/conversations/` lists only the caller's conversations and supports five composable filters. `search` is a bounded, case-insensitive title match. `archived` selects the lifecycle slice (false lists active conversations, true lists archived ones). `tags` keeps conversations carrying every listed tag (AND). `has_triage` filters by stored triage history: `true` keeps conversations with at least one `triage_revision` row, `false` keeps conversations without any, and omitting it applies no filter. `has_feedback` filters by rated triage history: `true` keeps conversations with at least one revision carrying feedback (including a rating archived on a superseded revision), `false` keeps conversations without any feedback (never-triaged and triaged-but-unrated alike), and omitting it applies no filter. The two presence filters are independent, so `has_feedback=true` together with `has_triage=false` legitimately returns an empty page. All filters are combined in one query, so the returned `count` is always the filtered total for the owner and pagination stays consistent.

The conversations page exposes the same filters: a title search, an Active/Archived toggle, the owner's tag chips, an `Any / Triaged / Not triaged` control, and an `Any / Feedback / No feedback` control. Changing any of them resets pagination to the first page.

## Conversation Export

`GET /api/v1/conversations/{id}/export` returns one conversation owned by the caller as a downloadable JSON document (`Content-Disposition: attachment; filename="conversation-<id>.json"`). The document is versioned (`"format": "conversation-export"`, `"version": 1`) and contains only the conversation `id`, `title`, `transcript`, `created_at`, `updated_at`, and the current triage result (`summary`, `intent`, `sentiment`, `next_action`, `triage_at`) or `null`. The owner id is deliberately omitted. Cross-user access follows the normal conversation rules (403 for a non-owner, including superusers, and 404 for an unknown id), and a document whose encoded body exceeds 64 KiB is refused with 413 rather than truncated.

## Conversation Archive and Restore

`POST /api/v1/conversations/{id}/archive` marks an owned conversation as archived and `POST /api/v1/conversations/{id}/restore` reverses it. Both are idempotent, return the updated conversation, and neither changes `updated_at`.

Archived conversations are hidden by default. `GET /api/v1/conversations/` returns only active conversations unless `archived=true` is passed, and `GET /api/v1/conversations/{id}` returns 404 unless `include_archived=true` is passed. Ownership rules are unchanged (403 for a non-owner, including superusers, and 404 for an unknown id), and `POST /{id}/triage` returns 409 `Conversation is archived` until the conversation is restored. Update, delete, export, and triage feedback remain available, so an archived conversation can still be exported or permanently deleted.

## Conversation Tags

Tags are owner-scoped labels on conversations. `POST /api/v1/tags/` creates one, `GET /api/v1/tags/` lists the caller's tags alphabetically with a `conversation_count`, `PUT /api/v1/tags/{id}` renames one, and `DELETE /api/v1/tags/{id}` removes it together with its conversation links. A non-owner receives 403 (including superusers) and an unknown id receives 404, so tags are never shared across accounts; the same name in two accounts is a different tag.

Names are normalized before storage: surrounding whitespace is trimmed, internal whitespace runs collapse to one space, and the name is lowercased. A normalized name must be 1-32 characters and must not contain control characters. A duplicate normalized name for the same owner is refused with 409. Rejections return a fixed message and never echo the submitted value.

`PUT /api/v1/conversations/{id}/tags` with a `{"tags": [...]}` body replaces the whole set for one owned conversation. Names are normalized and de-duplicated, at most 8 are accepted (a 9th distinct name rejects the request with 422), and missing names are created as the caller's own tags. Tags dropped by this call are deleted once they label no conversation. A tag created through `POST /api/v1/tags/` that is not attached to anything survives, because cleanup only considers tags detached by the current operation; deleting a conversation likewise deletes only the tags it orphaned.

`GET /api/v1/conversations/?tags=work&tags=urgent` filters the owner's list to conversations carrying **all** listed tags, and composes with `search`, `archived`, `skip`, and `limit` (the returned `count` stays the filtered total). Filter values use the same normalization; a value that cannot name a stored tag simply matches nothing. Conversation list and detail responses expose `tags` sorted by name.

## Conversation Import

`POST /api/v1/conversations/import` accepts one version-1 export document verbatim as its JSON request body (`Content-Type: application/json`), so a file produced by `GET /api/v1/conversations/{id}/export` can be posted unchanged. The document is validated in full before anything is stored: `format` must be `conversation-export`, `version` must be `1`, `exported_at` and the `conversation` block are required, every key the export does not produce is refused (including `owner_id`, `user_id`, and `tags`), title and transcript keep the existing 255 / 20 000-character limits, triage values must satisfy the existing limits and enums, and a body over 64 KiB is refused with 413. Rejections return one fixed message and never echo the document, because it contains the transcript.

Ownership always comes from the authenticated caller. A conversation id already owned by the caller makes the import idempotent: the response is 200 with `"status": "exists"` and the stored conversation unchanged, so rows are never duplicated and an import never overwrites. An id owned by another account is refused with 409 and changes nothing. A new import returns 200 with `"status": "created"`, preserves the document id, title, transcript and timestamps (missing timestamps default to now), restores the exported triage result, and starts active, untagged, and without feedback. The response body is `{"status": "created" | "exists", "conversation": ConversationPublic}`. Import never logs the document and never calls a provider.

## Triage Result History

A successful `POST /api/v1/conversations/{id}/triage` appends a row to `triage_revision` and marks it current; previous revisions are never modified, so the history is append-only. A unique constraint on `(conversation_id, revision_number)` numbers revisions 1, 2, 3, ... per conversation, and a partial unique index allows at most one row with `is_current` per conversation. `Conversation.triage_*` remains a denormalized projection of the current revision, which is why `ConversationPublic`, the version-1 export document, and import keep their existing shapes.

`GET /api/v1/conversations/{id}/triage/history` lists the caller's revisions newest first: `revision_number`, `is_current`, `summary`, `intent`, `sentiment`, `next_action`, `triaged_at`, and the rating that belongs to that revision. It never returns the transcript, prompt, or model output. Ownership follows the normal conversation rules (403 for a non-owner including superusers, 404 for an unknown id), and archived conversations still expose their history. A conversation that was never triaged returns an empty list.

Feedback belongs to the revision it judged. `PUT /conversations/{id}/triage/feedback` writes the rating onto the current revision and mirrors it onto the conversation projection; re-triage leaves the old rating archived on its old revision (visible in history) and starts the new revision unrated, so the conversation projection shows no rating for the new result. `DELETE /conversations/{id}/triage/feedback` clears only the current revision's rating. If a conversation has a triage result but no revision (data written before this feature), the feedback endpoint backfills one current revision instead of failing. Importing a document whose `triage` is not null creates revision 1 in the same transaction.

The migration for this change also backfills one current revision for every existing conversation that already has a triage result.

## Triage Feedback Analytics

`GET /api/v1/triage-feedback/` is a superuser-only, content-free aggregate of triage feedback; a normal user receives 403 with no aggregate data. It reads the append-only `triage_revision` table, never the `Conversation.triage_*` projection, so a rating archived with a superseded revision is counted once on the revision that judged it and nothing is double counted. Totals are global across accounts: there is no per-user or per-conversation breakdown.

The response contains only totals, the four grouped bucket lists, and counts:

- `revisions_total`, `rated_total`, `helpful_total`, `not_helpful_total`.
- `unrated_total`: revisions with no rating ("unreviewed").
- `unrated_current_total`: current revisions with no rating, i.e. the actionable backlog.
- `by_intent`, `by_sentiment`, `by_provider`, `by_model`: each bucket reports `helpful`, `not_helpful`, `unrated`, and `total`, and each list's totals reconcile with the top-level counts.

Dimension keys are bounded, validated labels: the triage intent (pattern and 64-character limit), the sentiment enum, and the triage-run provider (up to 64) and model (up to 96) captured on the revision when triage ran. A revision with no provider or model — an imported document or a row written before these columns existed — produces an explicit bucket whose key is `null`, meaning unknown; those rows are never dropped. Buckets are ordered by `total` descending, then by the label ascending with unknown last. Triaged results are never included, and neither are transcript text, titles, conversation ids, or user identifiers.

## Consequential-Action Audit Log

Every consequential conversation, triage, and feedback action appends one row to `audit_event`. A row stores only a timestamp, the actor's user id, an enumerated action (`conversation.create`, `conversation.update`, `conversation.delete`, `conversation.archive`, `conversation.restore`, `conversation.export`, `conversation.import`, `triage.run`, `triage.feedback.set`, `triage.feedback.clear`), a target type (`conversation`, `triage`, `triage_feedback`), a target id, an outcome (`succeeded` or `failed`), and an optional bounded reason code (`duplicate`, `conflict`, `invalid_document`, `too_large`, `provider_error`, `timeout`, `no_triage_result`). Transcripts, titles, prompts, model output, token values, and secret material are never written, and the table has no foreign keys, so deleting a conversation or a user never deletes or rewrites history. Triage events point at the triage revision id and feedback events at the revision they rated; every other event points at the conversation id.

Audit writes are best-effort and happen **after** the business transaction commits, in their own transaction. A failing audit write therefore rolls back only the audit insert, logs one fixed content-free warning, and leaves the business data exactly as committed: an audit failure can never roll back, alter, or block a user action, and a request whose audit write failed still succeeds. Tag CRUD, triage-history reads, logins, 401/403/404 refusals, and the audit endpoint itself are deliberately not audited, and no retention or purge policy exists yet.

`GET /api/v1/audit-events/` is superuser-only and returns events newest first. It filters by `action`, `outcome`, and a half-open `[since, until)` time range (naive timestamps are read as UTC), paginates with `skip`/`limit` (maximum 100), and reports `count` as the filtered total. The admin page renders the same data as a compact filtered table.

## Account Data Export

`GET /api/v1/users/me/export` returns one versioned JSON bundle of everything the authenticated caller owns, as a download (`Content-Disposition: attachment; filename="account-export-<user id>.json"`). The document is `{"format": "account-export", "version": 1, "exported_at", "user", "items", "tags", "conversations"}`:

- `user`: id, email, full name, active and superuser flags, created timestamp. The password hash is never selected.
- `items`: id, title, description, priority, created timestamp.
- `tags`: id, normalized name, created timestamp.
- `conversations`: id, title, transcript, timestamps, `archived_at`, `tags` (sorted names), `triage` (the current result plus its feedback, or `null`), and `triage_history` (every revision newest first, metadata only).

Every query is keyed by the authenticated owner, so another account's rows cannot be included; archived conversations are included because they are still the user's data. Audit events are deliberately absent (they are admin traceability, not user-owned content), and usage data is not applicable: `triage_usage` rows store no user or conversation identifier, so they cannot be attributed to an account and a global aggregate would expose other accounts.

The bundle is built through strict models and re-validated before it is serialized, so a generated bundle always matches the contract; there is no validator for incoming bundles because bundle import is out of scope. Encoded size is capped at 4 MiB of UTF-8 JSON (roughly 64 maximal single-conversation exports); a larger bundle is refused with 413 `This account export is too large` rather than truncated, and no error body ever echoes content. Exporting is read-only and does not create an audit event.

## Dashboard Summary

`GET /api/v1/dashboard/summary` returns the signed-in user's product counts and nothing else: `items_total`, `conversations_total`, `conversations_active`, `conversations_archived`, `tags_total`, `triage_revisions_total`, and `feedback_given_total`. Every counter is scoped to the authenticated caller: items, conversations, and tags are filtered on their `owner_id`, and revisions and ratings are counted through a join from `triage_revision` to `conversation` on `owner_id`, because a revision carries no user column. Another account's rows can never be included, including for a superuser.

`feedback_given_total` counts revisions that carry a rating (`helpful` or `not_helpful`), including ratings archived on superseded revisions, matching how history and analytics treat feedback. `conversations_active` plus `conversations_archived` always equals `conversations_total`.

The payload contains no titles, transcripts, prompts, model output, emails, or other user content — it is integers only. The endpoint is read-only: it writes no audit event, no usage row, and no state. The dashboard page renders the seven counters as cards with loading, error-with-retry, and empty states; there are no charts or trends.

## Email Templates

The email templates are written with [React Email](https://react.email) in `./packages/react-email/`. The `emails` directory holds one component per email and the `ui` directory holds the shared components (layout, heading, button, link, callout).

The rendered HTML in `./backend/app/email-templates/` is generated from those components. It is what the application sends and should not be edited by hand.

To preview the emails while editing them, start the dev server from the root of the project:

```console
$ bun run email:dev
```

Values coming from the backend are declared as Jinja placeholders in the component props, for example `username = "{{ username }}"`. The context for each email is built in `generate_*_email()` in `./backend/app/utils.py`, so a new placeholder needs to be added there too.

Once you are done, regenerate the templates used by the application:

```console
$ bun run email:export
```
