# In-context Ask the Twin, access parity, Graph Query schema, and Question Log

On 21 December 2026 (`America/Chicago`), after noticing that **Graph Query** returned 0 rows for a scaffolding question and that **Clusters and cut line** had no in-context AI option, Hamid Adesokan ran `/grill-with-docs` across three rounds to settle what needs to change before implementation. Markdown formatting in the quoted questions and recommendations is kept where it clarifies the options presented. One external provider brand name in Q4 is redacted to `[external AI provider]` per repository hygiene rules (`tests/test_hygiene_scrub.py`).

## Round 1 questions and answer

Questions and recommendations presented:

- **Q1 (Three distinct product concepts, glossary):** Should we give these three capabilities distinct, non-overlapping names in code, UI, and a new `GLOSSARY.md`: (1) **Explore** (navigation and highlight bar using fixed rules), (2) **Ask the Twin** (the single D25 plain-language assistant backed by verified tables, backend Relate Cypher, and scenario tools), and (3) **Graph Query** (the advanced read-only `Text-to-Cypher` workbench inside the Plant Graph tab for the browser Relate WASM graph)?
  - Recommendation: Yes: keep **Ask the Twin** as the one assistant planners talk to, and treat **Graph Query** as a Plant Graph inspection tool rather than a second AI chat.
- **Q2 (Which views get Ask the Twin):** Should the shared **Ask the Twin** drawer be available on the four main planning views in this change (**Plot plan**, **Clusters and cut line**, **P&ID**, and **Plant graph**), leaving **Review**, **Trace**, **Matching lab**, **Baseline & KPIs**, and Wave B views (`telemetry`, `jobpacks`, `execution`) for a later pass if needed?
  - Recommendation: Yes: cover the four main planning views first (Plot plan, Clusters and cut line, P&ID, Plant graph).
- **Q3 (Top `ExploreBar` button behavior):** Currently, clicking `"Ask AI (Ad-Hoc Cypher)"` in the top `ExploreBar` on Clusters and Cut Line silently jumps you to the Plant Graph and runs browser Text-to-Cypher. Should that button instead open **Ask the Twin** in place on whatever page you are viewing (while keeping raw `Text-to-Cypher` inside the Plant Graph tab only)?
  - Recommendation: Yes: route the top bar's AI button to **Ask the Twin** in place so users stay in context on Clusters, P&ID, or Plot plan.
- **Q4 (Paid AI access parity in open-demo mode):** Right now, **Ask the Twin** restricts live **Ask with AI** to admins in `DEMO_OPEN_ACCESS=true` (and signed-in members in private exercises), while Graph `Text-to-Cypher` lets unauthenticated local visitors call the paid [external AI provider] endpoint. Should both live AI paths follow the stricter **Ask the Twin** rule (`member.is_admin` required when `DEMO_OPEN_ACCESS=true`, signed-in member in private exercises, local deterministic fallback for guests)?
  - Recommendation: Yes: apply the same **Ask the Twin** access rule to both live AI endpoints so paid model calls cannot run unauthenticated.
- **Q5 (Unit-wide questions without an equipment tag):** `POST /api/v1/planning/answer` currently rejects requests without a valid Unit 5A equipment `tag` (`422`). Should `tag` become optional (defaulting to unit-wide scope) so **Clusters and cut line**, **P&ID** sheet-level, and **Plant graph** questions work naturally without attaching them to a specific exchanger?
  - Recommendation: Yes: make `tag` optional on `POST /api/v1/planning/answer`, keeping selected-tag binding only when the user actually has an equipment tag selected and asks about it.

Hamid's answer to Round 1:

> I am good with your suggestions with comments below:
>
> Q4: At first I do want team members to be able to explore this. Do i need to give them how to sign in or create a user for them to be able to use it?. Also we should have a way to log the questions being asked in a simple Relate file.

## Round 2 questions and answer

Before Round 2, the agent reported the existing auth modes from `docs/hosting.md` (zero-login guest mode, per-person **Issued Accounts** via `POST /api/v1/admin/local-users`, and hosted exe.dev SSO) and confirmed `/usr/local/bin/relate` is installed in the `twin` container with persistent storage at `/var/lib/twin`.

Questions and recommendations presented:

- **Q6 (How teammates get live AI access):** To let team members explore live AI in **Ask the Twin** and **Graph Query** without handing out the admin password, should we use **per-person issued accounts** (`DEMO_OPEN_ACCESS=false`, `DISABLE_DEMO_LOGINS=true`, created via `/api/v1/admin/local-users`) for shared team testing, keeping `DEMO_OPEN_ACCESS=true` strictly for solo/local demos where only admins trigger paid calls? (Alternative: add a separate `ALLOW_GUEST_LIVE_AI` switch for trusted closed tunnels, which leaves question logs tied to `"guest"` instead of named teammates.)
  - Recommendation: Yes: use per-person issued accounts for team exploration so every teammate gets live AI without admin privileges and each logged question maps to a person.
- **Q7 (Relate Question Log design and privacy):** Should every question sent to **Ask the Twin** and **Graph Query** be appended to a Relate store at `/var/lib/twin/question_log` (inside the existing `twin_state` volume, outside Git), storing `Question` nodes (`id`, `asked_at`, `exercise_id`, `view`, `panel`, `as_of_month`, `shift`, `budget_usd`, `route` in `table | cypher | tool | topic | graph_query`, `mode` in `live | cached | local | clarified | declined | refused`, `row_count`, `latency_ms`, `rejected_reason`, and `question_text` replaced with `"[blocked: non-synthetic input]"` if `require_synthetic_input` rejects it), links `(User)-[:ASKED]->(Question)`, `(Question)-[:ABOUT_TAG]->(Equipment)` (when a tag is selected), and `(Question)-[:FOLLOWS]->(Question)` for follow-up turns, with admin-only reads via `GET /api/v1/admin/question-log` (or direct `relate query`), never exposed to non-admin users, and never sent back to any external model?
  - Recommendation: Yes: log to `/var/lib/twin/question_log` with that schema, blocking raw non-synthetic text from disk and restricting reads to admins.
- **Q8 (Context and action boundary across the four views):** Inside the shared **Ask the Twin** drawer on **Plot plan**, **Clusters and cut line**, **P&ID**, and **Plant graph**, should the drawer receive the active view context (`view`, `panel`, `as_of_month`, `shift`, `tag`, `sheet`, `envelope`, `budget_usd`), show 3 to 4 starter questions tailored to the current view, and only explain and provide clickable links back to views or records (never auto-moving the budget slider, freeze state, or work list)?
  - Recommendation: Yes: pass view context and tailor starter prompts per view, while keeping replies read-only (text, tables, citations, and navigation links only).
- **Q9 (Fix the Graph Query schema gap too):** Since **Graph Query** stays inside the **Plant graph** tab as the read-only Relate WASM workbench, should we also add `Activity` and `LogisticsObject` (and their actual exported relationships) to `UNIT5A_RELATE_SCHEMA` in `explorer.py` so queries mentioning `scaffold` or schedule activities return real rows instead of 0 rows?
  - Recommendation: Yes: update `UNIT5A_RELATE_SCHEMA` to match the live exported graph labels and relationships.
- **Q10 (Documentation updates to produce):** Create `GLOSSARY.md`, create `docs/answers/2026-12-21-in-context-ask-the-twin.md`, and amend `docs/question-reader.md` and `docs/decisions.md` (extending D25 instead of adding a new `docs/adr/` directory)?
  - Recommendation: Yes.

Hamid's answer to Round 2:

> I agree with your suggestions with comments below:
>
> Q9: is there an additional items to add here that is very relevant and will be useful to have in context.
> Q10: and also use Matts to spec and to-ticket before implementation

## Round 3 questions and answer

After inspecting the live `graph/export.cypher` export, the agent presented:

- **Q9 (confirm scope, full live graph schema in `UNIT5A_RELATE_SCHEMA`):** Include `Activity`, `LogisticsObject`, `Permit`, `PlotPosition`, the `Equipment`/`Valve`/`ScopeItem` sub-labels, the six missing relationships (`SCHEDULED_FOR`, `PERMITTED_FOR`, `OCCUPIES_ZONE`, `POSITIONED_AT`, `SUCTION_VALVE`, `DISCHARGE_VALVE`), and the corrected `RESOLVES_TO` target list (presented in Round 3 as `Equipment`, `BlockValve`, `ReliefValve`, `Instrument`, and `PipingSegment`), leaving out `PipeTee` and `PlotPlanMeta`.
  - Recommendation: Yes.
- **Q11 (Tracker and seams for `to-spec` and `to-tickets`):** Publish the spec and tracer-bullet tickets to GitHub Issues (creating the `ready-for-agent` label), testing at three existing high seams: (1) backend HTTP API (`POST /api/v1/planning/answer`, `POST /api/v1/explore/adhoc-cypher`, and admin `GET /api/v1/admin/question-log`), (2) browser UI flows (shared **Ask the Twin** drawer across the four views and top bar routing), and (3) the Relate **Question Log** store and `scripts/check.sh` offline suite.
  - Recommendation: Yes (presenting the ticket breakdown for approval before creating ticket issues).

Hamid's answer to Round 3:

> yes to both

## Review errata and clarifications (2026-12-21)

Cross-model review of this record caught five factual or boundary gaps against the current codebase. These are recorded explicitly for implementation:

1. **`RESOLVES_TO` targets include control `Valve` nodes:** Round 3 listed `BlockValve` and `ReliefValve` without the parent `Valve` label. In `plant_loader.py`, all valves carry `:Valve:Asset`, and eight control valves (`role == "control"`, including `FV-5111`, `FV-5112`, and `FV-5115` with active work requests) do not carry `:BlockValve`. The true `RESOLVES_TO` target set is `Equipment`, `Valve` (covering `BlockValve`, control valves, and `ReliefValve`), `Instrument`, and `PipingSegment` (all sharing `Asset`).
2. **Unconditional synthetic-input redaction before Question Log writes:** Current `require_synthetic_input` guards run only on live external-AI paths (`analyst.py`, `planning_answers.py`, `explorer.py`). For the **Question Log**, synthetic-input filtering must run unconditionally on every logged question (both local and live, failing closed on filter error) before writing `question_text` to disk.
3. **Explore still has a decider fallback and wider auth gaps:** `POST /api/v1/explore/query` calls `_classify_intent_with_decider` (an external decision model) when deterministic classification is not confident and `allow_external_ai` is true; it calls only `require_live_member`, which is a no-op whenever `PPC_OBSERVABLE_API_URL` is unset (so it skips auth in both `AUTH_MODE=local` and `AUTH_MODE=exe`). `POST /api/v1/matching/side-questions/evaluate` skips authentication in every mode, and `POST /api/v1/sync` allows `use_ai=true&live_ai=true` on `mode="demo"` exercises without authentication in either `local` or `exe` mode (`graph/explain` and `adhoc-cypher` guard `mode == "exe"` only). Review those handlers during Ticket #112 implementation.
4. **Deferred Twin views and privacy boundary:** Per D22, `telemetry` is Wave A, `jobpacks` is Wave B, and `execution` is Wave C (Round 1 grouped all three as "Wave B views"); the 12th Twin view, `debrief` (**Freeze audit**), is also deferred. Per D25's privacy rule, new view-context values (`sheet`, `envelope`, `budget_usd`) bind server-side just like `tag` and `shift` and must never be sent raw to external models.
5. **Canonical Question Log `mode` set:** Round 2 listed `mode` as `live | cached | local | clarified | declined | refused`. The live **Ask the Twin** contract uses `live | cached | local | fallback | clarified | refused` (`"declined"` is only the UI display label for `"refused"`). Use `live | cached | local | fallback | clarified | refused` for the **Question Log** so `"fallback"` turns are not dropped or rejected.

## Status

Tickets #111 to #116 under Spec #110 landed in PRs #119, #120, #121, #122, #123, and #124. Ticket #117 covers end-to-end Question Log attribution verification and documentation close-out in its own PR.
