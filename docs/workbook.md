# Day-in-the-Life Interactive Workbook: Unit 5A 3.1 Frozen Work List

Keep this workbook open beside **IMPACT Web** (`/impactweb/`) and the **Unit 5A Digital Twin** (`/twin/`). Across eight hands-on labs, you will switch turnaround roles, create and edit live data, see the difference between deterministic parsing, the AI decision model, and the AI explanation model, and watch how every step closes a Workshop 3.1 gap.

Need a screen-by-screen reference first? Open the [System Walkthrough Guide](walkthrough.md) (`/walkthrough.html`).

---

## Quick Start: Switching Roles from the App Header

You can switch turnaround roles from a single browser session using the exact menu for your mode and app:
- **IMPACT Web (`Active persona` menu, local / open-access mode):** Lists all `11` seeded personas across all six roles (all six discipline leads: `R. Fixed-Equip`, `S. Rotating`, `K. Inspection`, `D. Operations`, `L. Projects`, `T. Instrumentation`, plus `J. Planner`, `P. Review-Board`, `M. Turnaround`, `V. Observer`, and `A. Lead (TAR Lead / Admin)`). On single-sign-on (`AUTH_MODE=exe`) deployments, **Active persona** is hidden and each signed-in user gets their assigned membership.
- **IMPACT Web and Digital Twin (`Acting as role` menu, TAR Lead / Admin accounts):** Previews six role scopes (`Admin (All actions)`, `TAR Manager`, `Discipline Planner`, `Fixed Equipment Lead`, `DRB Member`, and `Viewer (Read-only)`).
- **Digital Twin sign-in (local mode):** The Twin header has no **Active persona** dropdown; its sign-in modal switches between `j.planner@demo.local`, `ta.manager@demo.local`, and `facilitator@demo.local`.
- **Practicing alongside colleagues?** Click **New sandbox** in the IMPACT Web top bar before starting Lab 1 to clone all `200` Unit `5A` work requests into a separate `EX-SANDBOX-*` copy. Your edits, role switches, and freeze stay separate from Live (`EX-DEMO`), and clicking **Open digital twin** carries your sandbox straight into the Twin.
- Every button, permission rule, and audit log entry updates immediately.

### Turnaround Roles & Responsibilities (Workshop 3.1 Coverage)

All six Phase 3 / 3.1 Frozen Work List roles are modeled across `11` seeded personas:

| Role | Seeded persona(s) | What this role does in TAR 3.1 | Key permissions & boundaries | Labs |
|---|---|---|---|---|
| **Source Group Lead** (`source_group`) | `R. Fixed-Equip` (Fixed Equipment), `S. Rotating` (Rotating), `K. Inspection` (Inspection / RBI / API 510/570/571), `D. Operations` (Operations & Isolation), `L. Projects` (Capital Projects / T-18 IFC), `T. Instrumentation` (Instrumentation & Controls) | Submits discipline scope into IMPACT Web, defends items at Challenge and DRB, and raises late post-freeze change requests for their discipline | Can create and edit work requests and raise post-freeze change requests for their own source group only; cannot make DRB final decisions, freeze the list, or approve change requests | Lab 1, Lab 6 |
| **Turnaround Planner** (`planner`) | `J. Planner` | Screens requests at Fit-to-Frame, confirms ambiguous tag matches in the Twin, resolves duplicate pairs, validates shared scaffold/isolation bundles, prepares DRB cut-line options, and submits Twin write-through change requests | Can edit any candidate request pre-freeze, review Twin matches, save cut-line options, trigger `Sync now`, and submit delegated Twin change requests when write-through is on; cannot record DRB final decisions, freeze the list, or approve change requests | Lab 2, Lab 3, Lab 4, Lab 6, Lab 8 |
| **DRB Member** (`drb_member`) | `P. Review-Board` | Represents the Scope Review / Decision Review Board; challenges discretionary work, compares cut-line scenarios, and records DRB recommendations | Can comment and record DRB recommendations (**Recommend accept** / **Recommend defer**) in IMPACT Web's Review queue; cannot record final DRB decisions, freeze the list, or edit candidate scope directly | Lab 4, Lab 5 |
| **TAR Manager** (`ta_manager`) | `M. Turnaround` | Owns the turnaround work list; chairs Challenge and DRB, records final decisions, checks Cold Eyes readiness gates, locks the immutable Frozen Work List, and governs post-freeze scope growth | Can record final Accept/Defer decisions, toggle `Twin write-through` from the IMPACT Web top bar, click **Freeze work list**, and approve or reject post-freeze Change Requests; cannot reset scenarios or access `TAR Controls` | Lab 5, Lab 6 |
| **Observer / Stakeholder** (`viewer`) | `V. Observer` | Read-only visibility across both apps for site leadership, steering committee, Cold Eyes reviewers, and audit observers | View-only across IMPACT Web and Digital Twin; cannot create sandboxes, edit scope, record decisions, or trigger sync | Any lab (read-only audit) |
| **Facilitator / Admin** (`facilitator`) | `A. Facilitator` (shown as `A. Lead (TAR Lead / Admin)` in the persona menu) | Workshop and rehearsal operator; manages isolated exercises, advances governance clock stages, fires mid-planning injects, and resets or cleans up sandboxes | Exclusive access to **TAR Controls**, clock control, injects, scenario resets, and sandbox deletion (`HTTP 403` for non-admin accounts; protected by the Facilitator password on shared deployments). In planning rules, the facilitator orchestrates the exercise rather than owning scope decisions | Lab 7 |

**Wave 2 execution roles (not separate logins in 3.1):** Downstream Phase 4 and 5 execution roles (such as **Turnaround Scheduler**, **Materials / Kitting Coordinator**, and **Field / Contractor Execution Lead**) are intentionally not split into separate roles yet because detailed job-pack authoring (`41-*`) and live execution schedule tracking (`42-*`) are Wave 2 deferred (shown as reserved `null` placeholders on Twin `Baseline & KPIs`).

---

## Unit 5A World-Model Context Card (Prime Any AI Agent Once)

Before using any Lab prompt below, paste this context card once into any **AI agent** so every work request, bundle note, change request, or rehearsal inject it writes stays physically realistic for synthetic Pearland Refinery A `Unit 5A` (`TAR-5A-2028`) and uses valid Unit `5A` equipment tags and form choices:

```text
You are generating synthetic turnaround planning inputs for Pearland Petroleum Corporation Refinery A, Unit 5A Diesel Hydrotreater (event TAR-5A-2028, 28-day planned outage).

STRICT RULES:
1. Synthetic names only: never use any real oil company, consultancy, real refinery city, or real person name.
2. Use ONLY valid Unit 5A 510-series equipment tags, areas, envelopes, and allowed form choices listed below.
3. Keep all pressures, temperatures, and failure modes physically consistent with a diesel hydrotreater.

UNIT 5A PROCESS BASIS & EXACT AREA MAP:
- Feed: 42,000 BPSD current (60,000 BPSD nameplate), 85% SR diesel / 15% LCO, 1.35 wt% sulfur, API 33.8.
- Area 510-A (Feed): FL-5101A, FL-5101B, D-5101, P-5101A, P-5101B (charge pumps 4.5 -> 98.5 barg, 956 kW).
- Area 510-B (Reactors): R-5101 guard reactor (332 -> 346 C), R-5102 main reactor (346 -> 374 C); catalyst aging WM-3 current WABT 382.1 C vs 385.0 C EOR limit (critical path).
- Area 510-C (Exchanger bay): E-5101A, E-5101B, E-5101C (13.36 MW each; tube 62->278 C, shell 374->168.5 C; fouling on E-5101B), E-5102 (effluent trim cooler), E-5104 (product cooler), piping 510-P-0412 (10-inch reactor effluent line near E-5101C).
- Area 510-D (Heater): H-5101 (charge heater, two passes).
- Area 510-E (Separation): A-5101 (effluent air cooler, 4 bays), D-5102 (cold HP separator), D-5103 (LP separator), P-5104A, P-5104B (wash water pumps).
- Area 510-F (Gas compression): D-5104 (recycle KO drum), C-5102 (recycle gas amine scrubber), K-5101 (recycle gas compressor 74 -> 96 barg, 85 mol% H2, 903 kW), KT-5101 (steam turbine driver for K-5101), D-5106 (makeup KO drum), K-5102A, K-5102B (makeup H2 compressors).
- Area 510-G (Stripping): C-5101 (product stripper, 30 trays), E-5103 (stripper overhead condenser), D-5105 (stripper overhead drum), P-5102A, P-5102B (reflux pumps), P-5103A, P-5103B (bottoms pumps).
- Valid valves & PSVs (exact equipment-master ranges):
  HV: HV-5101..HV-5103, HV-5110..HV-5144, HV-5151..HV-5162, HV-5171..HV-5178, HV-5181..HV-5188, HV-5191..HV-5206
  XV: XV-5111..XV-5114, XV-5201..XV-5210, XV-5221..XV-5224, XV-5231..XV-5234, XV-5241..XV-5242, XV-5251..XV-5256
  PSV: PSV-5101..PSV-5130
- Isolation Envelopes: ENV-510-01 (Feed), ENV-510-02 (HP reaction loop), ENV-510-03 (Recycle gas), ENV-510-04 (Makeup gas), ENV-510-05 (LP separation), ENV-510-06 (Stripper).
- RIPT risk score range: integer 8 to 25 (20+ = high risk/mandatory integrity; 12-19 = medium reliability; 8-11 = discretionary).

ALLOWED IMPACT WEB FORM CHOICES:
- Category: Exchanger bundle work | Reactor internals and catalyst | Rotating equipment | Fired heater work | Column and vessel internals | PSV and relief devices | General piping and valves | Instrumentation and controls | Corrosion and thickness inspection | Electrical and heat tracing | Capital tie-in | Deferrable cleanup and painting
- Driver: Inspection | Reliability | Regulatory | Capital | Operations
- Source group: Fixed Equipment | Rotating | Inspection | Operations | Projects | Instrumentation
- Area: 510-A | 510-B | 510-C | 510-D | 510-E | 510-F | 510-G
- Downtime test: Requires TAR shutdown downtime | Can execute online (no unit outage)
```

---

## Lab 1: Deterministic Intake & Guardrails

- **Role to switch to:** Discipline Engineer (`R. Fixed-Equip` or `S. Rotating`)
- **Goal:** Create a new Unit `5A` work request whose free-text equipment reference resolves **deterministically** (zero AI calls), test the synthetic-data filter, and verify the deterministic stage in the Digital Twin.

### Steps
1. Open **IMPACT Web** (`/impactweb/`) and switch role to `R. Fixed-Equip` (or `Admin (All actions)`).
2. Click **+ New work request**.
3. First test the synthetic-data guardrail: type any real major oil-and-gas company name into **Scope description** and click **Create work request**. Confirm IMPACT Web blocks the submission with a synthetic-data filter error (`HTTP 422`).
4. Replace the fields using **Sample 1A** below (or generate a fresh one with **Prompt 1A**), then click **Create work request**.
5. Open the **Digital Twin** (`/twin/`), click **Sync now**, open **Trace**, and search for your new work request ID (`WR-5A-0201+`).
6. Inspect the resolution stages: confirm it matched cleanly in the **deterministic** stage (normalized prefix/spacing or exact tag) without calling any AI model.

#### Prompt 1A (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, create ONE new candidate work request for IMPACT Web designed to resolve DETERMINISTICALLY (zero AI calls).
Use a clean tag or simple formatting/prefix variant (such as "510-HV-5103" or "e 5101 b" or "P-5101B") in Equipment text, and match its exact Area from the Context Card.
Return exact values using ONLY the allowed IMPACT Web form choices for:
- Title
- Equipment text (free text)
- Scope description (include Unit 5A operating conditions and craft basis)
- Category (one of the 12 allowed Category choices)
- Driver (Inspection | Reliability | Regulatory | Capital | Operations)
- Source group (Fixed Equipment | Rotating | Inspection | Operations | Projects | Instrumentation)
- Area (510-A to 510-G matching the equipment's exact area)
- RIPT score (8 to 25)
- Downtime test (Requires TAR shutdown downtime | Can execute online (no unit outage))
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

- **What just happened:** IMPACT Web preserved your raw `510-E-5101B` free text while the Twin's Tier 1 deterministic code stripped the `510-` unit prefix and resolved `E-5101B` instantaneously with zero AI calls.
- **Workshop gap closed:** Solves `31-f1` and `31-f2` (clean discipline intake with instant, auditable tag normalization and fail-closed data safety).

---

## Lab 2: Ambiguous Free Text, Decision Model & Explanation Model

- **Role to switch to:** Discipline Planner (`J. Planner`)
- **Goal:** Inspect how the **AI decision model** and **AI explanation model** resolve ambiguous seeded scope (`WR-5A-0147`), submit a fresh tag-less request (`Sample 1B`) to see how newly added unmatched items route through deterministic fuzzy fallback into `Review`, and confirm the match.

### Steps
1. Open the **Digital Twin** (`/twin/`) -> **Trace** and select pre-seeded **`WR-5A-0147`** (`feed eff exchanger middle shell`). Observe the tiers:
   - Tier 1 deterministic rules find no exact tag.
   - Tier 2 **AI decision model** evaluates strictly real Unit `5A` candidates narrowed by the plant graph and proposes `E-5101B` with bounded probability scores (replayed from the recorded evaluation fixture offline, or live when configured).
   - Tier 3 **AI explanation model** adds a plain-English match rationale on `Trace` only when live external AI is enabled and configured (`DECIDER_API_KEY`, `DECIDER_CHAT_URL`, and `REASON_MODEL`; recorded offline fixtures store decision-model scores without pre-generated explanation prose), and never chooses or changes the tag.
2. Open **Matching lab** to compare `Code only` (`191/200`: `2` wrong, `14` abstentions) vs `Code then AI` (`200/200`) vs `AI on everything` (`200/200`), and see how wrong-unit traps (`E-4101B`, `K-201`, `P-5301A`) stay blocked from silent auto-matching.
3. Now test a brand-new messy request: in **IMPACT Web**, click **+ New work request** and enter **Sample 1B** (or generate one with **Prompt 1B**; notice Area `510-F` for gas compression and Category `Rotating equipment`), then click **Sync now** in the Twin.
4. Inspect your new `WR-5A-0201+` request in **Trace** and **Review**: under default `Sync now` (`live_ai=false`), fresh requests outside the recorded fixture set use deterministic fuzzy fallback rather than live external AI calls, and route straight to **Review** where you confirm or override the tag to keep readiness above the **`95%` gate**.

#### Prompt 1B (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, create ONE new candidate work request for IMPACT Web whose Equipment text is messy, tag-less field shorthand (for example describing the middle feed-effluent exchanger in 510-C, the recycle gas compressor or turbine in 510-F, or the stripper overhead drum in 510-G WITHOUT writing the official 510-series tag) so deterministic exact-tag rules cannot auto-match it and human Review is required.
Return exact values using ONLY the allowed IMPACT Web form choices for: Title, Equipment text (free text), Scope description, Category (one of the 12 allowed choices), Driver, Source group, Area (exact matching area from 510-A to 510-G), RIPT score (8-25), Downtime test (Requires TAR shutdown downtime | Can execute online (no unit outage)), Boilermaker hours, Pipefitter hours.
```

#### Sample 1B (Ready to paste directly)
```text
Title: Recycle gas machine dry gas seal vent line check and coupling alignment
Equipment text: main recycle gas compressor east skid seal housing
Scope description: Inspect primary dry gas seal vent piping and verify laser shaft alignment between recycle gas compressor and steam driver during ENV-510-03 outage (74 to 96 barg H2 service).
Category: Rotating equipment
Driver: Reliability
Source group: Rotating
Area: 510-F
RIPT score: 19
Downtime test: Requires TAR shutdown downtime
Boilermaker hours: 16
Pipefitter hours: 64
```

- **What just happened:** Pre-seeded `WR-5A-0147` demonstrated bounded decision-model candidate selection on recorded fixtures (with an AI explanation rationale added when live external AI is configured), while your brand-new tag-less `WR-5A-0201+` used deterministic fuzzy fallback under default `Sync now` and waited safely in `Review` for planner sign-off.
- **Workshop gap closed:** Solves `31-f2` (resolves messy shorthand transparently while preventing silent hallucinations or wrong-unit auto-matches).

---

## Lab 3: Spatial Map, Linked P&IDs & Supporting Evidence

- **Role to switch to:** Discipline Planner (`J. Planner`)
- **Goal:** Trace one congested asset (`E-5101B`) across the 2D layout, P&ID isolation boundaries, read-only supporting documents, and plant graph.

### Guided Click Checklist
1. Open Twin **Plot plan** (`Match status` layer) and click **`E-5101B`** in Area `510-C`.
2. In the right-hand asset panel, inspect all active work requests mapped to `E-5101B` and note the 2D layout boundary (supports proximity review, not 3D vertical/crane/bundle-pull clearance checks).
3. Click the jump link to **`510-PID-002`** (P&ID view): verify `E-5101B` highlights in cyan and the **`ENV-510-02`** HP reaction loop boundary valves on that sheet highlight in amber.
4. Click **Open sheet in Relate graph** in the P&ID sidebar to view **`P&ID sheet context`** for `510-PID-002` (showing equipment, PSVs, spanning envelopes, peer P&ID sheets connected via off-page connectors, supporting documents, and active scope items on that sheet).
5. Click **Documents** in the top bar (or click any pink `:Document` node in the graph) and review `report-e5101-exchanger-fouling-ep.pdf` and `unit-5a-master-blinds-list.csv` to cross-check fouling evidence and blind tags.
6. Switch the Graph query dropdown to **`Equipment neighborhood`** for `E-5101B` to see its nozzles, `:PidSheet`, linked documents, isolation valves, and work requests in one view.

- **What just happened:** You navigated from a 2D footprint to exact P&ID isolation valves, the sheet's full graph context, engineering PDFs, blinds list, and equipment topology in a few clicks instead of digging through shared folders.
- **Workshop gap closed:** Solves `31-d1` through `31-d7` (unified spatial, drawing, and document context).

---

## Lab 4: Bundling, Duplicates & What-If Cut Line

- **Role to switch to:** Discipline Planner (`J. Planner`) -> DRB Member (`P. Review-Board`)
- **Goal:** Resolve a cross-discipline duplicate, validate a shared-setup cluster with planner rationale, and test dynamic budget and man-hour cut lines.

### Steps
1. Open Twin **Clusters & cut line** and select the **Duplicate pairs (12)** tab. Inspect **`DUP-01`** to see overlapping scope on the same equipment.
2. Switch to the **Isolation (6)**, **Scaffold (7)**, or **Access (3)** tab (`16` shared-setup clusters total). Pick a pending cluster near `E-5101B` or `ENV-510-02`.
3. Paste **Sample 2** (or generate a custom rationale with **Prompt 2**) into the planner validation note and click **Confirm** (or **Reject** to simulate a safety clash). Watch `confirmed_shared_hours_saved` update in **Baseline & KPIs** (only planner-confirmed bundles credit KPI savings, while the cut-line optimizer counts shared setup once per active candidate cluster regardless of `validation_status`).
4. In the cut-line simulator on the same **Clusters & cut line** screen, remember the rule: **Above the line = IN scope**, **Below the line = OUT (deferred)**, ranked mandatory floor -> highest RIPT -> efficiency tie-breaker, with shared setup counted once per active candidate cluster.
5. Slide the budget target from **`$10M`** (Infeasible) -> **`$16M`** (Feasible) -> **`$20M`** -> **`$22M`**, then toggle to **Man-hours** mode (`55,000 h`) to see craft bottlenecks.
6. Force-exclude **`WR-5A-0001`** (`R-5101` guard reactor catalyst change-out) to watch live **critical-path** and **mandatory override** warnings fire (and try force-excluding **`WR-5A-0157`** to trigger the **2025 Lookback temporary-repair expiry** warning). Restore them, click **`Save cut-line option`**, and click **`Color cut line on plot plan`** to color the 2D layout by cut-line status.

#### Prompt 2 (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, write ONE concise planner bundle-validation note (2 to 3 sentences) explaining either:
(a) Why two nearby Unit 5A jobs inside ENV-510-02 (for example E-5101B and adjacent piping/valves in Area 510-C) CAN safely share one scaffold and blinding isolation setup, OR
(b) Why they CANNOT share a setup (for example hot work next to an open hydrocarbon line break or crane laydown conflict).
Keep it operational, realistic, and strictly synthetic.
```

#### Sample 2 (Ready to paste directly)
```text
Confirmed shared isolation and scaffold bundle for E-5101B work under ENV-510-02: both jobs require the same HP reaction loop depressurization, N2 purge, and channel-head deck access with no conflicting hot-work permits. Field crane and bundle-pull clearances remain subject to Phase 4 walkdown.
```

- **What just happened:** Confirming the bundle credited `confirmed_shared_hours_saved` in **Baseline & KPIs**, while cut-line what-if runs showed shared-setup deduplication and live governance warnings when excluding critical-path or lookback-locked jobs.
- **Workshop gap closed:** Solves `31-f4` (duplicates and shared setups) and previews `31-f3` / `31-d8` (set-level DRB what-if modeling).

---

## Lab 5: DRB Challenge, Cold Eyes Gates & Freeze

- **Role to switch to:** DRB Member (`P. Review-Board`) -> TAR Manager (`M. Turnaround`)
- **Goal:** Experience stale-decision protection, verify Cold Eyes readiness, and lock the frozen work list (`FRZ-EX-DEMO-V1`).

### Steps
1. In **IMPACT Web**, switch role to `P. Review-Board`, open **Review queue**, pick a candidate item, and record a DRB recommendation (**Recommend accept**).
2. Switch role to `M. Turnaround` and record final **Accept** on that item.
3. Open that same work request's edit drawer, adjust its scope description or craft hours slightly, and click **Save**. Confirm it immediately flips to **`Needs re-review`** in **Review queue** so stale approvals cannot hide edits. Re-approve it as `M. Turnaround`.
4. Open Twin **Baseline & KPIs** and review the **Cold Eyes 5-gate readiness checklist** (match readiness `>= 95%`, duplicates, mandatory/lookback items, T-18 IFC `3/4`, DRB sign-off).
5. Return to **IMPACT Web** **Review queue**, complete DRB sign-off (or use **Simulate DRB accept all**), and click **Freeze work list** (`FRZ-EX-DEMO-V1`). Confirm pre-freeze edit buttons lock immediately.

- **What just happened:** IMPACT Web locked an immutable frozen baseline snapshot with version-tracked stale-decision guards and full Cold Eyes traceability.
- **Workshop gap closed:** Solves `31-f5` (disciplined DRB challenge and immutable scope freeze).

---

## Lab 6: Post-Freeze Late Scope & Write-Through

- **Role to switch to:** Admin (`A. Facilitator`) or TAR Manager (`M. Turnaround`) to toggle write-through -> Discipline Planner (`J. Planner`) to submit from Twin -> TAR Manager (`M. Turnaround`) to approve in IMPACT Web
- **Goal:** Raise the planted post-freeze discretionary Change Request on `C-5101` from the Twin, review read-only **One-In, One-Out** offset suggestions, approve it in IMPACT Web, and verify the read-only fallback when write-through is OFF.

### Steps
1. Confirm **`Twin write-through`** is **ON** (it starts ON by default; Admin in **IMPACT Web** -> **TAR Controls** or `M. Turnaround` via the IMPACT Web top-bar toggle can turn it OFF anytime to demonstrate read-only fallback).
2. Open Digital Twin as **`J. Planner`** (or `Admin (All actions)`), select **`C-5101`** (Product Stripper, Area `510-G`, `ENV-510-06`) on **Plot plan** (or use **Raise change request (C-5101 N3)** on **Baseline & KPIs**).
3. Notice the modal automatically displays shared-setup hours already open on `C-5101` (`420` hours avoided) plus **read-only One-In, One-Out discretionary offset suggestions** for DRB review (the modal displays those candidates as read-only reference rows rather than submitting a selected offset field).
4. Review or paste **Sample 3** (or generate an alternative using **Prompt 3**; note that the modal submits `Change request title`, `Equipment text`, `Incremental hours`, `Incremental cost (USD)`, `Mandatory driver`, and `Reason and twin evidence (editable)`, while schedule impact defaults to `0.0` days and outage risk uses the UI default unless noted in the editable reason text). Click **Submit to IMPACT Web** and confirm it returns a pending `CR-5A-*` ID (`raised_via = twin`).
5. Switch to **IMPACT Web** -> **Change requests** as `M. Turnaround`, approve the pending `CR-5A-*`, then click **Sync now** in the Twin. Watch the **published turnaround scope-growth benchmark bar** (`<= 7%` top quartile vs `~19%` industry average) and Unit `5A` LPO (`$1,979,059/day`) context update in **Baseline & KPIs**.
6. Finally, toggle **`Twin write-through`** back to **OFF** and reopen **Raise change request** in the Twin to confirm IMPACT Web refuses delegated raises in read-only mode and offers a copyable text block instead.

#### Prompt 3 (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, create ONE realistic post-freeze Change Request for the Digital Twin's "Raise change request" modal on C-5101 (Area 510-G, ENV-510-06 Stripper) or K-5101 (Area 510-F, ENV-510-03 Recycle gas).
Return exact values ONLY for the six fields the Twin modal submits:
- Change request title
- Equipment text
- Incremental hours (integer, e.g. 90 to 240)
- Incremental cost (USD) (consistent with ~$235/hr blended rate)
- Mandatory driver (true or false)
- Reason and twin evidence (editable) (include inspection/engineering basis, any schedule/risk note, and a suggested One-In, One-Out offset note for DRB review)
```

#### Sample 3 (Ready to paste directly; aligns with `email-01-c5101-nozzle-n3-late-add.eml`)
```text
Change request title: Add discretionary nozzle N3 on product stripper C-5101 while open
Equipment text: C-5101
Incremental hours: 140
Incremental cost (USD): 32900
Mandatory driver: false
Reason and twin evidence (editable): Discretionary post-freeze request (email-01-c5101-nozzle-n3-late-add.eml) to add nozzle N3 on C-5101 while the 30-tray column is already open inside ENV-510-06 and scaffold cluster CL-SCAF-510-G-C-5101 (avoiding 420 hours of separate setup; 140 incremental direct hours). Submitted for DRB review under the One-In, One-Out rule with an illustrative discretionary offset noted for review.
```

- **What just happened:** `J. Planner` raised a governed post-freeze Change Request with prefilled isolation savings and read-only One-In, One-Out suggestions, `M. Turnaround` approved it in IMPACT Web, and toggling write-through OFF restored strict read-only isolation.
- **Workshop gap closed:** Solves `31-f5` (post-freeze scope growth control tracked against published turnaround scope-growth benchmark bands and Unit `5A` LPO).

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
  - `work_request` (for example, `INJ-RETIRED-TAG`, `INJ-RESUBMIT-DUP`, or a custom inject): inserts a new candidate `WorkRequest` (`WR-5A-0201+`) into IMPACT Web so the Twin sync picks it up and tests matching, duplicate detection, or retired-tag rejection. Note: custom `Candidate request` injects use generic Area `510-A` defaults (`ifc_gate_status = not_applicable`), so use **`Log note`** for custom facilitation injects or use library injects / `+ New work request` when specific equipment tags or IFC metadata are required.
  - `budget_cut` (for example, `INJ-BUDGET-CUT-10`): reduces the scenario's turnaround budget target by `10%` before DRB so the cut line recalculates immediately.
  - `comment` (for example, `INJ-HOTWORK-CLASH`, `INJ-DEFER-STRIPPER`): posts a challenge note onto the relevant equipment's work request (`E-5101B` or `C-5101`) so planners have to respond or override a bundle.
  - `change_request` (for example, `INJ-UT-THINNING`, or a post-freeze custom inject): creates a pending mandatory post-freeze `ChangeRequest` (`CR-5A-*`) with hours, cost, and schedule impact for TAR Manager review.
- **Reset / Clear scenario:** Wipes all edits, decisions, injects, and freeze records inside that sandbox and restores its starting fixture cleanly in one click, without affecting any other scenario.

### Steps
1. Open **IMPACT Web** -> **TAR Controls** as `A. Facilitator` / `Admin (All actions)`.
2. Click **Create scenario**, choose `partial` (or `blank`) starting scope, and switch the active scenario selector to your new `EX-PLAN-*` sandbox.
3. Click **Apply inject** on **`INJ-RETIRED-TAG`** (`action_kind = work_request`): verify a new candidate request naming retired tag `E-5099` appears and stays blocked from auto-matching in the Twin.
4. Advance the clock to `challenge` and fire **`INJ-BUDGET-CUT-10`** (`action_kind = budget_cut`) or **`INJ-HOTWORK-CLASH`** (`action_kind = comment`), plus submit a custom facilitation log note using **Sample 4** (or **Prompt 4**).
5. Open Twin **Freeze audit** (selected on your `EX-PLAN-*` scenario) to review the chronological audit timeline (first `40` recorded events).
6. Return to **TAR Controls** and click **Reset / Clear scenario** to restore the sandbox cleanly, then switch back to `EX-DEMO` to verify `EX-DEMO` was never touched.

#### Prompt 4 (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, create ONE custom rehearsal facilitation inject for IMPACT Web TAR Controls (choose a fouling discovery, a 2025 temporary repair expiry, or a capital tie-in missing T-18 IFC).
Use Effect: Log note (so the inject records a clean audit-log facilitation prompt without creating a generic Area 510-A placeholder request).
Return exact values for the Apply custom inject form:
- Custom ID (e.g. INJ-CUSTOM-5A-01)
- Title (concise realistic operational event)
- Description (2 sentences explaining impact on Unit 5A equipment and planning decision needed)
- Effect: Log note
```

#### Sample 4 (Ready to paste directly)
```text
Custom ID: INJ-CUSTOM-5A-01
Title: D-5102 capital tie-in nozzle missing T-18 IFC drawings
Description: Engineering reports the D-5102 HP separator boot level tie-in package (Area 510-E) has not reached Issued-For-Construction status at T-18. Planners must challenge inclusion in the Review queue and confirm whether to defer pending IFC gate sign-off.
Effect: Log note
```

- **What just happened:** You rehearsed realistic turnaround surprises inside an isolated sandbox with full clock governance, clean facilitation logging, and one-click reset.
- **Workshop gap closed:** Enables safe tabletop DRB and Cold Eyes rehearsals without risking live scope data.

---

## Lab 8: Plain-English & Text-to-Cypher Graph Exploration (Explanation Model in Action)

- **Role to switch to:** Any role / Planner / Analyst

Click **Ask AI** in the Explore bar to try a live query. Screen readers announce `Ask AI (Ad-Hoc Cypher)`.

- **Goal:** Query Unit `5A`'s plant graph in plain English using deterministic quick queries, interactive **Text-to-Cypher** examples on the **Graph** tab, and **`Ask AI`** executed locally in the browser's **Relate WASM** graph (using the configured external AI chat endpoint when `DECIDER_API_KEY`, `DECIDER_CHAT_URL`, and `REASON_MODEL` are set, or the local deterministic Text-to-Cypher translator offline), plus **`Explain with AI`**.

### Steps
1. In the **Digital Twin**, press `Cmd+K` (or `/`) to focus the **Explore** bar.
2. First click a deterministic **Quick query** (for example, `What shares isolation envelope ENV-510-02 with E-5101B?`) and click **Explore**. Notice it runs instantly offline via a named read-only template with zero AI calls and displays the Cypher query.
3. Paste **Sample 5** (or a fresh question from **Prompt 5**) into the **Explore** bar and click **`Ask AI`**, or open the **Graph** tab and click a one-click example in the **Text-to-Cypher** panel. Watch the translator (the configured external AI chat endpoint when set, or the local deterministic translator for supported Unit `5A` patterns when external AI is disabled, unconfigured, or temporarily unavailable) generate one read-only openCypher query, verify the `Read-only syntax checked` badge and `LIMIT <= 100` cap (`50` default), and see **Relate WASM** execute it in-browser with clickable Unit `5A` result cells.
4. On the **Graph** tab, inspect the instant deterministic summary banner; when external AI is configured, click **`Explain with AI`** (then **`Refresh AI note`**) to read the plain-English narration of the active subgraph. Click **Explore in Neo4j** -> **Copy Cypher** to inspect the exact query in Neo4j Browser.

#### Prompt 5 (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, write 3 plain-English turnaround planning questions I can paste directly into the Digital Twin's "Ask AI" bar to query equipment, isolation envelopes (ENV-510-01 to ENV-510-06), high-RIPT work requests (RIPT >= 20), or connected boundary valves across Unit 5A.
Keep each question concise (one sentence) and focused on read-only discovery.
```

#### Sample 5 (Ready to paste into `Ask AI`)
```text
Which Unit 5A equipment tags in isolation envelope ENV-510-02 have mandatory work requests with RIPT score 20 or higher?
```

- **What just happened:** Deterministic Quick queries answered common turnaround graph questions offline with zero AI calls, while (when configured) the non-decision language model translated broader English questions into validated read-only Cypher (`LIMIT <= 100`, default `50`) executed safely inside browser Relate WASM.
- **Workshop gap closed:** Solves `31-d1`..`31-d4` ad-hoc scope investigation without requiring turnaround planners to memorize Cypher syntax.
