# Scenario spec: Unit 5A diesel hydrotreater

Version 0.1, for review. All names, tags, people, hours and costs here are invented. Counts marked "target" are what the data generator aims for, and the scenario tests check them.

## 1. Why a diesel hydrotreater

A hydrotreater turnaround is usually set by the catalyst cycle. It packs most of the problems the 3.1 MVP is meant to solve into one unit: a high-pressure loop with a large blind list, exchanger bundle pulls that need cranes and laydown, a heater, a recycle gas compressor, a column with tray work at height, and dozens of relief valves. Many jobs share the same isolation and the same scaffold, which is the setting where shared-cost clusters pay off.

## 2. The unit

### 2.1 Process summary

Diesel feed from tankage passes the feed filters into the feed surge drum. The charge pumps lift it to reactor pressure, where it mixes with recycle hydrogen. It is preheated in the feed/effluent exchangers and the charge heater, then goes through the guard reactor and the main reactor. Reactor effluent gives up heat in the feed/effluent exchangers, has wash water injected, and is cooled in the effluent air cooler and trim cooler. It is then separated in the cold high-pressure separator. Gas goes through the amine scrubber to the recycle gas compressor. Liquid drops to the low-pressure separator and on to the product stripper. Stripped diesel is pumped out through the product cooler to tankage. Makeup hydrogen comes in through two makeup compressors.

### 2.2 Major equipment (target: 32 items)

| Area | Tag | Description |
|---|---|---|
| 510-A Feed | FL-5101A, FL-5101B | Feed filters |
| | D-5101 | Feed surge drum |
| | P-5101A, P-5101B | Charge pumps |
| 510-B Reactor structure | R-5101 | Guard reactor |
| | R-5102 | Main reactor, two beds with quench |
| 510-C Exchanger bay | E-5101A, E-5101B, E-5101C | Feed/effluent exchangers in series |
| | E-5102 | Effluent trim cooler |
| | E-5104 | Product cooler |
| 510-D Heater | H-5101 | Charge heater, two passes |
| 510-E Separation | A-5101 | Effluent air cooler, 4 bays |
| | D-5102 | Cold high-pressure separator |
| | D-5103 | Low-pressure separator |
| | P-5104A, P-5104B | Wash water pumps |
| 510-F Gas compression | D-5104 | Recycle gas knockout drum |
| | C-5102 | Recycle gas amine scrubber |
| | K-5101 | Recycle gas compressor, centrifugal |
| | KT-5101 | Steam turbine driver for K-5101 |
| | D-5106 | Makeup gas knockout drum |
| | K-5102A, K-5102B | Makeup hydrogen compressors, reciprocating |
| 510-G Stripping | C-5101 | Product stripper, 30 trays |
| | E-5103 | Stripper overhead condenser |
| | D-5105 | Stripper overhead drum |
| | P-5102A, P-5102B | Stripper reflux pumps |
| | P-5103A, P-5103B | Stripper bottoms pumps |

Supporting tags bring the total to about 400 (target 380 to 450): about 30 PSVs (`PSV-5xxx`), about 120 manual and control valves (`HV-`, `XV-`, `FV-`, `LV-`, `PV-`), about 140 instruments, and the piping segments between them.

### 2.3 P&ID sheets (target: 5)

| Sheet | Title | Covers |
|---|---|---|
| 510-PID-001 | Feed section | FL-5101A/B, D-5101, P-5101A/B |
| 510-PID-002 | Reaction | E-5101A/B/C, H-5101, R-5101, R-5102, quench |
| 510-PID-003 | Effluent cooling and separation | A-5101, E-5102, D-5102, D-5103, P-5104A/B |
| 510-PID-004 | Recycle and makeup gas | D-5104, C-5102, K-5101, KT-5101, D-5106, K-5102A/B |
| 510-PID-005 | Product stripping | C-5101, E-5103, D-5105, P-5102A/B, P-5103A/B, E-5104 |

### 2.4 Isolation envelopes (target: 6)

| Envelope | Contains | Block valve boundary (target) |
|---|---|---|
| ENV-510-01 Feed | FL-5101A/B, D-5101, P-5101A/B suction | 14 |
| ENV-510-02 HP reaction loop | P-5101A/B discharge, E-5101A/B/C, H-5101, R-5101, R-5102, A-5101, E-5102, D-5102 | 38 |
| ENV-510-03 Recycle gas | D-5104, C-5102, K-5101 | 16 |
| ENV-510-04 Makeup gas | D-5106, K-5102A/B | 12 |
| ENV-510-05 LP separation | D-5103, P-5104A/B | 10 |
| ENV-510-06 Stripper | C-5101, E-5103, D-5105, P-5102A/B, P-5103A/B, E-5104 | 22 |

The HP reaction loop is the big one. Every job inside it shares one blind list, which is where most of the isolation cluster saving comes from. `KT-5101` is the steam turbine driver for `K-5101` and stays outside the hydrocarbon isolation envelopes.

### 2.5 Plot plan

A 2D layout about 120 m by 80 m. A pipe rack runs east to west through the middle. The reactor structure has three levels (grade, 12 m, 24 m). The heater sits at the west end away from the hydrocarbon equipment. The exchanger bay has a bundle-pull area on the north side and a crane pad. The compressor shelter sits on the east side.

## 3. The turnaround event

| Field | Value |
|---|---|
| Event | TAR-5A-2028, Unit 5A diesel hydrotreater |
| Site | Pearland Refinery A (SITE-REF-A, fictional) |
| Driver | Catalyst end of run |
| Planned duration | 28 days, feed out to feed in |
| Candidate list | Target 200 work requests, about 120,000 estimated man-hours, about $28M |
| Budget target at DRB | About $22M. The candidate list is about 27% over target, so about $6M (21% of candidate cost) has to come out or be justified |

### Timeline (illustrative, months before feed out)

| Month | Step |
|---|---|
| T-18 | Candidate list opens. Source groups raise work requests in IMPACT Web |
| T-15 | Fit-to-frame screening |
| T-14 | Scope challenge. Duplicates and low-value items removed, shared setups bundled |
| T-13 | DRB review against the budget target. Cut line set |
| T-12 | Work list frozen. Baseline taken |
| T-12 to T-1 | Late adds and deletes, each logged against the baseline |

The demo clock can jump between these steps. The data behind each step is seeded, so the demo is the same every time.

## 4. The work list

### 4.1 Work request mix (target: 200)

| Category | Count | Typical line in the work list |
|---|---|---|
| Catalyst change-out and reactor internals | 14 | "R-5102 MAIN REACTOR: N2 PURGE, UNLOAD CATALYST, INSPECT INTERNALS, RELOAD" |
| Exchanger bundle work | 22 | "E-5101B FEED/EFF EXCH: BLIND, OPEN, PULL BUNDLE, HYDROBLAST, TEST, CLOSE" |
| Air cooler | 8 | "A-5101 BAY 3: OPEN HEADER PLUGS, CLEAN TUBES, IRIS INSPECTION" |
| Heater | 12 | "H-5101 CHARGE HEATER: DECOKE PASS 1 AND 2, TUBE THICKNESS SURVEY" |
| Columns and vessels | 24 | "C-5101 STRIPPER: OPEN MANWAYS, INSPECT TRAYS 1-10, REPLACE VALVE TRAYS AS REQUIRED" |
| Rotating equipment | 20 | "K-5101 RECYCLE COMPRESSOR: MAJOR OVERHAUL, BEARINGS AND SEALS" |
| Relief valves | 28 | "PSV-5104 ON D-5102: REMOVE, BENCH TEST, RECERTIFY, REINSTALL" |
| Valve overhauls | 30 | "XV-5210 REACTOR INLET ISOLATION: OVERHAUL, LEAK TEST" |
| Thickness, CUI and piping inspection | 26 | "LINE 510-P-0412: UT THICKNESS SURVEY, CUI STRIP AND INSPECT AT SUPPORTS" |
| Instruments and analyzers | 10 | "LT-5302 HP SEPARATOR LEVEL: REPLACE TRANSMITTER, CALIBRATE" |
| Capital tie-in | 4 | "TIE-IN T-07 NEW WASH WATER LINE AT E-5101A INLET" |
| General prep | 2 | "UNIT 5A: STEAM OUT AND CHEMICAL CLEAN HP LOOP" |

Each request carries a driver (inspection, reliability, regulatory, capital, operations), a source group (fixed equipment, rotating, inspection, operations, projects, instrumentation), a RIPT score, an estimate split by craft, and a cost.

### 4.2 How the equipment field is filled (target mix)

The equipment field is free text, as it is in IMPACT Web during the code freeze. The generator fills it in four ways:

| Pattern | Share | Examples |
|---|---|---|
| Clean tag | 40% | `E-5101B` |
| Tag variant | 30% | `E5101B`, `E-5101 B`, `E-5101-B`, `510-E-5101B` |
| Description only | 20% | "feed eff exchanger middle shell", "south charge pump", "recycle compressor" |
| Vague or wrong | 10% | "HP loop", "Unit 5A general", a tag that exists in Unit 4A, a retired tag |

Each request also gets a difficulty class and its true tag (or "none") in an answer key, which the matching showcase scores against. The classes are in [matching-showcase.md](matching-showcase.md) section 3.

Expected match results (targets):

| Stage | Result |
|---|---|
| Code acceptance only (exact tags and alias rules) | 146 of 200, a 73% match rate |
| After fuzzy and AI proposals, before review | 193 of 200 (96.5% proposal coverage: 146 code accepted plus 47 AI proposals, with 7 safe AI abstentions), reported rather than gated |
| After planner review | 193 of 200, a 96.5% match rate, which passes a 95% gate |

The remaining 7 are the honest "unit general" items that don't belong to one tag. They stay visible on the dashboard. The definitions and the arithmetic are in [matching-showcase.md](matching-showcase.md) section 3.

## 5. Problems planted in the data

These are the problems the workshop described. The demo has to find each one.

| Problem | Target count | How the demo shows it |
|---|---|---|
| Duplicate requests from different source groups for the same work | 9 planted benchmark pairs (12 cross-discipline pairs detected dynamically at initial sync) | Flagged at the scope challenge when two active items from different source groups share an equipment tag and work type (updating live as ambiguous tags are resolved) |
| Shared scaffold | 7 clusters | Jobs on the reactor structure top heads, C-5101/E-5103/D-5105 zone linked within 14 m and 3 m elevation, A-5101 header boxes |
| Shared isolation | 6 envelopes | Jobs inside ENV-510-02 share one blind list, counted once |
| Shared access and lifting | 3 clusters | E-5101A/B/C bundle pulls sharing one crane setup and laydown |
| Wrong-unit or retired tags | 4 items | Caught by the match step and sent to review |
| Over budget at DRB | About 27% over target | Cut line by location shows what falls below the line |
| Changes after freeze | 18 adds and 6 deletes approved, plus 5 rejected | Scope growth climbs on the KPI panel, each change with a reason and source group |
| Adding a nozzle to a column that's already open | 1 item | The workshop's example. C-5101 is already opened for tray work. After freeze, operations want a new nozzle N3 on it. The twin shows the work shares C-5101's entry, scaffold and isolation (ENV-510-06), so only the nozzle's own hours are new, and the planner raises the change request from the twin (walkthrough step 7). It is the 19th approved add, raised live, so it isn't part of the late-scope simulation |

Target scope growth after freeze: about 4,000 man-hours from approved changes net of deletes, which is about 3% to 4% of the frozen baseline.

## 6. Value panel

The panel uses the focus-area brief's defaults for 3.1 and labels them as unvalidated assumptions, not results:

| Lever | Default per TAR |
|---|---|
| Shared costs bundled | $1.13M |
| Scope removed or avoided | $0.75M |
| Duration (0.3 days) | $0.60M |
| Planning hours saved (250 hours) | $0.04M |
| Total | about $2.5M |

The demo also shows the counts the data produces (hours bundled, items removed, growth after freeze), so the audience can see what the twin measured separately from what the brief assumes.

## 7. Demo walkthrough (about 11 minutes)

The order follows the 3.1 slide in the MVP proposal.

1. **IMPACT Web (1 min).** Open TAR-5A-2028. Show 200 candidate requests, the free-text equipment field and the banner saying the twin reads this system and can only raise change requests through it. Say plainly in the first minute: "The switch is on so you can see the loop. Release one ships read-only, and I will turn it off in a moment."
2. **Match rate (2 min).** In the twin, run sync. Match rate shows 73% from code acceptance alone. Open the trace of a clean tag to show code accepted it on its own. Run the AI matcher. In the review queue, open the pending AI proposal that cites DEXPI neighbours to pick E-5101B over E-5101A, and accept it. Open the trace of the `E-4101B` request to show the wrong-unit `Finding`, then accept or correct its Unit 5A proposal in the queue. Open the mapping trace for one messy entry, "feed eff exchanger middle shell", and show each step from the raw IMPACT Web text to E-5101B in the twin. In the Matching lab, show the three-mode comparison by difficulty class, and quote the numbers from the run rather than the ones we expect. Match rate after review passes the gate.
3. **Scope on the plant (2 min).** The plot plan fills with job markers. Click a job on E-5101B. The graph panel runs Cypher in the browser and draws the chain: work request, E-5101B, nozzles and piping, block valves, ENV-510-02, and every other job inside it. The P&ID viewer highlights the same envelope on sheet 510-PID-002.
4. **Shared-cost clusters (1.5 min).** Show the dynamically computed isolation, scaffold and access clusters (derived from DEXPI isolation envelopes, 2D plot-plan proximity within 14 m and 3 m elevation, and per-area crane bays). Hours and cost are counted once per cluster, and the total drops against the summed estimate. Show the 12 dynamically detected cross-discipline duplicate pairs found at initial sync (updating live as tags are resolved).
5. **Cut line (1.5 min).** Set the DRB budget target. The plant colours above and below the line by location. Move one item across the line and watch the cluster saving change, because pulling one job out of a shared setup doesn't save the shared cost.
6. **Freeze and growth (1.5 min).** Freeze in IMPACT Web. The twin takes a baseline. Run the late-scope simulation. Adds and deletes arrive by sync, each logged with hours and reason. Scope growth in man-hours climbs on the KPI panel.
7. **Raise it from the twin (1 min).** In the twin, open C-5101, which is already open for tray work, and take the late ask to add nozzle N3. The twin shows it shares the column's entry, scaffold and ENV-510-06, so only the nozzle's own hours are new. Click "raise change request". Because the exercise's `twin_write_through` switch defaults to on (D9), the reason comes prefilled as text only (the tag link stays in the twin), and submitting creates a pending request in IMPACT Web raised by J. Planner and marked as raised from the twin. Switch to IMPACT Web, approve it as the DRB, sync, and watch growth go up by its hours. This is the 19th approved add; the other 18 come from the scripted late-scope simulation in step 6. Say it plainly: it went through IMPACT Web's normal change request step, and in the story no IMPACT Web code changed. The twin can't approve or touch the frozen copy, and it can't do anything the planner couldn't. Next, switch `twin_write_through` off in IMPACT Web (TAR Controls or TA manager toggle) and click "raise change request" again to show the conservative Release-One read-only option: IMPACT Web refuses delegated raises with 403 and the twin returns to read-only copyable text immediately while already-raised requests remain intact.
8. **Value and what's next (0.5 min).** Show the value panel with its unvalidated label. Point to the reserved slots for work packages (4.1) and activities and logistics (4.2).
