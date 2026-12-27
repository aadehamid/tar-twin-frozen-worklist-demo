# Verification and validation plan

Version 0.1, for review.

The data is synthetic, but it has to hold up in front of turnaround planners and engineers. Every piece is checked as it is written, not at the end. There are four layers, from cheapest to strongest, plus a person reviewing it.

| Layer | What it checks | Tool | When it runs |
|---|---|---|---|
| 1. Schemas | Every record has the right fields, types and formats | Pydantic models, DEXPI checks through pyDEXPI | On every write, in the generator and the APIs |
| 2. Engineering rules | The plant and work list make engineering sense | SHACL shapes run in Neo4j through neosemantics (n10s), plus Python rule checks for the Postgres side | After every load, and inside the load transaction for the twin |
| 3. Properties | The calculations obey their rules for any input, not just the seeded data | Hypothesis property-based tests in pytest | In CI on every push |
| 4. Formal specs | The workflow (sync, review, freeze, change log) can't reach a bad state | Quint (TLA), checked with Apalache or TLC | In CI, and the spec's traces drive tests against the real APIs |
| Human review | The scenario reads like a real hydrotreater turnaround | Hamid, plus any SME he brings in | At the end of phase 1 and before each demo |

## 1. Schemas

- Pydantic models for every work request, equipment record, plot-plan entry and API payload. A bad record fails at the point it is written ([D10](decisions.md), [D11](decisions.md)).
- DEXPI sheets are built with pyDEXPI and re-read after writing. A sheet that doesn't read back the same way fails the build ([D5](decisions.md), [D10](decisions.md)).

## 2. Engineering rules (SHACL)

SHACL runs on the twin's graph, so it can refuse a bad twin load but not an IMPACT Web save that already happened. The two sides split the work. IMPACT Web checks its own fields when they're saved. The twin checks everything that needs the plant model, such as work type against equipment class, and holds a failing item in the review queue with a clear message instead of matching it.

Neosemantics can validate a Neo4j graph against SHACL shapes, either for the whole graph or as a check inside a transaction that rolls back if a change breaks a rule ([Neo4j Labs, n10s validation](https://neo4j.com/labs/neosemantics/4.2/validation/)). The twin loader runs its writes this way. The [phase 0 spike](spikes/shacl-n10s.md) confirmed the trigger refuses bad writes on Neo4j 5.26, but only while the shapes are loaded and the trigger is running. If either is missing, writes go through unchecked. So before each sync the loader checks both. Syncs, resets and shape changes take one lock, and each sync is one transaction. About half the rules below can be n10s shapes. The rest need paths, lookups or arithmetic, so they run as Cypher checks in the same transaction or as Python checks on the rows before the write. The spike's section 6 sorts each rule.

Starting rule set, to be reviewed and extended in phase 1:

- Plant
  - Every equipment tag matches the Unit 5A tag pattern and exists in the CMMS master ([D10](decisions.md)).
  - Every pressure vessel, column, reactor and exchanger shell has at least one relief path to a PSV ([D5](decisions.md), [D10](decisions.md)).
  - Every PSV protects at least one item of equipment ([D5](decisions.md), [D10](decisions.md)).
  - Every shell-and-tube exchanger has shell-side and tube-side inlet and outlet nozzles ([D5](decisions.md), [D10](decisions.md)).
  - Every pump and compressor has suction and discharge block valves ([D5](decisions.md), [D10](decisions.md)).
  - Every isolation envelope is closed: every path leaving it ends at a block valve or blind point on its boundary ([D3](decisions.md), [D10](decisions.md)).
  - Every major item has a plot position inside its area, and equipment footprints don't overlap ([D6](decisions.md), [D10](decisions.md)).
- Scope
  - Every scope item has a driver, a source group, a RIPT score and an estimate split by craft ([D10](decisions.md)).
  - Craft hours add up to the item's total, and cost is consistent with hours at the scenario's labor rates ([D10](decisions.md)).
  - Work type fits equipment class. A bundle pull only goes on an exchanger. A tray inspection only goes on a column. A PSV recertification only goes on a PSV ([D10](decisions.md)).
  - Every frozen item ends in one of four outcomes: matched (exactly one accepted equipment match), unresolved, unit general, or incompatible ([D10](decisions.md), [D15](decisions.md)).
  - Every accepted AI match has a named reviewer ([D15](decisions.md), [D16](decisions.md)).

The checks on the matcher itself, deterministic and AI, are in [matching-showcase.md](matching-showcase.md) section 5.

## 3. Properties (Hypothesis)

The calculations get property tests that run on thousands of generated inputs:

- **Clusters.** A cluster's cost is never more than the sum of its items' standalone costs. Each shared cost is counted exactly once ([D10](decisions.md)).
- **Cut line.** When the budget is feasible, everything above the line fits it. Mandatory items are always above the line. If mandatory items alone exceed the budget, the run is marked infeasible with the shortfall, and nothing discretionary sits above the line. Moving an item from below to above never lowers the total above the line ([D10](decisions.md)).
- **Match rate.** It stays between 0 and 100. Accepting a proposal never lowers it ([D10](decisions.md), [D15](decisions.md)).
- **Baseline.** Scope growth equals the sum of the change events' hour deltas ([D10](decisions.md)).
- **Sync.** Running the same sync twice gives the same graph ([D3](decisions.md), [D10](decisions.md)).

### Optional cost checks with CrossHair

Run these [D10](decisions.md) checks from the repository root in Bash when changing shared costs or the dollar cut line. [CrossHair](https://crosshair.readthedocs.io/en/latest/contracts.html) checks the [contracts](../scripts/crosshair_costs.py) against the production Python functions. This command runs separately from CI and the Hypothesis tests.

```bash
PYTHONPATH="$PWD/apps/twin/backend" uv run --no-project --python 3.12 --with crosshair-tool==0.0.118 crosshair check --report_all --per_condition_timeout 5 scripts/crosshair_costs.py
```

Look for six confirmations. A timeout or a missing confirmation leaves that condition unresolved, even if the command exits successfully. Reproduce any counterexample in Python and add a regression test before fixing it.

Both examples call `evaluate_cut_line` with two candidate jobs. The shared setup example uses two mandatory jobs with distinct priority scores to keep the ranking fixed. Neither, either or both can use one scaffold setup. The three costs vary independently from zero to 1 million dollars. The contracts check the total and the setup charge.

The budget example uses one mandatory job and one discretionary job. Each costs between zero and 1 million dollars. The budget ranges from zero to 2 million dollars. The contracts check feasibility, shortfall, total cost and which jobs qualify. The mandatory job stays above the line even when it exceeds the budget.

These are test bounds, not input validation. For example, a cost of `10**309` raises `OverflowError` in the ranking calculation. These examples do not cover larger worklists, competing setups, forced selections or labor limits.

### Optional Unit 5A parity checks with CrossHair

Run these checks when refreshing `unit5a_access.py`, `unit5a_cpm.py`, or `unit5a_network_access.py` from PPC. [CrossHair](https://crosshair.readthedocs.io/en/latest/contracts.html) checks [scripts/crosshair_unit5a_parity.py](../scripts/crosshair_unit5a_parity.py) over finite, single-variable templates.

```bash
PYTHONPATH="$PWD/apps/twin/backend" uv run --no-project --python 3.12 --with crosshair-tool==0.0.118 --with z3-solver==5.5.0.0 crosshair check --report_all --per_condition_timeout 15 scripts/crosshair_unit5a_parity.py
```

Look for six confirmations. A timeout or missing confirmation leaves that check unresolved, even when the command exits 0. These are finite test bounds, not unbounded proofs.

The three UTC round-trip checks (`instant_preserves_utc_second`, `instant_preserves_utc_hour`, and `instant_preserves_utc_minute`) check single-field templates (`0..59`, `0..23`, `0..59`). A joint `(hour, minute)` check timed out at 15 seconds.

`instant_rejects_seven_fractional_digits` checks 10 fixed 7-digit dot-`Z` strings (`0..9`). It does not cover 8 or more digits, comma decimals, or non-`Z` offsets. `instant_rejects_naive_hour` checks 24 fixed naive ISO strings (`0..23`). It does not cover space separators, `HH:MM`, fractional seconds, or date-only inputs.

`starts_rejects_early_or_off_grid` checks 17 integers (`-4..12`) against private `_calculate()` on one task with `CAL-NIGHT` (`step=2`, `not_before_shift=1`) and zero links. It does not cover dependency links, multi-shift spans, or `simulate()`'s horizon ceiling.

### Local Unit 5A history

The [D26 reader](../data/upstream/world-bundle/README.md) verifies each observable issue against the publisher's contract. Run the [symbolic checks](../scripts/crosshair_unit5a_history.py) from the repository root in Bash.

```bash
PYTHONPATH="$PWD/apps/twin/backend:$PWD/tests" uv run --no-project --python 3.12 --with crosshair-tool==0.0.118 --with z3-solver==5.5.0.0 --with httpx --with pydantic python -m crosshair check --report_all --per_condition_timeout 10 scripts/crosshair_unit5a_history.py
```

Expect one confirmation for each `post:` line, including five for `estimate_delivery`. Check the source line numbers. An absent or inconclusive result leaves that claim open even if the command succeeds.

| Check | Bounds |
| --- | --- |
| `resource_scope` | A mapped or unmapped role, optional grants on two resources, a writable view and a duplicate role |
| `visible_receipts` | One header and a separately issued reading, with each receipt present or absent |
| `inspection_candidate` | Two months, a missing or adverse first point, a required opening and 0 to 744 excursion hours in the second month |
| `inspection_observation` | Either point of a normal pair. Test an alert, either exceedance, missing status, value, hours or month, positive hours, and a reading at or above the standard limit |
| `temperature_link` | One reactor point and one estimate. Vary the stream, equipment, date, provenance and duplicate month |
| `estimate_fields` | Change one of elapsed hours, aging rate and remaining hours to null, zero, 1.5, false or minus one |
| `publication_key` | One nested publication, assessment or order status time. Whole seconds with Z, zero or nonzero fractions, or a UTC offset |
| `estimate_delivery` | One planner at T-10 with three possible batches, a conflicting denial and a possible six-decimal alias. Check the series, assessment, reading, estimate header and estimate point separately through the D23 reader |
| `workshop_label` | Whole dollars from -1 to 1 billion and either the assumption or derived label |

These checks use invented inputs in memory. They exclude network access, persistent storage and browser behavior. The [reader tests](../tests/test_world_bundle.py) exercise both delivery paths. The [dated API tests](../tests/test_unit5a_history.py) and [generated examples](../tests/test_unit5a_properties.py) cover the observation calendar, role restrictions, gaps and rounding. A private trial cannot certify a released version.

## 4. Formal specs (Quint)

The workflow is where bugs would hurt credibility most: a change slipping past the log, a baseline that moves, or the twin writing to IMPACT Web outside its workflow. It is specified in Quint, which is built on TLA, the same logic as TLA+, and can be checked with the Apalache or TLC model checkers ([Quint FAQ](https://quint.sh/faq)).

`specs/worklist.qnt` models IMPACT Web, the twin, the sync, the review queue and freeze as one state machine. The model checker checks every reachable state, up to a bound, against these rules:

- **Workflow only.** A twin step leaves IMPACT Web as it was, or, with write-through on and the list frozen, raises exactly one pending change request from the twin, against the request's current version and hours, and changes nothing else. The twin never approves, edits a request, or touches the freeze or the frozen copy ([D9](decisions.md), [D10](decisions.md)). The raised request's target can't be negative, the same rule IMPACT Web's own raise applies. The model tracks only approvals on the feed. In the services, IMPACT Web's normal handler puts the pending row on the feed, the twin can't write the feed directly, and a pending row adds no change event or growth.
- **Read-only mode.** With an exercise's write-through switch off, no change request comes from the twin ([D9](decisions.md), [D10](decisions.md)). The model fixes the switch for a whole trace, so this covers exercises that start with it off. Turning it off part way through is left to the contract tests in design.md section 9.
- **Baseline fixed.** After freeze, the baseline never changes ([D10](decisions.md)).
- **Nothing missed.** Every approved change after freeze shows up as exactly one change event once a sync that starts after the approval finishes, however syncs overlap or repeat. A sync that finishes applies the whole window it read. The model doesn't claim that a sync will ever run ([D10](decisions.md)).
- **Freeze is exact.** Freeze copies exactly the requests whose current version the DRB accepted, at their hours at that moment, and the twin baseline always equals that copy, whichever order a freeze and an edit arrive in ([D10](decisions.md)).
- **Humans decide.** No AI proposal becomes accepted without a reviewer step. System acceptance is limited to exact and high-scoring rule matches, and the trace records it ([D10](decisions.md), [D15](decisions.md), [D16](decisions.md)).
- **Growth adds up.** In IMPACT Web, a request's live hours equal its live hours at the moment of freeze plus every approved change delta. That holds for requests left out of the frozen copy too. In the twin, scope growth equals the sum of the deltas of the change events it has applied. The two agree once a sync catches up. Pending and rejected changes add nothing ([D10](decisions.md)).
- **Gate.** The twin can't mark the baseline ready for use if the match rate on frozen items is below the gate. The freeze itself doesn't depend on the gate ([D10](decisions.md)).

The [phase 0 spike](spikes/quint-worklist.md) wrote the first version of this spec. Apalache found no broken rule in any trace up to 10 steps, TLC walked every state of a smaller instance, and both caught all twelve seeded bugs. One seeded bug first slipped through because its rule read the same setting the bug changed, so rules now state what's allowed in their own words. Review by a second model then found that Nothing missed and Freeze is exact were too weak to catch a sync that drops its window or a freeze that copies unaccepted requests. Both rules were tightened, with three more seeded bugs to prove it. The write-through change then replaced Read only with Workflow only and added Read-only mode, with six more seeded bugs, one of them added after review, and the full run passed again with all eighteen caught.

From phase 4 the spec also covers exercises, the clock, roles, concurrent editors and the change process from [interactive-planning.md](interactive-planning.md).

The same spec also produces example traces, such as "add after freeze, sync, review". A small test harness replays them against the real FastAPI services, which ties the spec to the code rather than letting it drift into a separate document. Sync and matching traces are replayed from phase 4, baseline and change traces from phase 6, and planning-mode traces in phase 8, each once the APIs they need exist.

### The operating panel

[`specs/operating_history.qnt`](../specs/operating_history.qnt) models the KPI panel's request, cancellation and retry logic in [useRead](../apps/twin/frontend/src/decisionData.ts). A request selects one of three months and one of two sessions. The session represents the exercise, viewer, role and scope revision. Only the first session has access. A reply can fail or lack temperature, sulfur or remaining life. Only the current attempt may update the display. An estimate requires both a temperature and a month in which the estimate is available. In this example it can first arrive in the second month.

Run `quint verify specs/operating_history.qnt --invariant safe --max-steps 6` with Quint 0.35.0 and Apalache 0.62.4. The model permits a current request and two delayed responses. In separate disposable copies, replace the condition in `val accept` with `true`, then with `reply.session == selected.session and reply.month == selected.month`. Both changes must produce a counterexample. Restore the original and verify again. The check covers safety within this bound. It makes no assumption about eventual delivery.

The model abstracts the transport and permissions. It cannot establish how other views handle a session change. The [operating panel test](../tests/e2e/test_twin_ui.py) delays two real replies, returns to a previous month, forces a failure and retries. The [session tests](../tests/e2e/test_unit5a_sessions.py) use an invented bundle and authenticated reads. They exercise guest entry, the bay, role changes, a deleted exercise, failed identity and work list reads and the phone question button. The [editing tests](../tests/e2e/test_unit5a_edits.py) cover failed handback and job pack refreshes, competing writes, discovery receipts and handback drafts by envelope and revision. The session tests return to a previous month, budget, work type or engineering answer while a read is pending or has failed. The [selection tests](../tests/e2e/test_unit5a_selection.py) check delayed or failed replies while a user changes equipment, drawing, question or role. The API tests check grants, cutoff and publication keys separately. The restart tests use a persistent test double and leave any earlier schedule untouched.

## Where Bend fits

Bend 2 is now a language with dependent types, where you write rules in a laws file and the compiler demands a proof that the code keeps them ([Bend on GitHub](https://github.com/bendlang/bend)). That fits the idea of proving the cost rules. The project's README also says it is young, mostly AI-written and not fully audited, and Python is only a planned target. So it stays out of the main build path. One optional spike: write the cluster-cost and cut-line rules as Bend laws and prove them, then check that the Python results match the Bend version on the same inputs. If it works cleanly it makes a good slide for an architect audience. If not, the Hypothesis properties already cover the same rules.

The [phase 0 spike](spikes/bend-cost.md) proved the cluster rule for a single shared setup: never more than standalone, setup counted once, and the saving equal to the setup times the extra items. The Lean kernel accepted the proof and rejected a tampered one, Bend's JavaScript matched Python on 5,000 cases, and all four seeded bugs failed at a proof. "Never more" alone missed three of the four bugs, so the Hypothesis property for clusters checks both halves.

## What formal methods don't cover

The proofs and model checks show the software follows its rules. They don't show the rules match a real refinery. That part comes from the engineering rule set, the scenario spec and human review, which is why the human review gate stays in the plan.

## Formal verification skills (pstack, optional)

Where a bug is costly and ordinary tests rarely reach the failing case, agents may also use `pstack`'s optional formal-verification workflow skills (`create-formal-verification-skill`, `maintain-formal-verification-skill`, and `statechart` when TLA+/TLC or Lean 4 is used) alongside Pydantic, SHACL/n10s, Hypothesis, CrossHair, and Quint/Apalache. Follow the reusable rule in the `way-of-working` skill (`references/guardrails.md`, "Formal verification skills (pstack, optional)"). `pstack` is installed on operator workstations, not bundled in this repository or CI; hosts without it keep running `scripts/check.sh` and the documented checks above.
