# AlphaProject Pbis3 — Ad-hoc delivery work

This file records bounded application work after the V5.2 RC closeout. It is application delivery,
not payload mechanism work. Metrics remain external to the payload and project-facing reports.

Recommended order: **P3-1 → further ad-hoc PBIs added only when approved**.

---

## P3-1 — Dashboard summary

### Learning outcomes

- read-only aggregate endpoint across multiple entities;
- owner-scoped counting;
- content-free product metrics;
- composing a real UI page from several backend aggregates.

### User story

As a signed-in user, I want a dashboard that summarizes my account activity, so I can see the state
of my items and conversations at a glance.

### Acceptance criteria

- `GET /api/v1/dashboard/summary` returns counts only:
  - items;
  - conversations;
  - active vs archived conversations;
  - tags;
  - triage revisions;
  - feedback given.
- Only the authenticated user’s data is counted.
- Response contains no titles, transcripts, prompts, model output, emails, or other user content.
- Dashboard page renders count cards with loading, error, and empty states.
- Tests cover correctness, owner isolation, empty account, and content-free response shape.
- No schema migration.
- Standard implementation log and disposable e2e validation.
- Final manual check in the existing localhost stack.

### Out of scope

Charts/trends, cross-user totals, admin reporting, product billing/usage accounting, AgenticLab
internal telemetry (tokens, tool calls, retrieval counts, gate blocks, cost).


### Run record — 2026-11-29

- **Status:** complete. Source changes are in the application working tree.
- **Result:** owner-scoped content-free dashboard summary endpoint and dashboard count cards with loading, error, and empty states implemented. Backend isolated suite **294 passed** (9 new dashboard tests); e2e exact command first run 22/26 from three new-spec locator issues and one known login stall, fixed in the approved spec, rerun **26/26**. Client/build/lint clean.
- **Knowledge:** `dashboard-owner-scoped-counts` staged and promoted after explicit approval; pending queue empty.
- **Measured session:** 494 s, 52 tool calls, 2 retrieval calls (0 applicable, 2 no_match), 31.1M tokens, $0.2020, `deepseek-v4.1-flash`, experiment `ALPHA-PBI3`. No gate blocks.
- **Deviations:** no lab-DB migration or service restart; disposable e2e substituted for the agent-side lab-stack check. Live backend health is 200, OpenAPI registers `/api/v1/dashboard/summary`, and DB head remains `a5f9c2d7b143`; final browser confirmation is left to the user.
- **Checkpoint:** B deleted after explicit authorization; implementation log retained.
