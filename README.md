# TAR digital twin: frozen work list demo

Plan the Unit 5A turnaround at Pearland Petroleum Corporation’s synthetic Refinery A. The original 3.1 Frozen Work List workshop remains at `v1.0-workshop-baseline`. The current prototype links a scope decision to the issued schedule, materials and work-pack evidence.

## Start with the five cuts

Open the Digital Twin from the home page. Use the original EX-DEMO list on April 1, 2028. Start in **Scope** on E-5101C. Open the report for WR-5A-0171 and compare leaving space open with refilling the same budget. The initial $22M estimate has 93,284 h and exceeds six craft limits. Holding five jobs back removes 4,932 h. Refilling adds 180 h relative to the start. All 16 shared setups remain.

In **Shift**, move from 24 to 25 and open **3D bay**. The schedule counts planned crew only on their assigned shifts. The area review stays open. In **Work pack** select E-5101B. Compare the proposed match for WR-5A-0147 with the inspection method and material need date. Try T-3 to see what was available earlier. The [presenter route](docs/walkthrough.md) explains the evidence, limitations and decisions.

Open **Ask the Twin** under the equipment name to question the selected scope, shift or work pack. Try “Which jobs still need the scaffold?” and **Show sources**. Use **Brief the turnaround manager** to review all three together. To test the schedule, open **Shift**, expand **Crews and dependencies** and ask “What if ACT-5A-140 slips by 2 shifts?” Compare it with the same delay to ACT-5A-100. One runs past a permit. The other also moves handback. Neither trial edits the issued plan.

PPC publishes the planning data and optional exchanger study. The Twin verifies their separate access receipts. The browser loads the model on demand, with a matching elevation for WebGL fallback. Live readers need the activity calendar for a shift-specific forecast. A compact schedule lacking this assignment cannot support the forecast. The bay requires the complete authorized schedule and equipment shown in the pinned study. These can come from the local planning issue or either verified bundle transport. A live row service cannot supply the study. The drawing gives no clearance or release.

## What the demo shows

The map connects these five tasks. IMPACT Web owns decisions, the frozen baseline and approved changes.

1. **Tag registry and match rate.** Scope items in IMPACT Web name their equipment in free text because a code freeze keeps IMPACT Web from adding a tag lookup. The twin resolves each item to a Unit 5A (`510`-series) equipment tag, flags neighboring Pearland unit traps (`4A` FCC, `4B` HCU `K-201`, `5C` Reformer) and retired tags, reports the match rate per site, area, and source group, and sends weak or AI-proposed matches to a review queue. A 7-step mapping trace shows every step from raw IMPACT Web text to the equipment in the twin.
2. **IMPACT Web read, and optional change requests raised from the twin.** The twin reads each work request's description, driver, RIPT score, API 580/581 RBI metadata, API 571 damage mechanism, T-18 capital IFC status, 2025 lookback repair lock, and estimate through IMPACT Web's public API. Every exercise starts with `twin_write_through` on so a planner can raise a pending change request after freeze through IMPACT Web's own handler (with live One-In, One-Out discretionary offset suggestions), and the DRB approves or rejects it in IMPACT Web. That is the only write. IMPACT Web checks the planner role, the freeze, and the switch. A facilitator or TA manager can switch `twin_write_through` off at any time to demonstrate strict Release One read-only isolation (showing prefilled text to copy into IMPACT Web). Write-through is a demo choice; the real write-back boundary stays open (see [D9](docs/decisions.md)).
3. **Scope on the plant, Supporting Documents, and natural-language exploration.** Jobs appear on a 2D plot plan, five interactive ISA 5.1 / ISO 10628-2 P&ID SVGs (`510-PID-001.svg` to `005.svg`) aligned to pyDEXPI 2.0.1 XML, and an in-browser Relate WASM graph panel. Both IMPACT Web and the Digital Twin include a read-only Supporting Documents viewer for Outlook `.eml` emails, engineering and inspection PDFs, the 2025 Phase 7 Lookback Report, and the 112-valve Master Blinds List. Planners can also type plain-English questions into the native Explore command bar to highlight shared isolation envelopes, duplicates, clusters, or budget cut-line options directly on the workspace.
4. **Shared-cost clusters and cut-line ranking preview by location.** Isolation, scaffold, and crane-access clusters and cross-discipline duplicate pairs are computed dynamically from DEXPI isolation envelopes, 2D plot-plan equipment coordinates, and live active scope items so each shared setup is counted once and newly added work requests join clusters automatically. A cut-line ranking preview ranks mandatory drivers first, flags critical-path exposure (`R-5101`/`R-5102` catalyst reload with the dated PPC margin when available) and 2025 Lookback temporary-repair expiry locks (`TR-510-01` `510-P-0412` clamp, `TR-510-05` `C-5101` tray clip), and shows above and below the cut line by location without re-estimating individual job Norms.
5. **Frozen baseline and post-freeze growth.** Check Cold Eyes readiness and review hours against the baseline in IMPACT Web. Pending requests do not add to approved growth. The Twin withholds rankings without a comparable period. PPC’s dated outage margin and the workshop value assumptions require validation. Neither a proposal nor a budget difference proves realized savings.

## Upstream bundle and synthetic scenario split

[D26](docs/decisions.md) makes World Model v2 the only source of current operating history. In **Baseline & KPIs**, choose **Operating month** to compare the main reactor, guard reactor, diesel sulfur and estimated remaining life. **View operating trends** opens R-5102 at the same date. A missing bundle, estimate or authorized point leaves the value **Not established**.

The workshop at `v1.0-workshop-baseline` retains the original application. In this checkout each source has a separate use.

- **Vendored upstream PPC `unit5a-v1/` bundle (`data/upstream/unit5a-v1/`):** Archived reference authored upstream by PPC and verified by `data/upstream/unit5a-v1/bundle_manifest.json` (30 files, zero-leak scanned, checked by `scripts/verify_upstream_unit5a.py`). Holds the Unit 5A `plant/` slice (`equipment-master.json` with 32 major equipment items, 30 PSVs, 120 valves, 143 instruments including `FI-5101`, `AI-5102`, and `AIC-5102`, and 70 piping segments; `process-basis.json`; `battery-limit-stream-map.json`; and 5 DEXPI 2.0.1 XML sheets), the `ot/` slice (`unit5a-ice-mapping.yaml` with 144 OPC-UA/UNS bindings), and the `context/` slice (18 supporting documents across Stage 1 2025 Lookback, Stage 2 May to June 2026 PPC-018, and Stage 3 2027 to 2028 TAR-5A-2028 plus ECE manifests).
- **Deterministic TAR scenario (`jobs/scenario/` -> `data/scenario/`):** Owns TAR-specific turnaround scenario JSONs (`seed=20280510`, verified in `data/scenario/manifest.json`): `scenario-config.json`, 2D plot plan, 6 isolation envelopes (112 boundary valves), 200 work requests, answer key, clusters and duplicates, 29 late-scope items, and exercise fixtures.
- **Interactive visual assets (`data/scenario/unstructured-manifest.json`):** Tracks the 5 interactive ISA 5.1 / ISO 10628-2 P&ID SVGs (`510-PID-001.svg` to `005.svg`) preserving exact `32/32` equipment and `112/112` boundary-valve `<g id="...">` highlight wrappers plus `documents/index.json` preview metadata. Every authored artifact is validated automatically for XML validity, 100% `<g id>` parity, `filter.py` privacy compliance, and zero conflicting numbers or tags.

### What the team could see on each date

The [Unit 5A planning evidence](data/upstream/unit5a-v2/bundle_manifest.json)
comes from Pearland Petroleum Corporation (PPC). Revision `U5A-REVIEW-01`
adds a calendar, review records, a planning order and a shift review to
the existing four files. The manifest pins the delivery. The plant and the
200 workshop requests keep their original identities.

January 1 has no published schedule. The February order for E-5101B names
its drawing, procedure and earlier finding. On April 1 the planner can compare
the inspection methods and the promised arrival with the need date. The May
outage is a plan. The freeze target is separate from the actual freeze in
IMPACT Web. A request match, a review window or a planning approval gives
no field clearance.

The default reader uses the verified files and the dated permissions in
the same manifest. It checks when PPC recorded the grant, when it applied
and when the role received each batch. An active denial takes precedence.
The parity check below also compares the copy of `unit5a_access.py` with
PPC's original. Refresh that file and the manifest together.

For the separate legacy ERP and schedule reader, set
`PPC_OBSERVABLE_API_URL`, `PPC_SESSION_TOKEN` and `PPC_ROLE` on the Twin
server. Use a role whose access suits everyone in this instance. The server
requests that role from PPC for every signed-in member. Guest access turns
off when a live URL is set. A rejected or unavailable query never falls back
to a local file. The application withholds local model predictions and
offline schedule graph links in live mode. It uses the local item dictionary
only to describe items on visible purchase orders with matching equipment.

For operating evidence, configure the local Twin with a pinned local folder (`WORLD_BUNDLE_DIR`) or an authenticated read-only HTTPS address (`WORLD_BUNDLE_URL` with `PPC_SESSION_TOKEN`) matching the `2.0.0` release pinned in `data/upstream/world-bundle/lock.json` (`QUALIFIED_PROVISIONAL` under PPC ADR-0109). The [bundle contract](data/upstream/world-bundle/README.md) explains both modes and the `Not established` fallback when no bundle is configured. The earlier operating files remain archives in either mode. The D23 register supplies the observation calendar, dated grants and receipts. Bundle roles can only narrow access. The local archive downloads in Documents keep the original bytes and carry an archive label.

PPC grants purchase order access to the TAR Manager role. The supporting
documents have a narrower grant. A manager principal can also request the
Planner role where authorized. If a role cannot read the register, repair
coverage remains unverified and the review gate stays closed. Without the
calendar, purchase order timing is unknown.

The PPC planning supplement (PPC PR 156) adds 41 dependencies and 57 planning crews across 26 activities. Its issue is `U5A-NET-01`. The Twin verifies the issue, grants, date, baseline, activity calendar and staffing before using it. The offline copy and the signed PPC Python reader support this supplement. A base-only HTTP reader continues to supply its original views. The Twin withholds additional schedule analysis when that reader cannot provide the supplement.

To check the three planning views and the planning supplement against the parent reader offline, run
`python scripts/check_planning_parity.py --ppc-root /path/to/pearland-petroleum-corporation`
with the Twin backend dependencies and the matching PPC checkout. The check
generates temporary test credentials in memory and sends no network traffic.

### What happens if the team removes five jobs

After the recorded sync, `POST /api/v1/cut-line/compare` with an empty
JSON object compares the same $22 million preview three ways. Removing five
discretionary exchanger requests frees 4,932 labor hours if the team holds
the other jobs fixed. Refilling from the queue brings back 5,112 hours in
11 other requests. The refilled plan costs $5,700 more and needs 180 more
hours than the original. All three plans exceed six craft limits.

The comparison also shows the mandatory floor and a choice that keeps
0171 and brings 0016 into scope for review. It leaves all eight temporary
repairs open. Check the actual request pairs against the board minutes.
The board allocation and the planning estimate use different amounts.
Neither their difference nor the daily margin counts as savings.

These previews leave the exercise unchanged. A different intake, match
or estimate can change the result. Only the current observation can use
today's list. A financial approval and a comparable outcome would each
need separate evidence.

## Running the demo with one command

For complete step-by-step instructions across macOS, Windows PowerShell (WSL2), Cloudflare tunnels, access control, pre-demo checks, backups, and troubleshooting, open the [operator runbook (Markdown)](docs/runbook.md) or the standalone [interactive HTML runbook](docs/runbook.html). On the running site use [operator sign-in](docs/hosting.md#operator-access) at `/operator`.

For user-facing walkthroughs and hands-on role labs, open the [System Walkthrough Guide](docs/walkthrough.md) (`/walkthrough.html`) and the [Day-in-the-Life Interactive Workbook](docs/workbook.md) (`/workbook.html`), both linked directly from the landing page (`/`). For the industry research value case, post-workshop evolution roadmap, and instructions for revisiting the permanent `v1.0-workshop-baseline` tag, read [Going beyond the workshop](docs/beyond-workshop-value.md).

Prerequisites: Docker Desktop (or OrbStack) with Docker Compose v2.

1. Copy the example environment file (optional, defaults work locally):

```bash
cp .env.example .env
```

2. Start the full stack (PostgreSQL 16, Neo4j 5.26 with n10s and APOC, IMPACT Web, Digital Twin, and Caddy edge proxy):

```bash
docker compose up --build
```

3. Open the landing page in your browser:

- Landing page: `http://127.0.0.1:8000/`
- IMPACT Web (system of record): `http://127.0.0.1:8000/impactweb/`
- Unit 5A Digital Twin: `http://127.0.0.1:8000/twin/`

To expose Neo4j Browser locally on `http://127.0.0.1:7474` without changing the hardened default stack, run:

```bash
docker compose -f compose.yml -f compose.local.yml up --build
```

### Demo accounts (local mode)

Non-admin local demo accounts share password `demo-pass-2028` (when `DISABLE_DEMO_LOGINS=false`). The `facilitator@demo.local` admin account uses `FACILITATOR_PASSWORD` from your env file (`.env` or `.env.local`) when set, falling back to `demo-pass-2028` only when `FACILITATOR_PASSWORD` is unset:

| Account | Role | Purpose |
|---|---|---|
| `ta.manager@demo.local` | `ta_manager` | Challenge, DRB decisions, freeze list, approve or reject change requests, toggle write-through |
| `j.planner@demo.local` | `planner` | Accept or reject equipment matches in the twin, raise change requests from IMPACT Web or the twin |
| `fixed.lead@demo.local` | `source_group` | Create and edit fixed-equipment work requests |
| `rotating.lead@demo.local` | `source_group` | Create and edit rotating-equipment work requests |
| `inspection.lead@demo.local` | `source_group` | Create and edit inspection / RBI work requests |
| `operations.lead@demo.local` | `source_group` | Create and edit operations and isolation work requests |
| `projects.lead@demo.local` | `source_group` | Create and edit capital project / T-18 tie-in work requests |
| `inst.lead@demo.local` | `source_group` | Create and edit instrumentation and controls work requests |
| `drb.member@demo.local` | `drb_member` | Record DRB recommendations |
| `facilitator@demo.local` | `facilitator` | Administer exercises and maintenance mode |
| `viewer@demo.local` | `viewer` | Read-only observer |

### Running the scripted late-scope simulation

After freezing `TAR-5A-2028` in IMPACT Web, run the 29 scripted post-freeze changes (18 approved adds, 6 approved deletes, 5 rejected; +4,020 net man-hours) through IMPACT Web's public API and sync the twin:

```bash
uv run --no-project --with httpx python jobs/simulate_late_scope.py \
  --impactweb-url http://127.0.0.1:18001 \
  --twin-url http://127.0.0.1:18002
```

## Architecture

- **Edge (`deploy/caddy/Caddyfile`).** Runs in host network mode on `127.0.0.1:8000`, serves the landing page, routes `/impactweb/` and `/twin/`, strips forged headers, and injects `X-Edge-Auth` only for loopback proxy traffic.
- **IMPACT Web (`apps/impactweb/`).** FastAPI, SQLModel, PostgreSQL 16, and a plain enterprise React UI. Includes the CMMS/TLM equipment master module.
- **Digital Twin (`apps/twin/`).** FastAPI, Neo4j 5.26 with neosemantics (n10s) SHACL validation and APOC triggers, pyDEXPI, and a React UI with 2D SVG plot plan (`d3-zoom`), DEXPI SVG P&ID viewer, Neo4j NVL (`@neo4j-nvl/react`) with touch pinch-zoom, zoom controls, and double-click/double-tap 1-hop node expansion, and `@relate/relate-wasm` running in a dedicated Web Worker.
- **AI matcher.** Code accepts exact matches. An optional decision endpoint scores the remaining candidates. Every suggestion goes to a planner. Explanations use separate settings. The workshop also runs offline with rules and recorded fixtures.

## Repository layout

```text
apps/impactweb/     IMPACT Web API, CMMS module, React UI, and Dockerfile
apps/twin/          Digital Twin API, Neo4j SHACL store, React UI (Relate WASM), and Dockerfile
deploy/             Caddy reverse proxy config, landing page, and Neo4j + n10s + APOC Dockerfile
jobs/               Scenario generator, DEXPI loader, matcher evaluator, late-scope simulator
data/upstream/      Read-only PPC upstream bundles: unit5a-v1/ (archived reference), unit5a-v2/ (domain slice), and world-bundle/ (D26 2.0.0 lock, parity vectors, contract)
data/scenario/      Turnaround scenario JSONs, interactive P&ID SVGs, plot plan, work list, fixtures
specs/              SHACL shapes and Quint workflow specifications
scripts/            Validation checks, paired backup/restore, deploy, and project memory helpers
tests/              Unit, contract, Hypothesis property, Neo4j integration, and Playwright E2E tests
docs/               Design, scenario spec, verification plan, hosting guide, and decision records
compose.yml         Hardened 5-container stack (Postgres, Neo4j, IMPACT Web, Twin, Caddy edge)
```

## Backups and exe.dev VM deployment

See [docs/hosting.md](docs/hosting.md) for the 4 GB exe.dev VM layout, security checks, and restore runbook:

- Deploy to VM: `scripts/deploy.sh main`
- Paired watermark backup: `scripts/backup.sh /opt/tar-twin/backups`
- Paired restore with cutoff check: `scripts/restore.sh /opt/tar-twin/backups/<timestamp>`
- Copy backups off VM: `scripts/pull-backup.sh`

## Configuration

| Variable | Purpose | Default |
|---|---|---|
| `AUTH_MODE` | `local` (JWT login) or `exe` (edge headers) | `local` |
| `FACILITATOR_PASSWORD` | Local admin password override for `facilitator@demo.local` | `demo-pass-2028` when unset |
| `EDGE_AUTH_SECRET` | Shared secret between Caddy edge and backend services | local dev value |
| `TWIN_SYNC_TOKEN` | Read-only machine token for Twin sync and CMMS reads. With live PPC and IMPACT Web, configure the same dedicated value on both applications. | Local development only. The live connector refuses the examples. |
| `TWIN_RAISE_TOKEN` | Delegated machine token restricted to `POST /api/v1/twin/change-requests` | local dev value |
| `DECISION_KEY_HEADER` | Pinned HTTP header for the decision key | empty |
| `DECISION_ENDPOINT` | Pinned native HTTPS decision endpoint | empty |
| `DECISION_KEY_FIELD` | Name of the API key variable inside the private file | `DECISION_API_KEY` |
| `DECISION_ENV_FILE` | Absolute path to a private native decision settings file on the host | empty |
| `DECIDER_API_KEY` | Key for chat and the legacy decision endpoint | empty |
| `DECIDER_URL` | Legacy decision endpoint URL | empty |
| `DECIDER_CHAT_URL` | External AI chat completions endpoint URL (required for live explanations and ad-hoc Cypher) | empty |
| `DECIDER_MODEL` | Legacy decision model ID | empty |
| `REASON_MODEL` | Explanation model for match reasons and optional planning answers | empty |
| `TWIN_PLANNING_AI_ONLY` | Reserve configured models for Ask the Twin. Matching, graph queries and the labs use local logic or recorded examples. | `false` |
| `WORLD_BUNDLE_DIR` | Local read-only directory path to a pinned PPC World Model v2 bundle (`2.0.0`). In Docker, mount it read-only via an external Compose override. Leave `WORLD_BUNDLE_URL` and `PPC_OBSERVABLE_API_URL` blank. See [bundle contract](data/upstream/world-bundle/README.md). | empty |
| `WORLD_BUNDLE_URL` | Authenticated HTTPS address for a read-only World Model v2 bundle. Requires `PPC_SESSION_TOKEN` and a dedicated non-example `TWIN_SYNC_TOKEN` on both IMPACT Web and Twin. Leave `WORLD_BUNDLE_DIR` and `PPC_OBSERVABLE_API_URL` blank. | empty |
| `PPC_SESSION_TOKEN` | Bearer token for `WORLD_BUNDLE_URL` or `PPC_OBSERVABLE_API_URL` (separate from `TWIN_SYNC_TOKEN`) | empty |
| `PPC_ROLE` | Role scope applied when reading World Model v2 operating history | `Planner` |
| `PPC_OBSERVABLE_API_URL` | Separate legacy planning connector (supplies planning data only, not operating history). Setting it alongside `WORLD_BUNDLE_DIR` or `WORLD_BUNDLE_URL` stops startup. | empty |
| `NEO4J_URI` | Twin graph store | `bolt://neo4j:7687` |
| `DATABASE_URL` | IMPACT Web PostgreSQL connection string | Compose Postgres URL |

### Planning questions

Open `?view=plot&ask=1` on the Twin to start with a local answer. **Ask (no AI)** and the suggested questions use local rules. In an open demo, sign in as an administrator to use **Ask external AI**. In a private exercise, sign in as a member. Enable external AI in the exercise and configure the relevant models first. Replace the default administrator password before enabling paid access.

Start with “How many active work requests are there by area?” Follow with “How many direct hours there?” and “Show the top 3 jobs there by hours”. The answer identifies the matching population, the calculation and the records. A short table can stand for a longer list. “How many of those are mandatory?” checks the full list unless you explicitly asked for a ranking. After “Show the top 3 jobs in 510-C by hours”, it checks just those three jobs. To switch areas, ask “What about 510-B instead?” after an area count. To change the breakdown, ask “What about by risk?” after a count or a sum by area. The Twin keeps the selected requests and the calculation. Grouping by downtime includes requests on both sides. “Which jobs require downtime?” selects only the ones that need it.

In this exercise, tickets and notifications mean active work requests. Backlog includes mandatory and optional work. Shared setup charges stay separate from direct hours. Choose **Start over** for a fresh question. The browser keeps up to four earlier exchanges while the selection stays the same.

**Ask external AI** sends the question and view to the decision model when configured. The planner model returns one structured JSON envelope with no prose: a typed table plan over the 21 tables, a read-only openCypher query over the scoped turnaround graph, a typed scenario tool call, two or three structured clarification options, or an unsupported decline. The Twin checks the record type, filters, units, calculation, graph schema and ordering against your question. Code writes a plain-language reading from the validated plan and runs every calculation locally against the authorized records. Clicking a clarification option executes its stored plan with no second model call. Follow-up buttons keep your live mode when you started with **Ask external AI**. When the local fallback reader cannot parse a question, the message reflects your AI access level without hiding hard refusals. The planning route cannot approve scope, issue a permit or release work. See [docs/question-reader.md](docs/question-reader.md).

Try “What if ACT-5A-140 starts two shifts late?” and then “What is the new finish for handback?” A start delay follows the scheduled working shifts and the published dependencies to handback. A longer task would need a separate duration estimate. Test one delay or one absolute budget at a time. The answer distinguishes the activity float printed in the plan from the float calculated from the network. Crew demand can exceed a daily trade limit. Only ACT-5A-080 has an issued production rule for changing crew strength. Other staffing trials can compare hours when you supply the assumptions. An open review remains open even if a trial moves the work. **New overlaps to review** lists newly occupied shifts that coincide with neighboring logistics or draft permit windows in the same area. The Twin checks assigned resources and required permit windows separately. Operations must verify field conditions. The draft register links permits to scheduled activities. It cannot prove approval or waive a permit. Lost margin is conditional on the actual outage changing. A work list cut alone cannot establish that change.

Two questions show how the Twin handles units and dates.

- Ask “What if we lose two scaffolding crews of six people for four shifts?” At 12 hours per shift, the loss is 576 hours. Change the wording to “two scaffolding crews with six people total for four shifts” and the loss is 288 hours. Both trials change available trade hours. Neither moves any task.
- Select E-5101B at T-0 and ask “What if the tube bundle arrives five days late?” The Twin adds five days to the May 14 supplier promise. The part arrives 42 hours after the step needs it. Ask “What if the tube bundle arrives five days after the need date?” to measure from May 17 instead. The part would then be 120 hours late.

Use only synthetic Pearland data in questions. Before a live model lookup, the Twin checks typed text with the IMPACT Web filter. It rejects known company and refinery names, personal ID patterns and out-of-scope equipment tags. If the check fails, the Twin sends nothing to the model. The filter cannot recognize every kind of private information.

The chat endpoint runs at temperature 0 with JSON-object output for planning envelopes and refuses truncated replies. The Twin labels live, cached, clarified, declined and local responses. A rejected proposal falls back to the local interpretation when one exists, while hard guard and population-size refusals stay refused. The Twin reports missing evidence when it cannot support the answer.

For `POST /api/v1/planning/answer`, pass `"turn": ""` with the first typed question and send the returned opaque turn ID with a follow-up. The server holds up to 256 short-lived analysis contexts in memory for 20 minutes. A change of user, role, selection or plan invalidates the context. An omitted turn retains the original brief interface.

### Optional native decisions

Set `DECISION_ENV_FILE` in the active Compose environment file to the absolute path of a readable private file outside this checkout. It must contain one literal setting each for `DECISION_API_KEY` and `DECISION_MODEL`. Restrict the file to its owner. Compose mounts it read-only in the Twin service. The Twin reads only those two settings. For a native Python process, set the path in the environment or supply both variables directly. Set `DECISION_KEY_FIELD` if the private file uses a different variable ending in `_API_KEY`. Set `DECISION_ENDPOINT` and `DECISION_KEY_HEADER` to the approved HTTPS URL and API key header from your account settings. The client checks both SHA-256 pins in `decision_transport.py` before sending credentials. An incomplete pair disables live decisions even if legacy credentials are present.

Leave `DECIDER_URL` and `DECIDER_MODEL` blank for this setup. Chat, explanations and optional graph queries keep their own key and endpoint. Restart Twin after changing settings. A live request still needs explicit exercise permission. The recorded workshop and rules remain available. See [evaluation details](docs/matching-showcase.md).

## Ground rules

- **Synthetic data only.** Unit 5A (Pearland Petroleum Corporation Refinery A) tags, equipment, personas, documents, costs, and hours are invented. Real companies, consultancies, real refinery sites, and real people remain blocked by `filter.py`.
- **Write-through is demo only.** IMPACT Web stays the system of record ([D9](docs/decisions.md)).
- **Value figures are unvalidated assumptions.** Focus-area brief defaults are labeled as unvalidated everywhere they appear.
- **Planning boundary.** Work packages (4.1) and execution plan and logistics (4.2) use dated prototype records. Site execution, permit and engineering systems retain their authority.
- **Validation and review.** Run `scripts/check.sh` before pushing; every PR receives cross-model review ([CONTRIBUTING.md](CONTRIBUTING.md)).

## Documents

- [docs/runbook.md](docs/runbook.md) (and standalone [docs/runbook.html](docs/runbook.html))
- [docs/design.md](docs/design.md)
- [docs/scenario-spec.md](docs/scenario-spec.md)
- [docs/verification.md](docs/verification.md)
- [docs/matching-showcase.md](docs/matching-showcase.md)
- [docs/interactive-planning.md](docs/interactive-planning.md)
- [docs/hosting.md](docs/hosting.md)
- [docs/question-reader.md](docs/question-reader.md)
- [docs/decisions.md](docs/decisions.md)
