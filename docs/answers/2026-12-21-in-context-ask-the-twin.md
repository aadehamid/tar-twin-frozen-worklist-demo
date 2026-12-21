# In-context Ask the Twin, access parity, Graph Query schema, and Question Log

On 21 December 2026 (`America/Chicago`), after noticing that Graph Query returned 0 rows for a scaffolding question and that Clusters and cut line had no in-context AI option, Hamid Adesokan ran `/grill-with-docs` across three rounds to settle what needs to change before implementation.

## Round 1 decisions

Hamid's reply to Q1 through Q5:

> I am good with your suggestions with comments below:
>
> Q4: At first I do want team members to be able to explore this. Do i need to give them how to sign in or create a user for them to be able to use it?. Also we should have a way to log the questions being asked in a simple Relate file.

Settled choices from Round 1:

- **Q1 (Canonical product concepts):** Define three non-overlapping terms in `GLOSSARY.md`: **Explore** (fixed-rule navigation and highlighting), **Ask the Twin** (the single D25 plain-language assistant), and **Graph Query** (the read-only openCypher workbench inside Plant Graph).
- **Q2 (Views receiving Ask the Twin):** Offer one shared collapsible **Ask the Twin** drawer on the four main planning views (**Plot plan**, **Clusters and cut line**, **P&ID**, and **Plant graph**). Leave **Review**, **Trace**, **Matching lab**, **Baseline & KPIs**, and Wave B views (`telemetry`, `jobpacks`, `execution`) for a later pass.
- **Q3 (Top bar button behavior):** Route the top `ExploreBar` AI action to open **Ask the Twin** in place on the current page instead of silently jumping to **Plant graph** and running browser Text-to-Cypher.
- **Q4 (Access parity and question logging):** Keep the stricter **Ask the Twin** live AI access rule on both **Ask the Twin** and **Graph Query** so paid model calls cannot run unauthenticated, and add a Relate **Question Log** to record asked questions.
- **Q5 (Optional equipment tag):** Allow unit-wide questions on `POST /api/v1/planning/answer` without requiring a selected equipment `tag`.

## Round 2 decisions

Hamid's reply to Q6 through Q10:

> I agree with your suggestions with comments below:
>
> Q9: is there an additional items to add here that is very relevant and will be useful to have in context.
> Q10: and also use Matts to spec and to-ticket before implementation

Settled choices from Round 2:

- **Q6 (Team access):** Use **Issued Accounts** (`DEMO_OPEN_ACCESS=false`, `DISABLE_DEMO_LOGINS=true`, created via `POST /api/v1/admin/local-users`) for shared team exploration so every teammate gets live **Ask with AI** without admin privileges and each question maps to a person in the **Question Log**. Keep `DEMO_OPEN_ACCESS=true` for solo local demos where only admins call live AI.
- **Q7 (Relate Question Log):** Persist every question sent to **Ask the Twin** or **Graph Query** in a Relate store at `/var/lib/twin/question_log` (inside the existing `twin_state` volume, outside Git). Store metadata (`id`, `asked_at`, `exercise_id`, `view`, `panel`, `as_of_month`, `shift`, `budget_usd`, `route`, `mode`, `row_count`, `latency_ms`, `rejected_reason`, and `question_text` redacted to `"[blocked: non-synthetic input]"` when `require_synthetic_input` rejects it) plus links `(User)-[:ASKED]->(Question)`, `(Question)-[:ABOUT_TAG]->(Equipment)` when a tag is present, and `(Question)-[:FOLLOWS]->(Question)` for follow-up turns. Restrict reads to admins via `GET /api/v1/admin/question-log` (or direct `relate query`), never exposing logged questions to non-admin users or external models.
- **Q8 (View context and read-only boundary):** Pass active view context (`view`, `panel`, `as_of_month`, `shift`, `tag`, `sheet`, `envelope`, `budget_usd`) into **Ask the Twin**, swap in 3 to 4 view-specific starter questions per view, and keep replies read-only (text, tables, citations, and clickable links only, never auto-changing sliders, freeze state, or work lists).
- **Q10 (Docs and planning workflow):** Create `GLOSSARY.md`, record this answers file, amend `docs/question-reader.md` and `docs/decisions.md` (D25), and publish a spec and tracer-bullet tickets before implementation.

## Round 3 decisions

After inspecting the live `graph/export.cypher` export, Hamid was asked Q9 (expanded schema scope) and Q11 (tracker and test seams).

Hamid's reply:

> yes to both

Settled choices from Round 3:

- **Q9 (Full live graph schema for Graph Query):** Add `Activity`, `LogisticsObject`, `Permit`, `PlotPosition`, the `Equipment`/`Valve`/`ScopeItem` sub-labels, the six missing relationships (`SCHEDULED_FOR`, `PERMITTED_FOR`, `OCCUPIES_ZONE`, `POSITIONED_AT`, `SUCTION_VALVE`, `DISCHARGE_VALVE`), and the corrected `RESOLVES_TO` targets (`Equipment`, `BlockValve`, `ReliefValve`, `Instrument`, `PipingSegment`) to `UNIT5A_RELATE_SCHEMA`, leaving out low-value geometry metadata (`PipeTee`, `PlotPlanMeta`).
- **Q11 (Spec and ticket tracker plus test seams):** Publish the spec and tracer-bullet tickets to GitHub Issues using the `ready-for-agent` label, testing at three high seams: backend HTTP API (`POST /api/v1/planning/answer`, `POST /api/v1/explore/adhoc-cypher`, `GET /api/v1/admin/question-log`), browser UI flows (shared **Ask the Twin** drawer across the four views and top bar routing), and the Relate **Question Log** store plus `scripts/check.sh`.

## Status

These decisions are approved for specification and ticketing. Implementation is pending in follow-up GitHub Issues.
