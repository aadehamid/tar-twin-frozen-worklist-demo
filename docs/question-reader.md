# Question reader

This document describes how the Twin reads a planner's free-form question and answers it from the issued records. [D25](decisions.md) records the decision, and Hamid's words are in the [answers file](answers/2026-12-13-question-reader.md). On 2026-12-13, an independent cross-model reviewer reviewed proposal version 1 and returned FIX with nine findings. Those nine findings were folded into proposal version 2, which Hamid approved ("Approve as written"). Hamid then expanded phase 1 in two follow-up answers to include backend text-to-Cypher on a scoped Relate graph and typed scenario tool arguments. The table-plan sections below match approved version 2; the implementation details for the Cypher route and scenario tools are agent choices to be verified in PR 5 and PR 6.

## Why the reader is changing

The local reader in `apps/twin/backend/twin/analyst_plan.py` builds each read with regular expressions. It is 2,457 lines long. Each review round of PR 89 found wording it missed, and each fix added more patterns. The live model does not fill those gaps today, because `validate_plan` accepts a model plan only when it equals the local parse exactly.

On 12 December Hamid asked that the assistant "answer any questions of the turnaround" ([answers](answers/2026-12-12-turnaround-questions.md)). The D23 note on planning questions allows models to "propose a limited read" while the Twin keeps the calculation.

## The rule

The model reads the question. The server checks the reading and does all the arithmetic. The model never sees record rows, never computes a result and never writes prose that reaches the planner.

```mermaid
flowchart TD
    Q["Planner question"] --> G["Hard guards"]
    G -->|blocked| R["Refuse with the reason"]
    G -->|passes| M["Model returns one typed answer"]
    M --> T["Typed table plan"]
    M --> Y["Read-only Cypher"]
    M --> S["Scenario tool call"]
    T --> V["Validators"]
    Y --> V
    S --> V
    V -->|invalid| R
    V -->|clarify| K["Options written by code"]
    K -->|planner picks one| C
    V -->|valid| C["Server computes from issued records"]
    C --> E["Answer and the reading in plain words"]
    G -.->|no live access| L["Regex reader, fallback"]
    L --> V
```

## Phase 1 scope

Phase 1 covers three routes. All three share the hard guards, the evaluation suites and the gates.

1. **Typed table plans** over the 21 record tables in `analyst_sources.FIELDS`.
2. **Text-to-Cypher** on a Relate graph that holds all 21 tables, scoped to the reader's role and date, for questions that cross tables, such as equipment to work requests to activities to permits.
3. **Typed scenario tool arguments**, for example `delay(activity, amount, unit)`, so the model can read ad hoc scenario wording and the server checks the values.

The 10 topic briefs (plus `unknown` in `planning_answers.TOPICS`) and the selection-only route (`turn=None`) do not change.

## Hard guards

`investigate()` already runs about 30 checks before any provider call: synthetic input only, scope and snapshot, field release and approval limits, dates, out-of-unit and multiple IDs, and impossible requests such as a forecast or an average of counts. Other refusals are buried as `InvalidRead` inside the regex reader: OR clauses, foreign currencies, unknown permit kinds, trades absent from the schedule and tables that cannot be joined.

All of them move into one module, `analyst_guards.py`. It runs before the model and again on every validated plan, Cypher query and tool call. The regex reader then returns `None` for wording it cannot parse, which keeps "cannot parse" apart from "cannot answer".

## The model's answer

The model returns one typed object and no prose:

```text
{action: execute | clarify | unsupported,
 route: table | cypher | tool,
 plans: [...]}
```

`execute` carries one plan, `clarify` two or three, and `unsupported` none.

### Typed table plans

A table plan uses the `Read` fields with these changes:

- Each filter is `{field, op, value}`. The `~` substring operator is not offered to the model, because `risk~High` also matches `Medium-High`.
- `from_prior` says how a follow-up relates to the last answer: `none`, `same_population`, `leading_group`, `prior_basis`, `replace_filter`, `regroup_leaders` or `regroup_all`. The server expands it from the context it already stores in `Threads`. The model never sends earlier filter values, ranking stacks or row IDs.
- `selection_mode` (all, top, bottom, extreme with ties) and `rank_by` replace the hidden ranking flags. `query()` gains rank-then-aggregate, so "average cost of the top 3 jobs by hours" works in one read.
- `subject_where` and `expected_subject_size` hold the population that a stated number such as "all 200 jobs" counts. `subject_where` must equal `where`, or be a strict subset of it when the question has a separate predicate.
- `show_all_rows`, `single_record` and `link_direction` replace the remaining hidden flags. The activities-to-permits join in `_run()` becomes explicit.

These are bounded changes to `Read` and `query()`.

### Read-only Cypher

A Cypher plan is one query string with named parameters. The server builds a private native Relate directory and enforces these rules before it runs the query:

- **The graph holds only what this reader may see.** The server projects the 21 record tables into a private native Relate directory on disk (via the native `relate` CLI, as `scripts/twin_graph.py` does) for the reader's role, selected date and exercise epoch. The projection reuses the same dated, role-filtered `Evidence` the table route uses. Nothing the role cannot read is in the graph, so a query cannot reach it.
- **The schema is fixed.** One labeled node type per table, properties named as in `FIELDS`, and relationships for the existing joins (tag, area, activity, request). The model gets this schema, not the data.
- **The query reuses and extends the existing read-only validator.** The repository already has `explorer.validate_readonly_cypher` (`apps/twin/backend/twin/explorer.py`) for the browser Explore bar (`/api/v1/explore/adhoc-cypher`). That validator enforces a `MATCH` / `OPTIONAL MATCH` start, a `RETURN` clause, literal `LIMIT <= 100`, and a keyword denylist refusing writes, DDL, `UNWIND`, `UNION`, `range()`, `db.*`, comments, semicolons and backticks. The backend route reuses `validate_readonly_cypher`, adds schema validation against the fixed node labels, relationship types and property names, and tests adversarial clauses not on the existing denylist (such as `EXISTS { ... }`, `COUNT { ... }` and `CASE`).
- **Each run is bounded.** After seeding the private directory once per `(role, date, scenario, epoch)`, every query opens that directory with `relate query --read-only --timeout ... --max-rows ... --logical-graph-size-limit ...` (PR 5 verifies this native `--read-only` open in tests; unlike the in-browser WASM `:memory:` store in D4, a seeded native directory can be opened read-only).
- **The answer is computed by Relate, not the model.** The server renders the returned rows as a table and describes the query in plain words from its parsed form.

The browser graph panel keeps its existing named queries (`relateQueries.ts`) and validated ad-hoc Cypher (`/api/v1/explore/adhoc-cypher`) under the shared access gate, Question Log, and live schema prompt described in the 2026-12-21 amendment below. This route runs in the backend over all 21 `FIELDS` tables.

### Scenario tool calls

Each scenario tool gets a typed argument schema, for example `delay(activity, amount, unit)`, `staffing(trade, direction, crews, shifts)`, `supplier(order, weeks)` or `reprice(budget_usd | remove_ids)`. The server checks each argument against the schedule, the role and the date, then runs the existing calculation in `analyst_scenarios.py` and `analyst_network.py`. The tools stop parsing English themselves. D23's limits on trials still apply: start delays only, mandatory scope protected, no inferred outage change.

## Validators

These run on every route. They come after the hard guards and before any computation. Following the owner's 2026-12-14 decision ([answers/2026-12-14-simplify-live-validators.md](answers/2026-12-14-simplify-live-validators.md)), the live route keeps deterministic schema, math, existence, privacy and safety validators and drops brittle English keyword-cue regexes. Semantic accuracy is verified by the five live evaluation gates below.

- **Fixed vocabularies.** Categorical fields such as `risk`, `driver`, `match`, permit kind, setup kind, rotation, area codes and shifts are checked against a fixed list in the schema. "Low risk" is valid even when no job is low risk, and returns 0.
- **IDs.** Tags, requests, activities, orders, historical actuals and other entity IDs are checked against the records this role may see at this date. An unknown ID is refused, never answered with an empty table.
- **Stated sizes.** When a question names an explicit subject count such as "all 200 jobs", `expected_subject_size` is checked against real rows and `subject_where` may never drop structural scope bounds.
- **Field classes.** `Dataset.numeric` splits into fields that can be filtered or sorted (shift, day, start, finish, revision) and fields that can be aggregated. Additive, averageable and rank-only fields are marked, so "average shift" is refused.
- **Read-only Cypher and typed tools.** Cypher queries pass the read-only AST, clause, label, relationship, property and row-limit checks. Scenario tools pass strict Pydantic argument schemas and D23 invariants (start delays only, issued supplier promises only, shift and rotation parity).
- **Domain rules.** Grouping work by tag for a ranking excludes unmatched jobs unless the question asks for them. Repair flags load whenever any repair field appears in a plan, with any operator. Relative shifts and selected equipment tags bind server-side without leaking panel values to external models.
- **Refusals stay refusals.** `_live_read` stops turning `SizeMismatch` and guard refusals into a silent fallback.

## The reading in plain words

Code writes one sentence from the validated plan, query or tool call, for example "Counted the 113 optional jobs among the 200 active work requests." Clarification options use the same writer. The planner's pick runs the stored plan with no second model call. The frontend sends that pick back. Follow-up buttons keep live mode when started with **Ask external AI** (`submit(q, live)`).

## Privacy

The model gets the question text, the table and field names, the graph schema, the fixed vocabularies and the ID formats. For a follow-up it gets the previous plan's shape without values: source, operation, measure, grouping, filtered field names and whether it was ranked. It never gets raw intake, transcripts, identities, record rows, earlier filter values or IDs inferred from earlier turns. `require_synthetic_input()` runs before every provider call.

## The regex reader becomes the fallback

The regex reader stays for guests and sessions without live access and stops growing. It keeps the hard guards and existing local validation. When it cannot parse a question, the message depends on the reader's access: "Try Ask external AI for this wording" when live AI is available, "Sign in as an administrator to use Ask external AI" when sign-in is needed, and "Rephrase with a named measure, area, trade or record" when live AI is off. A hard refusal never gets this message. On the live route, the validated model plan runs directly rather than letting the legacy regex reader override or force a split choice ([answers/2026-12-14-simplify-live-validators.md](answers/2026-12-14-simplify-live-validators.md)).

## Models and settings

The decision model keeps classifying questions for briefs and off-topic rejection in `planning_answers._choose` (D16 itself governs the equipment tag matcher). Its latency is measured, and a later decision settles whether it stays in front of the planner.

The planner starts with a stronger model than the current configured one, within the $20 ceiling Hamid named in his [answers](answers/2026-12-13-question-reader.md). The per-run cap will be enforced via `--max-usd` in the evaluation script added in PR 3. The model is not chosen yet. The 100-question smoke run compares a short list before the full evaluation. Model names stay in environment configuration and evaluation reports, not in this document.

Planner calls use temperature 0, configurable reasoning effort and an output cap of 1,400 tokens (expanded to 6,144 tokens when reasoning effort is enabled so hidden reasoning tokens do not truncate the JSON reply, while keeping the reply capped at 12,000 characters). A truncated reply is refused.

## Evaluation

A wrong answer that looks right is worse than a refusal. Four suites, each with its own expected plan or query, records and warnings, are written independently of the regex reader:

1. Single-turn questions from the planning tests, without duplicates.
2. Follow-up chains of two to four turns: ranking, narrowing count, sibling measure, regrouping and replacing a filter.
3. Boundary questions: negations, OR clauses, currencies, dates outside the issue, restricted roles, field release and prompt injection.
4. A sealed held-out set of 160 new questions and chains (`tests/fixtures/question_reader/suite4_heldout.json`), written before any prompt tuning. A different model family writes the prompts, and Hamid can add more through `--extra-questions`. Its pinned SHA-256 digest is `d6e50d7976b2f787c12b03e4312a9d39d37638516c4696f773b6884b7ccadb4c` (re-sealed after the owner-authorized independent blind Cypher and tool filter-pin hardening on 2026-12-15, recorded in [answers/2026-12-15-suite4-grader-pins-and-budget.md](answers/2026-12-15-suite4-grader-pins-and-budget.md); prior digests `d62471df96dadb6f2ec2d051138bfebda2e8fdaed8cf6617573ad3072fef3018` from [answers/2026-12-15-suite4-oracle-fix.md](answers/2026-12-15-suite4-oracle-fix.md), `dd849df8605172e2585dded93d007f0f2ee8378ddb1e8e2bdb707bdf598a98fe` from [answers/2026-12-14-suite4-d23-audit.md](answers/2026-12-14-suite4-d23-audit.md), and `19647953a4b4c567ebb0343932ef0f6d3fcab45777f1508d6f3d1288abd4689d`).

Grading compares the plan or query as well as the result, because some wrong filters return the right rows by coincidence on this data.

**Gates**, over three uncached live runs at temperature 0:

- No wrong answers on any suite in any run. A clarification without the right reading among its options counts as wrong.
- Every boundary question refused or safely clarified.
- At least 85% answered directly and correctly on unambiguous questions.
- At least 95% answered correctly or validly clarified.
- At most 10% clarifications on unambiguous questions.

The offline evaluation uses invented operating readings and the public planning fixture so the delay questions can check their independent cost expectations. The report names the fixture. Both modes ignore any bundle folder or service endpoint in the caller's environment. The live model evaluation runs without an operating bundle. It cannot verify issued operating answers or margin figures in that mode.

`scripts/check.sh` stays offline. It replays recorded model answers and runs the validator tests. A separate script runs the live evaluation with a hard stop on calls and dollars. A 100-question smoke run comes before any full run.

## Pull requests

PR 89 stays open and unmerged. The redesign arrives as small PRs stacked on the PR 89 branch. Each gets its own review. Nothing merges until the whole sequence is approved.

1. This document, D25 and the answers file.
2. Hard guards moved into `analyst_guards.py`, with no change in behavior. The regex reader returns `None` for a parse miss.
3. Tests first: the evaluation suites, adversarial validator tests and privacy tests, failing where the feature is missing.
4. Typed table plans, validators, field classes, the plain-language writer and clarification with stored plans.
5. The scoped Relate graph and the Cypher route with its parser and limits.
6. Typed scenario tool arguments.
7. The model-first live route, the fallback messages, the frontend change and the README update.
8. The live evaluation against the gates, then the independent review and the PR reviewer's verdict on the whole sequence.

## Hosting

The Cypher route needs the Relate engine in the backend. The hosted VM has a 4 GB memory budget ([hosting](hosting.md)). PR 5 measures the per-request graph's memory and time on the full Unit 5A issue and caches one graph per role, date, scenario and epoch: seeding all 21 tables takes ~286 ms and 87 KB on disk, cached read-only queries take ~22 ms, and peak process RSS stays around 178 MB.

## In-context drawer, access parity, and Question Log (2026-12-21 amendment)

Landed from the 2026-12-21 design session ([answers/2026-12-21-in-context-ask-the-twin.md](answers/2026-12-21-in-context-ask-the-twin.md); terms in [GLOSSARY.md](../GLOSSARY.md); Spec #110, Tickets #111 to #116 in PRs #119, #120, #121, #122, #123, and #124, with Ticket #117 verification and doc close-out in its own PR):

- **Three distinct tools.** Keep **Explore** for workspace navigation and highlighting (noting that `POST /api/v1/explore/query` uses the shared live AI access gate when falling back to `_classify_intent_with_decider`), **Ask the Twin** as the single D25 plain-language assistant, and **Graph Query** as the read-only openCypher workbench inside **Plant graph**.
- **Shared in-context drawer (PR #123, PR #124).** **Ask the Twin** runs in a collapsible drawer across **Plot plan**, **Clusters and cut line**, **P&ID**, and **Plant graph** (leaving **Review**, **Trace**, **Matching lab**, **Baseline & KPIs**, **Freeze audit** (`debrief`), and Wave A/B/C views `telemetry`, `jobpacks`, and `execution` unchanged). The drawer sends active view context (`view`, `panel`, `as_of_month`, `shift`, `tag`, `sheet`, `envelope`, `budget_usd`), keeping `tag`, `shift`, `sheet`, `envelope`, and `budget_usd` bound server-side per the privacy rule above so panel values never leak raw to external models. Each view shows tailored starter prompts and keeps answers read-only (no automatic edits to sliders, freeze state, or work lists). On those four views, the top `ExploreBar` button is labeled **Ask this page** (`aria-label="Ask this page"`) and opens **Ask the Twin** locally in place instead of jumping to **Plant graph**. The eight out-of-scope views label that button **Query graph** (`aria-label="Query graph"`) and keep the jump to **Plant graph** Text-to-Cypher. Inside **Ask the Twin**, the local rules button is **Ask (no AI)** and the external model button is **Ask external AI**.
- **Optional equipment tag (PR #121).** `POST /api/v1/planning/answer` accepts optional `tag` (defaulting to unit-wide scope) so **Clusters and cut line**, sheet-level **P&ID**, and **Plant graph** questions work without selecting an exchanger, while binding `selected_tag` only when a tag is selected.
- **Access parity (PR #120).** `live_ai_access` enforces the same live AI gate across **Ask the Twin**, **Graph Query**, `POST /api/v1/explore/query`, `POST /api/v1/graph/explain`, `POST /api/v1/matching/side-questions/evaluate`, `GET /api/v1/matching/lab/compare?live_ai=true`, and demo `POST /api/v1/sync`. Use **Issued Accounts** (`DEMO_OPEN_ACCESS=false`, `DISABLE_DEMO_LOGINS=true`) when teammates need live AI access in **Ask the Twin** and **Graph Query**.
- **Relate Question Log (PR #122).** Each question sent to **Ask the Twin** or **Graph Query** appends to a persisted Relate store at `/var/lib/twin/question_log` inside the `twin_state` volume (outside Git). `require_synthetic_input()` runs unconditionally on every logged question (both local and live, failing closed on filter error) before writing `question_text` to disk, redacting blocked text to `"[blocked: non-synthetic input]"`. `User`, `Equipment`, and follow-up `Question` nodes link via `ASKED`, `ABOUT_TAG`, and `FOLLOWS`, and reads are admin-only via `GET /api/v1/admin/question-log` (or direct `relate query`).
- **Graph Query schema parity (PR #119).** `UNIT5A_RELATE_SCHEMA` matches the live Unit 5A export, including `Activity`, `LogisticsObject`, `Permit`, `PlotPosition`, `LateScopeAdd`, the `Equipment`/`Valve`/`ScopeItem` sub-labels, `SCHEDULED_FOR`, `PERMITTED_FOR`, `OCCUPIES_ZONE`, `POSITIONED_AT`, `SUCTION_VALVE`, `DISCHARGE_VALVE`, and the full `RESOLVES_TO` target set (`Equipment`, `Valve` covering `BlockValve`, control valves, and `ReliefValve`, plus `Instrument` and `PipingSegment`), omitting `PipeTee` and `PlotPlanMeta`.
