# The pinned bundle of the PPC world

`apps/twin/backend/twin/world_bundle.py` reads Unit 5A from a bundle that PPC publishes. This folder holds what the reader needs to trust a bundle. The bundle itself is never committed.

| File | What it holds |
|---|---|
| `lock.json` | The version and manifest digest of the accepted bundle, and the digest of `world_bundle_consumer.py` |
| `parity_vectors.json` | PPC's shared cases with their expected answers, copied without a change |

No bundle has been released yet, so the lockfile pins none. The Twin runs on the frozen copies in `unit5a-v1/` and `unit5a-v2/`.

## Two ways, one set of checks

| Setting on the Twin server | Where the bundle comes from |
|---|---|
| `WORLD_BUNDLE_DIR` | A folder on this machine, for the 4 GB VM, a laptop and CI |
| `WORLD_BUNDLE_URL` and `PPC_SESSION_TOKEN` | A read-only PPC address. The Twin fetches the files when it starts |
| neither | The frozen copies alone |

Both ways compare every file with the digest in `lock.json`. They refuse a missing or changed file, a forbidden word and the months that are kept back for evaluation. They also refuse a bundle whose equipment, schedule, orders, readings, trade limits or lost margin differ from the frozen copies, because the workshop would then show two versions of Unit 5A. A refused bundle stops the start. `GET /api/v1/world-bundle` says which bundle was checked.

## Two values for a day of outage

| Value per day | Label | Owner |
|---|---|---|
| `$1,979,059.40` | `DERIVED` | PPC's linear program. The frozen process basis shows it in whole dollars |
| `$2,000,000` | `SCENARIO_ASSUMPTION` | The workshop. It lies in `data/scenario/scenario-config.json`, and the Twin does not show it without its label |

## Take a new bundle

1. Download the bundle to a folder outside this repository. Get the SHA-256 of its manifest from PPC's release and never from the bundle.
2. If PPC's `v2_bundle_consumer.py` has changed, copy it over `apps/twin/backend/twin/world_bundle_consumer.py`. Do not edit the copy.
3. Try the bundle:

   ```bash
   python3 scripts/open_world_bundle.py FOLDER --sha256 DIGEST
   ```

4. Write the version, both digests and a note into `lock.json`, and copy the bundle's `conformance/parity_vectors.json` here.
5. Run `scripts/check.sh`.
