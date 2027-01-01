# Design: frozen work list demo

Phase 0 design baseline (implemented in this repository; see [README.md](../README.md) for current build status, later decisions D16 to D26 in [decisions.md](decisions.md), and the post-workshop evolution brief in [beyond-workshop-value.md](beyond-workshop-value.md)).

[D26](decisions.md) governs operating history in the local application. The [World Model v2 bundle](../data/upstream/world-bundle/README.md) supplies the dated readings and estimates. The drawings describe design conditions. The earlier workshop application stays at `v1.0-workshop-baseline`.

## 1. Purpose

The demo shows a client audience what the 3.1 Frozen Work List MVP would look like in use. It has to be convincing to turnaround planners and to architects. Planners need to recognise their own work: the work list, the scope challenge, the freeze, late adds. Architects need to see that the parts are real: a system of record, a separate twin, a one-way sync, a graph built from a standard P&ID format, and AI that proposes rather than decides.

The demo also has to grow. 4.1 (Work Instructions & Job Packages) and 4.2 (Finalized Execution Plan) should be able to attach to the same graph later without a rewrite.

What the demo does not try to prove is whether the client's real data will match well enough. That is what the match-rate gate (31-n5) tests at the pilot site.

## 2. Scope

### In release one of the demo

| MVP item | Requirement IDs | What the demo does |
|---|---|---|
| Tag registry and match rate | 31-d1, 31-n5 | Resolves free-text equipment references to tags, scores each match, reports match rate per site and per area, and sends weak matches to a review queue |
| IMPACT Web read and write-through | 31-d3 | Reads work requests through the IMPACT Web API on a schedule. After freeze, a planner can raise a change request from the twin, which IMPACT Web's own change request handler checks and stores (section 5.8, demo only, [D9](decisions.md)) |
| Scope on the model, shared-cost clusters | 31-f1, 31-f2 | Places jobs on a 2D plot plan and groups jobs that share scaffold, isolation or access |
| Cut line by location | 31-f5 | Ranks scope against a budget target and shows above and below the line on the plant |
| Frozen baseline and change log | 31-n1 | Snapshots the list at freeze, logs each later add or delete with hours, reason and source group, and tracks scope growth |

### Out of release one

- Set-level what-if (31-f3), which waits for standardized Phase 3 estimates (31-d8).
- Remote estimating (31-f6), which waits for craft-level actual hours (31-n6).
- Any write to IMPACT Web other than raising a change request through its own workflow, and any change to IMPACT Web's code.
- 3D. The demo is 2D. The plot-plan layer is built so a 3D view can read it later.

The demo can show one "wave 2" screen that previews 31-f3 with fixed data, clearly labeled as a preview.

## 3. Architecture

### 3.1 Components

| Component | Role | Stack | Stands in for |
|---|---|---|---|
| IMPACT Web API | System of record for scope: turnaround events, work requests, estimates, RIPT scores, review decisions, freeze | FastAPI, SQLModel, PostgreSQL | IMPACT Web |
| IMPACT Web UI | Where planners and source groups raise and edit work requests, and the TA manager runs the challenge, DRB and freeze | React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Router and Query | IMPACT Web screens |
| CMMS / TLM module | Equipment master: tag, description, class, functional location, area, status | Module inside the IMPACT Web service with its own schema and API prefix | Maximo or JDE, plus TLM |
| Twin API | Plant graph, scope mirror, matching, envelopes, clusters, cut line, baseline, KPIs | FastAPI, Neo4j Python driver, pyDEXPI | The twin platform |
| Twin UI | Plot plan, P&ID viewer, graph panel, match review, cut line, baseline and KPIs | React, same front-end stack, SVG and d3-zoom for the plot plan, Neo4j NVL (`@neo4j-nvl/react`) for interactive graph drawing (pan, scroll/pinch zoom, zoom dock, double-click/tap node expansion), Relate WASM for the in-browser graph | The twin front end |
| Ingest jobs | DEXPI to Neo4j load, IMPACT Web and CMMS sync, browser graph export | Python, run by the twin service's scheduler or by CLI | Databricks jobs |
| AI matcher | Proposes tags for hard matches with a reason and cited evidence | Configurable external AI client (optional) | A client-approved LLM endpoint |

### 3.2 Why two services

The twin can only reach IMPACT Web through its public API, the same way it would reach a real export or integration. That keeps the code-freeze constraint and the write rule honest: there is no shared database and no back door. The one write the twin makes, raising a change request, goes through a single delegated endpoint that runs IMPACT Web's normal change request handler (section 5.8). Each mock sits behind a client interface in the twin (`ImpactWebClient`, `CmmsClient`), so a real connector can replace it without touching twin logic.

### 3.3 Deployment

- `compose.yml` runs Postgres, Neo4j, the IMPACT Web service and the twin service. Each service serves its built front end, following the template.
- Two front ends under two paths on one port, `/impactweb/` for IMPACT Web and `/twin/` for the twin, each with its own look, so the audience sees two separate systems. Locally they run on two ports as usual. One port on the VM is explained in [hosting.md](hosting.md) section 1.
- In local development, Neo4j Browser is available on `:7474` for architects who want to query the twin directly. On the hosted VM it is not exposed (see [hosting.md](hosting.md)).
- Development without Docker is also supported: a local Postgres 18, the Mailpit binary in place of the Compose mail catcher, a local Neo4j and `uv run` for each service. The [template spike](spikes/template-no-docker.md) ran the template's own CI this way, and the [SHACL spike](spikes/shacl-n10s.md) ran Neo4j 5.26 with n10s from the release tarball.
- Hosted team exercises run on one exe.dev VM. See [hosting.md](hosting.md).

## 4. Data model

### 4.1 IMPACT Web (Postgres)

Kept close to how a turnaround work list is managed, and deliberately limited where the real system is limited.

- `exercise`: id, name, mode (demo or planning), starting fixture, clock step. Every table below carries `exercise_id`. Demo mode ships one fixed default exercise (`EX-DEMO`) alongside facilitator-created exercises and self-service `EX-SANDBOX-*` sandboxes.
- `turnaround_event`: id, site, unit, name, planned start, duration days, freeze date, budget target.
- `work_request`: id (for example `WR-5A-0147`), event id, title, description (free text), equipment text (free text, no tag lookup), driver (inspection, reliability, regulatory, capital, operations), source group, RIPT score, estimate hours by craft, estimate cost, status (candidate, screened out, accepted, rejected, deferred, deleted), version (raised on every edit, used for optimistic locking), decision reason, submitted at, updated at.
- `review_decision`: request id, request version, stage (fit to frame, challenge, DRB), kind (recommendation or final), decision, reason, decided by, decided at. A decision goes stale when the request moves past its version.
- `freeze`: event id, frozen at, frozen by, list version.
- `freeze_item`: freeze id, request id, request version, and a copy of the request's fields at freeze. Written once, never changed.
- `change_request`: request id, base version, type (add, delete, change), schedule impact days, mandatory or discretionary, risk if not done, hours and cost delta, evidence, raised by, status (pending, approved, rejected), decided by, reason.
- `change_feed`: a sequence number for every committed change to a request, decision, freeze or change request. Writes to the feed take a per-exercise lock, so sequence order matches commit order and the twin never skips a gap. The twin syncs from this feed.
- `user` and auth from the template. The template only has a superuser flag, so the service adds `exercise_membership` (user, exercise, role) with the roles and permissions in [interactive-planning.md](interactive-planning.md) section 2. The twin's service account has its own read-only role.

The equipment field stays free text on purpose. It mirrors the IMPACT Web code freeze that the workshop described, which is the reason the twin needs a tag registry at all.

### 4.2 CMMS / TLM (Postgres, separate schema)

- `equipment`: tag (for example `E-5101A`), description, class (exchanger, vessel, column, heater, reactor, pump, compressor, air cooler, PSV, valve, instrument), functional location, area, parent tag, status.
- `functional_location`: code, description, parent.

### 4.3 Twin graph (Neo4j)

Plant, from DEXPI:

- `(:Equipment {tag, dexpi_id, class, description})`
- `(:Nozzle {id})`, `(:PipingSegment {line_number, spec, size})`, `(:Valve {tag, type, role})` where role is block, control, check or relief
- `(:Instrument {tag, type})`
- `(:PidSheet {number, title, svg_path})`, `(:OffPageConnector {number, sheet, ref_sheet, direction})`
- `(:Document {id, filename, title, doc_type, category, summary, stage})` loaded from `data/upstream/unit5a-v1/context/timeline-crosswalk.json` and `context/evidence-items.json`, with `data/scenario/documents/index.json` as the turnaround scenario metadata overlay
- `(:Area {code, name})`, `(:PlotPosition {x, y, elevation, footprint})`
- Relationships: `HAS_NOZZLE`, `CONNECTED_TO` (directed, following the DEXPI connectivity), `ON_SHEET` (from equipment, valves, relief valves, instruments, piping segments, and off-page connectors to `PidSheet`), `CONTINUES_ON_SHEET` (`OffPageConnector` -> target `PidSheet`), `CONNECTS_TO_SHEET` (`PidSheet` -> peer `PidSheet` via off-page connector), `SPANS_SHEET` (`IsolationEnvelope` -> `PidSheet`), `DOCUMENTS_ASSET` (`Document` -> `Asset`), `DOCUMENTS_SHEET` (`Document` -> `PidSheet`), `PROTECTS`, `MEASURES`, `SUCTION_VALVE`, `DISCHARGE_VALVE`, `LOCATED_IN`, `POSITIONED_AT`, `PART_OF`

Derived plant structure:

- `(:IsolationEnvelope {id, boundary_valve_count, blind_estimate})` with `CONTAINS` to equipment and `BOUNDED_BY` to block valves. Computed by walking `CONNECTED_TO` from each piece of equipment until every path ends at a block valve, a blind point or a boundary.

Scope and decisions:

- `(:ScopeItem {exercise_id, request_id, version, title, driver, ript, hours, cost, status})`, mirrored from IMPACT Web on each sync. Every scope and decision node carries `exercise_id`. The plant graph from DEXPI is shared by all exercises, read-only, and keyed on DEXPI ID
- `(:ScopeItem)-[:RESOLVES_TO {confidence, method, status, reviewed_by}]->(:Equipment)` where method is exact, rule, fuzzy or ai, and status is proposed, accepted or rejected
- `(:MatchProposal {model, question_version, probabilities, confidence, evidence})` for AI proposals, linked to the scope item and the candidate tags
- `(:Cluster {id, type, shared_hours, shared_cost})` where type is scaffold, isolation or access, with `INCLUDES` to scope items
- `(:Baseline {event, freeze_id, list_version, frozen_at, ready_for_use})` built from IMPACT Web's frozen copy, with `INCLUDES` to the frozen item versions
- `(:ChangeEvent {change_request_id, type, mandatory, at, hours_delta, reason, source_group})` for approved changes only, unique on change request ID, linked to the scope item and the baseline
- `(:CutLineRun {name, budget, ranking_rule, scope_version, saved_by, at, feasible, shortfall})` with `ABOVE` and `BELOW` to scope items. Twin-local. Saving one never changes a request

Reserved for later, with no features in release one:

- 4.1: `(:WorkPackage)-[:FOR]->(:ScopeItem)`, `(:Standard)`, `(:Material)`, `(:Redline)`
- 4.2: `(:Activity {start, end})-[:EXECUTES]->(:ScopeItem)`, `(:LogisticsObject {type, footprint, active_from, active_to})` for cranes, laydown, scaffold and tanks, `(:Permit)`

### 4.4 Plot plan layer

DEXPI describes process connectivity, not where equipment sits on the plot. A separate file, `data/scenario/plot-plan.json`, gives each major tag an area, x and y position, elevation and footprint. The twin loads it into `PlotPosition` nodes. Shared scaffold and access are computed from it: jobs on equipment within a set distance and at similar elevation in the same area are scaffold candidates.

## 5. Data flows

### 5.1 Plant load

1. `jobs/load_dexpi.py` reads each DEXPI XML sheet in `data/scenario/dexpi/` with pyDEXPI.
2. It exports the pyDEXPI graph (NetworkX) and writes nodes and relationships to Neo4j with `MERGE` on DEXPI IDs.
3. It renders each sheet to SVG with pyDEXPI and stores the file path on the `PidSheet` node.
4. It loads the plot-plan layer and computes isolation envelopes.

### 5.2 Scope sync

1. The twin scheduler calls `GET /api/v1/changes?exercise_id=…&after_seq=…` on IMPACT Web every 60 seconds, and on demand from "sync now". Only one sync runs per exercise at a time.
2. It upserts `ScopeItem` nodes keyed on exercise, request ID and version, and stores the last sequence number it applied in the same Neo4j transaction, so a crash mid-sync resumes cleanly. Replaying a sync changes nothing.
3. When the feed shows a freeze, the twin reads the frozen copy (`GET /api/v1/freezes/{id}/items`) and builds the baseline from it.
4. Approved change requests become `ChangeEvent` nodes, unique on change request ID. Pending and rejected ones are mirrored but don't count toward growth.
5. The sync never writes. Its token has a read-only role, and a test checks it. The only write the twin makes is the change request in section 5.8, which uses a separate delegate token that reaches one endpoint.

### 5.3 Matching

1. **Exact.** A tag pattern in the equipment text or description that matches a CMMS tag.
2. **Rules.** Known aliases and patterns, for example "feed/eff exch A" to `E-5101A`, or "charge pump south" to `P-5101B`, from a small alias table.
3. **Fuzzy.** rapidfuzz scoring against tag descriptions within the work request's area, if one is given.
4. **AI.** Anything left below the confidence threshold goes to the AI matcher (section 6). Code gathers the candidates and their DEXPI facts first, and code checks the AI's answer afterwards. The split, and how the demo shows it, is in [matching-showcase.md](matching-showcase.md).
5. **Review.** A tag is eligible as a candidate only if it is active, in Unit 5A (a unit prefix in the text counts) and passes the compatibility check (work type against equipment class). An ineligible tag gets a `Finding` in the trace and is left out of the candidates. Code accepts a match on its own only when the text yields exactly one eligible tag and, for an alias, the rule scores above the auto-accept threshold. The trace says so. Eligible tags that miss this stay candidates. Every other match, and every AI proposal however confident, lands in the review queue. A planner accepts, rejects or picks another tag. The decision is stored on `RESOLVES_TO`.
6. **Match rate.** The share of active scope items with an accepted match, reported per site, per area and per source group. The gate threshold (default 95 percent) is a setting.

### 5.4 Mapping trace

Every work request keeps a full record of how it got to its equipment, so anyone can see exactly how an IMPACT Web entry maps to the twin:

1. The raw equipment text and description as they stand in IMPACT Web, with the IMPACT Web request ID and last-updated time.
2. The normalized text, for example `510-E-5101 B` to `E-5101B`.
3. Each method that ran (exact, rules, fuzzy, AI), what it found and its score.
4. The candidate tags it considered, with class, area and DEXPI neighbours.
5. For AI proposals, the model version, question version, the probability for each candidate and the evidence fact it picked.
6. The reviewer's decision, who made it and when.
7. The result: the equipment node in the twin, its P&ID sheet, its plot position and its isolation envelope.

The trace is stored on the `RESOLVES_TO` relationship and its `MatchProposal`, so it can be queried in Cypher as well as viewed. In IMPACT Web, each request shows a "view in twin" link. It is only a link out to the twin, not a field the twin writes.

### 5.5 Clusters and the cut line

Clusters and duplicate pairs are computed dynamically from plant geometry, DEXPI envelopes, and live active scope items rather than read from `clusters-and-duplicates.json` at runtime ([D19](decisions.md); `clusters-and-duplicates.json` stays only as a reference key for expected equipment tag groups and planted benchmark duplicate pairs, and its historical hardcoded `CL-SCAF-01..07` IDs and scaffold hours are non-normative). Cluster IDs are keyed on physical location so stored planner validations never shift when jobs are added or matches are resolved, and shared setup hours are computed strictly from physical plant properties so they never drift within an exercise:

- **Isolation clusters (`ENV-510-xx`).** Scope items whose resolved or proposed equipment sits in the same DEXPI isolation envelope (`isolation-envelopes.json`). Shared blinding hours equal `blind_estimate * 36 h` at pipefitter rate (`$225/h`), counted once.
- **Scaffold clusters (`CL-SCAF-{area}-{first_tag}`).** Connected components on the 2D plot plan (`plot-plan.json`, `<= 14.0 m` center-to-center and `<= 3.0 m` elevation difference in the same area) across tags with `>= 1` active scaffolder job each, requiring `>= 2` total scaffolder jobs and `>= 1,000 h` total scaffolder demand across the component (so one job on each of two adjacent assets bundles). Shared erection/dismantle hours equal `round_to_10(sum(class_base + 4 * footprint_m2 + 40 * elevation_m))` at scaffolder rate (`$195/h`), with physical class bases (`reactor: 600`, `column: 420`, `heater: 410`, `air_cooler: 290`, `exchanger: 290`, `vessel: 170`, default `250`).
- **Access clusters (`CL-ACC-{area}`).** Heavy-lift equipment classes (`reactor`, `exchanger`, `compressor`, `turbine`) with active crane/rigging jobs grouped coarsely as one crane bay per area (`>= 2` tags, `>= 1,500 h` crane demand; separate areas such as the exchanger bay and reactor structure do not share a crane cluster in this demo). Shared setup hours equal `300 h` crane-pad mobilization plus per-unit class rigging (`reactor: 540`, `exchanger: 264`, `compressor: 160`, `turbine: 160`, default `200`) at crane/rigging rate (`$275/h`).
- **Cut-line ranking preview.** Scope is ranked by RIPT score, mandatory drivers first, then by direct cost or hours per risk point using clustered (not summed) shared costs. IMPACT Web keeps each work request's lump-sum estimate unchanged; the Twin states its cluster-level pro-rata allocation rule explicitly and labels interactive include/exclude toggles as a ranking and shared-setup preview rather than an individual-job Norms re-estimate (`31-f3`). The plot plan colours above and below the line.

### 5.6 Freeze and change simulation

- Freeze happens in IMPACT Web. The TA manager freezes the list, IMPACT Web writes the frozen copy, and the next sync builds the twin baseline from it. The race rules are in [interactive-planning.md](interactive-planning.md) section 3.4.
- The twin marks the baseline ready for 3.1 use only when the match rate on frozen items passes the gate. This is separate from the freeze itself.
- A simulation job (`jobs/simulate_late_scope.py`) raises a scripted set of change requests in IMPACT Web through its API, and approves or rejects them as the TA manager would, spread over the months after freeze. The twin picks them up through the normal sync. Scope growth in man-hours rises on the KPI panel as approved changes land.

### 5.7 Browser graph export

- `GET /api/v1/graph/export.cypher?event_id=…` on the twin returns a Cypher script for the plant graph and the event's scope.
- The twin UI loads Relate WASM in a module worker, creates an in-memory store and runs the script.
- The graph panel then runs Cypher locally. Example: click `WR-5A-0147` and the page runs a fixed query that returns the work request, its resolved equipment, the connected piping and block valves, the isolation envelope and the other scope items inside it. The panel shows the query text next to the drawing.
- Relate's read-only mode starts empty and refuses every write, so the browser copy can't be seeded and then switched to read-only. Instead the store stays private to the worker. The worker seeds once, from the twin's own export endpoint, and after that runs the panel's named queries with string parameters plus server-validated read-only ad-hoc Cypher (`doAdhocReadonly` via `adhoc_readonly`), refusing any unvalidated or mutating Cypher text. Neo4j stays the master. The worker has no connection to it ([spike](spikes/relate-wasm.md)).
- After seeding, the worker should run each named query once to warm it up. The first run of a query took about 110 ms in the spike, and later runs about 25 ms.

### 5.8 Raising a change request from the twin (demo only)

The scope tool's code is frozen, but its workflow isn't. After freeze, a planner looking at a job in the twin can click "raise change request", and the request lands in IMPACT Web's normal change request step. This is part of the demo mock. It isn't a proposed change to the real, code-frozen scope tool. The story assumes the real tool's existing API lets an integration raise a request on behalf of a named user; whether it does is a question to confirm, not something the demo proves.

How the mock identifies and limits the caller:

1. **A separate delegate credential.** The twin holds a second machine token, `TWIN_RAISE_TOKEN`, for its IMPACT Web service account, apart from the read-only sync token. IMPACT Web accepts it on one endpoint only, `POST /api/v1/twin/change-requests`, and refuses it with a 403 everywhere else. The read-only token can't call that endpoint. Planners' own form keeps using `POST /api/v1/change-requests` with their own session.
2. **Provenance comes from the credential, not the body.** IMPACT Web sets `raised_via = twin` because the delegate token was used, and `raised_via = iw` for every call through the planner's own session. A `raised_via` field in a request body is refused with a 422.
3. **The user comes from the twin's verified identity.** The body names the exercise, the request, the delta, the reason and `on_behalf_of`, the IMPACT Web user ID of the person signed in to the twin. The twin fills that from its own session: the edge-verified `X-ExeDev-Email` in `AUTH_MODE=exe` (hosting.md section 3), or the JWT user in `AUTH_MODE=local`, looked up through the membership API. It never takes it from the browser.
4. **The source checks everything again.** IMPACT Web checks, at the time of the call, that the named user is a member of that exercise with the planner role (the delegated raise is for planners only; the roles that may raise change requests in IMPACT Web itself are unchanged), that the exercise is frozen, that the change request is new, that the target hours are not negative, and that the exercise's `twin_write_through` switch is on. Any failure is a 403 or 422, and nothing is stored. So the twin can't do anything that user couldn't do in IMPACT Web.
5. **What gets stored.** A pending change request stamped against the request's current version, with `raised_by` set to the named user and `raised_via = twin`. The audit trail reads "raised from the twin by J. Planner" and logs the delegate token's ID. IMPACT Web's normal change request handler writes it, so its pending row goes on `change_feed` like any other (section 4.1). The twin never writes the feed directly. A pending request adds no change event and no growth.
6. **Estimates on manual changes.** The form and both APIs require explicit `hours_delta`, `cost_delta_usd` and `schedule_impact_days`. Use whole hours and dollars. New work needs positive hours and nonnegative cost and days. A change or deletion can have signed deltas. Zero days means the planner estimated no schedule impact. Only the original EX-DEMO C-5101 example offers the N3 estimate, and only while a confirmed tray inspection still uses the envelope in the example. The scheduler must verify overlap.
7. **The trust assumption.** The twin is trusted to name the signed-in user truthfully, in the same way the edge is trusted with the identity headers. If the twin were compromised it could raise pending requests in a planner's name, which the DRB still has to approve, and every one is marked as from the twin. It still couldn't approve, edit, withdraw, freeze or modify the frozen copy, because the delegate token only reaches the one endpoint.

The rest of the flow:

- The reason field is prefilled with the twin's evidence and the matched tag, for example "add nozzle N3 on C-5101; the column is already open for tray work, so entry, scaffold and isolation ENV-510-06 are shared". The planner can edit it before sending. The tag appears only as text in the reason. The normalized tag link stays in the twin, and IMPACT Web's equipment field is still free text.
- The DRB approves or rejects it in IMPACT Web. The next sync picks up the decision, and an approved request counts toward growth like any other.
- Each exercise has a `twin_write_through` switch, on by default in both demo and planning modes ([D9](decisions.md)), and toggleable off at any time by the facilitator or TA manager to demonstrate strict Release One read-only isolation. When it is off, IMPACT Web refuses delegated raises with a 403, and the twin only flags the issue and shows the prefilled text for the planner to enter in IMPACT Web. The planner's own form works whatever the switch says. Turning the switch off blocks new raises only. Requests already raised from the twin stay pending, approved or rejected as they were.

The Quint spec checks this as the `WorkflowOnly` and `ReadOnlyMode` rules ([verification.md](verification.md)). In the model the switch is fixed for a whole trace, so `ReadOnlyMode` covers exercises that start with write-through off. Toggling it part way through, as walkthrough step 7 does, is covered by the contract tests in section 9, not by the model. Where real write-back stops is still an open question from the workshop, which leaned towards starting conservative. This section is for the demo and doesn't change the proposal.

## 6. AI matcher

- **Model.** A dedicated decision model uses the private `DECISION_ENV_FILE`, `DECISION_ENDPOINT` and `DECISION_KEY_HEADER` settings (`DECISION_KEY_FIELD` defaults to `DECISION_API_KEY`) or the legacy endpoint (`DECIDER_URL`, `DECIDER_MODEL`). A decision model returns a probability for each option in a fixed list instead of writing free text, so it cannot invent a tag outside code's candidate list. The phase 0 spike measured about 0.3 seconds median per call ([spike](spikes/decider-matcher.md)).
- **Input.** The work request text, the area if known, and up to 12 candidate tags from the fuzzy step, each with its class, description, area and DEXPI neighbours (for example "downstream of R-5101, upstream of A-5101").
- **Output.** Two choice answers per request. `tag` is one of the candidates or none, with a probability for each and a confidence. `evidence` is the ID of the fact that best identifies the equipment. "None" is an abstention and creates no proposal. For a picked tag, code checks that the response is well formed (choices from the options sent, probabilities summing to 1), that the evidence fact belongs to the picked tag, and the compatibility rule. A pick that fails any check counts as "no proposal". The decision model writes no reason, so the review queue shows the candidate probabilities and the text of the evidence fact.
- **Reason writer.** After the checker passes a pick, a separate explanation model (`REASON_MODEL`) writes one sentence explaining it from the picked tag's facts. It runs in the background, sees only the pick and its facts, and can't change the outcome. Code drops a reason that names any tag other than the pick. The queue labels it as an AI summary of the selected facts. Each reason is stored against the exact proposal ID and version it explains, so a late reason for a superseded proposal is discarded. With no reason, the queue still shows probabilities and evidence.
- **Guardrails.** The model can only choose from the candidate list. It never creates tags. Every proposal goes to the review queue, however confident. Question wording is versioned, and each proposal records the question version and latency. The trace says `unreported` when the endpoint omits the served version.
- **Offline mode.** The workshop can replay labeled recordings without a network connection. With rules only, more items go to review.

## 7. Front ends

### 7.1 IMPACT Web UI

Built to look like an enterprise system of record, plain and dense, so it reads as a different product from the twin.

- Turnaround event list and event dashboard: counts by status, hours, cost against target, freeze status.
- Work request list with filters, and a detail and edit form. The equipment field is free text.
- Review screens for fit to frame, challenge and DRB decisions.
- Freeze action for the TA manager role, and the change request process after freeze.
- A banner showing that the twin reads this system and can only raise change requests through it, with the exercise's write-through switch shown as on or off.

### 7.2 Twin UI

- **Plot plan.** Unit 5A in 2D, with areas, equipment footprints and job markers. Layers for match status, clusters, cut line and changes after freeze.
- **P&ID viewer.** DEXPI sheets as SVG, with the selected job's equipment and envelope boundary valves highlighted.
- **Graph panel.** Relate in the browser, Neo4j NVL interactive graph drawing (pan, scroll/pinch zoom, zoom controls, double-click/tap 1-hop neighbor expansion), and the Cypher text.
- **Mapping trace.** Pick any IMPACT Web request and see each step from raw text to equipment (section 5.4). The plot plan, P&ID and graph panel highlight the result together. A side-by-side mode shows the IMPACT Web record on the left and the twin equipment on the right.
- **Match review.** The queue with method, confidence, candidate probabilities, the evidence fact and the AI summary when available, plus accept, reject and pick-another actions. Match rate by area and source group.
- **Matching lab.** Steps through one request showing what code did and what the AI did, in different colours, and compares code only, code then AI, and AI on everything against the answer key. See [matching-showcase.md](matching-showcase.md).
- **Clusters and cut line.** Cluster list with shared hours and cost counted once, the budget slider and the above and below totals.
- **Baseline and KPIs.** Scope growth after freeze in man-hours, tag match rate per site, and hours bundled or removed at the challenge. A value panel uses the brief's default assumptions, labeled unvalidated.

## 8. Extending to 4.1 and 4.2

- **4.1.** Work packages attach to `ScopeItem` and `Equipment`. Alpacka-style drafting would read twin context through a twin API, which keeps the Alpacka boundary decision open. A `jobs/` loader would add standards, materials and redlines.
- **4.2.** Activities from a P6-like schedule attach to `ScopeItem` with time windows. Logistics objects (cranes, laydown, scaffold) are the one place the twin is the system of record, as the brief proposes (42-p5). The plot-plan layer already holds the positions a 4D view needs.
- **The shared base** is the tag registry, the frozen and tagged list, and the isolation envelopes. 3.1 builds them, and 4.1 and 4.2 consume them, which matches the build order on the proposal's dependency slide.

## 9. Testing and verification

See [verification.md](verification.md) for the full plan: schemas, SHACL engineering rules, property tests and a Quint model of the workflow. The tests below sit alongside it.

- **Backend.** Pytest for both services, with a Neo4j test container or local instance for the twin.
- **Contract tests.** Twin to IMPACT Web, for section 5.8. The sync token gets a 403 on every write, including the delegated raise. The delegate token gets a 403 on every endpoint but `POST /api/v1/twin/change-requests`. A delegated raise is stored as pending, with `raised_via = twin`, the named user as `raised_by` and the current version as its base, and its pending row appears on the feed with no change event or growth. A body that sets `raised_via` gets a 422. A delegated raise gets a 403 before freeze, for a user who isn't a member or doesn't have the planner role in that exercise (including a TA manager or source lead who could raise one in IMPACT Web), and with the switch off, and a 422 for a negative target. The same planner raising the same request through their own session succeeds with the switch off and is marked `raised_via = iw`. Turning the switch off part way through blocks the next delegated raise and leaves earlier twin-raised requests unchanged, and the DRB can still approve them.
- **Scenario tests.** The seeded Unit 5A data produces the expected match rate before and after review, the expected clusters, and the expected scope growth after the simulation runs.
- **Front end.** Playwright end-to-end tests that follow the demo script.
- **CI.** GitHub Actions on each push.

## 10. Build phases

Each phase ends with a check-in before the next starts. Within each phase, the checks are written before the code, and each PR gets a review from a different model before merge ([CONTRIBUTING.md](../CONTRIBUTING.md)).

| Phase | Work | Exit check |
|---|---|---|
| 0. Spikes | Build and render one DEXPI sheet with pyDEXPI (done, see [spike](spikes/dexpi-sheet.md)). Seed Relate WASM from a Cypher script and run a traversal in a browser page (done, see [spike](spikes/relate-wasm.md)). Call a decision model through the Decisions API (done, see [spike](spikes/decider-matcher.md)). Run the template without Docker (done, see [spike](spikes/template-no-docker.md)). Run SHACL through n10s on a small graph (done, see [spike](spikes/shacl-n10s.md)). Model-check a first Quint spec of freeze and sync (done, see [spike](spikes/quint-worklist.md)). Optional: prove one cost rule in Bend 2 (done, see [spike](spikes/bend-cost.md)) | Each spike works or has a named fallback |
| 1. Scenario data | Generate the Unit 5A DEXPI sheets, plot plan, equipment master and work list from the scenario spec, with schema and SHACL checks on every write | All engineering rules pass, the counts match the spec, and Hamid signs off the scenario |
| 2. IMPACT Web | Service and UI, including review and freeze, plus the `raised_via` field and the per-exercise `twin_write_through` switch on change requests | Source groups and planners raise requests, the TA manager runs the challenge and DRB and freezes the list, and changes after freeze go through change requests. Permission and freeze-race tests pass |
| 3. Twin plant graph | DEXPI load, plot plan, isolation envelopes | Envelopes match the scenario spec |
| 4. Sync and matching | Sync, matching pipeline, AI matcher, review queue, match rate, mapping trace | Match rate before and after review matches the spec. Every request has a complete trace. The Quint workflow spec passes. Its sync and matching traces replay cleanly against the APIs. Baseline and change traces replay in phase 6. Planning-mode parts are checked as a model only until phase 8 |
| 5. Twin UI | Plot plan, P&ID viewer, graph panel, clusters, cut line | The demo script runs to the end of the cut-line step |
| 6. Baseline and KPIs | Freeze baseline, late-scope simulation, KPIs, value panel, "raise change request" from the twin (section 5.8) | Scope growth after freeze matches the spec. A change request raised from the twin is approved in IMPACT Web and shows up as growth after the next sync. The write-through contract tests pass. The Quint baseline and change traces replay cleanly |
| 7. Hardening | Compose, CI, Playwright, demo script, README | A fresh clone runs the demo with one command |
| 8. Planning mode | Exercises, roles per exercise, exercise clock, facilitator console, injects, reset, debrief ([interactive-planning.md](interactive-planning.md)) | All checks in section 5 of that document pass, the Quint planning traces replay cleanly, and the demo-mode suite still passes |

## 11. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| pyDEXPI cannot render a sheet built in code to SVG, because it lacks drawing data | No P&ID view | Write drawing positions into the generated sheets, or render our own SVG from DEXPI topology |
| Relate WASM limits, such as no multi-statement transactions and no loading a saved file in the browser | Seeding is slower or larger | Seed from a script in batches. The graph is small (a few thousand nodes) |
| An LLM proposes a plausible but wrong tag | Loss of trust | Candidate-only choices, every proposal reviewed, evidence shown |
| The demo looks too clean | Planners don't believe it | Plant the problems the workshop named, at realistic rates (see the scenario spec) |
| Scope creep into 4.1 or 4.2 | Release one slips | Schema slots only, no features |
