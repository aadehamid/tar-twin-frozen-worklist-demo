# Operator runbook: Unit 5A 3.1 Frozen Work List demo

This runbook takes an operator from a clean machine to a running, verified Unit 5A turnaround (TAR) digital twin demo across macOS, Windows, and exe.dev. An interactive HTML version with a platform switcher, copy buttons, and a saved checklist lives at [docs/runbook.html](runbook.html). On a running site open `/operator` and sign in. See [operator access](hosting.md#operator-access) to configure the owner and manage readers. For turnaround stakeholder walkthroughs and hands-on role labs, see [docs/walkthrough.html](walkthrough.html) (`/walkthrough.html`) and [docs/workbook.html](workbook.html) (`/workbook.html`).

All data in this system is synthetic. Keep client, consultant, real site, and workshop participant names out of the app, `.env` files, and Git commits.

## Quick map: choose your deployment mode

| Goal | Target host | Compose files | Auth mode |
|---|---|---|---|
| Run offline or demo from a laptop | macOS or Windows laptop | `compose.yml` + `compose.local.yml` | `AUTH_MODE=local`, `DEMO_OPEN_ACCESS=true` |
| Share a laptop demo with colleagues | macOS or Windows laptop + tunnel | `compose.yml` + `compose.local.yml` | Open guest link or per-person accounts (`DISABLE_DEMO_LOGINS=true`) |
| Host a shared team workshop | exe.dev VM (`tar-frozen-work-list.exe.xyz`) | `compose.yml` only | `AUTH_MODE=exe` (exe.dev SSO headers) |

Never run `compose.local.yml` on the exe.dev VM. It binds Neo4j ports and switches auth to `local`.

---

## 1. Prerequisites and first-time setup

### macOS laptop

1. Install Docker Desktop for Mac (or OrbStack) with Docker Compose v2 enabled. (Install Git only if you plan to clone from the repository rather than unzipping a release archive.)
2. Allocate at least 4 GB of memory to Docker Desktop in **Settings > Resources**. The five-container stack peaks around 2.5 to 3.0 GB.
3. Optional: install `cloudflared` (to share your local URL), Python 3 (for `scripts/warmup_ai_cache.py`), and `uv` (for `jobs/simulate_late_scope.py`):

```bash
brew install cloudflared python uv
```

4. Unpack a clean repository archive (`git archive --format=zip --prefix=tar-twin-demo/ -o tar-twin-demo.zip main`) or clone the repository, then open the project directory:

```bash
# Option A: from a ZIP archive exported with git archive (no Git required)
unzip tar-twin-demo.zip
cd tar-twin-demo

# Option B: starting from Git
git clone <repository-url> tar-twin-demo
cd tar-twin-demo
```

5. Verify Docker is running:

```bash
docker compose version
```

### Windows laptop (PowerShell + WSL2)

1. Install Docker Desktop for Windows. (Git for Windows is optional if you start from a ZIP archive exported via `git archive` from the repository.)
2. Enable the default **WSL2 Linux container backend** in Docker Desktop (**Settings > General > Use the WSL 2 based engine**). Do not switch to Windows containers.
3. Allocate at least 4 GB of RAM to Docker / WSL2.
4. Optional: install `cloudflared` (to share your laptop URL), Python 3.12 (for `scripts/warmup_ai_cache.py`), and `uv` (for `jobs/simulate_late_scope.py`):

```powershell
winget install --id Cloudflare.cloudflared
winget install --id Python.Python.3.12
winget install --id astral-sh.uv
```

5. Extract a clean ZIP archive exported from the repository (`git archive --format=zip --prefix=tar-twin-demo/ -o tar-twin-demo.zip main`), which preserves Unix LF line endings on `deploy/caddy/Caddyfile.laptop`, `.env.local.example`, scripts, and Compose files so Linux container bind mounts work cleanly without Git. If starting from Git instead, clone the repository (`.gitattributes` enforces the same LF endings):

```powershell
# Option A: from a clean git archive ZIP (no Git required on the laptop)
Expand-Archive -Path .\tar-twin-demo.zip -DestinationPath .
Set-Location tar-twin-demo

# Option B: starting from Git
git clone <repository-url> tar-twin-demo
Set-Location tar-twin-demo
```

6. Verify Docker Desktop and Compose v2 respond:

```powershell
docker compose version
```

### exe.dev VM host

The hosted workshop environment runs on one 2 vCPU, 4 GB RAM exe.dev VM (`tar-frozen-work-list.exe.xyz`). Do not build Docker or Vite images on the VM. GitHub Actions builds and tags images to GitHub Container Registry (`ghcr.io`), and the VM pulls them.

1. Confirm SSH access to your VM (`ssh tar-frozen-work-list.exe.xyz`) and exe.dev CLI access (`ssh exe.dev`).
2. Set port 8000 as the VM's single forwarded web port:

```bash
ssh exe.dev share port tar-frozen-work-list 8000
```

3. Keep the VM private. Add only invited workshop emails:

```bash
ssh exe.dev share add tar-frozen-work-list colleague@example.com
```

4. Create `/opt/tar-twin/.env` on the VM with mode `600` (see Section 2 under exe.dev). Never commit `.env` to Git.

---

## 2. Starting and running the system

### macOS: local and offline laptop startup

1. Create your local environment file from the template:

```bash
cp .env.local.example .env.local
```

2. Open `.env.local` and replace all seven placeholder `change-me-*` passwords and tokens, especially `FACILITATOR_PASSWORD`, with fresh random strings before sharing your laptop over any tunnel. For offline use leave `DECISION_ENV_FILE` and all AI settings empty. For live decisions set `DECISION_ENV_FILE`, `DECISION_ENDPOINT` and `DECISION_KEY_HEADER`. The private file must contain `DECISION_MODEL` and `DECISION_API_KEY`. If your key has another name, set `DECISION_KEY_FIELD` to that name. See [native decision settings](../README.md#optional-native-decisions). Optional explanations use their own `DECIDER_API_KEY`, `DECIDER_CHAT_URL` and `REASON_MODEL`.
3. Build and start all five containers (`postgres`, `neo4j`, `impactweb`, `twin`, `edge`). Passing `--build` on the first run builds locally from source and needs no GitHub Container Registry sign-in:

```bash
docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d --build
```

4. Wait about 30 seconds for all five services to report healthy, then verify health:

```bash
docker compose -f compose.yml -f compose.local.yml --env-file .env.local ps
curl -fsS http://127.0.0.1:8000/impactweb/api/v1/utils/health-check/
curl -fsS http://127.0.0.1:8000/twin/api/v1/utils/health-check/
```

5. Open the application in your browser:
   - Landing page: `http://127.0.0.1:8000/`
   - Sign in at `http://127.0.0.1:8000/operator` to read the runbook.
   - IMPACT Web (system of record): `http://127.0.0.1:8000/impactweb/`
   - Unit 5A Digital Twin: `http://127.0.0.1:8000/twin/`
   - Neo4j Browser (local loopback only): `http://127.0.0.1:7474`

After the first `--build`, images stay cached in Docker Desktop. To restart later while completely offline (airplane or site Wi-Fi off), run:

```bash
docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d
```

To stop the stack while keeping Postgres and Neo4j data:

```bash
docker compose -f compose.yml -f compose.local.yml --env-file .env.local down
```

### Windows PowerShell: local and offline laptop startup

1. Copy `.env.local.example` to `.env.local`:

```powershell
Copy-Item .env.local.example .env.local
```

2. Edit `.env.local` in Notepad or VS Code and replace all seven `change-me-*` passwords and tokens (including `FACILITATOR_PASSWORD`) before sharing externally. For offline use leave `DECISION_ENV_FILE` and all AI settings empty. For live decisions set `DECISION_ENV_FILE`, `DECISION_ENDPOINT` and `DECISION_KEY_HEADER`. The private file must contain `DECISION_MODEL` and `DECISION_API_KEY`. If your key has another name, set `DECISION_KEY_FIELD` to that name. See [native decision settings](../README.md#optional-native-decisions). Optional explanations use their own `DECIDER_API_KEY`, `DECIDER_CHAT_URL` and `REASON_MODEL`.
3. Build and boot all five containers:

```powershell
docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d --build
```

4. Wait about 30 seconds and verify both services answer:

```powershell
docker compose -f compose.yml -f compose.local.yml --env-file .env.local ps
Invoke-RestMethod http://127.0.0.1:8000/impactweb/api/v1/utils/health-check/
Invoke-RestMethod http://127.0.0.1:8000/twin/api/v1/utils/health-check/
```

5. Open `http://127.0.0.1:8000/` in Edge or Chrome.
6. After the first build, start offline without rebuilding:

```powershell
docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d
```

### Attach a local World Model v2 bundle (optional, D26)

Warning: while a private World Model v2 bundle is configured, keep this application, its logs, and any exports strictly on this machine. Do not open a tunnel or share the URL externally until the owner approves publication.

Under [D26](decisions.md), World Model v2 is the sole source of current Unit 5A operating history. Without a configured bundle, `GET /twin/api/v1/world-bundle` returns `"mode": "not_established"`, and **Baseline & KPIs** labels operating history values **Not established**.

Use only one bundle source (`WORLD_BUNDLE_DIR` or `WORLD_BUNDLE_URL`), never both. Leave `PPC_OBSERVABLE_API_URL` blank in `.env.local` (that separate legacy planning connector cannot supply operating history, and setting it alongside a bundle stops startup).

#### Option 1: pinned local bundle folder (`WORLD_BUNDLE_DIR`)

1. Verify a local copy of the pinned `2.0.0` bundle against `data/upstream/world-bundle/lock.json`.

**macOS / Linux (bash):**
```bash
python3 scripts/open_world_bundle.py /path/to/ppc-world-bundle/2.0.0 --check-only
```

**Windows PowerShell:**
```powershell
python scripts/open_world_bundle.py C:\path\to\ppc-world-bundle\2.0.0 --check-only
```

2. Create a local Compose override file outside the repository checkout (for example `../compose.world-bundle.override.yml`) so it stays outside Git:

```yaml
services:
  twin:
    environment:
      WORLD_BUNDLE_DIR: /mnt/ppc-world-bundle
      PPC_ROLE: Planner
    volumes:
      - /path/to/ppc-world-bundle/2.0.0:/mnt/ppc-world-bundle:ro
```

3. Restart the stack with the external override path, then verify `GET /twin/api/v1/world-bundle` reports `"mode": "pinned"` and `"bundle_version": "2.0.0"`.

**macOS / Linux (bash):**
```bash
docker compose -f compose.yml -f compose.local.yml -f ../compose.world-bundle.override.yml --env-file .env.local up -d
curl -fsS http://127.0.0.1:8000/twin/api/v1/world-bundle
```

**Windows PowerShell:**
```powershell
docker compose -f compose.yml -f compose.local.yml -f ..\compose.world-bundle.override.yml --env-file .env.local up -d
Invoke-RestMethod http://127.0.0.1:8000/twin/api/v1/world-bundle
```

#### Option 2: authenticated HTTPS bundle (`WORLD_BUNDLE_URL`)

1. In `.env.local`, set `WORLD_BUNDLE_URL`, `PPC_SESSION_TOKEN`, and `PPC_ROLE`. Replace `TWIN_SYNC_TOKEN` with a dedicated non-example secret shared by both `impactweb` and `twin` (separate from `PPC_SESSION_TOKEN`; startup refuses the example sync tokens for live PPC sources). Leave `WORLD_BUNDLE_DIR` and `PPC_OBSERVABLE_API_URL` blank.
2. Recreate both services so both load the updated settings:

```bash
docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d impactweb twin
```

3. Sign in to the exercise before reading live history. Verify `GET /twin/api/v1/world-bundle` returns `"mode": "live"` and `"bundle_version": "2.0.0"`. **Baseline & KPIs** shows **World Model v2 · Authenticated bundle 2.0.0**.

See the [bundle contract](../data/upstream/world-bundle/README.md) for the full schema, cutoff calendar, and role rules.

### exe.dev VM: deploying and updating

1. On the VM, ensure `/opt/tar-twin/.env` exists with `AUTH_MODE=exe`, fresh random secrets, `FACILITATOR_EMAILS` set to the operator email list, and file permissions set to `600`:

```bash
ssh tar-frozen-work-list.exe.xyz 'chmod 600 /opt/tar-twin/.env && ls -l /opt/tar-twin/.env'
```

2. Wait for GitHub Actions to publish the tagged container images after your PR merges to `main` (the `checks.yml` image build job runs on pushes to `main` and publishes `main`, `latest`, and `<git-sha>` tags).
3. From your local machine, run [scripts/deploy.sh](../scripts/deploy.sh). The script takes a paired pre-deploy backup, pulls images with `--no-build`, restarts containers, checks health on `/impactweb/` and `/twin/`, and enforces the port and isolation checks in [docs/hosting.md](hosting.md) section 6:

```bash
scripts/deploy.sh main
```

4. To deploy a specific commit tag instead of `main`, pass both the Git ref and image tag:

```bash
scripts/deploy.sh main <git-sha-tag>
```

5. Verify `https://tar-frozen-work-list.exe.xyz/` opens after exe.dev SSO sign-in.

---

## 3. Access control and sharing modes

On macOS and Windows, set `RUNBOOK_OWNER_EMAIL=facilitator@demo.local`
in `.env.local` and choose your own `FACILITATOR_PASSWORD` and `JWT_SECRET`
before starting the stack. Use at least 32 random characters for the secret.
Sign in at `http://127.0.0.1:8000/operator`. Only the owner can use
**Manage access** to add or remove individual readers. A shared demo link
does not grant access. For a named reader, issue an individual login.
The shared demo password cannot open this guide. Readers on a shared
HTTPS site can append `/operator` to its address. See
[operator access](hosting.md#operator-access) for laptop and hosted settings.

### Sharing a laptop demo over a tunnel

Warning: do not open a tunnel or share the URL while a private World Model v2 bundle (`WORLD_BUNDLE_DIR` or `WORLD_BUNDLE_URL`) is attached. Keep any instance with a private bundle, its logs, and its exports strictly local on this machine until the owner approves publication.

Both macOS and Windows bind the Caddy edge proxy to `127.0.0.1:8000` only. Caddy strips any incoming `X-ExeDev-*` and `X-Edge-Auth` headers on local runs. Pick one tunnel option:

1. **Cloudflare Quick Tunnel (frictionless open link, no Cloudflare account needed):**

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

If a corporate firewall blocks QUIC/UDP, add `--protocol http2`:

```bash
cloudflared tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:8000
```

Copy the printed `https://<random-id>.trycloudflare.com` URL and share it with colleagues. Press `Ctrl+C` in the terminal to close the tunnel immediately when finished.

2. **Cloudflare Protected Quick Tunnel (one-time email PIN gate, no Cloudflare account needed):**

```bash
cloudflared tunnel --url http://127.0.0.1:8000 --allowed-mail "colleague@example.com"
```

3. **Microsoft Dev Tunnels (for corporate laptops with Microsoft sign-in):**

```bash
devtunnel host -p 8000 --allow-anonymous
```

Remove `--allow-anonymous` to require Microsoft account sign-in before visitors reach port 8000.

### Mode A: Frictionless guest exploration (default on laptop)

`.env.local.example` ships with `DEMO_OPEN_ACCESS=true` and `DISABLE_DEMO_LOGINS=false`.

- Visitors open the shared URL with no sign-in screen and work interactively as a non-admin planner (`j.planner@demo.local`).
- Admin endpoints (`/api/v1/exercises/*/reset`, settings, clock, injects, memberships, and `/api/v1/admin/*`) return HTTP 403 until a TAR admin signs in.
- On `exe.dev` (`AUTH_MODE=exe`), `DEMO_OPEN_ACCESS` is ignored unconditionally; anonymous callers always receive HTTP 401.

Seeded local accounts (non-admin demo accounts share password `demo-pass-2028` when `DISABLE_DEMO_LOGINS=false`; `facilitator@demo.local` uses `FACILITATOR_PASSWORD` from `.env.local`, and you must set a private `FACILITATOR_PASSWORD` before opening any tunnel):

| Account | Role | Permissions |
|---|---|---|
| `facilitator@demo.local` | `facilitator` | Full TAR Controls admin, exercise reset, write-through toggle, user issuance |
| `ta.manager@demo.local` | `ta_manager` | Challenge, DRB decisions, freeze list, approve or reject change requests |
| `j.planner@demo.local` | `planner` | Accept or reject equipment matches, validate clusters, raise change requests |
| `fixed.lead@demo.local` | `source_group` | Create and edit fixed-equipment work requests |
| `rotating.lead@demo.local` | `source_group` | Create and edit rotating-equipment work requests |
| `drb.member@demo.local` | `drb_member` | Record DRB recommendations |
| `viewer@demo.local` | `viewer` | Read-only observer |

### Mode B: Hardened per-person sign-in (laptop sharing with accountability)

Use this mode when you want individual temporary passwords, automatic expiry, and an audit trail of logins.

1. In `.env.local`, set:

```dotenv
AUTH_MODE=local
DEMO_OPEN_ACCESS=false
DISABLE_DEMO_LOGINS=true
```

2. Restart the stack so both services load the updated flags:

```bash
docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d
```

3. Sign in as the global admin (`facilitator@demo.local`) using the `FACILITATOR_PASSWORD` you set in `.env.local` to obtain a bearer token:

**macOS / Linux (bash):**
```bash
ADMIN_TOKEN=$(curl -fsS -X POST http://127.0.0.1:8000/impactweb/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"facilitator@demo.local","password":"<your-facilitator-password>"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
```

**Windows PowerShell:**
```powershell
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/impactweb/api/v1/auth/login `
  -ContentType "application/json" `
  -Body '{"email":"facilitator@demo.local","password":"<your-facilitator-password>"}'
$ADMIN_TOKEN = $login.access_token
```

4. Issue a temporary per-person account (`expires_in_hours` defaults to 72; roles are `planner`, `ta_manager`, `source_group`, `drb_member`, `viewer`, `facilitator`). The API returns a one-time `generated_password` and `user_id`:

**macOS / Linux (bash):**
```bash
curl -fsS -X POST http://127.0.0.1:8000/impactweb/api/v1/admin/local-users \
  -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"email":"guest.planner@demo.local","full_name":"Guest Planner","role":"planner","exercise_id":"EX-DEMO","expires_in_hours":48}'
```

**Windows PowerShell:**
```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/impactweb/api/v1/admin/local-users `
  -Headers @{ Authorization = "Bearer $ADMIN_TOKEN" } `
  -ContentType "application/json" `
  -Body '{"email":"guest.planner@demo.local","full_name":"Guest Planner","role":"planner","exercise_id":"EX-DEMO","expires_in_hours":48}'
```

5. Monitor logins, lockouts, and account actions:

```bash
curl -fsS -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  "http://127.0.0.1:8000/impactweb/api/v1/admin/activity?limit=50"
```

6. Unlock a locked account after repeated wrong passwords (HTTP 429):

```bash
curl -fsS -X POST -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  "http://127.0.0.1:8000/impactweb/api/v1/admin/local-users/<user_id>/unlock"
```

7. Revoke a guest account immediately when a session ends:

```bash
curl -fsS -X POST -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  "http://127.0.0.1:8000/impactweb/api/v1/admin/local-users/<user_id>/revoke"
```

### Mode C: exe.dev SSO (`AUTH_MODE=exe`)

- Password login returns HTTP 404.
- Caddy injects `X-Edge-Auth` only for loopback requests from the exe.dev proxy and strips spoofed headers from every other source.
- Operators are listed in `FACILITATOR_EMAILS` in `/opt/tar-twin/.env`. Workshop participants must be added both via `ssh exe.dev share add tar-frozen-work-list <email>` and in the IMPACT Web TAR Controls membership table.

### Mode D: Zero-login public sharing on exe.dev (`AUTH_MODE=local` + `DEMO_OPEN_ACCESS=true`)

Use this mode when colleagues should open the hosted URL and explore IMPACT Web and the Digital Twin immediately with no login required (see [hosting.md](hosting.md) section 3 for the `AUTH_MODE=exe` vs Mode D trust boundary):

1. In `/opt/tar-twin/.env` on the VM (mode `600`), set `AUTH_MODE=local`, `DEMO_OPEN_ACCESS=true`, `DISABLE_DEMO_LOGINS=false`, and a strong random `FACILITATOR_PASSWORD`.
2. Restart the stack from `/opt/tar-twin/repo`, assert that both IMPACT Web and Digital Twin report `"auth_mode": "local"` (chained with `&&` so the shell stops and refuses to run `share set-public` if either service is still in `AUTH_MODE=exe`), and only then enable public HTTPS access on exe.dev:

```bash
cd /opt/tar-twin/repo \
  && docker compose --env-file /opt/tar-twin/.env up -d --no-build \
  && curl -fsS http://127.0.0.1:18001/api/v1/auth/mode | python3 -c 'import json,sys; assert json.load(sys.stdin).get("auth_mode") == "local", "Refusing public share outside AUTH_MODE=local"' \
  && curl -fsS http://127.0.0.1:18002/api/v1/auth/mode | python3 -c 'import json,sys; assert json.load(sys.stdin).get("auth_mode") == "local", "Refusing public share outside AUTH_MODE=local"' \
  && ssh exe.dev share set-public tar-frozen-work-list
```

3. Colleagues land directly as `J. Planner` (non-admin), can switch non-admin roles from the **Active persona** menu, and can click **New sandbox** in the IMPACT Web header (`POST /api/v1/exercises/sandbox`, capped at `25` active sandboxes by default via `MAX_SELF_SERVICE_SANDBOXES`) to clone a separate `EX-SANDBOX-*` copy so edits and freezes made inside that sandbox never touch `EX-DEMO`. Note two limits of Mode D on a public URL: (a) because zero-login visitors share the guest persona and `DISABLE_DEMO_LOGINS=false` keeps the published non-facilitator demo password active, any visitor who stays on `EX-DEMO` instead of creating a sandbox can still edit or freeze `EX-DEMO` directly, and active sandboxes remain visible in the scenario selector (use Mode C when you need per-person private isolation); (b) **Reset / Clear scenario**, **TAR Controls**, and sandbox deletion (`DELETE /api/v1/exercises/{exercise_id}`, which clears IMPACT Web rows and lets Twin backup export purge deleted sandboxes so paired backups stay restorable) remain locked (`HTTP 403`) unless signed in as `facilitator@demo.local` with `FACILITATOR_PASSWORD`.
4. **Switching back to Mode C (`AUTH_MODE=exe`):** Always make the share private **first**, before changing `/opt/tar-twin/.env` back to `AUTH_MODE=exe`, so `AUTH_MODE=exe` is never active on a public share:

```bash
ssh exe.dev share set-private tar-frozen-work-list
# Then set AUTH_MODE=exe and DEMO_OPEN_ACCESS=false in /opt/tar-twin/.env and restart:
cd /opt/tar-twin/repo && docker compose --env-file /opt/tar-twin/.env up -d --no-build
```

---

## 4. Pre-demo checklist and live operations

Run these checks 15 minutes before every live presentation or team workshop.

### Step 1: Reset the exercise to a clean baseline (optional)

Warning: resetting `EX-DEMO` archives the current log and restores the initial 200 synthetic Unit 5A work requests (unfrozen). Do not run this during an active workshop unless you intend to start over.

In IMPACT Web (both local laptop and hosted exe.dev), sign in as a TAR admin (`facilitator@demo.local` locally, or an email in `FACILITATOR_EMAILS` via exe.dev SSO), open **TAR Controls**, and click **Reset exercise**.

On a local laptop (`AUTH_MODE=local`), you can also reset via API with `$ADMIN_TOKEN`:

**macOS / Linux (bash, local mode):**
```bash
curl -fsS -X POST -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  http://127.0.0.1:8000/impactweb/api/v1/exercises/EX-DEMO/reset
```

**Windows PowerShell (local mode):**
```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/impactweb/api/v1/exercises/EX-DEMO/reset `
  -Headers @{ Authorization = "Bearer $ADMIN_TOKEN" }
```

### Step 2: Sync the Digital Twin and warm the AI cache

Warmup uses recorded matching and local Explore routing by default. Add `--live-decisions` only if the exercise allows external AI and you intend to make billable decision requests. When external AI is configured, live graph explanations require `--token <ADMIN_JWT>` in open-demo mode (`DEMO_OPEN_ACCESS=true`) or a signed-in Issued Account token in private exercises; without it, `live_access="sign_in"` warns and exits 1. Offline stacks with `DECIDER_API_KEY` blank return `live_access="off"` and exit 0, with or without `--token`.

- **Local laptop (`AUTH_MODE=local`):** Run [scripts/warmup_ai_cache.py](../scripts/warmup_ai_cache.py) to sync IMPACT Web into Neo4j and pre-fill the 512-entry LRU+TTL external AI response cache.

**macOS / Linux (bash, local mode):**
```bash
python3 scripts/warmup_ai_cache.py --base-url http://127.0.0.1:8000 --exercise-id EX-DEMO --token "${ADMIN_TOKEN}"
```

**Windows PowerShell (local mode):**
```powershell
python scripts/warmup_ai_cache.py --base-url http://127.0.0.1:8000 --exercise-id EX-DEMO --token $ADMIN_TOKEN
```

Omit `--token` on offline stacks (blank `DECIDER_API_KEY`), which report `live_access=off` and exit 0. Look for `Cache warm-up complete: 9/9 calls succeeded.`

- **Hosted exe.dev VM (`AUTH_MODE=exe`):** `scripts/warmup_ai_cache.py` uses local guest or bearer auth and does not send exe.dev SSO identity headers, so it does not run against `AUTH_MODE=exe`. Instead, open `https://tar-frozen-work-list.exe.xyz/twin/` while signed in through exe.dev SSO, click **Sync now** (or trigger sync over SSH on the VM with `TWIN_SYNC_TOKEN`), and click the starter Explore queries in the UI once to warm the external AI cache:

```bash
ssh tar-frozen-work-list.exe.xyz 'set -a && source /opt/tar-twin/.env && set +a && curl -fsS -X POST -H "Authorization: Bearer ${TWIN_SYNC_TOKEN}" "http://127.0.0.1:18002/api/v1/sync?exercise_id=EX-DEMO&use_ai=true"'
```

### Step 3: Verify readiness numbers before sharing your screen

Open `http://127.0.0.1:8000/twin/` (or `https://tar-frozen-work-list.exe.xyz/twin/`) and confirm:

1. **Plot Plan & Map** renders the Unit 5A equipment tags and work request overlays cleanly.
2. **P&ID Viewer** loads all five DEXPI sheets (`510-PID-001` through `510-PID-005`) and highlights isolation envelopes.
3. **Plant Graph** loads the color-coded circle nodes and lets you expand full-screen or click **Explore in Neo4j**.
4. **Matching Lab** shows the side-by-side deterministic vs AI decision example with 7-step mapping trace.
5. **Clusters & Cut Line** lists shared-setup bundles with planner validation and interactive what-if budget controls.
6. **Baseline & KPIs** shows match-rate readiness separately from freeze status and labels unvalidated values clearly. Check **Unit 5A operating history** as well. Without a bundle, values read **Not established**. With a local folder attached, the header reads **World Model v2 · Pinned bundle 2.0.0**. With an authenticated HTTPS bundle, the header reads **World Model v2 · Authenticated bundle 2.0.0** after sign-in. Choose an **Operating month** (`T-12` to `T-0`) and select **View operating trends** to open `R-5102`.
7. **TAR Controls** confirms `twin_write_through` is **ON** by default (and can be toggled **OFF** anytime to demonstrate strict Release One read-only fallback).

### Step 4: Run the scripted post-freeze late-scope simulation (local laptop only)

After freezing `TAR-5A-2028` in IMPACT Web on a local laptop (`AUTH_MODE=local` and `DISABLE_DEMO_LOGINS=false`), run [jobs/simulate_late_scope.py](../jobs/simulate_late_scope.py) to replay 29 scripted post-freeze change requests (18 approved adds, 6 approved deletes, 5 rejected; +4,020 net man-hours) through IMPACT Web's public API and sync the Twin. This script uses local password login and does not run against `AUTH_MODE=exe` (where password login returns HTTP 404).

**macOS / Linux (bash, local mode):**
```bash
uv run --no-project --with httpx python jobs/simulate_late_scope.py \
  --impactweb-url http://127.0.0.1:18001 \
  --twin-url http://127.0.0.1:18002
```

**Windows PowerShell (local mode):**
```powershell
uv run --no-project --with httpx python jobs/simulate_late_scope.py `
  --impactweb-url http://127.0.0.1:18001 `
  --twin-url http://127.0.0.1:18002
```

### Step 5: Inspect Neo4j Browser or attach read-only Neo4j MCP (laptop only)

- **Neo4j Browser:** Open `http://127.0.0.1:7474`, connect to `bolt://127.0.0.1:7687` with username `neo4j` and your `NEO4J_PASSWORD` from `.env.local`, and paste Cypher queries copied from the Twin's **Explore in Neo4j** button.
- **Read-only Neo4j MCP:** Attach the official Neo4j MCP server strictly in read-only mode on loopback:

**macOS / Linux (bash):**
```bash
NEO4J_URI=bolt://127.0.0.1:7687 NEO4J_USERNAME=neo4j NEO4J_PASSWORD=<local-pass> neo4j-mcp --read-only
```

**Windows PowerShell:**
```powershell
$env:NEO4J_URI="bolt://127.0.0.1:7687"; $env:NEO4J_USERNAME="neo4j"; $env:NEO4J_PASSWORD="<local-pass>"; neo4j-mcp --read-only
```

Never publish port 7474 or 7687 on the exe.dev VM. On exe.dev, inspect Neo4j over SSH with `docker compose exec neo4j cypher-shell` or an SSH tunnel (see [docs/hosting.md](hosting.md) section 1).

---

## 5. Backup, restore, and troubleshooting

### Paired watermark backups and restore

Data lives in two stores: PostgreSQL (IMPACT Web) and Neo4j (Twin-only reviews, AI proposals, findings, saved cut-line options, readiness flags). Always back up and restore them as a matched watermark pair so both stores share the same per-exercise change-feed cutoff.

The backup and restore helpers are bash scripts. On Windows, run these commands in **Git Bash** (installed with Git for Windows) or **WSL2 bash** rather than PowerShell.

1. **Take a paired backup** (briefly enters maintenance mode to drain writes and sync):

```bash
ENV_FILE=.env.local bash scripts/backup.sh ./backups
```

On the exe.dev VM, run from the repository directory:

```bash
cd /opt/tar-twin/repo && ENV_FILE=/opt/tar-twin/.env bash scripts/backup.sh /opt/tar-twin/backups
```

2. **Copy exe.dev VM backups off the VM** to your laptop:

```bash
scripts/pull-backup.sh ./backups/vm-snapshot
```

3. **Restore a paired backup** (refuses any pair whose Postgres and Twin cutoffs disagree):

```bash
ENV_FILE=.env.local bash scripts/restore.sh ./backups/<timestamp>
```

4. **Pre-workshop full VM copy on exe.dev:** Before a major team exercise, stop the stack on the VM, copy the VM with `ssh exe.dev cp tar-frozen-work-list tar-frozen-work-list-backup`, start the stack again, and verify the copy boots.

### Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `Bind for 127.0.0.1:8000 failed: port is already allocated` | Another local server or old Compose stack holds port 8000 | Stop the conflicting process (`lsof -i :8000` on macOS, `netstat -ano \| findstr :8000` on Windows) or stop the earlier stack with `docker compose -f compose.yml -f compose.local.yml down`. |
| Neo4j container exits with code 137 (OOM) | Docker Desktop RAM limit is below 4 GB | Raise Docker Desktop memory to at least 4 GB (6 GB recommended if running other containers), then run `up -d` again. |
| Caddy fails on Windows with syntax error on `Caddyfile.laptop` | Repository cloned before `.gitattributes` or with CRLF conversion | Run `git add --renormalize .` or re-clone on current `main`, verify no `\r` in `deploy/caddy/Caddyfile.laptop`, and restart `edge`. |
| Docker Desktop on Windows refuses Linux images | Docker Desktop switched to Windows containers | Right-click the Docker tray icon and select **Switch to Linux containers** (WSL2 backend). |
| Sign-in returns HTTP 429 (Too Many Requests) | Five consecutive wrong passwords locked an ordinary account for 15 minutes, or progressive cooldown (5s to 30s) triggered on an admin account | Unlock via `POST /api/v1/admin/local-users/<user_id>/unlock`, or clear in-memory throttles immediately on a laptop with `docker compose -f compose.yml -f compose.local.yml restart impactweb`. |
| Twin shows zero or stale work requests after reset | Initial sync has not completed yet | Click **Sync now** in the Twin header. On a local laptop (`AUTH_MODE=local`), you can also run `python3 scripts/warmup_ai_cache.py --base-url http://127.0.0.1:8000 --exercise-id EX-DEMO --token "${ADMIN_TOKEN}"` (use `python` and `--token $ADMIN_TOKEN` on Windows; omit `--token` on offline stacks, which return `live_access=off` and exit 0). On exe.dev (`AUTH_MODE=exe`), trigger sync over SSH using `TWIN_SYNC_TOKEN` against `http://127.0.0.1:18002/api/v1/sync?exercise_id=EX-DEMO&use_ai=true`. |
| Cloudflare Quick Tunnel fails to connect on corporate Wi-Fi | Corporate firewall blocks UDP/QUIC | Re-run with `--protocol http2`: `cloudflared tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:8000`, or use Microsoft Dev Tunnels (`devtunnel host -p 8000 --allow-anonymous`). |
| Need a complete factory wipe on a laptop | Corrupted local volumes or changed DB passwords in `.env.local` | Warning: deletes all local Postgres and Neo4j data. Run `docker compose -f compose.yml -f compose.local.yml --env-file .env.local down -v`, then start fresh with `up -d --build`. |

---

## 6. Unit 200 to Pearland Refinery A Unit 5A tag crosswalk (D18)

When replaying older workshop notes against `TAR-5A-2028`, use this 1-to-1 mapping:

| Legacy Unit 200 ID | Canonical Unit 5A ID (`510`-series) | Notes |
|---|---|---|
| `TAR-200-2028` / `WR-200-xxxx` / `CR-200-xxx` | `TAR-5A-2028` / `WR-5A-xxxx` / `CR-5A-xxx` | Event, work requests, change requests |
| `DEMO-U200-*` / `200-A`..`200-G` | `REFA-U5A-*` / `510-A`..`510-G` | Functional locations and 7 areas |
| `200-PID-001`..`005` / `ENV-200-01`..`06` | `510-PID-001`..`005` / `ENV-510-01`..`06` | 5 P&IDs and 6 envelopes (112 boundary valves) |
| `FL-201A/B`, `D-201..206`, `P-201A/B..P-204A/B` | `FL-5101A/B`, `D-5101..5106`, `P-5101A/B..P-5104A/B` | Avoids PPC `LINE-VGO-HCU` `P-201A/B` collision |
| `R-201`, `R-202`, `E-201A/B/C`, `E-202..204`, `H-201`, `A-201` | `R-5101`, `R-5102`, `E-5101A/B/C`, `E-5102..5104`, `H-5101`, `A-5101` | Reaction and exchanger train |
| `C-201`, `C-202`, `K-201`, `KT-201`, `K-202A/B` | `C-5101`, `C-5102`, `K-5101`, `KT-5101`, `K-5102A/B` | Avoids PPC Unit `4B` HCU `K-201` collision |
| `200-P-0412`, `PSV-2104`, `LT-2302` | `510-P-0412`, `PSV-5104`, `LT-5302` | Transfer line clamp, HP PSV, level transmitter |
| `E-301B` (Unit 300 wrong-unit trap) | `E-4101B` (`4A` FCC), `K-201` (`4B` HCU), `P-5301A` (`5C` Reformer) | Neighboring Pearland Refinery A traps |

---

## Related reference documents

- [docs/hosting.md](hosting.md): exe.dev architecture, 4 GB memory budget, threat model, and validation gates.
- [docs/scenario-spec.md](scenario-spec.md): Unit 5A equipment, planted problems, and 11-minute demo walkthrough.
- [docs/interactive-planning.md](interactive-planning.md): role matrix, workshop clock, injects, and 3-hour facilitator agenda.
- [docs/decisions.md](decisions.md): recorded architecture choices (D1 to D26).
- [docs/beyond-workshop-value.md](beyond-workshop-value.md): industry value case, post-workshop roadmap, and `v1.0-workshop-baseline` revisit guide.
