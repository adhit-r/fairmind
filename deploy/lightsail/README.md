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
- `backend.env`: the keys in `apps/backend/config/env.example` with real values. Required:
  `ENVIRONMENT=production`, `DATABASE_URL` (`fairmind-db`), `SECRET_KEY`, `JWT_SECRET`,
  `ALLOWED_ORIGINS=https://app.fairmind.xyz`. Leave `REDIS_URL` unset.
  Whenever `ASSURANCE_V2_ENABLED=true`, set `ASSURANCE_MIGRATION_SCHEMA=public`
  for this deployment. Migration preflight requires it to match the database
  role's current schema.
- Compose requires `frontend.env` even when there are no server-side frontend
  keys. Run `touch frontend.env` here to create an empty file if needed.
- The public demo ("Try the demo" on the sign-in page, read-only): `DEMO_USER_EMAIL=<demo account>` in
  `backend.env` (restart the backend) and `NEXT_PUBLIC_DEMO=true` as an Actions variable (built in, so
  it takes effect with the next deploy). The account must exist; leave both unset to keep it off.
- Assurance v2 screens: `NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED=true`, `NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED=true`
  and `NEXT_PUBLIC_ASSURANCE_V2_EVALUATOR_CATALOG_UI_ENABLED=true` as Actions variables; they
  take effect with the next deploy. They only show the screens; the matching
  `ASSURANCE_V2_*` flags in `backend.env` still decide what the API serves.

## 4. Deploy and update

### First installation or upgrade of the old timer

Use a maintenance window for this one-time transition. Older containers have no
admission lock. Pause submissions and new worker claims at their sources, wait for
active evaluations to finish, then keep the instance out of rotation for normal users
until the checks below finish. Allow the public login and health probes through. On
an existing host stop the timer and wait for any running deploy service to finish.
Preserve the existing `.deployed` marker. For a new host clone the repo into
`~/fairmind`, complete the configuration above and start with an empty database.
The host needs Python 3, curl, Git, Docker Compose and GHCR pull access.

Wait for **Deploy images** on the latest main revision to publish its release.
Bootstrap checks the tip of main only. If main advances, wait for its new release.
Candidate tags alone will not activate a release. The old timer looks for obsolete
`sha-` tags and therefore cannot install this change itself.

```bash
(
set -e
cd ~/fairmind
git pull --ff-only origin main
cd deploy/lightsail
./auto-deploy.sh --bootstrap
test -s .release.json
cat .deployed .release.json
sudo cp systemd/fairmind-deploy.service systemd/fairmind-deploy.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now fairmind-deploy.timer
)
```

Only enable the timer once bootstrap succeeds. If the worker API is enabled
and you stopped its supervisor, use a second terminal to resume polling
once the new worker listener starts. Bootstrap waits for that contact. The first worker
rollout on a new host can start with the worker flags off until the supervisor is ready.
Leave `.admission.lock` in place. Its inode is shared read-only with both APIs.

### Automated rollout

1. The image workflow builds two candidates for a push to main. It waits for the
   Tests and E2E Tests **push** runs on that exact revision and checks the built
   images against a disposable database. On success it publishes
   one metadata image, `fairmind-backend:release-<sha>`, containing both immutable
   image digests. A manual rerun on main also checks those runs.
2. The five-minute timer considers the newest 12 first-parent commits after
   `.deployed`, newest first. It accepts only matching manifests and fast-forward
   updates. An unpublished manifest means wait. A failed pull or malformed manifest
   stops the attempt. Inspect the journal if main moves but the marker stalls.
3. The timer holds an exclusive admission lock while checking PostgreSQL and swapping
   services. New behaviour jobs and worker claims take a shared lock until commit.
   During a drain, manual jobs and worker claims return 503. A queued Autopilot
   run records a skipped attempt and can run again on a future sweep.
   Existing work may still report progress. Active
   jobs or leases defer the release, and an unreadable query aborts it. Every
   stored `running` job counts. New behaviour jobs renew a five-minute database
   lease every 30 seconds. Recovery checks expired leases at startup and every
   minute. A job with no lease predates this protocol and requires operator
   reconciliation. Check executor logs and saved results first. A slow provider
   can leave progress unchanged while the lease is healthy.
4. `docker compose run --rm --no-deps -T migrate` uses the candidate backend
   before any serving container is replaced. A separate candidate process loads
   both listeners, checks routers and tests the application's database pool
   without running background jobs. Both steps must pass before retagging and
   a service-only Compose update. Do not run a plain stack-wide
   `docker compose up` for upgrades. Compose can remove the old backend before
   it checks the dependency. A schema upgrade can commit in stages, so require
   compatibility with the serving release or use a planned outage and tested recovery.
5. The script checks actual image payloads, four running services, the public login,
   `/api/proxy/health` including skipped routers, `/api/proxy/health/ready` and
   the loopback worker API. An enabled worker requires a successful claim poll or
   heartbeat within 90 seconds. Use `FAIRMIND_HEALTH_ORIGIN` for a different
   public origin in the deployment service environment. Only successful checks
   advance `.deployed` and `.release.json`. Those files describe the last
   accepted release. Compare against `docker compose ps` after any failed attempt.

### Failure and recovery

Monitor failed `fairmind-deploy.service` units, `.failed`, and the age of pending
releases. Read `journalctl -u fairmind-deploy -n 100` for migration and readiness
output. A failed or interrupted migration or switch leaves `.failed` and suppresses
further switches to that revision. A newer approved release can fix forward. If a
transient failure is resolved, inspect the running stack and schema, archive
`.failed` outside the checkout, then `sudo systemctl start fairmind-deploy`.
If bootstrap has never succeeded, repeat the maintenance-window bootstrap
instead. A fresh installation has no accepted revision for the timer to use.

- Missing objects or controls require correcting the upgrade or reference loader.
  A missing migration ledger tail is applied automatically. Investigate gaps
  against the approved migration history before applying any operator SQL.
- For a failed switch, stop the timer, pause submissions and claims, and compare
  `.previous.json`, `.release.json`, `.failed` and the actual container images.
  `fairmind-backend:previous` and `fairmind-frontend:previous` preserve the last
  accepted images across a switch. A failed preflight needs no image rollback.
- Prefer an approved corrective commit. Emergency rollback needs a compatible
  schema, the prior configuration and both recorded images. Confirm compatibility
  against an isolated restore first. Use the previous revision's Compose definition
  and matching environment in a separate checkout with the same Compose project
  name, volume names, tunnel files and lock inode. Retag the recorded image IDs
  to the two local app names and switch only the four services with
  `docker compose up -d --no-deps --no-build backend frontend worker-api cloudflared`.
  Do not apply old migrations to a newer database. If compatibility fails, restore
  into a separate instance and validate there before redirecting traffic.
- Repeat login, proxy, worker and data checks and record any manual recovery.
  Keep the timer paused until the running images, checkout and accepted receipts
  agree again. Verify a corrected release on staging before resuming the timer.

## Database (Postgres on its own instance)

Postgres 18 runs in Docker on `fairmind-db`, a second Lightsail instance (micro: 1 GB, 40 GB,
$7/mo, us-east-1a, private IP `172.26.4.206`). It replaces Neon. Neon Auth, the Data API and
Authentik are off in production, so nothing else depends on Neon.

- Reachable only from `fairmind-app`: the Lightsail firewall allows 5432 from `172.26.1.149/32`
  and nothing else, and Postgres binds the private IP. SSH is limited to the admin address ranges.
- Copy `db/docker-compose.yml`, `db/backup.sh` and `db/systemd/` to `~/db` on
  that host and create `postgres.env` with `POSTGRES_USER=fairmind`,
  `POSTGRES_DB=fairmind` and a unique `POSTGRES_PASSWORD`. Set mode 600 on
  configuration files and use shell-compatible quoted values. Update the private
  bind IP before starting Compose on a new instance. The app host uses the
  private database URL in `backend.env`.

### Operations and alerts

Copy [operations.sql](operations.sql) from the accepted release to
`~/db/operations.sql` on **fairmind-db** after migrations. Run this check
there as the Compose operator. It returns one aggregate JSON record.

```bash
cd ~/db
docker compose exec -T \
  -e 'PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=1000' \
  postgres sh -ec 'exec psql -X -qAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < operations.sql
```

Have the host monitoring agent run the check every minute and export the JSON
fields to an external monitor. Alert the on-call operator on command errors,
missing samples or a stale `observed_at`. Test delivery of a sample alert.

- If `ready_suites` and `oldest_ready_seconds` grow while `last_claim` stays
  fixed, check the supervisor and the worker's loopback readiness. An idle
  queue can have an old last claim. Persistent `expired_attempts` warrant
  checking the recovery sweep. `active_jobs` and `active_attempts` defer rollout.
- Alert on persistent `overdue_reports` or `pending_deliveries` across multiple
  one-minute compliance sweeps. Compare `oldest_report_lag_seconds` and
  `oldest_delivery_seconds` to distinguish scheduling and delivery delays.
  A null age can mean an empty queue or a due report with no scheduled time.
- Compare each enabled `last_sweep_success` entry against its configured
  interval plus a polling and execution allowance. Check missing entries
  after startup. Monitor `database_connections` against `server_max_connections`,
  allowing for other databases and reserved connections.
- Collect proxy response times and error rates, host memory pressure, swap I/O,
  application pool checkout latency and deployment lag separately. The query
  measures server connections and queue state. Record the supervisor checkout
  and runner digest alongside each release receipt when either changes.

### Compare a restored database with a fresh installation

Run `python scripts/setup_db.py verify` under the release configuration on both
isolated databases. Keep the results and this read-only inventory with the drill
record. A matching table count alone cannot establish schema parity.

```sql
SELECT tablename
FROM pg_catalog.pg_tables
WHERE schemaname = current_schema()
ORDER BY tablename;
```

Account for these historical differences before escalating unexpected changes.

| Tables | Handling |
|---|---|
| `analytics_snapshots`, `governance_incident_history`, `governance_incidents` | Only referenced by the optional 014 cleanup in the current backend. Preserve them through upgrades until data retention is reviewed. |
| `fairmind_reconciliation_quarantine_010r` | The 010 to 011 reconciliation can retain unmatched evidence here. Preserve and review it with the data owner. |
| `live_notes` | No current in-repository owner identified. Keep it in the backup and confirm external consumers before any change. |
| `india_compliance_metrics`, `india_compliance_alerts` | The fresh chain includes 005 and 006. Existing installations skip the fresh chain. Verify these tables before enabling the corresponding features. Test any backfill on a restore first. |

Keep cleanup and backfill decisions separate from automated releases. A new
unexplained difference, missing required column or failed catalog check warrants
investigation before switching traffic.

### Nightly backup on the database host

1. Configure an independent, encrypted off-host destination with retention and
   versioning. Install rclone for the `ubuntu` account, with upload and readback
   access. Set `BACKUP_REMOTE=r2:fairmind-backups/production` or the equivalent
   named remote in `~/db/.env`. Verify that this alias actually reaches independent
   storage. A local alias provides no protection against losing the instance.
2. Install the updated script and service even on hosts with an existing timer.
   Each invocation writes a custom dump, retains seven local copies, uploads it,
   reads it back, checks SHA-256, then publishes the `.dump.sha256` completion
   marker. A missing remote fails the service even if the local dump succeeded.

   ```bash
   cd ~/db
   chmod 700 backup.sh
   sudo cp systemd/fairmind-backup.{service,timer} /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl start fairmind-backup.service
   sudo journalctl -u fairmind-backup.service -n 30
   sudo systemctl enable --now fairmind-backup.timer
   ```

3. Record the remote object name, size and checksum. Monitor failed units,
   insufficient disk space and absence of a newly verified remote object within
   30 hours. The timer runs at 03:00 UTC. Schedule and confirm weekly Lightsail
   snapshots of **fairmind-db** separately from app snapshots.

### Recovery drill on an isolated host

Use a separate trusted host with Docker, Python 3, rclone read-only access to
the backup destination and GHCR pull access. Copy `db/backup.sh` and
`db/systemd/` into `~/restore-drill` there. Do not copy production
`postgres.env` or connect this host to the running application. Set these two
values in `~/restore-drill/.env` (mode 600). Replace the digest with
`digests.backend` from the accepted `.release.json` and update it after releases.

```dotenv
BACKUP_REMOTE=r2:fairmind-backups/production
VERIFY_BACKEND_IMAGE=ghcr.io/adhit-r/fairmind-backend@sha256:<64 hex digits>
```

```bash
cd ~/restore-drill
chmod 700 backup.sh
sudo cp systemd/fairmind-restore-drill.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start fairmind-restore-drill.service
sudo journalctl -u fairmind-restore-drill.service -n 50
sudo systemctl enable --now fairmind-restore-drill.timer
```

The weekly Sunday 05:00 UTC drill runs `./backup.sh verify`. It fetches the
latest complete remote copy, checks its age (default maximum 30 hours) and
checksum, then restores it to a fresh network-isolated PostgreSQL 18 container.
The verifier preserves schema ownership and grants, checks the catalog,
reference data and every organization's ledger using application code, and
logs system, evidence and ledger totals plus elapsed time. It removes the
temporary server and volume afterwards. Alert on errors and missed runs from
outside both hosts. Confirm a named operator receives a test failure.

For a real recovery, provision a new instance with the same owner roles and
PostgreSQL major version. Validate the chosen remote dump against its recorded
checksum, restore it with `pg_restore --exit-on-error` into an empty database,
and retain ownership and ACLs. Run the matching backend's
`python scripts/setup_db.py verify`, ledger and file checks before switching the
private database URL. Preserve the original database for investigation.

## Application files

The volume backup and drill run independently of the database jobs. On the
app host and a separate recovery host, install Python 3.11+ and configure
rclone for `ubuntu`. Create `~/volume-backup.env` (mode 600) with
`VOLUME_BACKUP_REMOTE=r2:fairmind-backups/app-volumes` or an equivalent
independent, encrypted destination with versioning and retention. Give the
app host upload and readback access and the recovery host read-only access.
Allow temporary disk space for one full uncompressed archive on the app
host and twice that on the recovery host. Use `TMPDIR` in the environment
file to place the staging area on a separate disk if needed.

On **fairmind-app**, run the first backup, confirm its checksum and enable
the nightly 03:15 UTC timer.

```bash
cd ~/fairmind/deploy/lightsail
sudo cp systemd/fairmind-volume-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start fairmind-volume-backup.service
sudo journalctl -u fairmind-volume-backup.service -n 30
sudo systemctl enable --now fairmind-volume-backup.timer
```

`volume_backup.py snapshot` checks the running backend's named mounts and
archives `uploads`, `datasets` and `models` from a separate container with
read-only access and no network. It uploads a timestamped tar, reads the
remote copy back and publishes a SHA-256 completion marker only on success.
Links and special files are rejected. A failed capture during active writes
needs a retry in a quiet period.

On the **recovery host**, copy `volume_backup.py` and
`systemd/fairmind-volume-drill.{service,timer}` to `~/restore-drill/`, keeping
the `systemd` subdirectory. The file drill needs no Docker or database access.

```bash
cd ~/restore-drill
sudo cp systemd/fairmind-volume-drill.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start fairmind-volume-drill.service
sudo journalctl -u fairmind-volume-drill.service -n 30
sudo systemctl enable --now fairmind-volume-drill.timer
```

The Sunday 06:00 UTC drill checks the newest complete remote archive's age
(default 30 hours maximum) and checksum. It restores the three directories
in temporary storage, hashes every restored file against the archive, logs
counts and elapsed time, then removes the temporary copy. Monitor failed or
missed runs, stale objects and unexpected changes in file counts.

These archives and database dumps capture different times. For a coordinated
recovery point pause writes across both backups. Back up any external artifact
bucket independently. During recovery use fresh volumes, restore the verified
archive with the backend's file ownership, and compare the database totals
against the source at backup time. Resolve sample artifacts, verify an offline
evidence pack and read a record through a disposable app. Record recovery point
age and end-to-end recovery time including file recovery and routing.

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
`ASSURANCE_V2_ENABLED=true`, `ASSURANCE_MIGRATION_SCHEMA=public`,
`EVALUATION_WORKER_API_ENABLED=true`, and
`EVALUATION_WORKER_RECOVERY_ENABLED=true` for the 30 s expired-lease sweep (one
sweep runs at a time across processes, under a database advisory lock). Worker
database sessions use a 5 s connect timeout and per-transaction
`statement_timeout` (10 s) and `lock_timeout` (3 s); tune them with
`EVALUATION_WORKER_DB_*`. A database timeout or deployment drain answers
`503 {"code":"retry"}`. A permanent rejection answers `409 {"code":"stop"}`.

The input broker serves a running lease the verified bytes of an input its job
envelope names, only once that upload is admitted (`available`). It reads them
from the artifact bucket with the same `EVALUATION_ARTIFACT_S3_*` and
`EVALUATION_ARTIFACT_AWS_*` settings as the upload route, so workers never hold
bucket credentials or a URL. With those unset every input read answers `stop`;
an unreachable bucket answers `retry`.

The supervisor on this host uses `http://127.0.0.1:8100` and needs no tunnel
route. For a remote worker, first obtain owner approval and configure a
Cloudflare Access service-token policy for a dedicated `worker.fairmind.xyz`
hostname. Keep it separate from `app.fairmind.xyz`. Submit the following
change to `deploy/lightsail/tunnel.yml` through normal code review, above
the final `http_status:404` rule. Editing tracked files on the host would
stop the timer's clean-checkout check.

```yaml
  - hostname: worker.fairmind.xyz
    service: http://worker-api:8100
```

Once the timer has accepted that revision, run
`docker compose up -d --no-deps --no-build --force-recreate cloudflared`
on the app host to reload the bind-mounted file. Confirm the app tunnel
recovers and the Access policy is active before publishing DNS with
`cloudflared tunnel route dns fairmind worker.fairmind.xyz` on your machine.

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
