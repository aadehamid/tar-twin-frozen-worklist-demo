# System Walkthrough Guide: Unit 5A 3.1 Frozen Work List

This guide walks turnaround planners, discipline engineers, DRB members, and TAR leaders through every screen, tab, drawer, and click path in the **Unit 5A Frozen Work List Demo** (`TAR-5A-2028`, synthetic Pearland Petroleum Corporation Refinery A).

Use this guide to understand:
- What each screen does during turnaround preparation.
- Which Workshop 3.1 pain points and System Inventory requirements (`31-*`, `41-*`, `42-*`) it solves.
- Where the demo delivers **Release 1 built** capability, where it previews **Beyond Release 1 preview** capability, and what remains **Wave 2 deferred**.

Want to practice hands-on by switching roles and entering new data? Open the companion [Day-in-the-Life Workbook](workbook.md) (`/workbook.html`). For setup and administration, see the [Operator Runbook](runbook.md) (`/runbook.html`).

---

## Pearland Petroleum Corporation (PPC): Physics-Informed Refinery & Turnaround Context

### How PPC stays physically and formally consistent

**Pearland Petroleum Corporation (PPC)** is an executable synthetic refinery world model built on closed process physics and layered verification rather than disconnected mock tables. Every equipment tag, P&ID connection, isolation boundary, operating limit, and financial driver is checked by ontology shapes, engineering schemas, and property tests in CI, paired with bounded formal workflow specs so drawings, blind lists, emails, and work requests stay consistent as data changes.

Three governing equations drive the Unit `5A` Diesel Hydrotreater turnaround scenario (`jobs/scenario/physics.py`):

1. **Catalyst WABT aging (`WM-3`):** `WABT(t) = WABT_SOR + (t / 1000) * r_base * [1 + alpha * (S - S_ref) / S_ref]`
   - *What it means:* As hydrotreating catalyst deactivates over run hours, operators raise reactor temperature to keep diesel sulfur on spec. Unit `5A` sits at `382.1 C` after `26,700` run hours (`335.0 C` start-of-run, `385.0 C` end-of-run limit), which sets the turnaround window.
   - *Source:* Synthetic PPC aging parameterization (Unit `5A` base rate `1.8 C` per 1,000 hours, reference sulfur `1.5 wt%`, sulfur sensitivity `0.2`).
2. **Mass, sulfur, and chemical hydrogen balance (`EQ-02` & `EQ-07`):** `m_feed + m_H2 = m_ULSD + m_naphtha + m_sour_offgas` and `m_H2,chem = m_feed * (0.0045 * w_SRGO + 0.0160 * w_LCO)`
   - *What it means:* Every ton of `85 wt%` SRGO and `15 wt%` LCO feed plus makeup hydrogen from Unit 6 SMR closes exactly to ULSD (`9.2 ppmw S` vs `< 15 ppmw` spec), wild naphtha, and H2S routed to Unit 9 SRU, keeping throughput, hydrogen supply, and sulfur limits physically consistent.
   - *Sources:* R. H. Perry & D. W. Green, *Perry's Chemical Engineers' Handbook*, 9th ed. (McGraw-Hill, 2019), Sec. 4; J. H. Gary, G. E. Handwerk, & M. J. Kaiser, *Petroleum Refining: Technology and Economics*, 5th ed. (CRC Press, 2007), Ch. 16; EPA 40 CFR Part 1090 / ASTM D975 S15.
3. **Refinery LP lost profit opportunity (`Pyomo + HiGHS`):** `LPO = Margin_base - Margin_U5A_offline` (LP delta: `$1,979,059/day`; rounded margins: `$2,386,300/day` baseline vs `$407,240/day` offline)
   - *What it means:* Each day Unit `5A` stays offline costs Pearland Refinery A nearly `$1.98M/day` in lost ULSD margin, anchoring critical-path scope and DRB cut-line trade-offs.
   - *Sources:* R. E. Maples, *Petroleum Refinery Process Economics*, 2nd ed. (PennWell, 2000); Pyomo and HiGHS.

Formal verification and validation libraries used in this repository (`docs/verification.md`):

- **[Quint](https://quint-lang.org/) (TLA, checked with Apalache & TLC):** Model-checks workflow invariants (every reachable state up to a bounded trace) across IMPACT Web, the Digital Twin, sync windows, human review, freeze lock, and post-freeze change logs (`specs/worklist.qnt`, `specs/planning_mode.qnt`), covering *Baseline fixed*, *Freeze is exact*, *Nothing missed*, and *Humans decide*.
- **[W3C SHACL](https://www.w3.org/TR/shacl/) (`pyshacl`, `rdflib`, Neo4j `n10s`) & `pyDEXPI` ([DEXPI 2.0.1](https://dexpi.org/)):** On every twin load, SHACL checks plant node shapes, PSV protection links, and envelope structure (`specs/shapes.ttl`) while Python graph checks verify closed isolation envelopes; `pyDEXPI` reloads generated sheets on write and runs XSD validation and byte-equality round-trip checks in CI.
- **[Hypothesis](https://hypothesis.readthedocs.io/) & Pydantic (plus optional Phase 0 Bend 2 / Lean spike):** Pydantic validates schemas on every write and Hypothesis property-tests cluster savings, cut-line feasibility, match-rate bounds, and sync idempotency in CI; the optional Bend 2 / Lean spike stays off the build path and proved the single shared-setup cluster cost rule (`docs/spikes/bend-cost.md`).

### The turnaround demo (`TAR-5A-2028`)

With Unit `5A` running at `42,000 BPSD` (`60,000 BPSD` nameplate) and reactor WABT nearing its `385.0 C` end-of-run limit, Pearland Refinery A is preparing a `28`-day, `$22M` turnaround (`TAR-5A-2028`). `6` discipline teams have submitted `200` candidate work requests in free text, including field nicknames, duplicates, shared isolation setups, and wrong-unit traps. IMPACT Web and the Unit `5A` Digital Twin work together to turn that messy intake into an auditable `3.1` Frozen Work List and govern late post-freeze scope growth.

---

## Chapter 1: System Map, Roles & Full 3.1 Traceability Crosswalk

### Why two applications work together

In turnaround preparation, teams need a clean separation between **governance** and **engineering context**:

- **IMPACT Web (`/impactweb/`) is the system of record.** Discipline groups submit work requests with free-text equipment descriptions, planners review supporting documents, the DRB records Fit-to-Frame, Challenge, and Accept/Defer decisions, and the TAR Manager locks the frozen work list (`FRZ-EX-DEMO-V1`). After freeze, every late addition or scope change goes through formal Change Requests.
- **Unit 5A Digital Twin (`/twin/`) is the spatial, relational, and scenario workspace.** It reads from IMPACT Web (staying read-only by default), resolves messy free-text entries onto real Unit `5A` assets, maps work onto an interactive 2D plant layout and five ISA 5.1 P&ID sheets, spots duplicates and shared scaffold/isolation bundles, simulates live budget and man-hour cut lines, and tracks post-freeze scope growth.

### Data foundation: structured deterministic data vs unstructured and visual documents

All structured turnaround records are generated deterministically for synthetic Pearland Refinery A `Unit 5A`: `200` candidate work requests, `32` major equipment items, `30` PSVs, `120` valves (`112` isolation boundary valves across `ENV-510-01` to `ENV-510-06`), `140` instruments, `64` piping segments, and the Master Blinds List (`unit-5a-master-blinds-list.csv`), anchored to consistent process physics (`42,000 BPSD` current diesel hydrotreater feed rate, `60,000 BPSD` nameplate, `382.1 C` current WABT against `385.0 C` end-of-run limit).

Alongside structured deterministic data, the demo includes unstructured and visual supporting documents (AI-authored and verified against the plant model): five interactive P&ID sheets (`510-PID-001` through `510-PID-005`), four operational emails (`.eml`), and five engineering and review PDFs.

### Turnaround roles (6 roles across 11 seeded personas)

| Role | Seeded persona(s) | Primary screens | Core responsibility & boundaries |
|---|---|---|---|
| Source Group Lead (`source_group`) | `R. Fixed-Equip`, `S. Rotating`, `K. Inspection`, `D. Operations`, `L. Projects`, `T. Instrumentation` | IMPACT Web `Work requests`, `Documents`, `Change requests` | Submit and edit discipline scope for their own source group only, defend items at Challenge and DRB, and raise late post-freeze change requests |
| Turnaround / Discipline Planner (`planner`) | `J. Planner` | Both apps (`Review`, `Clusters & cut line`, `Plot plan`, `P&ID`, `Trace`) | Screen at Fit-to-Frame, confirm ambiguous equipment matches, resolve duplicate pairs, validate shared-setup bundles, prepare cut-line options, and submit Twin write-through Change Requests |
| DRB Member (`drb_member`) | `P. Review-Board` | IMPACT Web `Review queue`; Twin `Clusters & cut line`, `Baseline & KPIs` | Challenge non-mandatory work, compare cut-line scenarios, and record DRB recommendations (Recommend Accept or Defer) |
| TAR Manager (`ta_manager`) | `M. Turnaround` | IMPACT Web `Review queue`, `Change requests`; Twin `Baseline & KPIs` | Record final decisions, toggle `Twin write-through` from the IMPACT Web top bar, verify Cold Eyes readiness gates, click **Freeze work list**, and approve or reject post-freeze Change Requests |
| Observer / Stakeholder (`viewer`) | `V. Observer` | Both apps (read-only) | Read-only visibility for site leadership, steering committee, Cold Eyes reviewers, and audit observers; cannot create sandboxes or modify data |
| TAR Lead / Facilitator (`facilitator`) | `A. Facilitator` (`A. Lead (TAR Lead / Admin)` in the persona menu) | IMPACT Web `TAR Controls`; both apps via role switcher | Run isolated rehearsal scenarios, advance governance clock stages, fire field injects, toggle `Twin write-through`, and reset or clean up sandboxes (admin-locked on shared deployments) |

Downstream Phase 4 and 5 execution roles (such as **Turnaround Scheduler**, **Materials / Kitting Coordinator**, and **Field / Contractor Execution Lead**) are intentionally not split into separate roles yet because detailed job-pack authoring (`41-*`) and live execution schedule tracking (`42-*`) are Wave 2 deferred (shown as reserved `null` placeholders on Twin `Baseline & KPIs`).

### Master 3.1 Traceability Crosswalk

| Inventory / Workshop ID | Capability | Status | Where to see it |
|---|---|---|---|
| `31-f1` | Consolidate scope across 6 discipline groups into one register | **Release 1 built** | IMPACT Web `Dashboard`, `Work requests (200)` |
| `31-f2` | Resolve free-text equipment descriptions to real Unit `5A` tags with human review | **Release 1 built** | Twin `Trace`, `Review`, `Matching lab` |
| `31-f3` / `31-d8` | Set-level what-if budget and man-hour cut line with shared-setup savings | **Beyond Release 1 preview** | Twin `Clusters & cut line` (previews target-state capability ahead of standardized Phase 3 Norms estimates) |
| `31-f4` | Duplicate scope detection and shared scaffold/isolation/access bundling | **Release 1 built** | Twin `Clusters & cut line` (`DUP-01`..`09`, `16` clusters) |
| `31-f5` | Immutable frozen work list, Cold Eyes 5-gate readiness, and late-scope governance | **Release 1 built** | IMPACT Web `Review queue`, `Change requests`; Twin `Baseline & KPIs`, `Freeze audit` |
| `31-d1`..`31-d4` | Equipment master, 2D plot plan, linked P&IDs, and isolation envelopes | **Release 1 built** | Twin `Plot plan`, `P&ID`, `Graph` |
| `31-d5`..`31-d7` | Supporting evidence library (emails, RBI/API 571 briefs, lookback, blinds list) | **Release 1 built** | Read-only `Documents` drawer in both apps |
| `41-f1`..`41-f3` | Detailed Phase 4 job-pack authoring, work-order kitting, and material staging | **Wave 2 deferred** | Reserved schema-slot-only (`null`) placeholder on Twin `Baseline & KPIs` |
| `42-f1`..`42-f2` | Live Phase 4/5 execution schedule integration and daily execution progress tracking | **Wave 2 deferred** | Reserved schema-slot-only (`null`) placeholder on Twin `Baseline & KPIs` |

---

## Chapter 2: IMPACT Web Part 1 - Scope Intake, Register & Supporting Documents

### What users see and click

1. **Dashboard:** Shows total candidate work requests (`200`), hours and cost totals, and breakdowns by Unit `5A` Area (`510-A` through `510-G`) and Source Group (`Fixed Equipment`, `Rotating`, `Inspection`, `Operations`, `Projects`, `Instrumentation`). Clicking any area or discipline card jumps straight to the filtered register.
2. **Work requests (`200`):** Searchable, filterable table showing each request's ID, title, raw free-text `Equipment text`, area, RIPT score (`8..25`), mandatory flag, hours/cost, and status.
3. **Work Request edit drawer:** Clicking any row opens its full scope description, craft-hour breakdown, RBI/API 571 damage mechanism, NII candidate flag, T-18 IFC status, 2025 Lookback temporary repair link, challenge comments, and a **View in twin** deep link that opens that exact item in the Digital Twin.
4. **+ New work request:** Lets a discipline engineer or planner submit a new candidate work request before freeze, keeping the `Equipment text (free text)` field intentionally open just like real turnaround intake.
5. **Read-only Documents drawer:** Opens the Unit `5A` evidence pack inline without leaving the register:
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
4. **Change requests & `Twin write-through`:** Post-freeze additions or removals enter as pending Change Requests (`CR-5A-*`) requiring TAR Manager approval. **`Twin write-through` defaults to OFF**, keeping IMPACT Web strictly isolated unless enabled by Admin in `TAR Controls` or by `M. Turnaround` using the top-bar toggle. Delegated submission from the Twin requires `J. Planner` (or Admin).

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
- **`Cut line`** (Above the line = IN scope vs Below the line = deferred)
- **`Post-freeze changes`** (approved and pending late scope additions)

Clicking any tag (such as `E-5101B`, `R-5101`, or `C-5101`) opens its equipment panel with linked work requests, supporting documents, and direct jumps to its P&ID sheet or Graph neighborhood.

> **Interactive 2D plant layout boundary (what 2D supports vs what 2D does NOT establish):**
> - **Useful for:** seeing where work is concentrated, spotting nearby jobs for shared scaffold or isolation review, opening equipment-linked work orders and drawings, and flagging areas that need field assessment.
> - **Not established by a 2D layout alone:** checking vertical clearances, validating crane movements or lift paths, confirming exchanger bundle-pull clearances, or detecting 3D physical clashes. A P&ID is linked as a process reference, never a substitute for physical layout or field verification.

### Linked ISA 5.1 P&ID sheets (`P&ID`)

All five Unit `5A` sheets (`510-PID-001` through `510-PID-005`) are interactive vector drawings and first-class `:PidSheet` nodes in the plant graph. Selecting an equipment tag or isolation envelope (`ENV-510-01` to `ENV-510-06`) highlights equipment in cyan and highlights **that active envelope's boundary valves present on the loaded sheet** in amber (out of `112` boundary valves across all six envelopes). Click **Open sheet in Relate graph** in the P&ID sidebar to inspect that sheet's connected equipment, PSVs, spanning isolation envelopes, peer P&ID sheets linked via off-page connectors, supporting documents, and active turnaround work requests.

### In-browser plant graph (`Graph`) and plain-English `Explore` bar

- **`Explore` bar (`Cmd+K` or `/`):** Type plain-English questions or click deterministic **Quick queries** to filter equipment, isolation envelopes, duplicates, or budget cut lines with zero external AI calls. Clicking **`Ask AI (Ad-Hoc Cypher)`** (or using the interactive **Text-to-Cypher** panel on the **Graph** tab with one-click example prompts) translates English questions into a strictly validated read-only Cypher query (explicit `LIMIT` capped at `100`, defaulting to `50` when omitted, write clauses blocked) and runs it immediately inside the browser's Relate WASM graph. When external AI is enabled and configured (`DECIDER_API_KEY`, `DECIDER_CHAT_URL`, and `REASON_MODEL`), translation calls the configured external chat endpoint (and fails closed if external AI returns unsafe Cypher); when external AI is disabled, unconfigured, or temporarily unavailable, the UI falls back to the local deterministic translator for supported Unit `5A` patterns and labels the source badge accordingly.
- **`Graph` view:** Renders four built-in views locally in a browser Web Worker with an instant deterministic summary banner and an interactive **Text-to-Cypher** panel (with clickable equipment, P&ID sheet, envelope, and work-request result cells): **Equipment neighborhood** (including its `:PidSheet` and linked `:Document` nodes), **P&ID sheet context** (equipment, PSVs, spanning envelopes, connected peer sheets via off-page connectors, supporting documents, and scope items on `510-PID-001`..`510-PID-005`), **Work request chain**, and **Isolation envelope closure**. Clicking a P&ID or Document node jumps straight to the P&ID viewer or Documents drawer. When external AI is configured, click **`Explain with AI`** (then **`Refresh AI note`**) for a plain-English narration of the current subgraph; click **`Explore in Neo4j`** -> **`Copy Cypher`** to inspect the same query against the master Neo4j graph.

### How we solve this gap technically

- Connecting equipment, P&ID coordinates, and isolation envelopes inside a single plant graph eliminates manual cross-referencing across spreadsheets and static PDF drawings (`31-d1`..`31-d4`).
- Ad-hoc plain-English queries pass through a deterministic read-only Cypher validator (`LIMIT <= 100`, default `50` when omitted) and execute inside an isolated browser WebAssembly copy of the graph, so exploratory questions cannot alter master data.

---

## Chapter 5: Digital Twin Part 2 - Solving Free-Text Equipment Identity

Real turnaround work lists mix clean tags (`E-5101B`), spacing typos (`e 5101 b`), unit-prefixed tags (`510-HV-5103`), field shorthand (`feed eff exchanger middle shell` on `WR-5A-0147`), and dangerous wrong-unit or retired tags (`E-4101B` from Unit 4A, `K-201` from Unit 4B, `P-5301A` from Unit 5C, `E-5099`, `PSV-5099`).

### Where to inspect identity resolution

1. **`Trace`:** Pick any work request (try `WR-5A-0147`) to view IMPACT Web's original free text side-by-side with the Twin's step-by-step matching pipeline, candidate scores, and final resolved tag.
2. **`Review`:** Shows only uncertain or ambiguous matches needing human sign-off. Planners confirm or override a tag to cross the **`95%` readiness gate** before freeze. Wrong-unit and retired tags never auto-match silently.
3. **`Matching lab`:** Compares three strategies head-to-head on all `200` work requests from the checked-in evaluation benchmark: **`Code only`: `191/200` (`2` wrong, `14` abstentions)** vs **`Code then AI`: `200/200`** and **`AI on everything`: `200/200`**, showing why deterministic code handles clean items instantly while bounded AI closes messy shorthand with zero hallucinated tags.

### How we solve this gap technically (3-tier architecture)

1. **Tier 1 - Deterministic code first (zero AI calls):** Normalizes case, spacing, and unit prefixes and checks exact Unit `5A` tags plus known CMMS/TLM aliases. Fast, repeatable, and auditable.
2. **Tier 2 - Bounded AI decision model second:** Called *only* when deterministic rules are uncertain (using recorded evaluation fixtures for seeded Unit `5A` items, or live calls when external AI is configured; fresh unmatched requests fall back to deterministic fuzzy proposals under default offline `Sync now`). Instead of generating free text that could hallucinate a tag, the decision model chooses strictly from real Unit `5A` candidate tags narrowed by the plant graph (plus an explicit "no match / wrong unit" option) and routes low-confidence proposals to the human `Review` queue.
3. **Tier 3 - Non-decision explanation model third:** When live external AI is enabled and configured (`DECIDER_API_KEY`, `DECIDER_CHAT_URL`, and `REASON_MODEL`), writes plain-English match rationales on `Trace` (recorded offline fixtures carry decision-model scores without pre-generated explanation text), narrates graph neighborhoods via **`Explain with AI`**, and translates ad-hoc English questions into read-only Cypher via **`Ask AI (Ad-Hoc Cypher)`**. It never selects or overrides an equipment tag.

---

## Chapter 6: Digital Twin Part 3 - Shared-Setup Clusters, Duplicates & Live What-If Cut Line

### Duplicate pairs and shared-setup clusters (`Clusters & cut line`)

- **Duplicate pairs (`9`, starting with `DUP-01`):** Surfaces overlapping scope submitted by different discipline groups on the same asset so planners remove double-counted hours before DRB.
- **Shared-setup clusters (`16` total: `6` isolation, `7` scaffold, `3` access):** Groups nearby or co-isolated jobs that can share blinding, scaffolding, or crane access. Planners click **Confirm** or **Reject** with a rationale note; **only planner-confirmed clusters credit `confirmed_shared_hours_saved` into `Baseline & KPIs`**.

### Exact Cut-Line Criteria (What goes IN vs OUT)

In the live what-if simulator:
- **Above the line = IN scope** (funded and kept in the turnaround).
- **Below the line = OUT of scope** (deferred to the next turnaround or online execution).
- **Ranking order:**
  1. **Mandatory floor first** (safety, regulatory, integrity, and 2025 Lookback temporary-repair expiry locks cannot be silently cut).
  2. **Highest RIPT risk score next** (`8` to `25`, highest risk-priority items stay above the line first).
  3. **Lowest direct cost or hours per RIPT point** as the efficiency tie-breaker.
  4. **Shared setup counted once per active candidate cluster:** The cut-line optimizer counts shared setup once for each active candidate cluster regardless of `validation_status`, while planner confirmation separately gates `confirmed_shared_hours_saved` in `Baseline & KPIs`.

### Live controls and interactive warnings

- Switch between **`Budget ($)`** mode (`$10M` Infeasible -> `$16M` Feasible -> `$20M` -> `$22M`) and **`Man-hours`** mode (revealing craft bottlenecks by trade).
- **Force-exclude or force-include** any item: force-excluding `WR-5A-0001` on `R-5101` fires **critical-path** and **mandatory override** warnings; force-excluding a lookback-linked request such as `WR-5A-0157` (`TR-510-01` temporary clamp on `510-P-0412`) fires the **2025 Lookback repair expiry lock** warning; splitting a co-isolated pair fires **broken bundle** and **knock-on isolation** warnings.
- Click **`Save cut-line option`** and **`Color cut line on plot plan`** to project above-the-line vs below-the-line scope onto the 2D layout.

> **Preview scope note (`31-f3` / `31-d8`):** Set-level budget and man-hour what-if modeling previews target-state decision support ahead of standardized Phase 3 Norms estimates.

---

## Chapter 7: Digital Twin Part 4 - Cold Eyes Readiness, Frozen Baseline, Value & Freeze Audit

### `Baseline & KPIs`

1. **Cold Eyes 5-gate readiness checklist:** Tracks match readiness (`>= 95%`), duplicate resolution, mandatory/lookback coverage, T-18 IFC readiness (`3/4` capital packages ready), and DRB decision completion before freeze.
2. **Scope growth & published turnaround benchmark bands:** Compares approved and pending post-freeze Change Requests against frozen baseline hours (`<= 7%` top-quartile band vs `~19%` industry average overrun band).
3. **Unit `5A` LPO & unvalidated value-case assumptions:** Displays the site-specific LP ULSD-cap outage proxy (**`$1,979,059/day`** lost profit opportunity, `$55.4M` over the 28-day planned outage) alongside the **`$2.0M/day` workshop placeholder** and the **`$2.5M` value-case table (both the `$2.0M/day` placeholder and every figure in the `$2.5M` value-case table are unvalidated assumptions)** so leadership distinguishes site planning economics from illustrative focus-area estimates.
4. **Technical drivers & governance cards:** Catalyst WABT (`382.1 C / 385.0 C` EOR limit), API 580/581 RBI & NII candidates, T-18 IFC gate (`3/4`), and read-only **One-In, One-Out** discretionary offset suggestions when raising late scope.
5. **`Raise change request`:** When `Twin write-through` is ON, `J. Planner` (or Admin) raises a prefilled Change Request directly from an asset (with shared-setup context and read-only One-In, One-Out suggestions); when OFF, the modal stays read-only and offers a one-click copy block for manual entry in IMPACT Web.
6. **Wave 2 reserved slots (`4.1`, `4.2`):** Explicitly marks Phase 4 job-pack authoring and live execution schedule integration as Wave 2 deferred schema-slot-only (`null`) placeholders.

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
| Group 05 | Phase 4 job packs (`4.1`) and live execution schedule integration (`4.2`) | **Wave 2 deferred** (reserved schema-slot-only `null` placeholders) |

### Carried-forward implementation items for production rollout

1. Connect live CMMS/IMPACT Web production extracts and site tag-master feeds (replacing synthetic Unit `5A` fixtures).
2. Calibrate craft-hour norms against Phase 3 Norms before relying on what-if cut lines for binding budget approval.
3. Validate physical scaffold/crane feasibility in the field or 3D engineering model (2D layout supports review only).
4. Implement Wave 2 live Phase 4/5 execution schedule integration (`4.2`).
5. Complete Phase 4 detailed job-pack authoring and kitting workflows (`4.1`).
6. Confirm site-specific LPO economic assumptions with refinery planning before publishing final turnaround business cases.
