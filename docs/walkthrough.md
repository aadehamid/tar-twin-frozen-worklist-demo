# System Walkthrough Guide: Unit 5A 3.1 Frozen Work List

Use this guide to follow one planning decision and the records behind it. The chapters explain the original workshop, the features in the current prototype and the decisions that still belong to a site.

Use this guide to understand:
- What each screen does during turnaround preparation.
- Which Workshop 3.1 pain points and System Inventory requirements (`31-*`, `41-*`, `42-*`) it solves.
- Where the demo delivers **Release 1 built** capability, where it previews **Beyond Release 1 preview** capability, and what remains **Wave 2 deferred**.

Want to practice hands-on by switching roles and entering new data? Open the companion [Day-in-the-Life Workbook](workbook.md) (`/workbook.html`).

---

## Present the turnaround in three decisions

Start with the original 200 requests in EX-DEMO on April 1, 2028 (T-0). Use the recorded proposals. March 15 was the freeze target. Only a freeze record in IMPACT Web locks the list. The budget comparison changes no records. The links open the original exercise. Sign in with the access assigned to you.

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

## Pearland Petroleum Corporation (PPC): Physics-Informed Refinery & Turnaround Context

### How PPC stays physically and formally consistent

**Pearland Petroleum Corporation (PPC)** is an executable synthetic refinery world model built on closed process physics and layered verification rather than disconnected mock tables. Every equipment tag, P&ID connection, isolation boundary, operating limit, and financial driver is checked by ontology shapes, engineering schemas, and property tests in CI, paired with bounded formal workflow specs so drawings, blind lists, emails, and work requests stay consistent as data changes.

### The turnaround demo (`TAR-5A-2028`)

Unit 5A has a 60,000 BPSD nameplate and a 42,000 BPSD design case. Pearland Refinery A is preparing a `28`-day, `$22M` turnaround (`TAR-5A-2028`). `6` discipline teams have submitted `200` candidate work requests in free text, including field nicknames, duplicates, shared isolation setups, and wrong-unit traps. IMPACT Web and the Unit `5A` Digital Twin work together to turn that messy intake into an auditable `3.1` Frozen Work List and govern late post-freeze scope growth.

---

## Chapter 1: System Map, Roles & Full 3.1 Traceability Crosswalk

### Why two applications work together

In turnaround preparation, teams need a clean separation between **governance** and **engineering context**:

- **IMPACT Web (`/impactweb/`) is the system of record.** Discipline groups submit work requests with free-text equipment descriptions, planners review supporting documents, the DRB records Fit-to-Frame, Challenge, and Accept/Defer decisions, and the TAR Manager locks the frozen work list (`FRZ-EX-DEMO-V1`). After freeze, every late addition or scope change goes through formal Change Requests.
- **Unit 5A Digital Twin (`/twin/`) is the spatial, relational, and scenario workspace.** It reads from IMPACT Web (with delegated post-freeze change-request write-through ON by default, toggleable OFF in IMPACT Web for strict read-only mode), resolves messy free-text entries onto real Unit `5A` assets, maps work onto an interactive 2D plant layout and five ISA 5.1 P&ID sheets, spots duplicates and shared scaffold/isolation bundles, previews budget and man-hour cut lines, and tracks post-freeze scope growth.

### Data foundation: structured deterministic data vs unstructured and visual documents

All structured plant and turnaround records are deterministic synthetic data for Pearland Refinery A `Unit 5A`. PPC authors the read-only plant baseline vendored under `data/upstream/unit5a-v1/plant/` (`32` major equipment items, `30` PSVs, `120` valves with `112` isolation boundary valves across `ENV-510-01` to `ENV-510-06`, `143` instruments, `70` piping segments) and the `18` observable Stage 1 to 3 supporting documents under `data/upstream/unit5a-v1/context/` (including `unit-5a-master-blinds-list.csv`). TAR generates the `200` candidate work requests and turnaround scenario records under `data/scenario/`, using those equipment identities. Only the World Model v2 bundle supplies operating readings.

Alongside the structured records, five interactive ISA 5.1 P&ID sheets (`510-PID-001` through `510-PID-005` under `data/scenario/dexpi/`) and the `18` vendored supporting documents (four TAR operational emails, five TAR and lookback PDFs, the Master Blinds List CSV, and the eight Stage 2 PPC-018 artifacts: one each of DOCX, Plotly HTML, XLSX, PPTX, VTT, EML, PDF, and OT JSON) provide cross-checked engineering context.

### Turnaround roles (6 roles across 11 seeded personas)

| Role | Seeded persona(s) | Primary screens | Core responsibility & boundaries |
|---|---|---|---|
| Source Group Lead (`source_group`) | `R. Fixed-Equip`, `S. Rotating`, `K. Inspection`, `D. Operations`, `L. Projects`, `T. Instrumentation` | IMPACT Web `Work requests`, `Documents`, `Change requests` | Submit and edit discipline scope for their own source group only, defend items at Challenge and DRB, and raise late post-freeze change requests |
| Turnaround / Discipline Planner (`planner`) | `J. Planner` | Both apps (`Review`, `Clusters & cut line`, `Plot plan`, `P&ID`, `Trace`) | Screen at Fit-to-Frame, confirm ambiguous equipment matches, resolve duplicate pairs, validate shared-setup bundles, prepare cut-line options, and submit Twin write-through Change Requests |
| DRB Member (`drb_member`) | `P. Review-Board` | IMPACT Web `Review queue`; Twin `Clusters & cut line`, `Baseline & KPIs` | Challenge non-mandatory work, compare cut-line scenarios, and record DRB recommendations (Recommend Accept or Defer) |
| TAR Manager (`ta_manager`) | `M. Turnaround` | IMPACT Web `Review queue`, `Change requests`; Twin `Baseline & KPIs` | Record final decisions, toggle `Twin write-through` from the IMPACT Web top bar, verify Cold Eyes readiness gates, click **Freeze work list**, and approve or reject post-freeze Change Requests |
| Observer / Stakeholder (`viewer`) | `V. Observer` | Both apps (read-only) | Read-only visibility for site leadership, steering committee, Cold Eyes reviewers, and audit observers; cannot create sandboxes or modify data |
| TAR Lead / Facilitator (`facilitator`) | `A. Facilitator` (`A. Lead (TAR Lead / Admin)` in the persona menu) | IMPACT Web `TAR Controls`; both apps via role switcher | Run isolated rehearsal scenarios, advance governance clock stages, fire field injects, toggle `Twin write-through`, and reset or clean up sandboxes (admin-locked on shared deployments) |

The workshop grouped the Turnaround Scheduler, Materials / Kitting Coordinator and Field / Contractor Execution Lead under Wave 2. The demo has no separate logins for these roles. The prototype identifies owners for planning review. The site retains release authority.

### Master 3.1 Traceability Crosswalk

| Inventory / Workshop ID | Capability | Status | Where to see it |
|---|---|---|---|
| `31-f1` | Consolidate scope across 6 discipline groups into one register | **Release 1 built** | IMPACT Web `Dashboard`, `Work requests (200)` |
| `31-f2` | Resolve free-text equipment descriptions to real Unit `5A` tags with human review | **Release 1 built** | Twin `Trace`, `Review`, `Matching lab` |
| `31-f3` / `31-d8` | Compare jobs, hours, costs and shared setups at each target | **Beyond Release 1 preview** | `Scope` and `Clusters & cut line` |
| `31-f4` | Check duplicates and shared setups | **Release 1 built** | Twin `Clusters & cut line`, starting at `DUP-01` |
| `31-f5` | Immutable frozen work list, Cold Eyes 5-gate readiness, and late-scope governance | **Release 1 built** | IMPACT Web `Review queue`, `Change requests`; Twin `Baseline & KPIs`, `Freeze audit` |
| `31-d1`..`31-d4` | Equipment master, 2D plot plan, linked P&IDs, and isolation envelopes | **Release 1 built** | Twin `Plot plan`, `P&ID`, `Graph` |
| `31-d5`..`31-d7` | Supporting evidence library (emails, RBI/API 571 briefs, lookback, blinds list) | **Release 1 built** | Read-only `Documents` drawer in both apps |
| `41-f1`..`41-f3` | Site authoring and material staging | **Wave 2 deferred** | Prototype in `Work pack` and `Job Packs & Risk`. Live package authoring and verified staging remain open. |
| `42-f1`..`42-f2` | Production schedule and progress integration | **Wave 2 deferred** | Prototype in `Shift` and `Execution & Ledgers`. Live progress, clearance and production scheduling remain open. |

---

## Chapter 2: IMPACT Web Part 1 - Scope Intake, Register & Supporting Documents

### What users see and click

1. **Dashboard:** Shows total candidate work requests (`200`), hours and cost totals, and breakdowns by Unit `5A` Area (`510-A` through `510-G`) and Source Group (`Fixed Equipment`, `Rotating`, `Inspection`, `Operations`, `Projects`, `Instrumentation`). Clicking any area or discipline card jumps straight to the filtered register.
2. **Work requests (`200`):** Searchable, filterable table showing each request's ID, title, raw free-text `Equipment text`, area, RIPT score (`8..25`), mandatory flag, hours/cost, and status.
3. **Work Request edit drawer:** Clicking any row opens its full scope description, craft-hour breakdown, RBI/API 571 damage mechanism, NII candidate flag, T-18 IFC status, 2025 Lookback temporary repair link, challenge comments, and a **View in twin** deep link that opens that exact item in the Digital Twin.
4. **+ New work request:** Lets a discipline engineer or planner submit a new candidate work request before freeze, keeping the `Equipment text (free text)` field intentionally open just like real turnaround intake.
5. **Read-only Documents drawer:** The eight Stage 2 documents, the catalyst memo and the inspection brief are archive downloads. The other records open in the register.
   - `email-01-c5101-nozzle-n3-late-add.eml` (discretionary late nozzle N3 addition request)
   - `email-02-k5101-dry-gas-seal-late-add.eml` (recycle compressor dry gas seal alert)
   - `email-03-online-executable-downtime-reject.eml` (challenge rejecting online-executable work from TAR)
   - `email-04-d5102-late-capital-missing-ifc.eml` (capital tie-in missing T-18 IFC package)
   - `brief-api510-inspection-d5102-a5101-c5102.pdf`, `lookback-2025-unit5a-phase7.pdf`, `memo-wm3-catalyst-eor-r5101-r5102.pdf`, `minutes-drb-scope-challenge-tar5a.pdf`, `report-e5101-exchanger-fouling-ep.pdf`, and `unit-5a-master-blinds-list.csv`.

### How we solve this gap technically

- **Zero intake friction (`31-f1`, `31-f2`):** Real discipline teams resist rigid tag pickers during early scope collection. IMPACT Web keeps free-text intake intact while passing structured RBI, lookback, and IFC metadata to the Twin on sync.
- **Fail-closed synthetic guardrail:** Every text input passes through a server-side synthetic filter (`filter.py`) that blocks prohibited real company/consultancy/site names and non-Unit-5A tag shapes with HTTP `422`. Membership against the exact Unit `5A` equipment master is then validated by the Digital Twin matcher.

---

## Chapter 3: IMPACT Web Part 2 - Role Switching, DRB Challenge, Freeze & TAR Controls

### Switching roles from the header

You can test turnaround roles from a single browser session using the exact menu for your mode and app:
- **IMPACT Web `Active persona` menu (local / open-access mode):** Switches across all `11` seeded personas: all six Discipline Leads (`R. Fixed-Equip`, `S. Rotating`, `K. Inspection`, `D. Operations`, `L. Projects`, `T. Instrumentation`), Planner (`J. Planner`), DRB Member (`P. Review-Board`), TAR Manager (`M. Turnaround`), Observer (`V. Observer`), and Facilitator / Admin (`A. Lead (TAR Lead / Admin)`). On single-sign-on (`AUTH_MODE=exe`) deployments, `Active persona` is hidden and each signed-in user receives their assigned exercise membership.
- **`Acting as role` menu (TAR Lead / Admin accounts in both IMPACT Web and Digital Twin):** Previews six role scopes (`Admin (All actions)`, `TAR Manager`, `Discipline Planner`, `Fixed Equipment Lead`, `DRB Member`, and `Viewer (Read-only)`).
- **Digital Twin sign-in (local mode):** The Twin has no `Active persona` dropdown; its sign-in modal switches between `j.planner@demo.local`, `ta.manager@demo.local`, and `facilitator@demo.local`.
- Every button, permission check, and audit trail entry enforces the selected role immediately.

### Review queue, stale decision protection, freeze, and change requests

1. **Review queue:** Filter items by Fit-to-Frame, Challenge, or DRB stage. A DRB Member can record a recommendation; the TAR Manager records final Accept or Defer decisions.
2. **Stale decision protection (`Needs re-review`):** If a work request's scope, hours, or equipment text is edited *after* a decision was recorded, its version increments and the item automatically flags **`Needs re-review`** in IMPACT Web's Review queue so stale approvals cannot slip into freeze.
3. **Freeze work list (`FRZ-EX-DEMO-V1`):** Once decisions are recorded, the TAR Manager locks the baseline snapshot. Pre-freeze direct edits close immediately.
4. **Change requests & `Twin write-through`:** Post-freeze additions or removals enter as pending Change Requests (`CR-5A-*`) requiring TAR Manager approval. **`Twin write-through` defaults to ON**, letting `J. Planner` (or Admin) start IMPACT Web's own pending change-request workflow directly from the Twin (it never writes scope decisions back). Presenter opening line: *"The switch is on so you can see the loop. Release one ships read-only, and I will turn it off in a moment."* Admin in `TAR Controls` or `M. Turnaround` via the IMPACT Web top-bar toggle can switch `Twin write-through` OFF at any time to demonstrate strict Release One read-only isolation (showing copyable prefilled text instead).

### TAR Controls: what each sandbox action does

In `TAR Controls` (accessible to Facilitator / Admin accounts), each button changes live turnaround state inside an isolated sandbox:

- **Create scenario (`EX-PLAN-*`):** Spawns a brand-new, separate turnaround exercise inside the same app with its own ID, its own stage clock (starting at `candidate_list`), its own work requests, DRB decisions, freeze snapshot, change requests, and Twin graph slice. Your live `EX-DEMO` data stays untouched. You choose its starting scope:
  - `full`: clones all `200` Unit `5A` candidate work requests for a full rehearsal.
  - `partial`: seeds a smaller starter set for a fast tabletop workshop.
  - `blank`: starts with `0` work requests so a team can enter scope from scratch.
- **Advance clock:** Moves that scenario forward along the turnaround lifecycle (`candidate_list` -> `fit_to_frame` -> `challenge` -> `drb` -> `freeze` -> `t_minus_9` -> `t_minus_6` -> `t_minus_3` -> `t_minus_1` -> `closed`). Governance rules follow the clock: for example, the clock cannot pass `freeze` until the TAR Manager actually freezes the work list, and pre-freeze edits lock once frozen.
- **Apply inject (Library or Custom):** Fires a realistic mid-planning surprise (logged once per scenario for audit) by mutating live scenario data based on its `action_kind`:
  - `work_request` (for example, `INJ-RETIRED-TAG`, `INJ-RESUBMIT-DUP`, or a custom inject): inserts a new candidate `WorkRequest` (`WR-5A-0201+`) into IMPACT Web so the Twin sync picks it up and tests matching, duplicate detection, or retired-tag rejection. Note: custom `Candidate request` injects use generic Area `510-A` defaults; use library injects or `+ New work request` when specific equipment identity or IFC metadata is required.
  - `budget_cut` (for example, `INJ-BUDGET-CUT-10`): reduces the scenario's turnaround budget target by `10%` before DRB so the cut line recalculates immediately.
  - `comment` (for example, `INJ-HOTWORK-CLASH`, `INJ-DEFER-STRIPPER`): posts a challenge note onto the relevant equipment's work request (`E-5101B` or `C-5101`) so planners have to respond or override a bundle.
  - `change_request` (for example, `INJ-UT-THINNING`, or a post-freeze custom inject): creates a pending mandatory post-freeze `ChangeRequest` (`CR-5A-*`) with hours, cost, and schedule impact for TAR Manager review.
- **Reset / Clear scenario:** Wipes all edits, decisions, injects, and freeze records inside that sandbox and restores its starting fixture cleanly in one click, without affecting any other scenario.

---

## Chapter 4: Digital Twin Part 1 - Interactive 2D Plant Layout, Linked P&IDs, Graph & Explore

### Interactive 2D plant layout (`Plot plan`)

The `Plot plan` overlays turnaround work onto Unit `5A`'s top-down equipment layout across areas `510-A` through `510-G`. Switch layers to color equipment by:
- **`Match status`** (confirmed, proposed, needs review, unmatched)
- **`Clusters`** (shared scaffold, isolation, and crane/access bundles)
- **`Cut line`** (inside or outside the estimate)
- **`Post-freeze changes`** (approved and pending late scope additions)

Clicking any tag (such as `E-5101B`, `R-5101`, or `C-5101`) opens its equipment panel with linked work requests, supporting documents, and direct jumps to its P&ID sheet or Graph neighborhood.

> **Interactive 2D plant layout boundary (what 2D supports vs what 2D does NOT establish):**
> - **Useful for:** seeing where work is concentrated, spotting nearby jobs for shared scaffold or isolation review, opening equipment-linked work orders and drawings, and flagging areas that need field assessment.
> - **Not established by a 2D layout alone:** checking vertical clearances, validating crane movements or lift paths, confirming exchanger bundle-pull clearances, or detecting 3D physical clashes. A P&ID is linked as a process reference, never a substitute for physical layout or field verification.

### Linked ISA 5.1 P&ID sheets (`P&ID`)

All five Unit `5A` sheets (`510-PID-001` through `510-PID-005`) are interactive vector drawings and first-class `:PidSheet` nodes in the plant graph. Selecting an equipment tag or isolation envelope (`ENV-510-01` to `ENV-510-06`) highlights equipment in cyan and highlights **that active envelope's boundary valves present on the loaded sheet** in amber (out of `112` boundary valves across all six envelopes). Click **Open sheet in Relate graph** in the P&ID sidebar to inspect that sheet's connected equipment, PSVs, spanning isolation envelopes, peer P&ID sheets linked via off-page connectors, supporting documents, and active turnaround work requests.

### In-browser plant graph (`Graph`) and plain-English `Explore` bar

On **Plot plan**, **Clusters and cut line**, **P&ID**, and **Plant graph**, click **Ask this page** in the Explore bar to open **Ask the Twin** locally on that view (no external AI call). On the other eight views, click **Query graph** in the Explore bar to jump to **Plant graph** and run a live Text-to-Cypher query.

- **`Explore` bar (`Cmd+K` or `/`):** Type plain-English questions or click deterministic **Quick queries** to filter equipment, isolation envelopes, duplicates, or budget cut lines with zero external AI calls. Clicking **`Query graph`** on views outside the **Ask the Twin** drawer (or using the interactive **Text-to-Cypher** panel on the **Graph** tab with one-click example prompts) translates English questions into a strictly validated read-only Cypher query (explicit `LIMIT` capped at `100`, defaulting to `50` when omitted, write clauses blocked) and runs it immediately inside the browser's Relate WASM graph. When external AI is enabled and configured (`DECIDER_API_KEY`, `DECIDER_CHAT_URL`, and `REASON_MODEL`), live translation requires an admin sign-in in open-demo mode or any signed-in Issued Account in private exercises (and fails closed if external AI returns unsafe Cypher); otherwise, the UI uses the local deterministic translator for supported Unit `5A` patterns and shows an access note or source badge.
- **`Graph` view:** Renders four built-in views locally in a browser Web Worker with an instant deterministic summary banner and an interactive **Text-to-Cypher** panel (with clickable equipment, P&ID sheet, envelope, and work-request result cells): **Equipment neighborhood** (including its `:PidSheet` and linked `:Document` nodes), **P&ID sheet context** (equipment, PSVs, spanning envelopes, connected peer sheets via off-page connectors, supporting documents, and scope items on `510-PID-001`..`510-PID-005`), **Work request chain**, and **Isolation envelope closure**. Clicking a P&ID or Document node jumps straight to the P&ID viewer or Documents drawer. When external AI is configured, click **`Explain with AI`** (then **`Refresh AI note`**) for a plain-English narration of the current subgraph (requires an admin sign-in in open-demo mode, or a signed-in Issued Account in private exercises); click **`Explore in Neo4j`** -> **`Copy Cypher`** to inspect the same query against the master Neo4j graph.

### How we solve this gap technically

- Connecting equipment, P&ID coordinates, and isolation envelopes inside a single plant graph eliminates manual cross-referencing across spreadsheets and static PDF drawings (`31-d1`..`31-d4`).
- Ad-hoc plain-English queries pass through a deterministic read-only Cypher validator (`LIMIT <= 100`, default `50` when omitted) and execute inside an isolated browser WebAssembly copy of the graph, so exploratory questions cannot alter master data.

---

## Chapter 5: Digital Twin Part 2 - Solving Free-Text Equipment Identity

Real turnaround work lists mix clean tags (`E-5101B`), spacing typos (`e 5101 b`), unit-prefixed tags (`510-HV-5103`), field shorthand (`feed eff exchanger middle shell` on `WR-5A-0147`), and dangerous wrong-unit or retired tags (`E-4101B` from Unit 4A, `K-201` from Unit 4B, `P-5301A` from Unit 5C, `E-5099`, `PSV-5099`).

### Where to inspect identity resolution

1. **`Trace`:** Pick any work request (try `WR-5A-0147`) to view IMPACT Web's original free text side-by-side with the Twin's step-by-step matching pipeline, candidate scores, and final resolved tag.
2. **`Review`:** Shows only uncertain or ambiguous matches needing human sign-off. Planners confirm or override a tag to cross the **`95%` readiness gate** before freeze. Wrong-unit and retired tags never auto-match silently.
3. **Matching lab** compares recorded results on these 200 examples. `Code only` scored `191/200` with two wrong proposals and `14` abstentions. Seven of those abstentions were correct. `Code then AI` and `AI on everything` each scored `200/200`, including the seven requests best left unresolved. A correct proposal still needs human review. These scores describe a fixed exercise.

### How we solve this gap technically (3-tier architecture)

1. **Tier 1 - Deterministic code first (zero AI calls):** Normalizes case, spacing, and unit prefixes and checks exact Unit `5A` tags plus known CMMS/TLM aliases. Fast, repeatable, and auditable.
2. **Tier 2 - Bounded AI decision model second:** Called *only* when deterministic rules are uncertain (using recorded evaluation fixtures for seeded Unit `5A` items, or live calls when external AI is configured; fresh unmatched requests fall back to deterministic fuzzy proposals under default offline `Sync now`). Instead of generating free text that could hallucinate a tag, the decision model chooses strictly from real Unit `5A` candidate tags narrowed by the plant graph (plus an explicit "no match / wrong unit" option) and routes low-confidence proposals to the human `Review` queue.
3. **Tier 3 - Non-decision explanation model third:** When live external AI is enabled, configured (`DECIDER_API_KEY`, `DECIDER_CHAT_URL`, and `REASON_MODEL`), and authorized for the caller (admin sign-in in open-demo mode, or any signed-in Issued Account in private exercises), writes plain-English match rationales on `Trace` (recorded offline fixtures carry decision-model scores without pre-generated explanation text), narrates graph neighborhoods via **`Explain with AI`**, and translates ad-hoc English questions into read-only Cypher via **`Query graph`** (and the **Graph** tab's **Text-to-Cypher** panel). It never selects or overrides an equipment tag.

---

## Chapter 6: Digital Twin Part 3 - Shared-Setup Clusters, Duplicates & Cut-Line Ranking Preview

### Duplicate pairs and shared-setup clusters (`Clusters & cut line`)

- Open **Clusters & cut line** and select **Duplicate pairs**. Compare both requests in `DUP-01`. The count changes with the matching mode and the current list. Check which items represent the same work before combining them.
- The original 16 shared setups comprise six isolation, seven scaffold and three access groups. The Twin computes them from isolation envelopes, elevation, proximity and crane areas. Use **Confirm** or **Reject** to record the planner’s judgment. The preview counts each active setup once, even while its validation is pending.

### Exact Cut-Line Criteria (What goes IN vs OUT)

In the cut-line ranking and shared-setup preview:
- Above the line means the preview includes the job. A separate decision in IMPACT Web determines the frozen list.
- Below the line means the job remains a proposal for review. The cut does not authorize a deferral.
- **Ranking order:**
  1. **Mandatory floor first** (safety, regulatory, integrity, and 2025 Lookback temporary-repair expiry locks cannot be silently cut).
  2. **Highest RIPT risk score next** (`8` to `25`, highest risk-priority items stay above the line first).
  3. **Lowest direct cost or hours per RIPT point** as the efficiency tie-breaker.
  4. The estimate counts each active candidate setup once, regardless of planner confirmation. IMPACT Web keeps each job’s original estimate. A planner can inspect the allocation before confirming a bundle.

### Live controls and interactive warnings

- Switch the **Budget ($)** target from $10M to $16M, $20M and $22M. A $10M budget falls $5,932,660 short of the required work. At $16M, the estimate fits but four crafts still exceed capacity. Choose **Man-hours** to inspect the labor limits.
- **Force-exclude or force-include** any item: force-excluding `WR-5A-0001` on `R-5101` fires **critical-path** and **mandatory override** warnings; force-excluding a lookback-linked request such as `WR-5A-0157` (`TR-510-01` temporary clamp on `510-P-0412`) fires the **2025 Lookback repair expiry lock** warning; splitting a co-isolated pair fires **broken bundle** and **knock-on isolation** warnings.
- Click **`Save cut-line option`** and **`Color cut line on plot plan`** to project above-the-line vs below-the-line scope onto the 2D layout.

> **Preview scope for `31-f3` and `31-d8`.** The comparison leaves the individual work estimates, approvals and issued schedule unchanged. Confirm the craft plan before committing to a date.

---

## Chapter 7: Digital Twin Part 4 - Cold Eyes Readiness, Frozen Baseline, Value & Freeze Audit

### `Baseline & KPIs`

1. **Cold Eyes 5-gate readiness checklist.** Check 95% tag matching, shutdown work, designated repair requests, T-18 IFC drawings and the review of duplicate pairs and shared bundles. IMPACT Web can freeze a list while readiness checks remain open. The board records its decision separately.
2. **Post-freeze growth.** Compare approved changes with the frozen hours. Pending changes stay separate. Without a comparable period the Twin cannot rank the result against other turnarounds.
3. **Planning economics.** The Twin shows the dated PPC margin to the cent when the role has the issued estimate. The workshop also shows a $2.0M/day placeholder, labeled `SCENARIO_ASSUMPTION`, and a $2.5M illustration. Both are unvalidated assumptions. A change in labor hours does not establish a shorter outage.
4. **Engineering evidence.** Choose Operating month on Baseline and KPIs. Check World Model v2 readings for the guard reactor R-5101, main reactor R-5102 and diesel sulfur at AI-5102. Only the main reactor controls the remaining life estimate. View operating trends opens R-5102 at that month. An unavailable reading or estimate displays as Not established. Review the RBI, NII and T-18 indicators. One-In, One-Out suggestions are read-only.
5. **`Raise change request`:** When `Twin write-through` is ON, `J. Planner` (or Admin) raises a prefilled Change Request directly from an asset (with shared-setup context and read-only One-In, One-Out suggestions); when OFF, the modal stays read-only and offers a one-click copy block for manual entry in IMPACT Web.
6. **Check the plan.** Open **4.1 Work packages** or **4.2 Execution plan and logistics** at the selected evidence date. Review the illustrative pack and schedule before considering live integration.

### `Freeze audit`

Displays the **first 40 chronological recorded events** (clock steps, rehearsal injects, freeze snapshots, review decisions, and Change Request outcomes) for Cold Eyes and Phase 7 Lookback reviews. Stale **`Needs re-review`** flags are shown and resolved directly in IMPACT Web's **Review queue**.

---

## Chapter 8: Complete Traceability Scorecard & Carried-Forward Gaps

### System Inventory Group Scorecard

| Group | Focus area | Coverage in this demo |
|---|---|---|
| Group 01 | Scope intake, free-text normalization, and tag governance | **Release 1 built** (`IMPACT Web` + `Trace` + `Review` + `Matching lab`) |
| Group 02 | 2D spatial layout, interactive P&IDs, isolation envelopes, and plant graph | **Release 1 built** (`Plot plan` + `P&ID` + `Graph` + `Explore`) |
| Group 03 | Duplicate detection, shared-setup bundling, and set-level cut line | **Release 1 built** + **Beyond Release 1 preview** for what-if cut line (`Clusters & cut line`) |
| Group 04 | DRB challenge, Cold Eyes readiness, immutable freeze, and late-scope governance | **Release 1 built** (`Review queue` + `Baseline & KPIs` + `Freeze audit`) |
| Group 05 | Live field authoring, verified material staging and shift reporting (4.1 and 4.2) | **Wave 2 deferred** for production. Both planning views are available in the prototype. |

### Carried-forward implementation items for production rollout

1. Connect live CMMS/IMPACT Web production extracts and site tag-master feeds (replacing synthetic Unit `5A` fixtures).
2. Calibrate craft-hour norms against Phase 3 Norms before relying on what-if cut lines for binding budget approval.
3. Validate the geometry and planned movements with site engineering. The 3D bay is illustrative.
4. Implement Wave 2 live Phase 4/5 execution schedule integration (`4.2`).
5. Connect authorized work-pack revisions and material staging records to the site systems.
6. Confirm site-specific LPO economic assumptions with refinery planning before publishing final turnaround business cases.

For the full industry value case, post-workshop roadmap (Waves A, B, and C rooted in PPC), and instructions on revisiting the frozen `v1.0-workshop-baseline` tag with an isolated `git worktree`, see [docs/beyond-workshop-value.md](beyond-workshop-value.md).
