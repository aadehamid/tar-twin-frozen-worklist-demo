# Hosting on exe.dev

Version 0.2, for review. Revised after the first cross-model review on PR #2.

Team exercises and shared demos run on one exe.dev VM on Hamid's Personal plan: 2 vCPU and 4 GB of memory, 100 GB of disk and 200 GB of outbound bandwidth a month, shared by every VM on the account ([exe.dev Personal plan](https://exe.dev/docs/billing/personal)). Local development stays on laptops with the normal template setup.

The data is synthetic, so a hosted service outside the client's network is fine. Anything with real client data would need a host the client approves.

## 1. What runs on the VM

One VM, `tar-frozen-work-list`, running Docker Compose. exe.dev VMs support `docker` and `docker-compose` directly ([exe.dev docs](https://exe.dev/docs/all.md)).

| Container | Network | Host listener | Reachable by |
|---|---|---|---|
| Edge (Caddy) | Host network mode | 127.0.0.1:8000 | People the VM is shared with, through the exe.dev proxy. `/` is a landing page, `/impactweb/` goes to IMPACT Web and `/twin/` to the twin |
| IMPACT Web (API plus built UI) | Compose bridge network | Docker mapping `127.0.0.1:18001` to the container's 8000 | The edge through the mapping. The twin through the Compose service name `impactweb:8000` |
| Twin (API plus built UI) | Compose bridge network | Docker mapping `127.0.0.1:18002` to the container's 8000 | The edge through the mapping |
| PostgreSQL | Compose bridge network | none | IMPACT Web only |
| Neo4j (Bolt and Browser) | Compose bridge network | none | The twin only |

The edge is the only container in host network mode. Every other container is on the Compose bridge network.

The exe.dev proxy serves `https://tar-frozen-work-list.exe.xyz/` and forwards ports 3000 to 9999 ([exe.dev proxy](https://exe.dev/docs/proxy)). The phase 0 spike showed it connects over loopback, so a loopback-only listener in that range is still reachable through the proxy ([spike results](spikes/exe-hosting.md)). The app mappings sit on 18001 and 18002, outside the forwarded range, so the proxy can't reach the apps directly. Nothing else of ours listens in 3000 to 9999. exe.dev's own agent, Shelley, listens on 127.0.0.1:9999.

Everything people use is on one port, 8000, set as the VM's default with `share port tar-frozen-work-list 8000`, so `https://tar-frozen-work-list.exe.xyz/` opens the landing page. One port is deliberate. exe.dev's docs say alternate ports are only for users with access to the VM, and an earlier incident let Web share recipients reach every port, Shelley included, before exe.dev fixed it ([exe.dev security note](https://exe.dev/security/over-sharing)). Path routing on one port works whichever way Web shares behave, and gate H13 in the [spike](spikes/exe-hosting.md) checks what a participant can actually reach. Neo4j's 7474 and 7687 sit inside the forwarded range, which is why they stay inside Docker.

For owner access to the graph, Hamid uses `cypher-shell` through `ssh` and `docker compose exec`. For Neo4j Browser he opens an SSH tunnel from his machine straight to the Neo4j container's address on the Docker network, for both 7474 and 7687, so nothing is published on the VM.

## 2. Memory budget for 4 GB

| Part | Setting | Expected use |
|---|---|---|
| OS, Docker, edge | | about 400 MB |
| Neo4j with n10s | heap 768 MB, page cache 384 MB | about 1.5 GB |
| PostgreSQL | `shared_buffers` 128 MB | about 300 MB |
| IMPACT Web API | one Uvicorn worker | about 200 MB |
| Twin API with pyDEXPI | one Uvicorn worker | about 350 MB |
| Sync and match jobs | in the twin process, one at a time | about 200 MB at peak |
| Total | | about 3 GB, leaving about 1 GB spare |

Rules that keep it inside 4 GB:

- Front ends are built in GitHub Actions, not on the VM. Vite builds use more memory than the running system.
- Images are built in CI, pushed to GitHub's container registry, and pulled on the VM. exe.dev can pull private ghcr.io images through its registry integration, using a classic GitHub token scoped to reading packages ([exe.dev docs](https://exe.dev/docs/all.md)).
- No local model. A hosted decision model is too large for this VM, so the AI matcher uses a configured external AI endpoint or runs rules-only. In planning mode, participant text is matched rules-only by default. The facilitator can turn on external AI for an exercise.
- Other VMs on the account share the same 4 GB, so they stay stopped during exercises.

If the soak test in section 6 fails, capacity can go to 4 vCPU and 8 GB with `billing capacity --cpu=4`, at $35 a month, prorated and immediate ([exe.dev Personal plan](https://exe.dev/docs/billing/personal)).

## 3. Who can get in

- **Private workshops (`AUTH_MODE=exe`, default on exe.dev).** The VM stays private. Hamid adds each participant with `share add tar-frozen-work-list <email>`, which gives web access only, no shell ([exe.dev sharing](https://exe.dev/docs/sharing)). Never run `share set-public` while `AUTH_MODE=exe` is active, because `AUTH_MODE=exe` trusts `X-ExeDev-*` identity headers coming through the loopback proxy.
- **Optional public zero-login demo (`AUTH_MODE=local` + `DEMO_OPEN_ACCESS=true`, Mode D in [runbook.md](runbook.md)).** When sharing the synthetic demo publicly with no login required, switch the VM to `AUTH_MODE=local` with a strong `FACILITATOR_PASSWORD` and assert both `http://127.0.0.1:18001/api/v1/auth/mode` and `http://127.0.0.1:18002/api/v1/auth/mode` return `"auth_mode": "local"` before running `share set-public`. Under `AUTH_MODE=local`, both IMPACT Web and the Digital Twin ignore `X-ExeDev-*` and `X-Edge-Auth` headers completely. Before ever switching back to `AUTH_MODE=exe`, first make the VM private again with `ssh exe.dev share set-private tar-frozen-work-list`, then edit `/opt/tar-twin/.env` and restart Compose so `AUTH_MODE=exe` is never active on a public share.
- exe.dev adds `X-ExeDev-Email` and `X-ExeDev-UserID` headers to requests from signed-in users ([exe.dev docs](https://exe.dev/docs/all.md)). exe.dev's own deploy guides show the proxy replacing any such headers a client sends, and phase 0 confirms it on our VM.

### Trusting the identity headers

- **Threat model.** The exe.dev proxy is the only path from outside to the edge. Only Hamid has root on the VM, and only our containers run on it. Anyone with root could fake a header, so root is never shared. Any process on the host can also connect from 127.0.0.1, so host processes count as trusted. The only ones are Docker, our stack and exe.dev's own agent, Shelley.
- **Only the edge can carry a user identity.** The edge is the only service reachable from the proxy. It runs in host network mode and listens on 127.0.0.1:8000 only. The apps' Docker mappings are bound to 127.0.0.1 on ports the proxy doesn't forward, so the only ways to reach an app are through the edge, from a host process, or from another container on the Compose network.
- **The edge only passes identity from the exe.dev proxy.** The phase 0 spike showed the proxy connects to the VM over loopback, from 127.0.0.1, and replaces any client-sent `X-ExeDev-*` headers ([spike results](spikes/exe-hosting.md)). The edge strips any incoming `X-Edge-Auth` header. It keeps `X-ExeDev-Email` and `X-ExeDev-UserID`, and adds its own `X-Edge-Auth` secret, only when the peer is 127.0.0.1. Bridge-network containers can't reach the host's loopback (spike check H11), so a request from one of our containers never gets the secret. The rule assumes the edge is the only host-network container, and the deploy check enforces that.
- **The apps check the secret's value.** They read `X-ExeDev-Email` only when `X-Edge-Auth` matches the expected secret, using a constant-time compare. A missing or wrong value means the request is anonymous. A request that doesn't come through the edge, for example the twin calling IMPACT Web at `impactweb:8000`, never has the secret and must use a machine token.
- **Owner-only until verified.** Until the identity checks in section 6 and gate H13 pass on the VM, the VM is shared with Hamid only. If H13 shows a Web-only participant can reach Shelley or any port other than 8000, Shelley is turned off on the VM before anyone is invited. In `AUTH_MODE=exe`, the site is never made public; public zero-login sharing is only permitted after switching to `AUTH_MODE=local` (Mode D in [runbook.md](runbook.md)) so `X-ExeDev-*` headers are ignored.

### People

- Both services get an auth adapter with two modes:
  - `AUTH_MODE=local` uses the template's normal JWT login, for development and tests.
  - `AUTH_MODE=exe` reads `X-ExeDev-Email` (from the edge only), checks for an active `exercise_membership` or an email listed in `FACILITATOR_EMAILS`, and refuses anyone else. Demo logins and password login are turned off.
- The facilitator console is open only to emails listed in `FACILITATOR_EMAILS`.

### Machines

- The twin's scheduled sync and its membership lookups don't come from a person. They use a machine token for the twin's IMPACT Web service account, sent in `Authorization` to the Compose service `impactweb:8000` over the bridge network.
- That account has a read-only role. It can read the change feed, frozen copies, memberships and the CMMS equipment master and functional locations (the matcher's tag list), and nothing else.
- A change request raised from the twin uses a second token for the same account, `TWIN_RAISE_TOKEN`, which IMPACT Web accepts only on `POST /api/v1/twin/change-requests`. The twin names the signed-in user from its own edge-verified session, and IMPACT Web checks that user's membership and role, the freeze and the exercise's write-through switch before storing anything ([design section 5.8](design.md)). The token lives with the other secrets in section 4.
- The twin container holds no Postgres credentials, and Postgres accepts connections only from the IMPACT Web container's database user.

## 4. Secrets

- The external AI API key, the twin's two IMPACT Web tokens (the read-only sync token and `TWIN_RAISE_TOKEN`) and the database passwords live in `/opt/tar-twin/.env` on the VM, owned by root with mode 600. They are never committed.
- Each participant's exe.dev email is stored only in Postgres (`user_account` and `exercise_membership`), plus `FACILITATOR_EMAILS` in `/opt/tar-twin/.env` for operators.

## 5. Deploying and backups

- `scripts/deploy.sh` runs from Hamid's machine or GitHub Actions. It connects over SSH, pulls the tagged images, runs database migrations, restarts with `docker compose up -d`, and runs the smoke test.
- Every deploy is tagged with the Git commit. Before running migrations it takes a paired backup of both stores (see "What gets backed up").

### Database changes and rollback

- **Expand, then contract.** A release may add tables, columns, node labels or properties. It may not drop or rename anything the previous release still uses. Drops happen in a later release, once nothing reads them.
- **Rollback.** Going back means redeploying the previous tag. Because migrations only expand, the previous release still runs against the new schema.
- **Graph changes are compatible only.** The twin graph never gets a breaking migration. If its model has to change in a breaking way, the release rebuilds the graph from DEXPI and a sync and reimports twin-only state, and rollback does the same with the previous release.
- **If a Postgres migration must break compatibility,** the PR says so. Its rollback restores the paired pre-deploy backup of both stores, and the rollback test exercises that path.

### What gets backed up

The data lives in two places, and both are backed up:

- **IMPACT Web (Postgres).** Nightly `pg_dump`.
- **Twin-only state (Neo4j).** This is the data that exists only in the twin: reviewed matches, AI proposals, findings, saved cut-line options, baseline readiness flags and sync cursors. A nightly export from the twin API writes it to JSON. Everything else in the twin rebuilds from the DEXPI files and an IMPACT Web sync.
- **Paired, at one watermark per exercise.** The nightly backup and the pre-deploy backup put the stack in maintenance mode for about a minute:
  1. IMPACT Web refuses writes.
  2. For each exercise, the backup records the latest change-feed sequence number as that exercise's cutoff.
  3. The twin drains its sync until every exercise's cursor equals its cutoff.
  4. The backup takes the `pg_dump`, then the twin-only export, which records each exercise's cursor.
  5. Both files carry the per-exercise cutoffs. A pair whose cutoffs don't match is rejected.
- **Restore:**
  1. Put back the Postgres dump. The change feed is in it, so the whole scope history comes back.
  2. Rebuild the plant graph from DEXPI.
  3. Replay each exercise's feed from the start up to its cutoff, which rebuilds the mirrored scope, decisions, baselines and change events.
  4. Import the twin-only export: reviewed matches, AI proposals, findings, saved cut-line options and readiness flags.
  5. Check that each exercise's cursor equals its cutoff, then leave maintenance mode and resume the sync.
- **The limit.** Writes made after the backup aren't in the dump. They're lost unless someone enters them again. That's acceptable for rehearsal data.
- **Off the VM.** Copies on the same VM don't protect against losing the VM. `scripts/pull-backup.sh`, run from Hamid's machine, copies the latest dumps off the VM. exe.dev S3 backups need an S3 bucket and a Workload Identity Federation integration ([exe.dev docs](https://exe.dev/docs/all.md)), so they're an option for later.
- **Before each team exercise,** Hamid stops the stack, copies the whole VM with exe.dev's `cp` ([exe.dev docs](https://exe.dev/docs/all.md)), starts the stack again, and checks that the copy boots.

## 6. Validation for hosting (decided before any code)

| Acceptance criterion | Check |
|---|---|
| Only the edge is reachable through the proxy | Post-deploy checks on our stack only, from `docker compose config`, `docker compose ps` port mappings and `ss -tlnp` filtered to our containers' processes. The edge is the only service with `network_mode: host` and listens on 127.0.0.1:8000 only. IMPACT Web and the twin have exactly one mapping each, `127.0.0.1:18001` and `127.0.0.1:18002`. Postgres and Neo4j have none. Anything else fails the deploy |
| Neo4j and Postgres can't be reached through the proxy | Smoke test as a web-shared, low-privilege user: `:7474`, `:7687` and `:5432` through `tar-frozen-work-list.exe.xyz` fail |
| Only shared users get in | Test with an unshared exe.dev account on `/`, `/impactweb/` and `/twin/`. Each gets the exe.dev login and no app content |
| Web-only participants reach only the app | Gate H13 in the [spike](spikes/exe-hosting.md), run before each new group is invited: a Web-only share reaches port 8000 with its own identity and nothing else, Shelley included |
| A forged identity header doesn't work | From outside: a client-sent `X-ExeDev-Email` or `X-Edge-Auth` on `/impactweb/` and `/twin/` doesn't change who the app sees. From inside: a container calling an app directly with `X-ExeDev-Email` is anonymous, with no secret or a wrong one. A container can't open a connection to the edge at all, because it listens on loopback only. A local request to 18001 or 18002 that skips the edge is anonymous, with no secret |
| Users without a membership or allowlist entry are refused | API test in `AUTH_MODE=exe` with an unlisted email and no active membership |
| Machine sync works without a person and can't write | Test that the twin sync and a CMMS master read run on its token with no user session, that each allowed read endpoint answers, and that every IMPACT Web write endpoint and every other endpoint refuses that token |
| The twin has no database access to IMPACT Web | Check that the twin container's environment holds no Postgres credentials, and that Postgres refuses a connection from the twin container |
| Demo logins are off when hosted | Test that password login returns 404 in `AUTH_MODE=exe` |
| The system fits in 4 GB | Soak test: 15 simulated users through a full exercise, including a cold start, the DEXPI load with SHACL checks, concurrent edits, matching, graph exports and a reset. Peak memory stays below 3.5 GB on the VM, `docker stats` peaks are logged per container, and there are no out-of-memory kills, container restarts or 5xx errors. Twin freshness stays inside the targets in [interactive-planning.md](interactive-planning.md) section 7 |
| Disk stays in budget | Deploy check of the VM's actual filesystem free space with `df` (the VM disk is 25 GB, 17 GB free after the phase 0 images), and of account usage against the 100 GB allowance, with image pruning |
| Deploys can be reversed | Test deploying tag N, then N-1, then N again with data intact, using a release that adds a real column |
| A breaking migration can be undone | Test restoring the pre-deploy dump after a breaking migration, then deploying forward again |
| Backups restore the whole state | Monthly restore into a scratch stack from the off-VM copies: Postgres row counts match, and a sample of reviewed matches, findings and saved cut-line options come back exactly. After restore, the mirrored scope items, decisions and change events from before the cutoff are all in Neo4j and match Postgres, per exercise. A write made after the backup is absent after restore. A new write after restore is applied exactly once. A pair with mismatched cutoffs is refused |
| A pre-exercise copy is usable | Boot the copied VM and run the smoke test on it |
| Secrets stay off Git | CI secret scan, plus a check that `.env` is mode 600 on the VM |

## 7. Phase placement

- **Phase 0.** Create the VM, check Docker and the proxy ports, run the forged-header spike, and run Neo4j and Postgres together to measure idle memory.
- **Phase 7.** Edge, deploy script, CI image builds, machine token, the post-deploy port checks, backups with restore test, and the first soak test. The VM stays shared with Hamid only.
- **Phase 8.** `AUTH_MODE=exe`, membership by email, the facilitator list, the identity-header checks, and the 15-user soak test. Only after these pass is the VM shared with the team.

## 8. Local laptop hosting profile

When you want to run the full Unit 5A demo on a laptop (Windows Docker Desktop, macOS Docker Desktop, or Linux) and share a temporary URL with colleagues, use `compose.local.yml` alongside `compose.yml`. Never apply `compose.local.yml` on the hosted exe.dev VM.

### Starting the local laptop stack (Windows, macOS, or Linux)

1. Ensure Docker Desktop is running (on Windows, use the default WSL2 Linux container backend). `.gitattributes` keeps `Caddyfile.laptop`, `.env.local.example`, and Compose files LF-clean on Windows checkouts.
2. Copy `.env.local.example` to `.env.local` (`Copy-Item .env.local.example .env.local` in Windows PowerShell, or `cp .env.local.example .env.local` in bash) and replace the placeholder local passwords and tokens. Keep `.env.local` out of Git.
3. Build and start all five containers bound to `127.0.0.1:8000` (plus Neo4j Browser on `127.0.0.1:7474` and Bolt on `127.0.0.1:7687`). Passing `--build` on the first run builds locally from source without needing a GitHub Container Registry login:
   ```bash
   docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d --build
   ```
   After the first `--build`, the images live in Docker Desktop's local cache. With `DECIDER_API_KEY` left blank, the stack starts and runs completely offline (rules-only matching plus the in-browser Relate WASM graph) using `docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d`.
4. Optional: pre-warm the bounded external AI cache before sharing the link so repeated visitor clicks return instantly without hitting upstream rate limits (use `python` instead of `python3` on Windows PowerShell):
   ```bash
   python3 scripts/warmup_ai_cache.py --base-url http://127.0.0.1:8000 --exercise-id EX-DEMO --token "${ADMIN_TOKEN}"
   ```
   Warmup does not request live decisions for matching or Explore unless you add `--live-decisions`. When external AI is configured, live graph explanations require `--token <ADMIN_JWT>` in open-demo mode (or a signed-in Issued Account token in private exercises); without it, `live_access="sign_in"` warns and exits 1. Offline stacks with `DECIDER_API_KEY` blank return `live_access="off"` and exit 0, with or without `--token`.

### Frictionless sharing vs hardened per-person sign-in

- **Frictionless default (`DEMO_OPEN_ACCESS=true`, `AUTH_MODE=local`).** Visitors open the shared URL with no sign-in wall and land directly in IMPACT Web and the Digital Twin as an interactive non-admin planner guest (`j.planner@demo.local`). TAR Controls (`/api/v1/exercises/*/reset`, settings, clock, injects, memberships, and `/api/v1/admin/*`) stay admin-protected and return HTTP 403 until an admin signs in.
- **Hardened per-person mode (`DEMO_OPEN_ACCESS=false`, `DISABLE_DEMO_LOGINS=true`).** Seeded `@demo.local` non-admin passwords are disabled. Global admins issue per-person accounts with random passwords and expiry windows through `POST /api/v1/admin/local-users`, revoke accounts immediately through `POST /api/v1/admin/local-users/{user_id}/revoke`, clear login throttles through `POST /api/v1/admin/local-users/{user_id}/unlock`, and monitor logins and lockouts through `GET /api/v1/admin/activity`. Login throttling is keyed strictly on account email and direct TCP peer (never trusting `X-Forwarded-For` or other client headers): ordinary accounts lock for 15 minutes after five consecutive failed sign-ins (HTTP 429), while global facilitator accounts use a short bounded progressive cooldown (5s, 10s, 20s, capped at 30s with `Retry-After`) so an unauthenticated caller cannot impose a 15-minute facilitator lockout. Restart `impactweb` (`docker compose -f compose.yml -f compose.local.yml restart impactweb`) to clear in-memory throttles immediately without signing in.
- **Zero impact on exe.dev.** When `AUTH_MODE=exe`, `DEMO_OPEN_ACCESS` is unconditionally ignored and anonymous requests always receive HTTP 401.

### Sharing options (tunnel-agnostic `127.0.0.1:8000`)

- **Cloudflare Quick Tunnel (open frictionless link, no account needed):**
  ```bash
  cloudflared tunnel --url http://localhost:8000
  ```
- **Cloudflare Protected Quick Tunnel (email one-time PIN gate, no account needed):**
  ```bash
  cloudflared tunnel --url http://localhost:8000 --allowed-mail "colleague@example.com"
  ```
- **Microsoft Dev Tunnels (Windows or macOS corporate laptops):**
  ```bash
  devtunnel host -p 8000 --allow-anonymous
  ```
  Omit `--allow-anonymous` to require Microsoft account sign-in before reaching port 8000.

### Optional read-only Neo4j MCP on laptop

Because `compose.local.yml` binds Bolt to `127.0.0.1:7687` on your laptop only, you can attach Neo4j's official `neo4j/mcp` server strictly in read-only mode (`--read-only`) against `bolt://127.0.0.1:7687` for local agent exploration of the Unit 5A graph:

```bash
NEO4J_URI=bolt://127.0.0.1:7687 NEO4J_USERNAME=neo4j NEO4J_PASSWORD=<local-pass> neo4j-mcp --read-only
```

Do not expose port 7687 or run Neo4j MCP against the public network on exe.dev.

## Operator access

The website keeps the guide private even when the workshop is open to visitors. The [owner rule](decisions.md#d24-operator-runbook-on-a-shared-website) applies to this website. The source repository and standalone copies have separate access. Never put private credentials in the guide.

1. Set `RUNBOOK_OWNER_EMAIL` to one active account in the stack’s private environment file. A blank value closes the guide to everyone. Use a fresh random secret of at least 32 characters for `JWT_SECRET` on a laptop or `EDGE_AUTH_SECRET` behind the trusted hosted proxy. Replace all example credentials before sharing.
2. In local mode, use the private `facilitator@demo.local` account with a unique `FACILITATOR_PASSWORD`. Only that account can own the local guide. Locally issued readers use their individual passwords. Local login tokens last 24 hours. A revoked reader loses access on the next request, even with a valid token. In hosted mode, enter the exact email the trusted proxy supplies for the owner. The account must have site access. Recreate the application containers after changing settings.
3. Open `/operator` or choose **Sign in** in the home page footer. Use the laptop’s loopback address or HTTPS. Hosted sign-in uses the existing site identity. A guest session cannot open the guide. A password entered on this page stays out of storage. **Close guide** closes the operator view. Sign out of the site separately on a shared machine.
4. Choose **Manage access**, enter an individual account email and select **Grant access**. Readers can open the guide. They gain no other permissions. Choose **Revoke** beside the email to remove access without changing the workshop account. The server checks each request. The viewer rechecks on focus and every 30 seconds. Copies a reader already made cannot be recalled.

The owner and sign-in mode scope each grant. Changing either selects a separate reader list. Remove existing grants first if they should remain revoked when you return to the original configuration. The account activity log records grants and revocations.
