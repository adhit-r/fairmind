# Rootless Docker sandbox on the Lightsail host

Runbook for P1 slice S4, owner decision 2026-11-08: evaluation sandboxes run under a second,
rootless Docker daemon on the same Lightsail box as the app (`deploy/lightsail`). All 12 steps were run on the
production host on 2026-12-15, and the first evaluation run went through the sandbox there on 2026-12-16. Do it by hand, in order, and check each step before going on.

The trade-off was accepted knowingly: a kernel exploit from inside a sandbox lands on the box that
holds the production database credentials. What this setup does guarantee is that the sandbox runs as
an unprivileged host user, cannot reach the network, cannot see the app's Docker daemon, and can
never take memory from the backend.

## What runs where

| Piece | Runs as | Can reach |
|---|---|---|
| App stack (backend, frontend, cloudflared) | rootful Docker, user `ubuntu` | unchanged |
| Rootless Docker daemon | host user `fmsandbox`, its own user namespace | its socket `/run/user/<uid>/docker.sock`, mode 0600, owned by `fmsandbox` |
| Launcher / supervisor (S5) | host user `fmworker`, never `fmsandbox` | the rootless socket (through one ACL entry, step 7) and the API |
| Sandbox containers | UID 65532 inside, a subordinate UID of `fmsandbox` outside | nothing: `--network=none`, no mounts |

The app's compose file never mounts the rootless socket, and neither `fmsandbox` nor `fmworker` is
in the `docker` group, so the sandbox daemon and the app daemon cannot reach each other.

The supervisor holds the service token, the lease credential and the IAM access key that may call
`kms:Sign`, so it must not share a host UID with the rootless daemon. Under rootless Docker,
container root and the daemon both map to host UID `fmsandbox`: a sandbox that escapes to container
root through a runc or containerd bug is `fmsandbox` on the host. If the supervisor ran as
`fmsandbox` too, that attacker could read its `/proc/<pid>/environ` and memory and sign forged
Passports. As `fmworker` it is a different UID, so `fmsandbox` cannot ptrace it, read its
environment or read its environment file. What such an attacker still has is the daemon, so it
could forge a container's stdout; the supervisor already treats that output as hostile.

## Memory budget

The box has 2 GB of RAM and 4 GB of swap (`deploy/lightsail/README.md`). The backend (TensorFlow)
relies on swap. The sandbox side gets a hard cap and no swap at all, so under pressure the kernel
kills a sandbox, never the backend:

| Item | Cap | Where it is set |
|---|---|---|
| Everything `fmsandbox` runs (rootless dockerd, containerd, rootlesskit, sandboxes) | 900 MiB RAM, 0 swap, 512 tasks, 1 CPU | `user-<uid>.slice`, step 6 |
| One sandbox container | 512 MiB RAM, memory-swap equal to memory (no swap), 64 pids, 1 CPU, 300 s wall clock | `SANDBOX_MAX_*` settings; the launcher refuses budgets above them |
| Concurrency | one sandbox at a time | the supervisor (S5) runs attempts one by one |
| Backend and the rest of the app | about 1.1 GiB RAM plus all 4 GB of swap | unchanged |

Every sandbox also runs with `--oom-score-adj=1000`, so if the whole host ever runs out of memory
the kernel's first choice is the sandbox. Do not raise `SANDBOX_MAX_MEMORY_MIB` above about
`900 - 250` MiB without raising the slice cap, and do not raise the slice cap without moving to a
bigger bundle.

## Setup

Run as `ubuntu` with sudo unless a step says otherwise. Ubuntu 24.04, Docker installed by
get.docker.com (which includes `docker-ce-rootless-extras`).

1. Packages and the user:

   ```bash
   sudo apt-get install -y uidmap dbus-user-session systemd-container acl
   sudo useradd --create-home --shell /bin/bash fmsandbox
   # The supervisor; no subuid range needed. Pin the UID: a plain --system user gets 999, the UID
   # the backend containers run as, so their processes would show up on the host as fmworker.
   sudo groupadd --system --gid 950 fmworker
   sudo useradd --system --uid 950 --gid 950 --create-home --shell /usr/sbin/nologin fmworker
   ps -eo uid= | sort -un   # 950 must not be in this list
   grep fmsandbox /etc/subuid /etc/subgid   # both must list a range of 65536 or more
   ```

2. Ubuntu 24.04 blocks unprivileged user namespaces through AppArmor. Allow them for rootlesskit
   only, not system-wide:

   ```bash
   sudo tee /etc/apparmor.d/usr.bin.rootlesskit >/dev/null <<'EOF'
   abi <abi/4.0>,
   include <tunables/global>

   /usr/bin/rootlesskit flags=(unconfined) {
     userns,
     include if exists <local/usr.bin.rootlesskit>
   }
   EOF
   sudo systemctl restart apparmor
   ```

3. Delegate the cgroup v2 controllers to user sessions, without which Docker silently ignores
   `--memory`, `--pids-limit` and `--cpus` (the launcher's `check_host` refuses to start then):

   ```bash
   sudo mkdir -p /etc/systemd/system/user@.service.d
   printf '[Service]\nDelegate=cpu cpuset io memory pids\n' | sudo tee /etc/systemd/system/user@.service.d/delegate.conf
   sudo systemctl daemon-reload
   ```

4. Keep the user's services running without a login:

   ```bash
   sudo loginctl enable-linger fmsandbox
   ```

5. Install the rootless daemon as `fmsandbox`:

   ```bash
   sudo machinectl shell fmsandbox@ /bin/bash -lc 'dockerd-rootless-setuptool.sh install && systemctl --user enable --now docker'
   ```

6. Cap the user's whole slice (step "Memory budget"):

   ```bash
   UID_SBX=$(id -u fmsandbox)
   sudo systemctl set-property user-$UID_SBX.slice MemoryMax=900M MemorySwapMax=0 TasksMax=512 CPUQuota=100%
   ```

7. Let `fmworker` reach the rootless socket and nothing else of `fmsandbox`'s. One ACL entry on the
   runtime directory (search only) and one on the socket, set again every time the daemon starts,
   because `/run/user/<uid>` is a tmpfs and the socket is recreated:

   ```bash
   sudo -u fmsandbox mkdir -p ~fmsandbox/.config/systemd/user/docker.service.d
   sudo -u fmsandbox tee ~fmsandbox/.config/systemd/user/docker.service.d/fmworker-socket.conf >/dev/null <<'EOF'
   [Service]
   ExecStartPost=/usr/bin/timeout 30 /bin/sh -c "until [ -S %t/docker.sock ]; do sleep 0.2; done"
   ExecStartPost=/usr/bin/setfacl -m u:fmworker:x %t
   ExecStartPost=/usr/bin/setfacl -m u:fmworker:rw %t/docker.sock
   EOF
   sudo machinectl shell fmsandbox@ /bin/bash -lc 'systemctl --user daemon-reload && systemctl --user restart docker'
   ```

   `fmsandbox` owns this drop-in and could remove the ACL, but that only stops sandboxes; it gives
   it nothing of `fmworker`'s.

8. Check the daemon. All of these must hold:

   ```bash
   sudo machinectl shell fmsandbox@ /bin/bash -lc \
     'DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock docker info --format "{{.SecurityOptions}} {{.CgroupVersion}} {{.MemoryLimit}} {{.SwapLimit}} {{.PidsLimit}} {{.CPUCfsQuota}}"'
   # expect: [... name=seccomp,profile=builtin name=rootless name=cgroupns] 2 true true true true
   cat /sys/fs/cgroup/user.slice/user-$UID_SBX.slice/user@$UID_SBX.service/cgroup.controllers
   # expect at least: cpu io memory pids
   ls -l /run/user/$UID_SBX/docker.sock   # owner fmsandbox, no access for other
   getfacl -p /run/user/$UID_SBX/docker.sock   # user:fmworker:rw- is the only named entry, other::---
   sudo -u fmworker env DOCKER_HOST=unix:///run/user/$UID_SBX/docker.sock docker info --format '{{.SecurityOptions}}'
   # expect the same options as above, from fmworker
   ```

9. Install the seccomp profile root-owned so the sandbox user cannot change it:

   ```bash
   sudo install -D -o root -g root -m 0644 apps/eval-runner/seccomp/sandbox.json /etc/fairmind/sandbox-seccomp.json
   ```

10. Pull the runner image by digest (the launcher runs with `--pull=never` and only accepts
    allowlisted digests). The `Eval runner image` workflow (`.github/workflows/eval-runner-image.yml`)
    pushes it on every published release, or run it by hand from the Actions tab; its job summary
    prints the digest. The same digest goes in `SANDBOX_RUNNER_DIGESTS` (step 11) and in the suite
    version's `runnerImageDigest`. A new ghcr package starts private: make
    `fairmind-eval-runner` public once in its package settings, or `docker login ghcr.io` as
    `fmsandbox` with a read-only token.

   ```bash
   sudo machinectl shell fmsandbox@ /bin/bash -lc \
     'DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock docker pull ghcr.io/adhit-r/fairmind-eval-runner@sha256:<digest>'
   ```

11. Launcher settings go in `/etc/fairmind/worker.env`, owned by root with mode 0600. systemd reads
    it for the supervisor's unit (`User=fmworker`, `EnvironmentFile=/etc/fairmind/worker.env`; the
    unit is `deploy/lightsail/fairmind-supervisor.service`, step 12), so the service token and the KMS IAM key that S5 adds there stay out of
    `fmsandbox`'s reach. Never put any of it in the app's `.env`.

    ```bash
    SANDBOX_LAUNCHER_ENABLED=true
    SANDBOX_DOCKER_CLI=/usr/bin/docker
    SANDBOX_DOCKER_HOST=unix:///run/user/<fmsandbox uid>/docker.sock
    SANDBOX_REQUIRE_ROOTLESS=true
    SANDBOX_RUNNER_REPOSITORY=ghcr.io/adhit-r/fairmind-eval-runner
    SANDBOX_RUNNER_DIGESTS=sha256:<digest>
    SANDBOX_SECCOMP_PROFILE=/etc/fairmind/sandbox-seccomp.json
    SANDBOX_MAX_MEMORY_MIB=512
    SANDBOX_MAX_PROCESSES=64
    SANDBOX_MAX_DURATION_SECONDS=300
    SANDBOX_MAX_DISK_MIB=64
    ```

    Check: `sudo -u fmsandbox cat /etc/fairmind/worker.env` must fail with permission denied.

    On start the launcher checks the daemon (rootless, cgroup v2, seccomp, limits enforced) and
    removes every container labelled `io.fairmind.sandbox=1`; `run()` refuses until that start has
    succeeded. Before every run it removes labelled containers again (sandboxes run one at a time),
    and it refuses to launch while one survives, so a failed cleanup cannot leak memory into the
    next run.

12. The supervisor (P1 S5). It claims one attempt at a time from the worker API, fetches the
    attempt's inputs through the input broker, runs the suite's runner image in the sandbox, and
    signs an Evidence Passport with an AWS KMS Ed25519 key before completing the attempt. A timeout,
    OOM, crash, invalid runner output, refused budget or unreachable dependency becomes one of the
    queue's fixed failure codes instead. Only suites whose adapter it knows run
    (`ADAPTERS` in `src/application/evaluation_worker_adapters.py`; today `ev-tst-01` 1.0.0 for EV-TST-01).

    a. Signing key: in KMS create an asymmetric key, usage `SIGN_VERIFY`, key spec
       `ECC_NIST_EDWARDS25519`. Give a dedicated IAM user only `kms:Sign` and `kms:GetPublicKey` on
       that key ARN. Its access key goes in `worker.env`, nowhere else.

    b. Code: a root-owned checkout that `fmworker` can read but not change. uv is not on the host
       (the backend image does not ship it either); install a release binary after checking its
       checksum:

       ```bash
       V=<uv version>; F=uv-x86_64-unknown-linux-gnu.tar.gz
       curl -fsSLO https://github.com/astral-sh/uv/releases/download/$V/$F
       curl -fsSLO https://github.com/astral-sh/uv/releases/download/$V/$F.sha256
       sha256sum -c $F.sha256 && tar xzf $F
       sudo install -o root -g root -m 0755 uv-x86_64-unknown-linux-gnu/uv /usr/local/bin/
       sudo git clone https://github.com/adhit-r/fairmind /opt/fairmind
       cd /opt/fairmind/apps/backend && sudo uv sync --frozen --no-dev
       ```

    c. Add to `/etc/fairmind/worker.env` (still root, 0600):

       ```bash
       FAIRMIND_WORKER_API_URL=http://127.0.0.1:8100   # worker-api's loopback port on this host
       FAIRMIND_WORKER_SERVICE_TOKEN=<from scripts/mint_worker_token.py>
       FAIRMIND_WORKER_KMS_KEY_ID=<key ARN from a>
       FAIRMIND_WORKER_ISSUER_ID=<issuer key from d>
       FAIRMIND_WORKER_KEY_ID=<key id from d>
       FAIRMIND_WORKER_EVALUATOR_ID=<evaluator id from d>
       AWS_DEFAULT_REGION=us-east-1
       AWS_ACCESS_KEY_ID=<the IAM user from a>
       AWS_SECRET_ACCESS_KEY=<its secret>
       ```

    d. Trust: print the key's public JWK, then register it in the app as an admin. Create an
       issuer of type `fairmind_worker` (`POST /api/v1/ai-governance/organizations/{org}/evaluation-v2/trust/issuers`),
       add the key with that JWK (`.../trust/issuers/{issuer}/keys`), and register the evaluator for
       the adapter tuple and key (`/api/v1/ai-governance/organizations/{org}/evaluation-v2/evaluator-catalog/registrations`);
       an owner approves it.

       ```bash
       sudo sh -c 'set -a; . /etc/fairmind/worker.env; cd /opt/fairmind/apps/backend && \
         .venv/bin/python scripts/run_worker_supervisor.py --print-public-jwk'
       ```

    e. Install and start the unit, then watch it claim:

       ```bash
       sudo install -o root -g root -m 0644 /opt/fairmind/deploy/lightsail/fairmind-supervisor.service /etc/systemd/system/
       sudo systemctl daemon-reload && sudo systemctl enable --now fairmind-supervisor
       journalctl -u fairmind-supervisor -f
       ```

    Upgrades: `cd /opt/fairmind && sudo git pull && cd apps/backend && sudo uv sync --frozen --no-dev
    && sudo systemctl restart fairmind-supervisor`. Auto-deploy does not touch this checkout.

    The supervisor checks the sandbox daemon before every claim and claims nothing while it fails,
    because a claimed attempt that then fails or expires is terminal. It validates the Passport
    against the admission rules before KMS signs it, and passes on only the adapter's allowlisted
    metric names. If the lease is lost mid-run the sandbox still runs to its own wall clock.

    Each Passport's signed `passportId` is the attempt id, and completion refuses a Passport signed
    for any other attempt (`docs/architecture/evidence-passport-v2-signing.md`).

## Kill switches and removal

- Stop all sandboxes now: `sudo systemctl stop user@$(id -u fmsandbox).service`.
- Stop new ones: `sudo systemctl stop fairmind-supervisor`. The attempt in hand finishes first (up
  to about 6 minutes); a hard kill leaves it to expire, and an expired running attempt is terminal, or set `SANDBOX_LAUNCHER_ENABLED=false` so the supervisor refuses to start
  (systemd retries it every 30 s).
- Remove: as `fmsandbox`, `systemctl --user disable --now docker && dockerd-rootless-setuptool.sh uninstall`,
  then `sudo loginctl disable-linger fmsandbox`, `sudo systemctl revert user-$(id -u fmsandbox).slice`,
  and delete `/etc/apparmor.d/usr.bin.rootlesskit` and `/etc/systemd/system/user@.service.d/delegate.conf`.
  Then `sudo systemctl disable --now fairmind-supervisor`, delete
  `/etc/systemd/system/fairmind-supervisor.service` and `/opt/fairmind`, schedule the KMS key's
  deletion, `sudo userdel --remove fmworker` and delete `/etc/fairmind/worker.env`.

## What CI proves and what it does not

The `sandbox` job in `.github/workflows/tests.yml` runs `apps/backend/tests/test_sandbox_docker.py`
against the runner image on the GitHub runner's default (rootful) Docker daemon with the same
launcher argv: EROFS on the root filesystem, noexec `/tmp`, only `lo`, UID 65532 with every
capability set empty, no-new-privileges and seccomp on, memfd_create denied, the pids, memory, CPU
and wall-clock kills, and zero orphans. Rootless mode is not exercised there: ubuntu-24.04 runners
need step 2's AppArmor change and a lingering user session to start a rootless daemon. The
launcher's refusals (not rootless, cgroup v1, no seccomp, a limit not enforced), the reaper, and
the outcome and cleanup mapping of `run()` are covered without Docker in the main backend job, by
`tests/test_sandbox_launcher.py` against a fake docker CLI. Run the
same test on the host after step 12b to cover it, as `fmworker`. The test harness needs a
disposable PostgreSQL and the `psql` client, never the production database; a throwaway container
on loopback is enough. Sync the test extra for the run, then sync without it again:

```bash
sudo apt-get install -y postgresql-client
docker run -d --rm --name fm-sandbox-test-pg -p 127.0.0.1:55432:5432 \
  -e POSTGRES_HOST_AUTH_METHOD=trust --memory 256m postgres:14
cd /opt/fairmind/apps/backend && sudo uv sync --frozen --no-dev --extra test
sudo -u fmworker env PYTHONDONTWRITEBYTECODE=1 HOME=/home/fmworker \
  FAIRMIND_SANDBOX_IT_IMAGE=ghcr.io/adhit-r/fairmind-eval-runner@sha256:<digest> \
  FAIRMIND_SANDBOX_IT_ROOTLESS=1 DOCKER_HOST=unix:///run/user/<uid>/docker.sock \
  FAIRMIND_TEST_POSTGRES_URL=postgresql://postgres@127.0.0.1:55432/postgres \
  .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_sandbox_docker.py
docker stop fm-sandbox-test-pg && sudo uv sync --frozen --no-dev
```

Run on the production host on 2026-12-15 against runner digest `sha256:1adb85ca…faa1`: 12 passed,
no sandbox containers left.
