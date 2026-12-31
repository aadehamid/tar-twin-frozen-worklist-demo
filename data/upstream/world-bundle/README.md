# Unit 5A operating history

The local Twin uses one PPC World Model v2 export for reactor temperatures, diesel sulfur, remaining catalyst life and all other operating streams. [D26](../../../docs/decisions.md) records the decision. Never put an export or values from a private trial in this repository.

## Start the Twin

PPC published the [reader and 95 shared cases](https://github.com/aadehamid/pearland-petroleum-corporation/pull/328) at commit `3cb74276` and released World Model v2 bundle `2.0.0` (development and validation splits, cutoff `2028-04-01T07:45:21.981714Z`). `lock.json` pins `2.0.0` by its observable manifest SHA-256 (`9b1ea83ca636430a08fa2451ecdf0db64dc6ca98ac67d9f3001a51b2e7039a9a`) alongside the reader's `consumer_sha256`. Results resting on `2.0.0` remain capped at `QUALIFIED_PROVISIONAL` under PPC ADR-0109. In the manifest, `COMPLETE` means every section is populated, not a quality approval. Passing the 95 synthetic parity cases proves parity with PPC's evaluators, not a human audit of real-plant truth. On 31 December 2026, PPC backed up the World Model v2 data sets and document sets behind bundle `2.0.0`, restored them into an empty folder, and confirmed every restored file equaled its source with clean release checks. After publishing the bundle, PPC read back every object and verified that the bundle opened, both data folders passed the consumer check, and the shared parity cases passed. The backup covered the source sets rather than the published bundle itself, and PPC ran both checks. Moving to a later release such as `2.1.0` requires a separate lock update and manifest digest. With no bundle configured, the workshop work list and dated planning register remain available, and the Twin reports operating values and the current LP estimate as **Not established**.

| Server settings | What the Twin reads |
| --- | --- |
| `WORLD_BUNDLE_DIR` | An external local folder |
| `WORLD_BUNDLE_URL` and `PPC_SESSION_TOKEN` | A read-only HTTPS endpoint. The Twin fetches the export at startup with authenticated GET requests and refuses redirects. |
| `PPC_ROLE` | The instance's existing D23 role. The default is Planner. |

Use one bundle source. The older `PPC_OBSERVABLE_API_URL` is a separate planning connector and cannot supply operating history. Set no legacy URL alongside a bundle. A configured source that fails verification stops startup. A service token never signs a visitor in.

When the Twin connects to IMPACT Web and a live PPC source, set the same dedicated `TWIN_SYNC_TOKEN` on both applications. The Twin refuses to start that connection with an empty value or a workshop, Compose or laptop example. The PPC session and IMPACT Web sync use separate credentials.

Sign in to the exercise before reading a live source's work list, baseline, graph or dated evidence. Changing exercise, account or acting role clears the previous view. If a check fails, use **Try again** to load the current work list.

The Twin builds the schedule graph in memory for the current role, including when the exercise uses Neo4j. The plant and saved work list can persist across restarts. A schedule left in the database cannot supply the current graph. The network and bay require the matching authorized schedule. The bay also requires the equipment in the pinned study. The same checks apply to a verified folder and a verified download.

With a bundle configured, the Twin disables external model calls for questions and matching. Keep the local app, its logs and any exports on this machine until the owner authorizes publication.

Both modes check the consumer hash in `lock.json`, the pinned bundle version, the SHA-256 of the manifest, the complete file list and each file's length and SHA-256. The reader rejects forbidden tokens and held-back data. It runs the publisher's shared cases from the export before selecting Unit 5A. The reference cases in `parity_vectors.json` let local tests run without an export. The reader checks the site's identities, instrument units and ranges, the catalyst link and the agreement between schedule and outage economics. A change from an archived measurement is valid.

## Check a date

`GET /api/v1/world-bundle` identifies the source mode and versions. Use the same `as_of_month` on `/api/v1/process-basis`, `/api/v1/value`, `/api/v1/kpis`, `/api/v1/debrief` and `/api/v1/telemetry/iow`. In **Baseline & KPIs**, choose **Operating month**, then **View operating trends**. The Twin opens R-5102 at the selected month.

| Evidence | Identity | Unit |
| --- | --- | --- |
| Main reactor weighted average bed temperature | R-5102, TT-5202 | °C |
| Guard reactor weighted average bed temperature | R-5101, TT-5221 | °C |
| Diesel sulfur | E-5104, AI-5102 | ppmw |
| Estimated remaining catalyst life | R-5102, joined to its authorized temperature by month | hours |

D23 receipts use the exact publication key `YYYY-MM-DDTHH:MM:SSZ`. A fractional second or numeric offset in a publication key stops startup. A correctly written key still needs a matching receipt. The separate export cutoff keeps its six fractional digits.

The D23 observation calendar runs from April 2027 (T-12) to April 2028 (T-0) at midnight UTC on the first of each month. The earlier of that date and the export cutoff applies. An observation, its publication and the role's delivery must all be visible by then. The D23 grant, denial and receipt history still applies. The publisher's `tar_p6` scope, workforce mapping and individual role lists can only restrict it. A later reading, a different reactor or a previous month's estimate cannot fill a gap. A purchase order needs its own receipt and a placement date by the cutoff. Only delivered lifecycle events determine its status. Unknown basis defaults to an inherited assumption when the field is absent. An unrecognized label stops startup.

R-5102 and diesel sulfur come directly from World Model v2. The guard reactor and heater outlet derive from that history. The other streams and all operating limits are inherited assumptions. On modeled and derived streams, excursion hours count time above the standard limit since the previous observation. A normal monthly sample can follow an excursion. Inherited hours have no confirmed threshold rule. A missing or undelivered month leaves the cumulative figure unknown.

Both legacy folders stay unchanged. Drawing conditions, calendar metadata and issued planning supplements are reference material. The eight Stage 2 records, the dry gas seal email, the catalyst memo, the exchanger report, the inspection brief and the board minutes are archive downloads. They contain earlier operating or cost assumptions. A source link names the page and downloads the original file. The historical application stays at `v1.0-workshop-baseline`.

## Outage amounts

The LP estimate carries `DERIVED` and uses the exact cents supplied by PPC. The workshop illustration of $2,000,000 per day carries `SCENARIO_ASSUMPTION`. Missing economics never select the illustration as the LP result. The issued schedule uses 28 days for planned exposure. Whether the available crews can complete the work in that window remains UNKNOWN.

## Verify a candidate locally

1. Obtain the observable export outside the checkout and its manifest SHA-256 separately from PPC. Keep private output local.
2. Run `python scripts/open_world_bundle.py FOLDER --sha256 DIGEST --check-only` with the independent digest. The trial still verifies the consumer against the lock. It uses the independent manifest digest without changing the application lock. Use this mode for logs others can read. It prints only the verdict. Exit 0 means verified, 1 means refused and 2 means the check failed to run to completion.
3. Wait for the publisher's release on its main branch. Verify the exact consumer and shared vectors. Replace the consumer only with a complete publisher copy in a separately authorized update.
4. Record the released version, manifest digest, consumer digest and release note in `lock.json`. Run `scripts/check.sh` and the local browser tests. Keep the owner's push and publication approvals separate from verification.
