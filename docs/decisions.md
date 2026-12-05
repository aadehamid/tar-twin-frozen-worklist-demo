# Decision records

Short records of the choices behind the design. Each one says what we chose, why, and what would make us revisit it.

## D1. Two FastAPI services in one repo

- **Decision.** IMPACT Web mock and the digital twin are separate services with separate databases and front ends, kept in one repository.
- **Why.** The twin should only reach scope through an API, which is how it would reach the real IMPACT Web. One repo keeps the demo easy to clone, run and version.
- **Revisit if.** Either service needs its own release cycle.

## D2. Start from the full-stack FastAPI template

- **Decision.** Both services start from [fastapi/full-stack-fastapi-template](https://github.com/fastapi/full-stack-fastapi-template): FastAPI, SQLModel, PostgreSQL, React with TypeScript and Vite, Tailwind with shadcn/ui, JWT auth, Docker Compose, pytest and Playwright.
- **Why.** It gives auth, a generated API client, tests and CI from day one, so the demo looks and behaves like real software.
- **Revisit if.** The template's Postgres coupling gets in the way of the Neo4j-backed twin. The twin then keeps the template's auth and front end and drops SQLModel for its plant data.
- **Status.** The template at `f8c6c14` builds and passes its lint, migrations and backend tests with no Docker, using local Postgres 18 and the Mailpit binary. Its Playwright suite passed in six of eight runs. Both failures were reset password tests. The template's signup test helper has a race that fits them, and we patch it when we fork the template. See the [template spike](spikes/template-no-docker.md).

## D3. Neo4j is the twin's master store

- **Decision.** The twin graph lives in Neo4j Community.
- **Why.** The twin's work is traversal: job to equipment to piping to valves to envelope to other jobs. Cypher states that directly. Neo4j Browser also lets architects check the graph themselves.
- **Revisit if.** The client standard for the graph store is different. The graph model doesn't depend on Neo4j-only features.

## D4. Relate in the browser for the graph panel

- **Decision.** The twin UI loads a copy of the graph into Relate, Neo4j's embedded Cypher engine, compiled to WebAssembly and running in a browser worker.
- **Why.** The audience sees real Cypher run against the real graph when they click a job, with no round trip. It shows the connection rather than a picture of it.
- **Known limits.** In the browser, Relate can't open a saved database file or URL, and there are no multi-statement transactions, so we seed it from a Cypher script. Neo4j stays the master.
- **Revisit if.** The phase 0 spike shows seeding or query speed is not good enough at about 5,000 nodes. The fallback is the same panel calling the twin API.
- **Status.** The phase 0 spike passed on 2026-11-27 ([spike](spikes/relate-wasm.md)). At 5,040 nodes, headless Chromium seeded the store in about 1.4 seconds and ran the chain and the walk in a median of 26 ms, so the fallback isn't needed. Relate's read-only mode can't hold seeded data, so the worker answers only named queries instead.

## D5. DEXPI through pyDEXPI

- **Decision.** The plant model is authored as DEXPI P&IDs with [pyDEXPI](https://github.com/process-intelligence-research/pyDEXPI) and loaded into Neo4j from its graph export.
- **Why.** DEXPI is the open standard for P&ID data exchange, and the client's P&IDs could reach the twin in this form. pyDEXPI reads and writes it, renders SVG and exports to NetworkX.
- **Revisit if.** The SVG render of generated sheets fails in the phase 0 spike. We then render our own SVG from the DEXPI topology and keep DEXPI as the data source.
- **Status.** The phase 0 spike passed on 2026-11-26. pyDEXPI built, validated and rendered sheet 200-PID-002 ([spike](spikes/dexpi-sheet.md)), so the fallback isn't needed.

## D6. A separate plot-plan layer

- **Decision.** Equipment positions and elevations live in a separate file keyed by tag, not in DEXPI.
- **Why.** DEXPI describes connectivity, not plot location. Scaffold and access clusters need location. Keeping it separate lets a 3D model or GIS layer replace it later.

## D7. External AI through a configurable API endpoint

Superseded by D16 on 26 November 2026. Kept for the record.

- **Decision.** The AI matcher calls a configurable external AI endpoint with an interchangeable default model.
- **Why.** A configurable endpoint lets a client swap in an approved hosted or self-hosted model by changing environment settings without modifying application code.
- **Guardrails.** The model chooses only from candidate tags, returns schema-checked JSON, and every proposal goes to a planner for review.
- **Revisit if.** A client requires a specific approved endpoint. Only the base URL and model setting change.

## D8. 2D first

- **Decision.** The demo is 2D: plot plan, P&ID sheets and graph panel.
- **Why.** The 3.1 features are about location, connectivity and scope, which 2D shows clearly. 3D adds build time without changing the argument for release one.
- **Revisit if.** The 4.2 demo needs a 4D view of logistics, which would read the same plot-plan layer.

## D9. Write through IMPACT Web's workflow (demo only)

- **Decision.** The twin reads IMPACT Web through its service account, which has a read-only role. The one write it makes is raising a change request after freeze, for the signed-in planner, through a delegate token that reaches one endpoint and runs IMPACT Web's normal change request handler (design section 5.8). IMPACT Web, not the twin, checks the user's role, the freeze and the switch, and marks the request as raised from the twin. The request is pending until the DRB decides in IMPACT Web. The twin can't approve, edit a request, or touch the freeze or the frozen copy. Each exercise has a switch that turns write-through off, and then the twin is read only.
- **Why.** The workshop said two things that pull against each other: IMPACT Web is under a code freeze and can't be changed now, and the room wanted changes made in the system of record with the twin feeling like one tool. Raising the request through IMPACT Web's existing workflow does both. The change still lands in the system of record and the DRB still decides. In the mock, IMPACT Web needs the delegated endpoint. For a real scope tool the story only works if its existing API already lets an integration raise a request for a named user, which is a question to confirm rather than an assumption to build on. That closes the loop in the demo: the planner sees the issue in the twin, raises it there, the DRB approves in IMPACT Web, and growth updates after the next sync.
- **Scope.** This is a demo choice, made on 2026-11-27. On 2026-11-28, the default state of the per-exercise `twin_write_through` switch was set to `off` (read-only). On 2026-12-03, Hamid decided to make write-through the default again while keeping the toggle to demonstrate read-only behavior ("make the twin write through default. We can always have an option to turn it off to show how it will work if we tunr it off."). The workshop named three integration options: show-only read-only guidance, starting IMPACT Web's own change-request workflow, and writing scope decisions directly back to IMPACT Web; this demo uses the middle option (starting IMPACT Web's own change-request workflow) and never writes scope decisions back. Every fresh exercise now opens with `twin_write_through` set to `on`, and facilitators or the TAR Manager can toggle it `off` at any time in IMPACT Web (header toggle or TAR Controls) to show strict read-only fallback (`403` + copyable prefilled text). A one-shot startup migration flips only the seeded `EX-DEMO` row on existing databases so any custom planning exercise explicitly switched `off` stays `off`. If switch metadata is missing on the Twin side, the Twin fails closed (`off`). The proposal deck is unchanged.
- **Checks.** The Quint rules `WorkflowOnly` and `ReadOnlyMode`, and the write-through contract tests in design section 9.
- **Earlier version.** Until 2026-11-27 this decision was "read only from IMPACT Web": the twin never wrote to it.

## D10. Layered verification, with Quint for the workflow

- **Decision.** Check data with Pydantic and SHACL (through n10s), calculations with Hypothesis property tests, and the sync, review and freeze workflow with a Quint spec checked by Apalache or TLC. Bend 2 is an optional spike for proving the cost rules.
- **Why.** Each tool fits one kind of mistake. SHACL catches bad plant and scope data, property tests catch bad maths, and model checking catches workflow states nobody thought to test. Quint reads more like code than TLA+ and still compiles to TLA+. Bend 2 is promising but young, and it can't run inside the Python services yet.
- **Status.** The SHACL half passed its phase 0 spike on 2026-11-27 ([spike](spikes/shacl-n10s.md)). n10s found the same violations as pySHACL on 18 mutants and at 5,040 nodes, and its trigger refused every bad write. Two things change. The guard lets writes through if the shapes node is missing or the trigger is paused, so the loader checks both before each sync, under a lock that resets and shape changes also take. The trigger checks each transaction on its own, so each sync is one transaction. Rules that walk paths or do arithmetic run as Cypher or Python checks in the loader. The Quint half passed its spike the same day ([spike](spikes/quint-worklist.md)). Apalache to 10 steps, TLC on a smaller instance and 20,000 simulated traces found no broken rule, and both checkers caught all twelve seeded bugs, three of them added after review found two rules too weak. After the write-through change (D9) they caught all eighteen. TLC can't cover the full instance on this hardware, so CI runs Apalache at 6 steps and a nightly job runs the rest. The optional Bend 2 spike also passed ([spike](spikes/bend-cost.md)). It proved the cluster cost rule for one shared setup, and the Lean kernel accepted the proof. Bend stays out of the build path until it has a Python target.
- **Revisit if.** Bend 2 gains a Python target and a stable checker, or the client wants TLA+ itself, which Quint can produce.

## D11. Validation first, and cross-model PR review

- **Decision.** Every change starts with acceptance criteria and checks that fail before the code exists. Every PR is reviewed by a different AI model from its author before merge.
- **Why.** Hamid's rule for this repo. Writing the checks first stops the tests from being shaped to fit whatever the code does. A second model tends to catch mistakes the author model misses.

## D12. One codebase, two modes

- **Decision.** Demo mode and planning mode share the same services. Planning mode adds exercises, per-exercise roles, an exercise clock and a facilitator console.
- **Why.** A team rehearsal uses the exact system the demo shows, so the demo shows the same system a team would use.
- **Revisit if.** Planning-mode needs, such as many teams at once, start to slow the demo down.

## D13. Host team exercises on one exe.dev VM

- **Decision.** One exe.dev VM on Hamid's Personal plan (2 vCPU, 4 GB) runs the whole system with Docker Compose. Sign-in comes through exe.dev, and roles come from our own membership table.
- **Why.** It gives private HTTPS, sign-in by email and persistent disks for $15 a month, with no server to run. The data is synthetic, so a host outside the client's network is fine.
- **Revisit if.** The 15-user soak test goes over the memory budget (move to 4 vCPU and 8 GB), the team needs SSO or sharing controls (Work plan), or real client data comes in (a client-approved host).

## D14. Trust identity from loopback only

- **Decision.** The edge runs in host network mode, listens on 127.0.0.1:8000 only, routes both apps by path, and passes the exe.dev identity headers only when the peer is 127.0.0.1. The apps stay on the Compose bridge network with loopback-only Docker mappings outside the proxy's range.
- **Why.** The phase 0 spike showed the exe.dev proxy connects over loopback and replaces client-sent `X-ExeDev-*` headers, and that containers can't reach the host's loopback ([spike results](spikes/exe-hosting.md)). A peer-address rule on loopback is simple to test. One port avoids depending on how exe.dev handles alternate ports for Web shares, after its over-sharing incident ([exe.dev security note](https://exe.dev/security/over-sharing)).
- **Revisit if.** exe.dev changes how the proxy connects, the site goes public, or anything other than our stack and exe.dev's agent runs on the host.

## D15. Code first, AI only to tell names apart

- **Decision.** Deterministic code normalizes, parses tags, applies aliases, scores with rapidfuzz and gathers DEXPI facts. The AI only chooses among code's candidates when names are ambiguous, code checks its answer, and only code or a planner can accept a match. The demo shows the split and compares it with code alone and AI on everything.
- **Why.** Code is repeatable and testable, and it handles most of the field. Telling E-201A, B and C apart from "middle shell" needs plant context, which is where a model helps. Checking the model with code keeps it from inventing tags or evidence.
- **Revisit if.** The live evaluation shows the AI adds little on the sibling and process-context classes, or a client won't allow a model in the loop. Offline mode already runs without it.

## D16. Dedicated decision model instead of a general reasoning model

- **Decision.** The AI matcher calls a dedicated decision model through the configured Decisions API (`DECIDER_URL`, `DECIDER_MODEL`). The separate explanation model (`REASON_MODEL`) no longer picks tags and only writes reasons. This replaces D7.
- **Why.** The matcher only asks the AI to choose among code's candidates, which is the question a decision model answers. A decision model returns a probability for each candidate, can't name an option it wasn't given, and has no free text to parse. In the phase 0 spike it got all 18 calls right, including the planted instruction, gave the same answer every run, and took about 0.3 seconds median against 2.9 seconds for the general chat model ([spike](spikes/decider-matcher.md)).
- **Reasons.** The decision model writes no prose reason. The explanation model, through the configured chat completions endpoint, writes the one-line reason a planner reads. It runs only after the checker has passed a decision-model pick, sees only that pick and its facts, and never changes the outcome. If the explanation model is slow, fails or isn't configured, the queue shows the candidate probabilities and the evidence fact without a reason. The phase 0 spike already showed the explanation model returns schema-valid JSON at 2.9 seconds median, so reasons are written in the background and appear when ready. Evidence is requested as a second bounded choice question over fact IDs.
- **Hosting.** exe.dev stays the host (D13). FastAPI Cloud was considered and set aside, because it has no Neo4j and no sign-in gate for invited participants.
- **Revisit if.** The configured endpoint gets rate limited or withdrawn (swap `DECIDER_MODEL` and rerun the evaluation), the 200-request evaluation shows weak results on the sibling or process-context classes, or a client wants the model hosted in its own network.

## D17. Shared Relate memory for every coding agent

- **Decision.** Every coding agent on this repository shares one Relate graph as long-term memory. `scripts/memory.sh` is the only way to save to it. The store is the git-ignored `.relate-memory/` folder at the root of the main checkout, so every worktree shares it. The graph follows Relate's `relate-agent-memory` model: entities, episodes, and facts with a slot, two time ranges and a link to the episode they came from. A correction closes the old fact and keeps it in the history. Recall uses full-text search over current facts. The skill at `.agents/skills/project-memory/SKILL.md` says when to read and how to save, `AGENTS.md` points to it, a session-start hook prints the newest facts, and workspace settings instruct agents to read `AGENTS.md`.
- **Why.** Hamid asked for it on 2026-11-27 for this repository, copying a setup approved for another repository on the same day. Each agent otherwise keeps notes in its own folder, where other agents cannot read them. The store stays out of `.git` because sandboxed agent workspaces block writes inside `.git`.
- **Syncing across machines.** File-sync services can mirror the store across machines, but Relate's write lock holds only on one machine. Agents save from one machine at a time. `scripts/memory.sh` refuses to save, and `check` fails, when a sync conflict leaves conflicted copies in the store.
- **Maintenance.** Since 2026-11-27, `scripts/memory.sh`, its Cypher files and `tests/test_memory.py` come from the `relate-project-memory` skill, whose installer (`install.py --update`) replaces them. Hamid asked for that update on 2026-11-27: "Please resolve bring tar-twin up to date". Change the skill's templates, not these copies.
- **Revisit if.** All agents share one embedding model, which would make vector recall worth adding, or saves from two machines at once become common.

## D18. PPC Refinery A Unit 5A alignment, hybrid data generation, Supporting Documents viewer, and six 3.1 enhancements

- **Date.** 2026-11-30
- **Decision.**
  1. **Unit 5A canonical alignment.** Re-base the synthetic turnaround scenario from standalone Unit 200 to fictional Pearland Petroleum Corporation (PPC) Refinery A (`SITE-REF-A`) Unit 5A Diesel Hydrotreater (`510`-series tags, `TAR-5A-2028`, `510-PID-001..005`, `ENV-510-01..06`, `REFA-U5A-*`, `WR-5A-xxxx`, `CR-5A-xxx`), avoiding any tag collision with PPC Unit `4B` (`K-201`) and `LINE-VGO-HCU` (`P-201A/B`). Centralize unit metadata in `data/scenario/scenario-config.json`. Align `jobs/scenario/physics.py` and `process-basis.json` to PPC `refinery_a_design_basis.yaml` (60,000 BPSD capacity, `EQ-07` H2 uptake `0.0045` SR / `0.0160` LCO, `REFA.DHT.FI_5101.PV` 0 to 80 t/day, SRU Unit `9`), `WM-3` catalyst WABT aging (335 C SOR to 385 C EOR at 1.80 C/1000 h), and site-specific Pyomo LP LPO (`$1,979,059/day`) computed read-only from PPC's `planning_lp.py`. Use neighboring Pearland units (`4A` FCC, `4B` HCU `K-201`, `5C` Reformer) for wrong-unit matcher traps. Leave `docs/spikes/` and `spikes/` as historical Phase 0 records (note: on 2026-12-02, personal email and AI model/vendor identifiers in the Phase 0 spikes were redacted while preserving all measured results and replay tests).
  2. **Public privacy boundary.** Keep fictional Pearland Petroleum Corporation Refinery A Unit 5A synthetic data public in `tar-twin-frozen-worklist-demo`, while `filter.py` continues blocking all real companies, consultancies, real refinery cities/sites, SSNs, and non-allowlisted plant tags. Keep `pearland-petroleum-corporation` private and unmodified during Stage 1.
  3. **Hybrid data generation split.** Deterministic Python (`jobs/scenario/`) owns all structured data (JSONs, 5 pyDEXPI 2.0.1 XMLs, Master Blinds List CSV, exercise fixtures, and `data/scenario/manifest.json`). AI-assisted authoring owns all non-deterministic visual and unstructured artifacts: the 5 interactive ISA 5.1 / ISO 10628-2 P&ID SVGs (`510-PID-001.svg` to `005.svg`) preserving exact `<g id="...">` highlight wrappers, 4 Outlook `.eml` emails, and 5 engineering/inspection/governance PDFs tracked in `data/scenario/unstructured-manifest.json` and `data/scenario/documents/index.json`. Every authored artifact is validated automatically for XML validity, 100% `<g id>` parity, `filter.py` compliance, and factual consistency with the Python JSONs.
  4. **Option 2 Supporting Documents viewer and six 3.1 enhancements.** Ship a read-only Supporting Documents drawer in both IMPACT Web and Digital Twin, plus six turnaround best-practice features: (1) AP-Networks scope-growth quartile bands (~19% avg vs ~7% top quartile) and PPC LP `$1,979,059/day` LPO beside the unvalidated `$2M/day` workshop default; (2) API 580/581 RBSR, API 571 damage mechanisms (`HTHA`, `NH4HS`, `Amine SCC`), and NII deferral candidates (`D-5105`); (3) `R-5101`/`R-5102` critical-path protection, One-In/One-Out late-scope offset suggestions, and cut-line knock-on warnings; (4) `T-18` capital tie-in IFC gate status; (5) 2025 Phase 7 Lookback temporary repair expiry locks (`TR-510-01` `510-P-0412` clamp, `TR-510-05` `C-5101` tray clip) warning if cut below budget; and (6) pre-freeze Cold Eyes 5-gate readiness checklist plus prior `TAR-5A-2025` man-hours comparison.
- **Why.** Aligning the 3.1 Frozen Work List demo with the fictional Pearland Refinery A digital plant makes the physics, LP economics, neighboring units, and supporting emails/PDFs coherent for turnaround workshops while keeping deterministic structured data strictly reproducible and delegating rich unstructured/visual authoring under automated validation.
- **Revisit if.** Stage 2 cross-repo linkage with `pearland-petroleum-corporation` changes Unit 5A capacity, tag numbering, or LP margin assumptions, or if deterministic P&ID layout generation becomes preferable to separately authored SVGs. (Note on 2026-12-04: amended by D21, moving deterministic Unit 5A plant, OT, and context bundle authoring upstream into PPC `unit5a-v1/` while TAR consumes a vendored read-only copy under `data/upstream/unit5a-v1/` and retains the five interactive SVGs in `data/scenario/dexpi/`.)

## D19. Dynamic physical cluster computation, stable location-keyed IDs, and ranking preview scope

- **Date.** 2026-12-03
- **Decision.**
  1. **Zero runtime lookup of `clusters-and-duplicates.json`.** Compute isolation, scaffold, crane-access clusters, and cross-discipline duplicate pairs dynamically from DEXPI isolation envelopes (`isolation-envelopes.json`), 2D plot-plan geometry (`plot-plan.json`), equipment master classes (`equipment-master.json`), and live active scope items, so newly added work requests join clusters automatically and resolving ambiguous tags updates duplicates live. Keep `clusters-and-duplicates.json` only as the equipment-tag-group and benchmark-duplicate-pair reference key (its historical hardcoded `CL-SCAF-01..07` IDs and scaffold hours from `jobs/scenario/worklist.py` are non-normative; runtime IDs and shared setup hours follow the D19 physical geometry norms below).
  2. **Deterministic physical geometry norms and location-keyed IDs.** Compute shared setup hours strictly from physical plant properties rather than mutable job-hour totals so cluster hours never drift as matches are confirmed or jobs are added, and key cluster IDs on physical location (`ENV-510-xx`, `CL-SCAF-{area}-{first_tag}`, `CL-ACC-{area}`) so stored planner confirmations never re-target a different bundle:
     - Isolation: `blind_estimate * 36 h` at pipefitter rate (`$225/h`), matching `jobs/scenario/worklist.py`.
     - Scaffold (`<= 14.0 m` 2D and `<= 3.0 m` elevation connected components per area across tags with `>= 1` scaffolder job each, requiring `>= 2` total scaffolder jobs and `>= 1,000 h` across the component): `round_to_10(sum(class_base + 4 * footprint_m2 + 40 * elevation_m))` at scaffolder rate (`$195/h`), with round class bases (`reactor: 600`, `column: 420`, `heater: 410`, `air_cooler: 290`, `exchanger: 290`, `vessel: 170`, default `250`).
     - Heavy-lift crane access (heavy-lift classes per area with `>= 2` tags and `>= 1,500 h` crane demand): `300 h` bay mobilization plus per-unit rigging (`reactor: 540`, `exchanger: 264`, `compressor: 160`, `turbine: 160`, default `200`) at crane/rigging rate (`$275/h`).
     - Debrief missed-cluster scoring uses the same physical geometry functions and scenario craft rates (`load_craft_rates`) rather than mixing answer-key hours with runtime hours (falling back to the answer-key entry only if an isolation envelope ID is absent from `isolation-envelopes.json`).
  3. **Explicit shared-setup allocation rule and ranking preview label.** Keep IMPACT Web's lump-sum work-request estimates unchanged, state the Twin's cluster-level pro-rata allocation rule explicitly in `Clusters & cut line`, and relabel the cut-line toggles as `"Scope ranking and shared-setup preview (what-if toggles)"` so the UI never overclaims individual-job Norms re-estimation (`31-f3`).
- **Why.** Following an external architecture audit on 2026-12-03, Hamid approved implementing all audit recommendations ("Please implement all of them."). Dynamic physical calculation eliminates scripted cluster lookups, prevents silent validation re-targeting when scope changes, and keeps UI labels honest about release-one boundaries.
- **Revisit if.** Standardized Phase 3 Norms estimates separate shared setup lines directly in IMPACT Web or a 3D layout model replaces 2D plot-plan proximity.

## D20. Batched SideQuestions triage calibration and 360-case synthetic Unit 5A benchmark

- **Date.** 2026-12-04
- **Decision.**
  1. **Single-call batched SideQuestions inference.** Add a pure-Python `SideQuestions` engine (`apps/twin/backend/twin/side_questions.py`) that asks the configured AI decision endpoint one base question plus N targeted binary side questions in a single batched API call, extracts calibrated `P(yes)` values with strict fail-closed validation, and combines their log-odds through a fitted L2-regularized logistic combiner. Avoid adding heavy runtime training dependencies (such as DSPy, PyTorch, or scikit-learn) to the Twin container to stay well inside the 4 GB hosting memory budget ([docs/hosting.md](hosting.md)).
  2. **Three fixed-class turnaround triage tasks backed by a deterministic 360-case benchmark.** Generate a seed-pinned synthetic benchmark (`jobs/generate_side_questions_benchmark.py` to `data/scenario/side-questions-benchmark.json`, 40 train / 40 val / 40 test per task) covering `match_gate` (propose Unit 5A match vs abstain), `duplicate_pair` (cross-discipline duplicate vs distinct scope), and `fit_to_frame_online` (online-executable screen-out vs requires TAR downtime). Ground all 510-series equipment tags and `TR-510-XX` lookback references in `equipment-master.json` and `work-requests.json`, and train the committed weights offline with `jobs/train_side_questions.py` into `data/scenario/side-questions-artifact.json` with SHA-256 benchmark provenance and 120 persisted held-out traces.
  3. **Fail-closed exercise governance.** Expose `GET /api/v1/matching/side-questions` and `POST /api/v1/matching/side-questions/evaluate` inside the Digital Twin Matching lab, reusing `_resolve_external_ai_allowed` so live external AI calls are blocked whenever `impactweb_client` is absent, the exercise sets `allow_external_ai` to anything other than `True`, or the exercise lookup fails. When live AI is disabled, replay recorded held-out test traces or clearly labeled deterministic offline heuristic previews.
- **Why.** Hamid asked to apply the SideQuestions pattern where the demo already calls its AI decision endpoint and to create additional synthetic training data so turnaround planners can see how modern single-call binary verification improves abstention, duplicate screening, and Fit-to-Frame triage without changing deterministic matching or system-of-record rules.
- **Revisit if.** Real pilot work-request datasets replace synthetic Unit 5A data for combiner retraining or the Twin adopts a multi-class candidate reranker beyond binary gating.

## D21. Upstream PPC `unit5a-v1/` bundle authority, vendored offline consumption, and 2025 to 2028 document timeline crosswalk

- **Date.** 2026-12-04
- **Decision.**
  1. **One-way authority from PPC downstream into TAR.** Pearland Petroleum Corporation (`pearland-petroleum-corporation`, private, `ADR-0081`) becomes the single upstream author of the Unit 5A `unit5a-v1/` bundle (`bundle_manifest.json` with SHA-256 digests, `provenance: "SYNTHETIC"`, `timestamp_basis: "logical"`, and `scan_observable_bytes_v2` zero-leak receipt, plus `plant/`, `ot/`, and `context/`). This repository (`tar-twin-frozen-worklist-demo`, public) remains `100%` offline-runnable (including from a downloaded `.zip` archive) by consuming a committed read-only snapshot under `data/upstream/unit5a-v1/` while keeping interactive turnaround workflow writes local to Postgres 16 and Neo4j (Compose) or SQLite and `MemoryPlantStore` (standalone). Authority stays strictly one-way from PPC downstream; TAR does not export ECE evidence back upstream in v1 (any future Stage 4 flow-back requires a joint PPC and ECE ADR).
  2. **Shared DEXPI, instrumentation, PSV, and OT namespace contract.** PPC pins `pydexpi==2.1.0` to match TAR (`apps/twin/Dockerfile`, `apps/twin/backend/pyproject.toml`, `scripts/check.sh`) and generates `plant/dexpi/510-PID-001.xml` to `510-PID-005.xml` containing all 32 major equipment items, 84 nozzles, 78 piping segments, 43 valves, 27 off-page connectors, 143 instruments (`ProcessInstrumentationFunction` with `ProcessInstrumentationFunctionLabel`, adding `FI-5101`, `AI-5102`, and `AIC-5102` to the 140 existing tags, each carrying an engineering unit and `measures_tag` to `parent_tag` mapping), and 30 PSVs (`SpringLoadedAngleGlobeSafetyValve` with `SafetyValveOrFittingLabel`). When loaded into TAR's plant graph, XML PSVs load under `:ReliefValve` and instruments under `:Instrument` (never `:Equipment`, preserving `equipment_count == 32` and `boundary_valve_count == 112`). The five interactive ISA 5.1 SVG drawings remain in `data/scenario/dexpi/` (preserving D18 `32/32` equipment and `112/112` boundary-valve `<g id="...">` parity) until EDI or pyDEXPI renders them from XML. PPC's `ot/unit5a-ice-mapping.yaml` bridges `REFA.DHT.<TAG_UNDERSCORE>.<SUFFIX>` (`.PV`, `.SP`, `.OP`) to `<TAG-HYPHEN>` onto frozen `ice-contracts-v1.2.0` (`BAR -> KPA`, `CEL`, `J62 -> MQH`, `L71 -> KGS`, `P1`, and projection-only `ppmw -> P1 * 1e-4`).
  3. **May 2026 versus March 2028 document timeline crosswalk (`timestamp_basis: "logical"`).** PPC's `context/` slice unifies 18 observable synthetic Unit 5A documents under `ece-contracts-v1.0.0` (`timestamp_basis: "logical"`, all six monotonic timestamps with `ingested_at >= delivered_at + 60s`) across three stages without altering the frozen `384`-document `PPC-018` catalog (`a5687a05...`) byte for byte:
     - **Stage 1 (`2025` lookback):** `DOC-PDF-04` (`TAR-5A-2025` Phase 7 Lookback).
     - **Stage 2 (May to June `2026` PPC operational gate, `DEC-PPC-M11`):** PPC's untouched eight observable `PPC-018` Unit 5A artifacts (`ART-U5A-01-REL` through `ART-U5A-08-OTJSON`), admitted at the June `2026` cutoff while all nine `2028` documents remain blocked.
     - **Stage 3 (early-`2028` TAR worklist freeze, `TAR-5A-2028`):** Nine early-`2028` turnaround documents (`DOC-PDF-01..03`, `DOC-PDF-05`, `DOC-EML-01..04`, `DOC-CSV-01`), admitted alongside Stages 1 and 2 at the March `2028` worklist freeze (`18 / 18` admitted). `context/timeline-crosswalk.json` links Stage 2 operational records to Unit 5A sub-equipment and documents how the May `2026` gate feeds the March `2028` freeze without modifying Stage 2 bytes.
- **Why.** On 2026-12-04, Hamid approved the locked `unit5a-v1/` contract and authorized end-to-end execution ("/goal work through the goals until everything is none with no obvious or hidden issues... we are trying to build a cohesive world in a complexe landscape of different capabilities"). Moving Unit 5A plant, OT, and context authoring upstream into PPC removes inverted dependencies and lets EDI, ICE, ECE, and TAR share one coherent synthetic refinery truth without weakening PPC's private boundary or TAR's offline portability.
- **Revisit if.** EDI or pyDEXPI renders interactive ISA 5.1 SVGs directly from DEXPI XML (retiring the separate AI-authored SVGs in `data/scenario/dexpi/`), or a joint PPC and ECE ADR authorizes Stage 4 turnaround workflow evidence flowing back upstream.
