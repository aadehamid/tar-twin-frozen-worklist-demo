# Going beyond the workshop: industry gaps and value case for the TAR digital twin

Prepared 2026-12-05 for Pearland Petroleum Corporation Refinery A Unit 5A (`TAR-5A-2028`) planning and stakeholder presentations.

## Reading this roadmap after the workshop

This December 5 document describes the `v1.0-workshop-baseline` tag. It preserves the original value hypotheses and does not describe the current release. The [walkthrough](walkthrough.md) covers the working prototype. The project uses PPC as the sole source of new plant evidence under D22, D23 and [D26](decisions.md). Only the World Model v2 bundle supplies the current operating history. The model names and figures in the original proposal below describe the workshop archive. Site owners still control approvals.

The prototype now links dated evidence, engineering checks, pack revisions, parts, a shift schedule and prior findings to the Unit 5A map. PPC also supplies a synthetic exchanger study. These records support planning. They cannot establish field progress, permit effectiveness, cost savings or a shorter outage. For example, the five cuts leave all shared setups in place. Refilling the budget increases the estimate by 180 hours.

Use the historical vendor and workshop figures below only to frame questions. Count identified work, estimated impact, approved value and comparable realized outcomes separately. The current comparison records no finance approval and no comparable actual cost outcome.

## Original proposal, December 5, 2026

## Core message for colleagues

The workshop baseline (`v1.0-workshop-baseline`) proves that a plant-graph digital twin can clean messy turnaround scope intake, map jobs onto P&IDs and a 2D plot plan, bundle shared setups, and govern post-freeze change requests. However, four artificial workshop constraints kept the baseline from solving the biggest reasons refinery turnarounds still overrun cost, schedule, and safety targets today: IMPACT Web stayed under a code freeze (limiting the twin to read-only sync plus the default-on D9 delegated change-request endpoint, with a strict read-only fallback when `twin_write_through` is off), work-request estimates stayed fixed (with craft breakdowns, but without standardized Phase 3 estimates or craft-level actual hours), work packages (`4.1`) and schedules (`4.2`) stayed empty, and live plant telemetry stayed disconnected.

The planned next stage keeps all real-world operational messiness intact while removing those artificial tool constraints and integrating with PPC's operational systems rather than inventing separate copies of plant data.

| What stays messy (real plant life) | What we plan to remove (artificial workshop limits) |
|---|---|
| Free-text equipment entries with typos, nicknames, neighboring-unit traps, and retired tags | IMPACT Web code freeze blocking audited write-back of verified tags, bundles, and dispositions beside raw text |
| Cross-discipline duplicate requests across six source groups | Fixed work-request estimates (craft breakdowns exist, but no standardized Phase 3 estimates `31-d8` for set-level what-if `31-f3` and no recorded craft-level actual hours `31-n6` for remote estimating `31-f6`) |
| Scattered evidence across Outlook emails, inspection PDFs, lookback reports, and blind lists | Empty schema placeholders for `4.1` work packs/materials and `4.2` schedules/permits |
| Post-freeze scope pressure, T-12 to T-0 plant degradation, field discovery surprises, and shadow-work attempts | Static 2D snapshot with no time axis and no live OT/IOW drift connection |

Keeping messy inputs ensures the app demonstrates real value under field conditions rather than idealized demo data. Removing artificial software boundaries lets the twin act on what it finds while keeping named human roles in charge of all safety and operational approvals.

## Revisiting the workshop baseline (`v1.0-workshop-baseline`)

Before post-workshop changes begin, the Release One workshop baseline is preserved permanently as annotated Git tag `v1.0-workshop-baseline` at commit `396dd245bcb2bd00e8324e800d120f0c062f5a40`. That tag keeps the 3.1 Frozen Work List MVP, the six `D18` enhancements, `D19` dynamic clustering, `D20` SideQuestions triage, and `D21` vendored `unit5a-v1/` bundle intact with all workshop constraints active.

**Local unshared laptop replay only.** Do not run the unauthenticated local replay below on a shared hosted `exe.dev` VM (a fresh worktree defaults to local demo logins and an empty `FACILITATOR_PASSWORD`). For hosted rollbacks, follow the authenticated `.env` and `scripts/deploy.sh` procedure in [docs/runbook.md](runbook.md) instead.

Because both the baseline stack and the active development stack use loopback port `8000`, replay the baseline on your laptop using a **stop-and-replay** workflow in a separate `git worktree` with `compose.local.yml` (matching [docs/runbook.md](runbook.md) for macOS and Windows Docker Desktop), an isolated Compose project name (`-p tar-baseline`), and explicit baseline image names:

```bash
(
  set -euo pipefail
  DEV_ROOT="$(pwd)"

  # 1. Create or reuse the baseline worktree and verify HEAD while the active stack stays up
  if [ ! -d ../tar-twin-baseline ]; then
    git worktree add ../tar-twin-baseline v1.0-workshop-baseline
  fi
  cd ../tar-twin-baseline
  test "$(git rev-parse HEAD)" = "396dd245bcb2bd00e8324e800d120f0c062f5a40"

  # 2. Build baseline-tagged images before taking the active stack offline
  IMPACTWEB_IMAGE=tar-twin-impactweb:v1.0-workshop-baseline \
  TWIN_IMAGE=tar-twin-twin:v1.0-workshop-baseline \
  NEO4J_IMAGE=tar-twin-neo4j:v1.0-workshop-baseline \
  docker compose -f compose.yml -f compose.local.yml -p tar-baseline build

  # 3. Cut over port 8000 only after preflight and build succeed (active volumes stay intact)
  docker compose -f "$DEV_ROOT/compose.yml" -f "$DEV_ROOT/compose.local.yml" --env-file "$DEV_ROOT/.env.local" down
  IMPACTWEB_IMAGE=tar-twin-impactweb:v1.0-workshop-baseline \
  TWIN_IMAGE=tar-twin-twin:v1.0-workshop-baseline \
  NEO4J_IMAGE=tar-twin-neo4j:v1.0-workshop-baseline \
  docker compose -f compose.yml -f compose.local.yml -p tar-baseline up --no-build -d

  # 4. Verify both proxied services answer on http://127.0.0.1:8000
  curl -fsS http://127.0.0.1:8000/impactweb/api/v1/utils/health-check/
  curl -fsS http://127.0.0.1:8000/twin/api/v1/utils/health-check/
)
```

To replay the exact immutable published container images for commit `396dd245bcb2bd00e8324e800d120f0c062f5a40` instead of building from source, verify the worktree checkout and pull the digest-pinned `@sha256:` images before stopping the active stack:

```bash
(
  set -euo pipefail
  DEV_ROOT="$(pwd)"

  # 1. Create or reuse the baseline worktree and verify HEAD while the active stack stays up
  if [ ! -d ../tar-twin-baseline ]; then
    git worktree add ../tar-twin-baseline v1.0-workshop-baseline
  fi
  cd ../tar-twin-baseline
  test "$(git rev-parse HEAD)" = "396dd245bcb2bd00e8324e800d120f0c062f5a40"

  # 2. Pull immutable digest-pinned baseline images before taking the active stack offline
  export IMPACTWEB_IMAGE="ghcr.io/aadehamid/tar-twin-impactweb@sha256:2323d4595597a326abd074a2cd141cc2b0b6b8f56cf55bcd52b8250e6e887de2"
  export TWIN_IMAGE="ghcr.io/aadehamid/tar-twin-twin@sha256:41e64b8623f4a7f523963aeb6e5eec4ccac306278af463d1f6fd4f67ca05e6f8"
  export NEO4J_IMAGE="ghcr.io/aadehamid/tar-twin-neo4j@sha256:88807c6a193ad1e57d0f902cf4c4915363bd84dd4c767a75a6ab2e84ba1c5389"
  docker compose -f compose.yml -f compose.local.yml -p tar-baseline pull

  # 3. Cut over port 8000 only after worktree verification and image pull succeed
  docker compose -f "$DEV_ROOT/compose.yml" -f "$DEV_ROOT/compose.local.yml" --env-file "$DEV_ROOT/.env.local" down
  docker compose -f compose.yml -f compose.local.yml -p tar-baseline up --no-build -d

  curl -fsS http://127.0.0.1:8000/impactweb/api/v1/utils/health-check/
  curl -fsS http://127.0.0.1:8000/twin/api/v1/utils/health-check/
)
```

If baseline startup fails after cutover, stop the baseline project and bring your development stack back up with `docker compose -f ../tar-twin-baseline/compose.yml -f ../tar-twin-baseline/compose.local.yml -p tar-baseline down -v && docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d`. When finished inspecting the baseline, stop the isolated stack and remove the temporary worktree before restarting your development stack:

```bash
docker compose -f ../tar-twin-baseline/compose.yml -f ../tar-twin-baseline/compose.local.yml -p tar-baseline down -v
git worktree remove ../tar-twin-baseline
docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d
```

## Cohesive ecosystem rooted in PPC

`tar-twin-frozen-worklist-demo` does not author competing copies of refinery data. `pearland-petroleum-corporation` (PPC) is the single root world model for all sibling capability repositories (`enterprise-performance-model`, `engineering-drawing-intelligence`, `industrial-context-engineering`, `enterprise-context-engineering`, `enterprise-people-graph`, and `tar-twin-frozen-worklist-demo`), codified in PPC `ADR-0082`. All cross-domain data reinforces PPC's mechanistic physics (`EQ-01` through `EQ-08`, `WM-3` catalyst aging, Refinery A design basis, and Pyomo LP economics).

| Turnaround domain | Authoritative system or repo in PPC ecosystem | Status and connection pattern |
|---|---|---|
| Plant topology and P&IDs | PPC `unit5a-v1/plant/`, `EDI` (`structured-dexpi-v1.0.0`), and Neo4j 5.26 | **Shipped (`D21` / `ADR-0081`)** via vendored `data/upstream/unit5a-v1/`; planned extension in Wave A for API 571/581 and positive-isolation metadata |
| Evidence, documents, and provenance | PPC `unit5a-v1/context/` and `ECE` (`ece-contracts-v1.0.0`) | **Shipped (`D21` / `ADR-0081`)** across 18 Stage 1 to 3 documents; planned Wave A reuse for `EngineeringBasis` and `DeferralAssessment` |
| Refinery economics, LPO, and KPIs | PPC Pyomo + HiGHS LP (`$1,979,059/day`) and `EPM` KPI Store | **Shipped (`D18`)** read-only LPO figure; planned Wave C `ValueClaim` ledger mapped onto EPM measure classes |
| Scope, DRB, freeze, and late changes | IMPACT Web inside `tar-twin-frozen-worklist-demo` | **Shipped (Release One)** with D9 delegated change requests; planned Wave C audited write-back beside untouched raw intake text |
| OT historian, IOWs, and UNS | PPC TimescaleDB, OPC UA, Mosquitto Sparkplug B, `WM-3` kernel, and `ICE` (`ice-contracts-v1.2.0`) | **Planned (Wave A, Slice A1):** 144 tag mappings shipped in `unit5a-v1/ot/`; `OtHistorianClient` will query a scoped read-only PPC slice locally and pinned PPC rollups on the 4 GB VM |
| ERP (materials, POs, receipts, kitting, cost actuals, maintenance WOs) | ERPNext v15.58.0 (`--profile erp`, `ADR-0080`) | **Planned (Wave B, Slice B1):** `ErpClient` will query scoped ERPNext REST API locally alongside PPC and PPC-generated pinned observable projections (`unit5a-v2/erp/`, proposed) on the 4 GB VM |
| People, roles, contractors, and competencies | `enterprise-people-graph` (`EPG`) patterns | **Planned (Wave B, Slice B1):** reuse EPG role and competence shapes for TAR's contractor review lane while keeping PPC v1 unchanged per `ADR-0042` |
| Schedule (`4.2`) and control of work | Planned PPC `unit5a-v2/schedule/` (`P6ScheduleClient`) and dedicated `ControlOfWorkClient` schema | **Planned (Wave C, Slices C1 and C2):** typed connector envelopes keeping operational authority in site systems |

## Industry baseline: why frozen worklists still fail today

Published turnaround benchmarks explain why a paper-frozen worklist is not enough on its own:

- **High failure rate.** Asset Performance Networks (AP-Networks) reports that more than two-thirds of turnarounds exceed planned cost or schedule by more than 10% or suffer a post-startup trip, and 40% overrun by more than 30%.
- **Post-freeze scope growth.** Public summaries of AP-Networks database benchmarks cite average scope growth from scope freeze to execution at 19% to 22%, compared to 7% to 8% for top-quartile performers. Secondary verification in December 2026 confirmed AP-Networks' scope-control landing page while the full white paper PDF timed out, so production claims must cite the exact source edition and benchmark population before quoting those bands as guarantees.
- **Discovery work exposure.** Industry turnaround analyses show discovery work (hidden defects found after opening equipment) drives roughly 9% scope growth on typical turnarounds and 12% on complex conversion units.
- **Low productive wrench time.** AP-Networks benchmarks place average turnaround wrench time at 50% to 60% (5 to 6 productive hours per 10-hour shift), with the rest lost to permitting, waiting on parts, isolation delays, and craft interference.
- **Heavy indirect and support burden.** Scaffolding alone accounts for 15% to 20% of direct field labor hours and up to 25% of the critical path.
- **Late-add cost multiplier.** Post-freeze work added without full planning is widely cited in turnaround practice at 3x to 5x the cost of pre-planned work.
- **Scope bloat from copy-paste lists.** Becht reports that structured Risk-Based Work Selection (RBWS) routinely eliminates 24% to 26% of low-return worklist items carried over from prior cycles.
- **High downtime stakes on Unit 5A.** In the synthetic Unit 5A LP model, every day of critical-path extension costs `$1,979,059/day` in lost profit opportunity (`$55.4M` over the 28-day planned outage).

## Seven planned improvements and product-gap additions

| # | Planned capability | Specific industry problem solved | Value delivered to the business | Industry standard or benchmark |
|---|---|---|---|---|
| 1 | Executable freeze gate, versioned job packs (`4.1`), and ERPNext kitting (Wave B) | Worklists freeze on paper while 40 to 50 week alloy parts, IFC drawings, kitted job packs, and contractor reviews are missing | Prevents mid-outage craft stand-down, stales job packs automatically on scope edits, blocks unexecutable late adds before DRB votes, and enforces role-owned readiness gates | AP-Networks TRI, 50% to 60% wrench time, OSHA 29 CFR 1910.119(f) and (h) |
| 2 | Live OT and IOW drift monitor, T-12 to T-0 (Wave A) | 9 to 12 months of unit operation after freeze invalidates static RBI assumptions and triggers 3x to 5x emergency late adds | Catches accelerating damage early enough to buy materials, shifts healthy vessels to on-stream NII, and treats telemetry strictly as operating context | API RP 584 (IOW), API RP 580/581, HOIS-RP-103 (30% to 60% fewer vessel entries), OPC 10000-14 |
| 3 | Probabilistic discovery model, "if-found" kits, and expedited discovery workflow (Wave B) | Single fixed estimates and flat 10% to 15% contingencies collapse when opened vessels reveal severe corrosion or tray damage | Replaces guesswork with P50/P80/P90 cost and duration curves, pre-approved repair kits, and shift-level discovery governance | AACE RP 112R-20, AACE RP 41R-08, API 579 FFS, AP-Networks (9% to 12% discovery) |
| 4 | Positive-isolation graph check, child cascades, engineering basis, MOC, and 4D SIMOPS (Waves A and C) | Missed blinds, blocked relief paths, orphaned scaffolds, unreviewed deferrals, rushed flange bolting, and radiography clashes cause leaks and incidents | Flags unsafe candidate isolations, auto-updates linked support work and ASME PCC-1 bolting, captures engineering basis and deferral risk, screens MOC, and flags potential shift conflicts for named site-authority clearance | Public U.S. CSB turnaround and refinery safety investigations (2013 to 2018), ASME PCC-1, OSHA 29 CFR 1910.119(l), 1910.147, HSE HSG250/253 |
| 5 | Schedule-, craft-, and LPO-coupled cut-line optimizer (`4.2`, Wave C) | Dollar-only cut lines and manual critical-path flags hide P6 float, craft peaks, and `$1.98M/day` critical-path exposure | Imports P6 logic ties and baselines separately from current dates, prices true marginal cost (direct, unshared indirect, craft peak, LPO days), and proposes real bottleneck offsets | AP-Networks Cost of Change, Oracle P6 EPPM, PPC Pyomo LP LPO model |
| 6 | Closed-loop write-back, shadow-scope detector, and startup handback (Wave C) | Free-text intake stays disconnected from ERP/P6, informal field adds bypass governance, and completion stops before PSSR handback | Keeps messy real-world intake while writing verified tags, clusters, and decisions back beside raw text, flags rogue ERPNext work orders, and assembles mechanical completion and PSSR evidence | SAP PM/MM to Primavera P6 fragmentation gap, OSHA 29 CFR 1910.119(i) |
| 7 | Multi-cycle bow-wave ledger, actuals calibration, and finance-reviewed value ledger (Wave C) | Deferred scope piles up into future outages or startup trips, mixed actuals block Norms calibration, and generic ROI claims lack proof | Tracks deferred items across cycles, separates Base/Emergent/Discovery actuals and variance causes, flags repeat no-defect scope, and separates synthetic assumptions from validated value | Becht RBWS (24% to 26% scope trim), AACE RP 112R-20 and 116R-21, ISO 14224:2016, NIST AI 600-1 |

## Safety, operational authority, and AI boundaries

The twin is an engineering context, readiness, and decision layer. Operational authority remains in each named system of record and with authorized site roles:

- **Precise safety language.** Planned views will display "graph-derived candidate isolation envelope", "potential SIMOPS conflict", "PSSR evidence assembled", and "administrative readiness complete". They must never display "verified zero energy", "SIMOPS cleared", "safe to energize", or "PSSR passed" based on twin data alone.
- **No single green score.** Cold Eyes and Phase 4 readiness will show administrative completeness, missing evidence, material shortages, field prerequisites, waivers, and stale source data separately.
- **Human decision authority.** AI drafts, screens, and ranks candidates for named roles. AI never approves MOC, issues permits, verifies isolation, approves technical deferrals, removes a lock, or releases unit startup.
- **Data contracts before writes.** Planned external feeds will use one versioned connector envelope (`source_system`, `source_record_id`, `source_revision`, `event_time`, `ingest_time`, `schema_version`, `idempotency_key`, `correlation_id`, `content_hash`, `raw_payload_location`) and a versioned `IdentityCrosswalk` handling tag renames, splits, merges, and retirements.

## Presentation talking points by planned capability

### 1. Executable freeze gate and versioned job packs: prove the worklist can be built

In most refineries, a "frozen" worklist only means the list of work requests stopped changing in the database. Materials sit in ERP marked "received" without being verified, kitted, or staged for a job pack, long-lead alloy valves still face 40 to 50 week delivery timelines, and contractors have not reviewed their assigned packages.

In Wave B, activating the `4.1` `WorkPackage` and immutable `WorkPackageRevision` layer inside the Cold Eyes freeze gate and linking `ErpClient` to PPC's `ERPNext v15.58.0` will bind every frozen item to exact scope and drawing revisions, bill of materials, lead-time margin against T-0, physical kitting state, engineering IFC status, and EPG-aligned contractor acceptance. Editing a linked scope item will stale package approval automatically, technical material substitutions will route back to engineering review, and pre-DRB late-add checks will flag any unexecutable item before leadership votes.

### 2. Live OT and IOW drift monitor: close the 9-to-12-month blind window

Turnaround scope freezes 9 to 12 months before feed-out, yet the hydrotreater runs continuously through that window. When process variables breach API RP 584 Integrity Operating Windows, corrosion and fouling accelerate beyond static API 580/581 assumptions, causing 3x to 5x emergency additions weeks before shutdown while healthy vessels still get opened on calendar habit.

Unit 5A already has 144 OPC-UA and UNS bindings and the `WM-3` catalyst WABT aging model authored upstream in PPC (`unit5a-v1/`). In Wave A, wiring those streams onto DEXPI piping circuits will let the twin alert planners months early when cumulative IOW exceedances put a deferred or excluded asset at risk, and simultaneously nominate healthy-trend vessels for on-stream Non-Intrusive Inspection (NII) under API 580 and HOIS-RP-103 (30% to 60% fewer vessel entries). Telemetry will stay strictly labeled as operating context rather than automatic work completion.

### 3. Probabilistic discovery model and pre-engineered "if-found" kits

Opening reactors, columns, and exchangers exposes hidden defects. AACE RP 112R-20 separates emergent work (before shutdown) from discovery work (after opening), and benchmarks show discovery work alone adds 9% to 12% scope growth. Flat 10% to 15% contingencies hide where risk sits and leave shift crews scrambling when an inspector finds cracking on shift 4.

In Wave B, attaching API 571 damage mechanisms and API 581 failure probabilities to each equipment node will let the twin run Monte Carlo P50, P80, and P90 cost and duration forecasts (AACE RP 112R-20 and 41R-08). High-risk assets will also carry pre-engineered "if-found" conditional scope kits with API 579 Fitness-for-Service thresholds, pre-staged contingency spares, and an expedited shift-level `DiscoveryCase` approval route.

### 4. Positive-isolation rules, child-scope cascades, engineering basis, and 4D SIMOPS

Three of the most expensive turnaround failures come from flat worklists that ignore physical connectivity, engineering rationale, and time. Public U.S. Chemical Safety Board (CSB) turnaround and refinery safety investigations (2013 to 2018) documented severe releases caused by blocked pressure-relief paths, non-isolating slide or single block valves treated as positive isolation, missed blinds, disconnected engineering hazard programs, and unreviewed transient MOC changes. Separately, cutting or adding a mechanical job without cascading linked scaffold (15% to 20% of direct labor hours), insulation, blinding, NDE, and ASME PCC-1 bolt-torque work creates orphaned indirects and startup flange leaks. Concurrent hot work, crane swings, and radiography exclusion zones stall neighboring crafts when planned only in 2D.

Using PPC/EDI DEXPI topology, 30 `:ReliefValve` `PROTECTS` links, 112 boundary valves, and plot-plan geometry, Wave A and Wave C will check candidate isolation envelopes in the graph, auto-cascade linked support scope and ASME PCC-1 bolting records, attach structured `EngineeringBasis` and `DeferralAssessment` records with OSHA 29 CFR 1910.119(l) MOC screening, and overlay a 4D shift timeline (`4.2`) to flag potential SIMOPS and radiography clashes for named site-authority clearance.

### 5. Schedule-, craft-, and LPO-coupled cut-line optimizer

Budget cut lines ranked only by risk per dollar hide schedule economics. Removing a `$50,000` job with eight days of float saves `$50,000` in maintenance spend and zero days of downtime. Letting a `$50,000` late add slip the `R-5101` reactor catalyst critical path or overload alloy welders on a peak shift costs `$1,979,059/day` in lost margin on Unit 5A.

In Wave C, connecting `P6ScheduleClient` to PPC's schedule baselines and current dates (preserving locked baselines separately and showing data date on every claim), craft ceilings, late-change efficiency penalties, and PPC Pyomo LP LPO economics will let the TA manager compare total turnaround value (maintenance spend plus outage margin) rather than maintenance budget in isolation.

### 6. Closed-loop write-back, shadow-scope detection, and startup handback

In real refineries, scope fragments across ERP, CMMS, Primavera P6, RBI tools, and field spreadsheets while informal verbal adds bypass governance ("shadow scope") and completion records fragment before startup.

Preserving free-text intake in IMPACT Web keeps the real-world data challenge honest. In Wave C, removing the code-freeze restriction will let the twin write planner-confirmed canonical tags, cluster links, child support tasks, and DRB decisions back beside the raw text in one audited loop. A Shadow-Scope Detector will scan ERPNext work orders, material reservations, and permit references targeting Unit 5A tags to flag unapproved work, and system-level `HandbackRecord` tracking will assemble mechanical completion, punch items, blind removal reconciliation, MOC closure, and PSSR evidence for named operations handback authorization.

### 7. Multi-cycle bow-wave ledger, actuals calibration, and validated value

Refinery units run 4 to 6 or more years between major turnarounds. Cutting scope without tracking the aftermath pushes a "scope bow wave" into the next cycle or causes startup trips. Copying prior worklists inflates scope by 24% to 26% (Becht RBWS), and mixing base, emergent, and discovery actuals blocks future Norms calibration.

In Wave C, extending the twin across `TAR-5A-2025`, `TAR-5A-2028`, and `TAR-5A-2032` will track deferred items with an escalating risk clock and interim mitigation, separate closeout actuals into Base, Emergent, and Discovery buckets (aligned with ISO 14224 reliability categories plus explicit cost variance causes), and replace generic ROI slides with an EPM-aligned `ValueClaim` ledger separating synthetic assumptions, observed operational changes, modeled financial effects, and finance-validated net value.

## Planned visualization, tabular ML, and offline evaluation choices

None of the tooling items below are shipped at the `v1.0-workshop-baseline` tag; each will land in its assigned wave:

- **Interactive charts (`plotly.js`, planned starting in Wave A).** Aligned with PPC `ADR-0063`, the Twin frontend will adopt a lightweight `plotly.js` Cartesian bundle for T-12 to T-0 OT/IOW trend bands, material lead-time countdowns, Monte Carlo P50/P80/P90 S-curves, shift craft-loading histograms, spend-vs-LPO cut-line trade-offs, and multi-cycle variance breakdowns.
- **Tabular discovery and calibration modeling (`TabPFN-4` with `PriorLabs/autofit`, planned in Waves B and C).** Will run offline on a developer laptop (requiring zero Prior Labs API key for Phase 0, Wave A, or the hosted 4 GB VM) to train leakage-safe discovery-risk, overrun-risk, and repeat no-defect models using sample weights (LPO exposure), group IDs (turnaround cycle and piping circuit), and label reliability scores. Saved predictions will load on the 4 GB VM with a local deterministic Python fallback when no saved file exists or users change sliders live. Outputs trained on synthetic Unit 5A data will be labeled strictly as modeling demonstrations.
- **Offline deterministic algorithm tuning (`pi-autoresearch 2.0` pattern, planned in foundation and Wave C).** Rather than embedding an external coding-agent plugin into the web app, a small repo-native evaluation script (`scripts/eval_experiment.py`) will test offline tweaks to the messy-tag matcher and cut-line heuristics against locked adversarial benchmarks, enforce `scripts/check.sh` as a hard gate, revert regressions automatically on experiment branches, and log every trial.
- **Excluded tools.** Large-scale vector k-means (`e-means` / FAISS) is excluded because turnaround physical bundling depends on DEXPI piping topology, safety rules, and 2D/4D geometry rather than million-vector Euclidean clustering.

## Recommended phasing and evidence note

1. **Wave A (plant physics, safety, and engineering basis):** Wire PPC's 144 OT/UNS tags and `WM-3` catalyst model into the API RP 584 drift monitor and NII flags (#2), and add positive-isolation relief-path verification, child-scope cascading, `EngineeringBasis`, `DeferralAssessment`, and MOC screening (#4).
2. **Wave B (executable freeze, job packs, ERPNext kitting, and discovery risk):** Activate `4.1` versioned job packs, PPC ERPNext material/kitting readiness inside expanded Cold Eyes gates, and the EPG-aligned contractor review lane (#1), then add probabilistic discovery modeling with pre-engineered "if-found" kits and the offline `TabPFN-4`/`Autofit` harness (#3).
3. **Wave C (schedule, 4D SIMOPS, closed loop, handback, and multi-cycle learning):** Add P6 schedule integration, 4D SIMOPS, and the schedule/craft/LPO cut-line optimizer (#4 and #5), audited IMPACT Web write-back, shadow-scope detection, and PSSR handback tracking (#6), and the multi-cycle bow-wave ledger, actuals calibration, and finance-reviewed value ledger (#7).

Published benchmark ranges in this brief come from public summaries of AP-Networks, Becht, AACE RP 112R-20, 41R-08, and 116R-21, API RP 580/581/584, HOIS-RP-103, ASME PCC-1, ISO 14224:2016, NIST AI 600-1, OSHA 29 CFR 1910.119 and 1910.147, UK HSE HSG250/253, and public U.S. CSB investigation reports rather than proprietary raw benchmark databases. Unit 5A economic figures (`$1,979,059/day` LPO, `$22M` budget, 28-day outage) are synthetic scenario figures from Pearland Petroleum Corporation Refinery A and are presented as illustrative modeling values rather than audited refinery returns.
