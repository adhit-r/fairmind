"""Run the installed timer entry point against isolated host/registry fixtures."""

import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
BASE = "0" * 40
SHA = "a" * 40
BACKEND = "sha256:" + "b" * 64
FRONTEND = "sha256:" + "c" * 64

# Deliberately make the legacy sha tags available, even without an approved pair.
# A direct compose up changes the fixture's running version before migration.
HOST = r"""#!/bin/bash
set -eu
echo "${0##*/} $*" >> "$R/log"
case "${0##*/} $*" in
 "flock "*|"git fetch "*|"git diff "*|"git merge-base "*) ;;
 "git rev-parse origin/main") echo "$SHA";;
 "git rev-parse HEAD"|"git rev-parse --short HEAD") echo "$BASE";;
 "git rev-list "*) echo "$SHA";;
 "git merge "*) ;;
 "docker pull "*:release-*)
    case "$MODE" in
      pending) echo 'manifest unknown' >&2; exit 1;;
      registry) echo 'connection refused' >&2; exit 1;;
    esac;;
 "docker pull "*)
    if [ "$MODE" = partial ] && [[ "$*" == *frontend* ]]; then exit 1; fi;;
 "docker image inspect "*:release-*)
    if [ "$MODE" = mismatch ]; then SHA="$BASE"; fi
    echo "{\"org.opencontainers.image.revision\":\"$SHA\",\"io.fairmind.backend\":\"$BE\",\"io.fairmind.frontend\":\"$FE\"}";;
 "docker image inspect "*)
    if [ "$MODE" = wrong_payload ] && [[ "${!#}" == "$BE" ]]; then echo stale; else echo payload; fi;;
 "docker tag "*|"docker image rm "*|"docker images "*) ;;
 "docker compose ps "*)
    if [[ "$*" == *--services* ]]; then
      printf "backend\nfrontend\nworker-api\ncloudflared\n"
    else echo "container-${!#}"; fi;;
 "docker inspect "*)
    if [[ "$*" == *frontend* ]]; then echo "$FE"; else echo "$BE"; fi;;
 "docker compose run "*)
    if [[ "$*" == *"migrate python -c "* ]]; then
        test -f "$R/migrated"
        if [ "$MODE" = preflight ]; then exit 1; fi
        touch "$R/preflight"
    elif [[ "$*" == *"migrate python -"* ]]; then
        cat > "$R/activity.sql"
        case "$MODE" in
            active) echo "1 0";;
            lease) echo "0 1";;
            unknown) exit 1;;
            invalid) echo "unknown";;
            *) echo "0 0";;
        esac
    else
        if [ "$MODE" = migration ]; then exit 1; fi
        echo "${FAIRMIND_MIGRATION_IMAGE:-wrong}" > "$R/migrated"
    fi;;
 "docker compose up "*)
    echo switched > "$R/switched"
    if [ "$MODE" = migration ] || [ "$MODE" = swap ]; then exit 1; fi;;
 "docker compose exec "*) cat >/dev/null; echo 0;;
 "curl "*8100*) if [ "$MODE" = worker ]; then exit 1; fi; echo '{"status":"ready"}';;
 "curl "*/login) if [ "$MODE" = login ]; then echo maintenance; else echo '<title>FairMind</title>'; fi;;
 "curl "*/api/proxy/health/ready) if [ "$MODE" = db ]; then exit 1; fi; echo '{"status":"ready"}';;
 "curl "*/api/proxy/health)
    if [ "$MODE" = skipped ]; then echo '{"status":"healthy","skipped_routers":["essential"]}'
    else echo '{"status":"healthy","skipped_routers":[]}'; fi;;
 *) echo "unexpected host operation: ${0##*/} $*" >&2; exit 80;;
esac
"""


class RolloutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.deploy = self.root / "deploy" / "lightsail"
        self.deploy.mkdir(parents=True)
        for path in SCRIPTS.glob("*"):
            if path.suffix in (".sh", ".py"):
                shutil.copy(path, self.deploy)
        for exe in ["flock", "git", "docker", "curl"]:
            script = self.root / exe
            script.write_text(HOST)
            script.chmod(0o755)
        self.marker = self.deploy / ".deployed"
        self.marker.write_text(BASE + "\n")
        (self.deploy / ".admission.lock").touch()
        self.switched = self.root / "switched"
        self.log = self.root / "log"

    def run_timer(self, mode, *args, revision=SHA, backend=BACKEND, frontend=FRONTEND):
        result = subprocess.run(
            ["bash", str(self.deploy / "auto-deploy.sh"), *args],
            cwd=self.root,
            env={
                "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
                "R": str(self.root),
                "BASE": BASE,
                "SHA": revision,
                "BE": backend,
                "FE": frontend,
                "MODE": mode,
                "READY_TRIES": "1",
                "READY_PAUSE": "0",
            },
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertNotIn("unexpected host operation", result.stderr)
        return result

    def test_no_release_manifest_never_switches_despite_both_images(self):
        result = self.run_timer("pending")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.switched.exists())
        self.assertEqual(self.marker.read_text().strip(), BASE)

    def test_incomplete_or_wrong_pair_and_unknown_activity_fail_closed(self):
        for mode in ("registry", "partial", "mismatch", "unknown", "invalid"):
            with self.subTest(mode=mode):
                self.assertNotEqual(self.run_timer(mode).returncode, 0)
                self.assertFalse(self.switched.exists())
                self.assertFalse((self.root / "migrated").exists())

    def test_active_jobs_and_leases_defer_before_migration(self):
        for mode in ("active", "lease"):
            with self.subTest(mode=mode):
                result = self.run_timer(mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(self.switched.exists())
                self.assertFalse((self.root / "migrated").exists())
                self.assertNotIn("updated_at", (self.root / "activity.sql").read_text())

    def test_admission_in_progress_defers_without_querying_stale_state(self):
        with (self.deploy / ".admission.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            result = self.run_timer("ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.switched.exists())
        self.assertFalse((self.root / "activity.sql").exists())

    def test_upgrading_without_lock_requires_explicit_bootstrap(self):
        (self.deploy / ".admission.lock").unlink()
        self.assertNotEqual(self.run_timer("ok").returncode, 0)
        self.assertFalse(self.switched.exists())
        self.assertNotEqual(self.run_timer("active", "--bootstrap").returncode, 0)
        self.assertFalse(self.switched.exists())
        result = self.run_timer("ok", "--bootstrap")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.marker.read_text().strip(), SHA)

    def test_initial_bootstrap_has_no_job_tables_yet(self):
        self.marker.unlink()
        result = self.run_timer("unknown", "--bootstrap")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "activity.sql").exists())
        self.assertEqual(self.marker.read_text().strip(), SHA)

    def test_success_removes_only_obsolete_pair(self):
        stale = "sha256:" + "d" * 64
        (self.deploy / ".previous.json").write_text(
            json.dumps(
                {
                    "revision": "1" * 40,
                    "digests": {"backend": stale, "frontend": FRONTEND},
                }
            )
        )
        (self.deploy / ".release.json").write_text(
            json.dumps(
                {
                    "revision": BASE,
                    "images": {"backend": BACKEND, "frontend": FRONTEND},
                    "digests": {"backend": BACKEND, "frontend": FRONTEND},
                }
            )
        )
        result = self.run_timer("ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        removals = [
            line
            for line in self.log.read_text().splitlines()
            if "docker image rm" in line
        ]
        self.assertEqual(
            removals, ["docker image rm ghcr.io/adhit-r/fairmind-backend@" + stale]
        )

    def test_failed_migration_preserves_running_services_and_tags_and_suppresses_retry(
        self,
    ):
        self.assertNotEqual(self.run_timer("migration").returncode, 0)
        self.assertFalse(self.switched.exists())
        self.assertEqual(self.marker.read_text().strip(), BASE)
        self.assertNotIn("docker tag", self.log.read_text())
        self.run_timer("ok")
        self.assertFalse(self.switched.exists())

    def test_candidate_startup_failure_leaves_old_images_running(self):
        self.assertNotEqual(self.run_timer("preflight").returncode, 0)
        self.assertTrue((self.root / "migrated").exists())
        self.assertFalse(self.switched.exists())
        self.assertNotIn("docker tag", self.log.read_text())

    def test_readiness_or_switch_failure_preserves_previous_record(self):
        for mode in ("swap", "worker", "login", "db", "skipped", "wrong_payload"):
            with self.subTest(mode=mode):
                (self.deploy / ".failed").unlink(missing_ok=True)
                self.assertNotEqual(self.run_timer(mode).returncode, 0)
                self.assertTrue(self.switched.exists())
                self.assertEqual(self.marker.read_text().strip(), BASE)
                self.assertEqual(
                    json.loads((self.deploy / ".previous.json").read_text())[
                        "revision"
                    ],
                    BASE,
                )
                self.switched.unlink()

    def test_approved_fix_recovers_failed_switch_preserving_last_accepted_pair(self):
        accepted = {
            "revision": BASE,
            "images": {"backend": BACKEND, "frontend": FRONTEND},
            "digests": {"backend": BACKEND, "frontend": FRONTEND},
        }
        receipt = self.deploy / ".release.json"
        receipt.write_text(json.dumps(accepted))
        self.assertNotEqual(self.run_timer("worker").returncode, 0)
        self.assertEqual(json.loads(receipt.read_text()), accepted)
        self.assertEqual((self.deploy / ".failed").read_text().strip(), SHA)
        repaired = "d" * 40
        pair = {"backend": "sha256:" + "e" * 64, "frontend": "sha256:" + "f" * 64}
        result = self.run_timer("ok", revision=repaired, **pair)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(receipt.read_text())["digests"], pair)
        self.assertEqual(json.loads((self.deploy / ".previous.json").read_text()), accepted)
        self.assertEqual(self.marker.read_text().strip(), repaired)
        self.assertFalse((self.deploy / ".failed").exists())

    def test_migrates_exact_backend_then_switches_once_and_records_both_digests(self):
        result = self.run_timer("ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.switched.exists())
        self.assertTrue((self.root / "preflight").exists())
        self.assertEqual(self.marker.read_text().strip(), SHA)
        self.assertEqual(
            (self.root / "migrated").read_text().strip(),
            "ghcr.io/adhit-r/fairmind-backend@" + BACKEND,
        )
        release = json.loads((self.deploy / ".release.json").read_text())
        self.assertEqual(release["revision"], SHA)
        self.assertEqual(release["digests"], {"backend": BACKEND, "frontend": FRONTEND})
        self.assertEqual(self.log.read_text().count("docker compose up"), 1)
        self.assertIn(
            "--no-deps",
            next(l for l in self.log.read_text().splitlines() if "compose up" in l),
        )
