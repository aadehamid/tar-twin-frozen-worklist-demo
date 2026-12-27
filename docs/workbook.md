# Day-in-the-Life Interactive Workbook: Unit 5A 3.1 Frozen Work List

Keep this workbook open beside **IMPACT Web** (`/impactweb/`) and the **Unit 5A Digital Twin** (`/twin/`). Across eight hands-on labs, you will switch turnaround roles, create and edit live data, see the difference between deterministic parsing, the AI decision model, and the AI explanation model, and watch how every step closes a Workshop 3.1 gap.

Need a screen-by-screen reference first? Open the [System Walkthrough Guide](walkthrough.md) (`/walkthrough.html`).

---

## Try the three decisions before Lab 1

Start with the original 200 requests in EX-DEMO on April 1, 2028 (T-0). Use the recorded proposals. March 15 was the freeze target. Only a freeze record in IMPACT Web locks the list. The budget comparison changes no records. Ask a partner which plan they would defend. Write down the record that would change their mind.

Open **Ask the Twin** below the equipment name. Try “Which jobs still need the scaffold?” in **Scope**. On E-5101B at shift 25, choose **Brief the turnaround manager** and **Show sources**. Identify the inspection conflict, the missing spare and the open area review. The work list estimate does not change the shift plan.

**Ask (no AI)** uses local rules. **Ask external AI** can send your question and planning context to external models if your exercise allows it. Use synthetic data only. The Twin checks the proposal and calculates results locally. Check the sources and any stated limits. A copied link opens the selection without your question or AI response.

**Test a change without editing the plan**

1. Ask “How many active work requests are there by area?” Find the 46 in 510-C. Then ask “How many direct hours there?” Confirm 26,464 hours against the requests. Shared setup hours are separate.
2. Choose **Start over**. Open **Shift** and expand **Crews and dependencies**. Compare ACT-5A-210 at shifts 24 and 25. A crew works the night rotation on 24. The area review still applies on 25.
3. Ask “What if ACT-5A-140 slips by 2 shifts?” Then ask “What if ACT-5A-100 slips by 2 shifts?” The first misses PTW-5A-001 and holds handback at shift 56. The second moves handback to shift 58. Check the isolation review before discussing the lost margin.
4. Try “What if we lose two scaffolding crews?” Losing them on one rotation gives a different finish from losing them on both rotations. These trials show planned demand. The Lead Scheduler needs to confirm availability, and Operations retains every open review.

### Scope · What do five cuts buy?

Select **E-5101C** and **WR-5A-0171**. Read page 3 of the exchanger report. The board must decide whether to keep this inspection. Follow **TR-510-03** to **WR-5A-0016** on E-5104. Including a job in a preview leaves the repair open.

The $22M preview includes 120 jobs, 93,284 h and $21,965,120. It fits the budget, but six crafts exceed capacity. **Leave space open** removes 4,932 h and $1,187,600 from the estimate. **Refill to budget** puts the plan at 93,464 h, up 180 h and $5,700 from the original.

All 16 setups remain. The Twin estimates $3,587,000. The minutes show $3,516,800. The $70,200 difference exceeds the $34,880 left in the original budget. Open **Shared setups** to check the hours and rates.

The board minutes list 9 pairs for the whole unit. The Twin finds 12 candidates with rules alone and 13 candidates with recorded proposals. With the five jobs out, **Duplicate review** shows 6 plus 3 in this option. Six are in the minutes. Three more need review. Check the request IDs before merging any work.

### Shift · What is still open at handover?

Start at shift 24. The radiography activity has a crew on 24, 26 and 28. The area review covers 510-C and 510-D through shift 28, including 25 and 27. At 25 the planned work on A and C ends its overlap, while B still needs review. Check the handover and owners. The schedule runs independently of the budget preview.

Open **3D bay** from the plot plan to locate the three shells. The elevation is available without WebGL. Both images come from the same PPC planning study. Neither proves clearance. At 29 the review window has ended. Only field records can establish actual conditions.

### Work pack · What would hold the job?

Select **E-5101B** and **WR-5A-0147** on shift 25. The request calls for eddy current testing. The activity lists IRIS and weld overlay. The Lead Inspection Engineer must resolve the method. The pack authorizes no overlay. Open **Hold points and sources** for the procedure and drawing.

The required part is promised for May 14 and needed May 17. None is staged at the cutoff. Check the required order separately from the optional kit. **ACT-2025-04** records 320 h planned and 590 h actual. The earlier finding changed step S20. PPC has no comparable result for the revised step.

Try **T-3** (January 1). The selected equipment stays in view, but you cannot see an April pack or schedule before PPC issues it. Switch back to T-0. The cutoff dates the planning evidence. It does not rewind edits to the exercise.

### What counts as value?

**Identified** lists the jobs that move. **Estimated** uses their labor and setup costs. **Approved** needs a finance decision. **Realized** needs comparable actuals. The exercise has neither of the last two. Keep setup, duplicate hours and lost margin separate to avoid counting the same effect twice.

Only demonstrate confirmation in a disposable copy of the original exercise. Confirming WR-5A-0147 moves the accepted count from 146 to 147 and marks the middle shell pack stale. The planner has linked the tag. Engineering still needs to review the revision.

For the separate C-5101 nozzle exercise, 420 h is a setup assumption. Only the original EX-DEMO column with confirmed tray work in ENV-510-06 offers this estimate. In IMPACT Web enter hours, cost and schedule impact for each new request. The example adds 140 h after manager approval. Do not subtract 420 h from the baseline or book it as a saving.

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

The workshop grouped the Turnaround Scheduler, Materials / Kitting Coordinator and Field / Contractor Execution Lead under Wave 2. The demo has no separate logins for these roles. The prototype identifies owners for planning review. The site retains release authority.

---

## Unit 5A World-Model Context Card (Prime Any AI Agent Once)

Use the synthetic context card with an AI agent only if you want help drafting a sample. Check every tag, area, assumption and estimate against the PPC records before entering anything. The ready-made samples work offline.

```text
You are generating synthetic turnaround planning inputs for Pearland Petroleum Corporation Refinery A, Unit 5A Diesel Hydrotreater (event TAR-5A-2028, 28-day planned outage).

STRICT RULES:
1. Synthetic names only: never use any real oil company, consultancy, real refinery city, or real person name.
2. Use ONLY valid Unit 5A 510-series equipment tags, areas, envelopes, and allowed form choices listed below.
3. Keep all pressures, temperatures, and failure modes physically consistent with a diesel hydrotreater.

UNIT 5A PROCESS BASIS & EXACT AREA MAP:
- Design feed of 42,000 BPSD (60,000 BPSD nameplate), 85% SR diesel / 15% LCO, 1.35 wt% sulfur, API 33.8.
- Area 510-A (Feed): FL-5101A, FL-5101B, D-5101, P-5101A, P-5101B (charge pumps 4.5 -> 98.5 barg, 956 kW).
- Area 510-B has the R-5101 guard reactor and R-5102 main reactor. Use Operating month in Baseline and KPIs for World Model v2 temperatures, diesel sulfur and estimated catalyst life. Only R-5102 controls the estimate. Leave missing values as Not established.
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
2. **Matching lab** compares recorded results on these 200 examples. `Code only` scored `191/200` with two wrong proposals and `14` abstentions. Seven of those abstentions were correct. `Code then AI` and `AI on everything` each scored `200/200`, including the seven requests best left unresolved. A correct proposal still needs human review. These scores describe a fixed exercise.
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
1. Open **Clusters & cut line** and select **Duplicate pairs**. Compare both requests in `DUP-01`. The count changes with the matching mode and the current list. Check which items represent the same work before combining them.
2. Inspect a pending setup near `E-5101B` or `ENV-510-02`.
3. Open **Isolation (6)**, **Scaffold (7)** or **Access (3)** in the starting exercise. Add **Sample 2** as your rationale for a bundle near `E-5101B`, then select **Confirm**. Check the validation state.
4. The preview ranks mandatory work first, then discretionary jobs by RIPT score and direct cost or hours per point. The Twin charges each shared setup once and allocates that estimate across its included jobs. IMPACT Web retains the original direct job estimates.
5. Switch the **Budget ($)** target from $10M to $16M, $20M and $22M. A $10M budget falls $5,932,660 short of the required work. At $16M, the estimate fits but four crafts still exceed capacity. Choose **Man-hours** to inspect the labor limits.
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

- **What just happened?** The planner recorded a judgment. The estimate counts each active setup once. Confirming a bundle alone cannot establish savings.
- **Workshop gap closed:** Solves `31-f4` (duplicates and shared setups) and previews `31-f3` / `31-d8` (set-level DRB what-if modeling).

---

## Lab 5: DRB Challenge, Cold Eyes Gates & Freeze

- **Role to switch to:** DRB Member (`P. Review-Board`) -> TAR Manager (`M. Turnaround`)
- **Goal:** Experience stale-decision protection, verify Cold Eyes readiness, and lock the frozen work list (`FRZ-EX-DEMO-V1`).

### Steps
1. In **IMPACT Web**, switch role to `P. Review-Board`, open **Review queue**, pick a candidate item, and record a DRB recommendation (**Recommend accept**).
2. Switch role to `M. Turnaround` and record final **Accept** on that item.
3. Open that same work request's edit drawer, adjust its scope description or craft hours slightly, and click **Save**. Confirm it immediately flips to **`Needs re-review`** in **Review queue** so stale approvals cannot hide edits. Re-approve it as `M. Turnaround`.
4. In the Twin open **Baseline & KPIs** and the **Cold Eyes 5-gate readiness checklist**. Check 95% tag matching, shutdown work, designated repair requests, T-18 IFC drawings and the review of duplicate pairs and shared bundles. IMPACT Web can freeze a list while readiness checks remain open. The board records its decision separately.
5. Return to **IMPACT Web** **Review queue**, complete DRB sign-off (or use **Simulate DRB accept all**), and click **Freeze work list** (`FRZ-EX-DEMO-V1`). Confirm pre-freeze edit buttons lock immediately.

- **What just happened:** IMPACT Web recorded the frozen list and the version of each request. Check readiness separately in the Twin.
- **Workshop gap closed:** Solves `31-f5` (disciplined DRB challenge and immutable scope freeze).

---

## Lab 6: Post-Freeze Late Scope & Write-Through

- **Role to switch to:** Admin (`A. Facilitator`) or TAR Manager (`M. Turnaround`) to toggle write-through -> Discipline Planner (`J. Planner`) to submit from Twin -> TAR Manager (`M. Turnaround`) to approve in IMPACT Web
- **Goal:** Raise the planted post-freeze discretionary Change Request on `C-5101` from the Twin, review read-only **One-In, One-Out** offset suggestions, approve it in IMPACT Web, and verify the read-only fallback when write-through is OFF.

### Steps
1. Confirm **`Twin write-through`** is **ON** (it starts ON by default; Admin in **IMPACT Web** -> **TAR Controls** or `M. Turnaround` via the IMPACT Web top-bar toggle can turn it OFF anytime to demonstrate read-only fallback).
2. Open Digital Twin as **`J. Planner`** (or `Admin (All actions)`), select **`C-5101`** (Product Stripper, Area `510-G`, `ENV-510-06`) on **Plot plan** (or use **Raise change request (C-5101 N3)** on **Baseline & KPIs**).
3. Read **One-In, One-Out** suggestions as prompts for review. Only the original column example in EX-DEMO suggests 140 h and $32,900. Enter the schedule impact separately. Use zero only for the sample assumption of no extra days. Other exercises require all three estimates.
4. Review **Sample 3**. Check the title and equipment. Enter incremental hours, cost and **Schedule impact in days**. Confirm the driver, include the assumptions in your reason and select **Submit to IMPACT Web**.
5. In **IMPACT Web** open **Change requests** as `M. Turnaround`. Check and approve the pending `CR-5A-*` in the rehearsal. Select **Sync now** in the Twin. Approved growth increases by 140 h. If you started after the scripted +4,020 h run, the total becomes +4,160 h.
6. Finally, toggle **`Twin write-through`** back to **OFF** and reopen **Raise change request** in the Twin to confirm IMPACT Web refuses delegated raises in read-only mode and offers a copyable text block instead.

#### Prompt 3 (Copy for any AI agent)
```text
Using only the synthetic Unit 5A records and the N3 email, draft a change request for C-5101. State what needs verification. Ask for any missing estimates. Never book setup time as a saving.
Use the seven fields from the exercise.
- Change request title
- Equipment text
- Incremental hours (whole hours)
- Incremental cost (USD)
- Schedule impact in days
- Mandatory driver (true or false)
- Reason and twin evidence (editable) with the source, assumptions and open questions
```

#### Sample 3 (Ready to paste directly; aligns with `email-01-c5101-nozzle-n3-late-add.eml`)
```text
Change request title: Add discretionary nozzle N3 on product stripper C-5101 while open
Equipment text: C-5101
Incremental hours: 140
Incremental cost (USD): 32900
Schedule impact in days: 0
Mandatory driver: false
Reason and twin evidence (editable): Workshop example from email-01-c5101-nozzle-n3-late-add.eml. The 140 h estimate assumes C-5101 shares entry and setup in ENV-510-06. Confirm overlap and the zero-day assumption with the scheduler. The 420 h reference is unverified.
```

- **What just happened?** `J. Planner` proposed a change and `M. Turnaround` approved it. Turning write-through off keeps the text available for manual entry.
- **Workshop outcome.** The exercise tracks approved hours after freeze (`31-f5`). No comparable peer period is available for ranking.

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

On **Plot plan**, **Clusters and cut line**, **P&ID**, and **Plant graph**, click **Ask this page** in the Explore bar to open **Ask the Twin** locally on that view (no external AI call). On the other eight views, click **Query graph** in the Explore bar to jump to **Plant graph** and run a live Text-to-Cypher query.

- **Goal:** Query Unit `5A`'s plant graph in plain English using deterministic quick queries, interactive **Text-to-Cypher** examples on the **Graph** tab, and **`Query graph`** executed locally in the browser's **Relate WASM** graph (using the configured external AI chat endpoint when `DECIDER_API_KEY`, `DECIDER_CHAT_URL`, and `REASON_MODEL` are set and the caller is authorized with an admin sign-in in open-demo mode or a signed-in Issued Account in private exercises, or the local deterministic Text-to-Cypher translator otherwise), plus **`Explain with AI`**.

### Steps
1. In the **Digital Twin**, press `Cmd+K` (or `/`) to focus the **Explore** bar.
2. First click a deterministic **Quick query** (for example, `What shares isolation envelope ENV-510-02 with E-5101B?`) and click **Explore**. Notice it runs instantly offline via a named read-only template with zero AI calls and displays the Cypher query.
3. From a view outside the **Ask the Twin** drawer (such as **Review** or **Trace**), paste **Sample 5** (or a fresh question from **Prompt 5**) into the **Explore** bar and click **`Query graph`**, or open the **Graph** tab and click a one-click example in the **Text-to-Cypher** panel. Watch the translator (the configured external AI chat endpoint when enabled and authorized for the caller, or the local deterministic translator for supported Unit `5A` patterns otherwise) generate one read-only openCypher query, verify the `Read-only syntax checked` badge and `LIMIT <= 100` cap (`50` default), and see **Relate WASM** execute it in-browser with clickable Unit `5A` result cells.
4. On the **Graph** tab, inspect the instant deterministic summary banner; when external AI is configured and the caller is authorized (admin sign-in in open-demo mode, or a signed-in Issued Account in private exercises), click **`Explain with AI`** (then **`Refresh AI note`**) to read the plain-English narration of the active subgraph. Click **Explore in Neo4j** -> **Copy Cypher** to inspect the exact query in Neo4j Browser.

#### Prompt 5 (Copy for any AI agent)
```text
Using the Unit 5A World-Model Context Card, write 3 plain-English turnaround planning questions I can paste directly into the Digital Twin's Explore bar (Query graph button) or Graph Query panel to query equipment, isolation envelopes (ENV-510-01 to ENV-510-06), high-RIPT work requests (RIPT >= 20), or connected boundary valves across Unit 5A.
Keep each question concise (one sentence) and focused on read-only discovery.
```

#### Sample 5 (Ready to paste into the Explore bar (`Query graph`) or **Graph Query** panel)
```text
Which Unit 5A equipment tags in isolation envelope ENV-510-02 have mandatory work requests with RIPT score 20 or higher?
```

- **What just happened:** Deterministic Quick queries answered common turnaround graph questions offline with zero AI calls. When external AI is configured and the caller is authorized (admin sign-in in open-demo mode, or a signed-in Issued Account in private exercises), the non-decision language model translated broader English questions into validated read-only Cypher (`LIMIT <= 100`, default `50`) executed safely inside browser Relate WASM.
- **Workshop gap closed:** Solves `31-d1`..`31-d4` ad-hoc scope investigation without requiring turnaround planners to memorize Cypher syntax.
