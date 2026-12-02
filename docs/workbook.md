# Day-in-the-Life Interactive Workbook: Unit 5A 3.1 Frozen Work List

Keep this workbook open beside **IMPACT Web** (`/impactweb/`) and the **Unit 5A Digital Twin** (`/twin/`). Across eight hands-on labs, you will switch turnaround roles, create and edit live data, see the difference between deterministic parsing, the Decision model (`Decider`), and the Explanation model (`Inkling`), and watch how every step closes a Workshop 3.1 gap.

Need a screen-by-screen reference first? Open the [System Walkthrough Guide](walkthrough.md) (`/walkthrough.html`).

---

## Quick Start: Switching Roles from the App Header

You can play every turnaround role from a single browser session:
- In the top bar of **IMPACT Web** or **Digital Twin**, open the role menu (**Active persona** or **Acting as role** for TAR Lead / Admin accounts).
- Pick the role listed at the top of each lab (`R. Fixed-Equip`, `S. Rotating`, `J. Planner`, `P. Review-Board`, `M. Turnaround`, `D. Operations`, `A. Facilitator`, or `Admin (All actions)`).
- Every button, permission rule, and audit log entry updates immediately.

---

## Unit 5A World-Model Context Card (Prime Any AI Agent Once)

Before using any Lab prompt below, paste this context card once into any **AI agent** so every work request, bundle note, change request, or rehearsal inject it writes stays physically realistic for synthetic Pearland Refinery A `Unit 5A` (`TAR-5A-2028`) and passes the synthetic-data filter cleanly:

```text
You are generating synthetic turnaround planning inputs for Pearland Petroleum Corporation Refinery A, Unit 5A Diesel Hydrotreater (event TAR-5A-2028, 28-day planned outage).

STRICT RULES:
1. Synthetic names only: never use any real oil company, consultancy, real refinery city, or real person name.
2. Use ONLY valid Unit 5A 510-series equipment tags, areas, and envelopes listed below.
3. Keep all pressures, temperatures, and failure modes physically consistent with a diesel hydrotreater.

UNIT 5A PROCESS BASIS:
- Feed: 42,000 BPSD current (60,000 BPSD nameplate), 85% SR diesel / 15% LCO, 1.35 wt% sulfur, API 33.8.
- Catalyst aging (WM-3): R-5101 guard reactor (332 -> 346 C) and R-5102 main reactor (346 -> 374 C); current WABT 382.1 C vs 385.0 C EOR limit (critical path).
- Charge pumps P-5101A/B: 4.5 barg suction -> 98.5 barg discharge (956 kW).
- Feed/effluent exchangers E-5101A/B/C (13.36 MW each; tube 62->278 C, shell 374->168.5 C; fouling on E-5101B).
- Recycle compressor K-5101 (turbine KT-5101): 74 -> 96 barg, 85 mol% H2, 903 kW. Makeup K-5102A/B.
- Product stripper C-5101 (reboiler E-5103, overhead drum D-5105, pumps P-5102A/B, P-5103A/B).
- Separators: HP D-5102, LP D-5103, Recycle KO D-5104, Amine absorber C-5102, Effluent air cooler A-5101, Charge heater H-5101.
- Piping example: 510-P-0412 (10-inch reactor effluent line near E-5101C).
- Valves & PSVs: HV-5101..HV-5206, XV-5201..XV-5256, PSV-5101..PSV-5130.
- Areas: 510-A (Feed), 510-B (Reactors), 510-C (Exchangers/Heater), 510-D (Compression), 510-E (Separation), 510-F (Stripper), 510-G (Utilities/Flare).
- Isolation Envelopes: ENV-510-01 (Feed), ENV-510-02 (HP reaction loop), ENV-510-03 (Recycle gas), ENV-510-04 (Makeup gas), ENV-510-05 (LP separation), ENV-510-06 (Stripper).
- RIPT risk score range: integer 8 to 25 (20+ = high risk/mandatory integrity; 12-19 = medium reliability; 8-11 = discretionary).
```

---

## Lab 1: Deterministic Intake & Guardrails

- **Role to switch to:** Discipline Engineer (`R. Fixed-Equip` or `S. Rotating`)
- **Goal:** Create a new Unit `5A` work request whose free-text equipment reference resolves **deterministically** (zero AI calls), test the synthetic-data filter, and verify the deterministic stage in the Digital Twin.

### Steps
1. Open **IMPACT Web** (`/impactweb/`) and switch role to `R. Fixed-Equip` (or `Admin (All actions)`).
2. Click **+ New work request**.
3. First test the synthetic-data guardrail: type any real major oil-and-gas company name into **Scope description** and click **Create work request**. Confirm IMPACT Web blocks the submission with a synthetic-data filter error.
4. Replace the fields using **Sample 1A** below (or generate a fresh one with **Prompt 1A**), then click **Create work request**.
5. Open the **Digital Twin** (`/twin/`), click **Sync now**, open **Trace**, and search for your new work request ID (`WR-5A-0201+`).
6. Inspect the resolution stages: confirm it matched cleanly in the **deterministic** stage (normalized prefix/spacing or exact tag) without calling any AI model.

#### Prompt 1A (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, create ONE new candidate work request for IMPACT Web designed to resolve DETERMINISTICALLY (zero AI calls).
Use a clean tag or simple formatting/prefix variant (such as "510-HV-5103" or "e 5101 b" or "P-5101B") in Equipment text.
Return exact values for these IMPACT Web form fields:
- Title
- Equipment text (free text)
- Scope description (include Unit 5A operating conditions and craft basis)
- Category
- Driver
- Source group
- Area (510-A to 510-G)
- RIPT score (8 to 25)
- Downtime test (Requires TAR shutdown downtime OR Can execute online)
- Boilermaker hours
- Pipefitter hours
```

#### Sample 1A (Ready to paste directly)
```text
Title: E-5101B channel cover gasket face ultrasonic inspection and re-torque
Equipment text: 510-E-5101B
Scope description: During ENV-510-02 HP reaction loop outage (shell side 305.5 C to 237.0 C), inspect E-5101B channel cover gasket seating surface for fouling erosion and replace spiral-wound gasket per API 510 plan.
Category: Exchanger bundle work
Driver: Reliability
Source group: Fixed Equipment
Area: 510-C
RIPT score: 17
Downtime test: Requires TAR shutdown downtime
Boilermaker hours: 48
Pipefitter hours: 24
```

- **What just happened:** IMPACT Web preserved your raw `510-E-5101B` free text while the Twin's Tier 1 deterministic code stripped the `510-` unit prefix and resolved `E-5101B` instantly with zero AI calls.
- **Workshop gap closed:** Solves `31-f1` and `31-f2` (clean discipline intake with instant, auditable tag normalization and fail-closed data safety).

---

## Lab 2: Ambiguous Free Text, Decision Model & Explanation Model

- **Role to switch to:** Discipline Planner (`J. Planner`)
- **Goal:** Enter a messy, tag-less field description (or wrong-unit trap) to watch the **Decision model (`Decider`)** score real Unit `5A` candidates and the **Explanation model (`Inkling`)** narrate the rationale, then confirm the match in `Review`.

### Steps
1. In **IMPACT Web**, click **+ New work request** and paste **Sample 1B** (or generate a fresh messy description with **Prompt 1B**). Notice there is no exact `E-5101B` tag in the `Equipment text` field.
2. In the **Digital Twin**, click **Sync now**.
3. Open **Trace** and select your new request (and also inspect pre-seeded `WR-5A-0147` whose text is `feed eff exchanger middle shell`).
4. Observe the three tiers in action:
   - Tier 1 deterministic rules report no exact tag match.
   - Tier 2 **Decision model (`Decider`)** evaluates only real Unit `5A` graph candidates and proposes the top match with confidence scores.
   - Tier 3 **Explanation model (`Inkling`)** writes the plain-English summary of why the evidence points to that equipment (without choosing the tag itself).
5. Open **Matching lab** to compare `Code only` vs `Code then AI` vs `AI on everything`, and see how wrong-unit traps (`E-4101B`, `K-201`, `P-5301A`) are caught rather than auto-matched.
6. Open **Review**, confirm or override the proposed match, and watch the readiness bar cross the **`95%` gate**.

#### Prompt 1B (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, create ONE new candidate work request for IMPACT Web whose Equipment text is messy, tag-less field shorthand (for example, describing the middle feed-effluent exchanger, the recycle gas compressor turbine, or the product stripper overhead drum WITHOUT writing the official 510-series tag) so deterministic rules cannot auto-match it and the bounded Decision model (Decider) plus human Review are required.
Return exact values for: Title, Equipment text (free text), Scope description, Category, Driver, Source group, Area, RIPT score (8-25), Downtime test, Boilermaker hours, Pipefitter hours.
```

#### Sample 1B (Ready to paste directly)
```text
Title: Recycle gas machine dry gas seal vent line check and coupling alignment
Equipment text: main recycle gas compressor east skid seal housing
Scope description: Inspect primary dry gas seal vent piping and verify laser shaft alignment between recycle gas compressor and steam driver during ENV-510-03 outage (74 to 96 barg H2 service).
Category: Rotating equipment overhaul
Driver: Reliability
Source group: Rotating
Area: 510-D
RIPT score: 19
Downtime test: Requires TAR shutdown downtime
Boilermaker hours: 16
Pipefitter hours: 64
```

- **What just happened:** Deterministic rules stepped aside because no tag was present, `Decider` narrowed the choice strictly to real Unit `5A` rotating candidates (`K-5101` / `KT-5101`), `Inkling` explained the match facts in plain English, and your confirmation in `Review` locked the mapping with an audit trail.
- **Workshop gap closed:** Solves `31-f2` (eliminates spreadsheet tag-cleanup bottlenecks while preventing AI tag hallucinations).

---

## Lab 3: Spatial Map, Linked P&IDs & Supporting Evidence

- **Role to switch to:** Discipline Planner (`J. Planner`)
- **Goal:** Trace one congested asset (`E-5101B`) across the 2D layout, P&ID isolation boundaries, supporting documents, and plant graph.

### Guided Click Checklist
1. Open Twin **Plot plan** (`Match status` layer) and click **`E-5101B`** in Area `510-C`.
2. In the right-hand asset panel, inspect all active work requests mapped to `E-5101B` and note the 2D layout boundary (supports proximity review, not 3D vertical/crane/bundle-pull clearance checks).
3. Click the jump link to **`510-PID-002`** (P&ID view): verify `E-5101B` highlights in cyan and the **`ENV-510-02`** HP reaction loop boundary valves highlight in amber.
4. Click **Documents** in the top bar and open `report-e5101-exchanger-fouling-ep.pdf` and `unit-5a-master-blinds-list.csv` to cross-check the fouling evidence and blind tags.
5. Switch to **Graph** (`Equipment neighborhood` for `E-5101B`) to see all connected nozzles, isolation valves, and work requests in one view.

- **What just happened:** You navigated from a 2D footprint to exact P&ID isolation valves, engineering PDFs, blinds list, and graph topology in four clicks instead of digging through shared folders.
- **Workshop gap closed:** Solves `31-d1` through `31-d7` (unified spatial, drawing, and document context).

---

## Lab 4: Bundling, Duplicates & What-If Cut Line

- **Role to switch to:** Discipline Planner (`J. Planner`) -> DRB Member (`P. Review-Board`)
- **Goal:** Resolve a cross-discipline duplicate, validate a shared-setup cluster with planner rationale, and test dynamic budget and man-hour cut lines.

### Steps
1. Open Twin **Clusters & cut line** and select the **Duplicate pairs (9)** tab. Inspect **`DUP-01`** to see overlapping scope on the same equipment.
2. Switch to **Shared-setup clusters (16)** (`6` isolation, `7` scaffold, `3` access). Pick a pending cluster near `E-5101B` or `ENV-510-02`.
3. Paste **Sample 2** (or generate a custom rationale with **Prompt 2**) into the planner validation note and click **Confirm** (or **Reject** to simulate a safety clash). Watch `confirmed_shared_hours_saved` update in **Baseline & KPIs**.
4. Open the **Cut line** tab. Remember the rule: **Above the line = IN scope**, **Below the line = OUT (deferred)**, ranked mandatory floor -> highest RIPT -> efficiency tie-breaker, with shared setup counted once per active cluster.
5. Slide the budget target from **`$10M`** (Infeasible) -> **`$16M`** (Feasible) -> **`$20M`** -> **`$22M`**, then toggle to **Man-hours** mode (`55,000 h`) to see craft bottlenecks.
6. Force-exclude **`WR-5A-0001`** (`R-5101` guard reactor catalyst change-out) to watch live **critical-path** and **mandatory override** warnings fire. Restore it, click **Save DRB option**, and click **View on Plot plan** to color the 2D layout by cut-line status.

#### Prompt 2 (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, write ONE concise planner bundle-validation note (2 to 3 sentences) explaining either:
(a) Why two nearby Unit 5A jobs inside ENV-510-02 (for example E-5101B and adjacent piping/valves) CAN safely share one scaffold and blinding isolation setup, OR
(b) Why they CANNOT share a setup (for example hot work next to an open hydrocarbon line break or crane laydown conflict).
Keep it operational, realistic, and strictly synthetic.
```

#### Sample 2 (Ready to paste directly)
```text
Confirmed shared isolation and scaffold bundle for E-5101B work under ENV-510-02: both jobs require the same HP reaction loop depressurization, N2 purge, and channel-head deck access with no conflicting hot-work permits. Field crane and bundle-pull clearances remain subject to Phase 4 walkdown.
```

- **What just happened:** Confirmed shared-setup savings flowed directly into cut-line math and KPIs, while forcing out a critical-path reactor job immediately triggered governance warnings.
- **Workshop gap closed:** Solves `31-f4` (duplicates and shared setups) and previews `31-f3` / `31-d8` (set-level DRB what-if modeling).

---

## Lab 5: DRB Challenge, Cold Eyes Gates & Freeze

- **Role to switch to:** DRB Member (`P. Review-Board`) -> TAR Manager (`M. Turnaround`)
- **Goal:** Experience stale-decision protection, verify Cold Eyes readiness, and lock the frozen work list (`FRZ-EX-DEMO-V1`).

### Steps
1. In **IMPACT Web**, switch role to `P. Review-Board`, open **Review queue**, pick a candidate item, and record a DRB recommendation (**Recommend accept**).
2. Switch role to `M. Turnaround` and record final **Accept** on that item.
3. Open that same work request's edit drawer, adjust its scope description or craft hours slightly, and click **Save**. Confirm it immediately flips to **`Needs re-review`** so stale approvals cannot hide edits. Re-approve it as `M. Turnaround`.
4. Open Twin **Baseline & KPIs** and review the **Cold Eyes 5-gate readiness checklist** (match readiness `>= 95%`, duplicates, mandatory/lookback items, T-18 IFC `3/4`, DRB sign-off).
5. Return to **IMPACT Web** **Review queue**, complete DRB sign-off (or use **Simulate DRB review**), and click **Freeze work list** (`FRZ-EX-DEMO-V1`). Confirm pre-freeze edit buttons lock immediately.

- **What just happened:** IMPACT Web locked an immutable frozen baseline snapshot with version-tracked stale-decision guards and full Cold Eyes traceability.
- **Workshop gap closed:** Solves `31-f5` (disciplined DRB challenge and immutable scope freeze).

---

## Lab 6: Post-Freeze Late Scope & Write-Through

- **Role to switch to:** Operations (`D. Operations`) -> TAR Manager (`M. Turnaround`)
- **Goal:** Raise a realistic post-freeze Change Request from the Twin with a **One-In, One-Out** discretionary offset, approve it in IMPACT Web, and verify the read-only default when write-through is OFF.

### Steps
1. In **IMPACT Web** -> **TAR Controls** (as `Admin (All actions)` or `M. Turnaround`), toggle **`Twin write-through`** to **ON**.
2. Open Twin **Plot plan** (or **Baseline & KPIs**), select **`C-5101`** (Product Stripper, `ENV-510-06`), and click **Raise change request**.
3. Notice the modal automatically displays shared-setup hours already open on `C-5101` plus **One-In, One-Out** discretionary offset candidates to stay hours-neutral.
4. Enter **Sample 3** (or generate a fresh post-freeze discovery with **Prompt 3**), select an offset candidate, and submit. Confirm it returns a pending `CR-5A-*` ID (`raised_via = twin`).
5. Switch to **IMPACT Web** -> **Change requests** as `M. Turnaround`, approve the pending `CR-5A-*`, then click **Sync now** in the Twin. Watch the **AP-Networks scope-growth bar** (`<= 7%` vs `~19%`) and Unit `5A` LPO (`$1,979,059/day`) context update in **Baseline & KPIs**.
6. Finally, toggle **`Twin write-through`** back to **OFF** and reopen **Raise change request** in the Twin to confirm IMPACT Web refuses delegated raises in read-only mode and offers a copyable text block instead.

#### Prompt 3 (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, create ONE realistic post-freeze Change Request discovered after work-list freeze on C-5101 (ENV-510-06 Stripper) or K-5101 (ENV-510-03 Recycle gas).
Include:
- Title
- Equipment text
- Hours delta (integer, e.g. 90 to 240)
- Cost delta USD (consistent with ~$235/hr blended rate)
- Mandatory (true or false)
- Schedule impact days (e.g. 0.5 or 1.0)
- Risk if not done (concrete Unit 5A safety/integrity/reliability consequence)
- Reason / Evidence (reference inspection or UT/vibration finding and suggest a One-In, One-Out discretionary offset rationale)
```

#### Sample 3 (Ready to paste directly)
```text
Title: C-5101 nozzle N3 weld overlay repair per late UT thickness finding
Equipment text: C-5101
Hours delta: 140
Cost delta USD: 32900
Mandatory: true
Schedule impact days: 0.5
Risk if not done: Localized corrosion thinning at stripper feed nozzle N3 risks loss of containment before next 4-year cycle.
Reason / Evidence: On-stream UT scan confirmed wall loss near minimum retirement thickness on C-5101 nozzle N3; shares existing ENV-510-06 blinding and stripper scaffold. Offset hours using one discretionary low-RIPT painting/cleanup item via One-In, One-Out.
```

- **What just happened:** Late scope entered under full governance with shared-setup savings, One-In/One-Out offset visibility, and strict adherence to the `Twin write-through` boundary.
- **Workshop gap closed:** Solves `31-f5` (post-freeze scope growth control against AP-Networks benchmarks).

---

## Lab 7: Run an Isolated Rehearsal Scenario (`TAR Controls`)

- **Role to switch to:** TAR Lead / Facilitator (`A. Facilitator` / `Admin (All actions)`)
- **Goal:** Run a safe, isolated turnaround rehearsal from scratch, fire library and custom field injects, inspect `Freeze audit`, and reset cleanly without touching `EX-DEMO`.

### What each `TAR Controls` action actually does

In **TAR Controls**, each button changes live turnaround state inside an isolated sandbox:

- **Create scenario (`EX-PLAN-*`):** Spawns a brand-new, separate turnaround exercise inside the same app with its own ID, its own stage clock (starting at `candidate_list`), its own work requests, DRB decisions, freeze snapshot, change requests, and Twin graph slice. Your live `EX-DEMO` data stays untouched. You choose its starting scope:
  - `full`: clones all `200` Unit `5A` candidate work requests for a full rehearsal.
  - `partial`: seeds a smaller starter set for a fast tabletop workshop.
  - `blank`: starts with `0` work requests so a team can enter scope from scratch.
- **Advance clock:** Moves that scenario forward along the turnaround lifecycle (`candidate_list` -> `fit_to_frame` -> `challenge` -> `drb` -> `freeze` -> `t_minus_9` -> `t_minus_6` -> `t_minus_3` -> `t_minus_1` -> `closed`). Governance rules follow the clock: for example, the clock cannot pass `freeze` until the TAR Manager actually freezes the work list, and pre-freeze edits lock once frozen.
- **Apply inject (Library or Custom):** Fires a realistic mid-planning surprise (logged once per scenario for audit) by mutating live scenario data based on its `action_kind`:
  - `work_request` (for example, `INJ-RETIRED-TAG`, `INJ-RESUBMIT-DUP`, or a custom inject): inserts a new candidate `WorkRequest` (`WR-5A-0201+`) into IMPACT Web so the Twin sync picks it up and tests matching, duplicate detection, or retired-tag rejection.
  - `budget_cut` (for example, `INJ-BUDGET-CUT-10`): reduces the scenario's turnaround budget target by `10%` before DRB so the cut line recalculates immediately.
  - `comment` (for example, `INJ-HOTWORK-CLASH`, `INJ-DEFER-STRIPPER`): posts a challenge note onto the relevant equipment's work request (`E-5101B` or `C-5101`) so planners have to respond or override a bundle.
  - `change_request` (for example, `INJ-UT-THINNING`, or a post-freeze custom inject): creates a pending mandatory post-freeze `ChangeRequest` (`CR-5A-*`) with hours, cost, and schedule impact for TAR Manager review.
- **Reset / Clear scenario:** Wipes all edits, decisions, injects, and freeze records inside that sandbox and restores its starting fixture cleanly in one click, without affecting any other scenario.

### Steps
1. Open **IMPACT Web** -> **TAR Controls** as `A. Facilitator` / `Admin (All actions)`.
2. Click **Create scenario**, choose `partial` (or `blank`) starting scope, and switch the active scenario selector to your new `EX-PLAN-*` sandbox.
3. Click **Apply inject** on **`INJ-RETIRED-TAG`** (`action_kind = work_request`): verify a new candidate request naming retired tag `E-5099` appears and stays blocked from auto-matching in the Twin.
4. Advance the clock to `challenge` and fire **`INJ-BUDGET-CUT-10`** (`action_kind = budget_cut`) or **`INJ-HOTWORK-CLASH`** (`action_kind = comment`), plus submit a custom inject using **Sample 4** (or **Prompt 4**).
5. Open Twin **Freeze audit** (selected on your `EX-PLAN-*` scenario) to review the chronological audit timeline.
6. Return to **TAR Controls** and click **Reset / Clear scenario** to restore the sandbox cleanly, then switch back to `EX-DEMO` to verify `EX-DEMO` was never touched.

#### Prompt 4 (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, create ONE custom rehearsal inject for IMPACT Web TAR Controls (choose either a fouling discovery, a 2025 temporary repair expiry, or a capital tie-in missing T-18 IFC).
Return exact values for the Apply custom inject form:
- Custom ID (e.g. INJ-CUSTOM-5A-01)
- Title (concise realistic operational event)
- Description (2 sentences explaining impact on Unit 5A equipment and planning decision needed)
- Effect (choose one: Candidate request, Post-freeze CR, Log note, or Budget cut (10%))
```

#### Sample 4 (Ready to paste directly)
```text
Custom ID: INJ-CUSTOM-5A-01
Title: D-5102 capital tie-in nozzle missing T-18 IFC drawings
Description: Engineering reports the D-5102 HP separator boot level tie-in package has not reached Issued-For-Construction status at T-18. Planners must challenge inclusion and confirm whether to defer pending IFC gate sign-off.
Effect: Candidate request
```

- **What just happened:** You rehearsed realistic turnaround surprises inside an isolated sandbox with full clock governance and one-click reset.
- **Workshop gap closed:** Enables safe tabletop DRB and Cold Eyes rehearsals without risking live scope data.

---

## Lab 8: Plain-English & Text-to-Cypher Graph Exploration (Explanation Model in Action)

- **Role to switch to:** Any role / Planner / Analyst
- **Goal:** Query Unit `5A`'s plant graph in plain English using both deterministic quick queries and live **`Ask AI (Ad-Hoc Cypher)`** executed locally in the browser's **Relate WASM** graph (no external MCP required), plus **`Explain with AI`**.

### Steps
1. In the **Digital Twin**, press `Cmd+K` (or `/`) to focus the **Explore** bar.
2. First click a deterministic **Quick query** (for example, `What shares isolation envelope ENV-510-02 with E-5101B?`) and click **Explore**. Notice it runs instantly via a named read-only template with zero AI calls and displays the Cypher query.
3. Next, paste one of the plain-English questions from **Sample 5** (or ask any AI agent for fresh Unit `5A` questions using **Prompt 5**) into the **Explore** bar and click **`Ask AI (Ad-Hoc Cypher)`**.
4. Watch the explanation model (`Inkling`) translate your English question into one read-only openCypher query, verify that the deterministic safety validator enforces read-only clauses and `LIMIT <= 50`, and see the **Graph** tab execute it immediately in-browser via **Relate WASM**.
5. On the **Graph** tab, click **`Explain with AI`** to read `Inkling`'s plain-English summary of the active subgraph, and click **Explore in Neo4j** -> **Copy Cypher** if you want to inspect the exact query in Neo4j Browser.

#### Prompt 5 (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, write 3 plain-English turnaround planning questions I can paste directly into the Digital Twin's "Ask AI (Ad-Hoc Cypher)" bar to query equipment, isolation envelopes (ENV-510-01 to ENV-510-06), high-RIPT work requests (RIPT >= 20), or connected boundary valves across Unit 5A.
Keep each question concise (one sentence) and focused on read-only discovery.
```

#### Sample 5 (Ready to paste into `Ask AI (Ad-Hoc Cypher)`)
```text
Which Unit 5A equipment tags in isolation envelope ENV-510-02 have mandatory work requests with RIPT score 20 or higher?
```

- **What just happened:** The non-decision language model (`Inkling`) acted strictly as a read-only translator and narrator while deterministic validation and browser Relate WASM guaranteed zero write risk to master plant data.
- **Workshop gap closed:** Solves `31-d1`..`31-d4` ad-hoc scope investigation without requiring turnaround planners to memorize Cypher syntax.
