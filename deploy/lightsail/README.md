# FairMind on Lightsail + Cloudflare Tunnel

One Lightsail instance (us-east-1; 2 GB, $12/mo) runs the app. Postgres runs on a second, micro instance (`fairmind-db`, see Database below).
The app instance takes no inbound web traffic: cloudflared dials out to Cloudflare.
The marketing website is not here: Netlify builds `apps/website` from `main` and serves it at fairmind.xyz.

```
app.fairmind.xyz -> tunnel -> frontend:3000 -> /api/proxy/* -> backend:8000 -> fairmind-db:5432 (private network)
```

## 1. Instance

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/fairmind-lightsail
aws lightsail import-key-pair --region us-east-1 --key-pair-name fairmind --public-key-base64 "$(cat ~/.ssh/fairmind-lightsail.pub)"
aws lightsail create-instances --region us-east-1 --instance-names fairmind-app \
  --availability-zone us-east-1a --blueprint-id ubuntu_24_04 --bundle-id small_3_0 --key-pair-name fairmind
aws lightsail allocate-static-ip --region us-east-1 --static-ip-name fairmind-app-ip
aws lightsail attach-static-ip --region us-east-1 --static-ip-name fairmind-app-ip --instance-name fairmind-app
aws lightsail enable-add-on --region us-east-1 --resource-name fairmind-app \
  --add-on-request addOnType=AutoSnapshot,autoSnapshotAddOnRequest={snapshotTimeOfDay=21:00}
```

Firewall: SSH from your IP only, nothing else.

```bash
aws lightsail put-instance-public-ports --region us-east-1 --instance-name fairmind-app --port-infos \
  "fromPort=22,toPort=22,protocol=tcp,cidrs=[$(curl -s https://checkip.amazonaws.com)/32]"
```

On the instance (2 GB RAM: swap keeps image builds and TensorFlow spikes from OOM-killing):

```bash
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker ubuntu
```

## 2. Tunnel (on your machine, after `cloudflared tunnel login`)

```bash
cloudflared tunnel create fairmind
cloudflared tunnel route dns fairmind app.fairmind.xyz   # fairmind.xyz is on Cloudflare DNS, see deploy/dns/fairmind.xyz.md
scp ~/.cloudflared/<tunnel-id>.json ubuntu@<static-ip>:fairmind/deploy/lightsail/tunnel.json
```

On the instance: `chmod 644 tunnel.json` (cloudflared runs as a non-root user in its container).

## 3. Config (on the instance, in `deploy/lightsail/`; all gitignored)

- `.env`: `TUNNEL_ID=<tunnel-id>`, `PUBLIC_APP_URL=https://app.fairmind.xyz` (the website's Sign in target), plus build-time `NEXT_PUBLIC_*` values if you build here by hand. Automatic deploys build the frontend in CI,
  which reads them from the repository's Actions variables (Settings, Secrets and variables, Actions, Variables).
- `backend.env`: the keys in `apps/backend/.env.example` with real values. Required:
  `ENVIRONMENT=production`, `DATABASE_URL` (`fairmind-db`), `SECRET_KEY`, `JWT_SECRET`,
  `ALLOWED_ORIGINS=https://app.fairmind.xyz`. Leave `REDIS_URL` unset.
- `frontend.env`: server-side frontend keys (`DATABASE_URL`, `NEON_REALTIME_SECRET`, `NEON_REALTIME_URL`).
- The public demo ("Try the demo" on the sign-in page, read-only): `DEMO_USER_EMAIL=<demo account>` in
  `backend.env` (restart the backend) and `NEXT_PUBLIC_DEMO=true` as an Actions variable (built in, so
  it takes effect with the next deploy). The account must exist; leave both unset to keep it off.
- Assurance v2 screens: `NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED=true`, `NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED=true`
  and `NEXT_PUBLIC_ASSURANCE_V2_EVALUATOR_CATALOG_UI_ENABLED=true` as Actions variables; they
  take effect with the next deploy. They only show the screens; the matching
  `ASSURANCE_V2_*` flags in `backend.env` still decide what the API serves.

## 4. Deploy / update

```bash
git clone https://github.com/adhit-r/fairmind.git && cd fairmind/deploy/lightsail
docker compose up -d --build
docker compose logs -f backend
```

Update: `git pull && docker compose up -d --build`, or let the instance do it (below).

### Automatic deploys

A timer on the instance checks `main` every 5 minutes and, when it has moved since the last good
deploy, pulls that commit's images from ghcr.io, fast-forwards and runs `docker compose up -d --no-build`.
The images are built by the "Deploy images" workflow on every push to `main`, tagged `sha-<commit>`;
until both are published the timer waits (the journal says so). Building on the instance itself takes
over 20 minutes on 2 GB of RAM and starves the running app, so it no longer does. A deploy counts only once the backend
answers its health check and the backend, frontend and tunnel are all running (within 3 minutes). It pulls rather than being pushed to,
so the instance still takes no inbound traffic and GitHub holds no key to it. A failed
migration leaves the running containers alone and is tried again on the next run. Install once:

```bash
cd ~/fairmind/deploy/lightsail
git rev-parse HEAD > .deployed   # what is running now, so the first run does not rebuild it
sudo cp systemd/fairmind-deploy.service systemd/fairmind-deploy.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now fairmind-deploy.timer
```

- What happened: `journalctl -u fairmind-deploy -n 50`
- Which commit is live: `cat ~/fairmind/deploy/lightsail/.deployed`
- Deploy now: `sudo systemctl start fairmind-deploy`
- Pause: `sudo systemctl stop fairmind-deploy.timer` (start it again to resume)
- Roll back: `docker pull ghcr.io/adhit-r/fairmind-backend:sha-<commit>` (and `fairmind-frontend`), `docker tag` each
  to `fairmind-backend` / `fairmind-frontend`, pause the timer, then `docker compose up -d --no-build`

Local edits on the instance stop the fast-forward; the journal says so. Keep changes in git.

Every `up` first runs the `migrate` service (`scripts/setup_db.py`: schema upgrade,
reference data, then verify). The backend starts only if it succeeds; otherwise the
running backend stays up. Read why with `docker compose logs migrate`, or check without
changing anything: `docker compose run --rm migrate python scripts/setup_db.py verify`.
The app itself no longer creates tables outside development.

Before the first deploy with this step, run the verify once from your machine against
production: `DATABASE_URL=<production url> uv run python scripts/setup_db.py verify` in
`apps/backend`. When `migrate` fails, its log names each problem:

- `missing table` / `missing column`: rerun `docker compose up -d`; setup adds what is missing.
- `controls not loaded`: the reference data step failed; the log above it says why.
- `migration ledger`: the database is behind the operator chain. Setup applies the
  missing `migrations/upgrade_paths/` wrappers itself when they are the tail of the
  chain (each is one transaction); it stops with "upgrade by hand" when there is a gap.
  Then apply the listed files in order with `psql -v ON_ERROR_STOP=1 -f <file>` and rerun.

There is no flag to skip the step: a backend on a schema that failed verify is the
failure this step exists to prevent. The previous backend keeps serving meanwhile.

## Database (Postgres on its own instance)

Postgres 18 runs in Docker on `fairmind-db`, a second Lightsail instance (micro: 1 GB, 40 GB,
$7/mo, us-east-1a, private IP `172.26.4.206`). It replaces Neon. Neon Auth, the Data API and
Authentik are off in production, and live notes are not served, so nothing else depends on Neon.
The frontend's `DATABASE_URL`/`NEON_REALTIME_*` are unused.

- Reachable only from `fairmind-app`: the Lightsail firewall allows 5432 from `172.26.1.149/32`
  and nothing else, and Postgres binds the private IP. SSH is limited to the admin address ranges.
- Files live in `~/db` on that instance: `docker-compose.yml`, `backup.sh` (copy them from
  `deploy/lightsail/db/`), and `postgres.env` (`POSTGRES_USER`, `POSTGRES_DB`,
  `POSTGRES_PASSWORD`; never committed). Builds run on `fairmind-app`, so a build spike cannot
  starve the database.
- You own backups and upgrades. The nightly dump is the only copy off the Postgres volume: set
  `BACKUP_REMOTE` (an rclone remote, e.g. `r2:fairmind-backups`) in `~/db/.env` before cutover and
  take a Lightsail snapshot of `fairmind-db` weekly.

### Cutover (from Neon)

Neon must be under its plan quota: a project over quota refuses every connection, dump included.

1. Dump Neon on `fairmind-app` with the **unpooled** URL (`DATABASE_URL_UNPOOLED` in `frontend.env`):
   `docker run --rm -v ~:/out postgres:18-alpine pg_dump "$URL" -Fc --no-owner --no-acl -f /out/neon.dump`
2. `docker compose stop backend frontend`. Restore into `fairmind-db` over the private network, with
   the password from `~/db/postgres.env` on that instance:
   `docker run --rm -v ~:/out -e PGPASSWORD="$PW" postgres:18-alpine pg_restore -h 172.26.4.206 -U fairmind -d fairmind --no-owner --no-acl /out/neon.dump`
   Compare row counts of the big tables with Neon before going on.
3. In `backend.env` set `DATABASE_URL=postgresql://fairmind:<password>@172.26.4.206:5432/fairmind?sslmode=disable`
   (keep the Neon URL in a comment until the check below passes), then `docker compose up -d`
   (runs `migrate`, which verifies the schema) and open the app.
4. On `fairmind-db`, install the nightly dump and run one dump and one restore check:
   ```bash
   sudo cp ~/db/systemd/fairmind-backup.service ~/db/systemd/fairmind-backup.timer /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now fairmind-backup.timer
   cd ~/db && ./backup.sh && ./backup.sh verify
   ```
5. Delete `neon.dump` from both instances. After a week of clean backups, delete the Neon project
   (or leave it idle on the free plan).

Restore after loss: recreate `postgres.env` in `~/db`, `docker compose up -d`, then `pg_restore`
the newest dump into it. Upgrading Postgres across major versions needs a dump and restore.

## Cloudflare controls

Before the first customer signs in, apply the WAF, rate-limit, cache and Access rules in
[cloudflare.md](cloudflare.md).

## Evaluation worker API (internal :8100)

`worker-api` runs `api.worker_main:app` from the backend image on port 8100. The
worker routes (`/worker/v1/claim`, `/worker/v1/attempts/{id}/start|heartbeat|fail|complete`,
and the input broker `GET /worker/v1/attempts/{id}/inputs/{role}`)
exist only there, never on `backend:8000`, because the frontend proxy forwards any
path to `backend:8000`. The container is on the internal `worker` network shared
only with cloudflared, plus an `egress` network for its connection to the database instance. Its
only host port is `127.0.0.1:8100`, on loopback, for the supervisor on this host; the Lightsail
firewall opens only SSH, and loopback is not reachable from off the box anyway. Any local user can
connect to it, `fmsandbox` included, so every call still needs the worker service token.

Everything is off by default. To enable, set in `backend.env`:
`ASSURANCE_V2_ENABLED=true`, `EVALUATION_WORKER_API_ENABLED=true`, and
`EVALUATION_WORKER_RECOVERY_ENABLED=true` for the 30 s expired-lease sweep (one
sweep runs at a time across processes, under a database advisory lock). Worker
database sessions use a 5 s connect timeout and per-transaction
`statement_timeout` (10 s) and `lock_timeout` (3 s); tune them with
`EVALUATION_WORKER_DB_*`. A database timeout answers `503 {"code":"retry"}`; every
other rejection answers `409 {"code":"stop"}`.

The input broker serves a running lease the verified bytes of an input its job
envelope names, only once that upload is admitted (`available`). It reads them
from the artifact bucket with the same `EVALUATION_ARTIFACT_S3_*` and
`EVALUATION_ARTIFACT_AWS_*` settings as the upload route, so workers never hold
bucket credentials or a URL. With those unset every input read answers `stop`;
an unreachable bucket answers `retry`.

The supervisor on this host uses `http://127.0.0.1:8100` and needs no tunnel route. Only a worker
on another machine needs one. Route a dedicated worker hostname through the tunnel, never through
`app.fairmind.xyz`:

```bash
cloudflared tunnel route dns fairmind worker.fairmind.xyz
```

Then add this rule to `tunnel.yml` above the final `http_status:404` rule, put a
Cloudflare Access service-token policy on `worker.fairmind.xyz` (pending owner
decision; do not route the hostname without it), and `docker compose up -d`:

```yaml
  - hostname: worker.fairmind.xyz
    service: http://worker-api:8100
```

Register the worker identity first (operator only, database access; it prints the
identity id). Claims match its worker type against each suite's, so the supervisor's
identity is `fairmind_worker`:

```bash
docker compose run --rm --no-deps worker-api \
  python scripts/register_worker_identity.py --org-id <org-id> --subject <worker-subject> \
  --worker-type fairmind_worker --created-by <your user id>
```

Mint the worker host's service token on the instance (operator only; it needs
`JWT_SECRET` and database access, and refuses unless an active worker identity is
registered for that organization and subject). The token is printed to stdout only:

```bash
docker compose run --rm --no-deps worker-api \
  python scripts/mint_worker_token.py --org-id <org-id> --subject <worker-subject> --ttl-hours 168
```

The worker sends it as `Authorization: Bearer <token>` and the lease token only in
the `X-FairMind-Lease-Token` header. Re-mint before expiry; there is no rotation
service yet.

The worker that uses this token is the supervisor (`fairmind-supervisor.service`), which runs on
the host as `fmworker` beside the rootless sandbox daemon, not in this compose stack. Setup is step
12 of [docs/operations/rootless-docker-sandbox.md](../../docs/operations/rootless-docker-sandbox.md).

## Cloudflare free-plan limits

- 100 MB request body: larger dataset uploads fail at the edge.
- 100 s response timeout: longer analyses return 524; run them as background jobs.

## Maintenance page

During a deploy the containers restart for up to a minute. A Cloudflare Worker on
`app.fairmind.xyz/*` ([maintenance/](maintenance/)) passes every request through and, when the
app answers 502-530 or not at all, shows browsers a "FairMind is updating" page that reloads
itself once the app is back. Deploy it from `deploy/lightsail/maintenance` with `npx wrangler deploy`.
