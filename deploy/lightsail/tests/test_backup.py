"""Exercise the public backup.sh CLI without a real bucket or production Docker."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "db" / "backup.sh"
DOCKER = r"""#!/usr/bin/env bash
set -eu
echo "$*" >> "$T/operations"
case "$*" in
 "compose exec -T postgres pg_dump"*)
    echo fixture-content
    [ "$FAIL" != pg_dump ];;
 "run "*"--network none"*) printf '%064d\n' 1;;
 "exec "*pg_isready*) ;;
 "exec "*pg_restore*) cat > "$T/restored"; [ "$FAIL" != pg_restore ];;
 "exec "*psql*) cat >/dev/null; [ "$FAIL" != sql ];;
 "run "*"--network container:"*) cat >/dev/null; [ "$FAIL" != ledger ];;
 "rm "*|"stop "*) touch "$T/stopped";;
 *) echo "unexpected Docker operation $*" >&2; exit 9;;
esac
"""
RCLONE = r"""#!/usr/bin/env bash
set -eu
[ "$FAIL" != upload ] || exit 1
case "$1" in
 copyto)
    cp "$2" "$T/object/${3##*/}";;
 lsf) ls -1 "$T/object";;
 cat)
    cat "$T/object/${2##*/}"
    if [ "$FAIL" = corrupt ]; then echo corrupt; fi;;
 *) exit 8;;
esac
"""


class BackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "db"
        self.drill = self.root / "drill"
        self.remote = self.root / "object"
        self.remote.mkdir()
        for box in (self.source, self.drill):
            box.mkdir()
            shutil.copy(SCRIPT, box)
        (self.source / "postgres.env").write_text(
            "POSTGRES_USER=fairmind\nPOSTGRES_DB=fairmind\n"
        )
        for cmd, text in (("docker", DOCKER), ("rclone", RCLONE)):
            p = self.root / cmd
            p.write_text(text)
            p.chmod(0o755)
        self.ops = self.root / "operations"

    def invoke(
        self,
        *args,
        fail="",
        remote="storage:independent",
        source=False,
        image="fixture@sha256:" + "d" * 64,
    ):
        cwd = self.source if not args or source else self.drill
        return subprocess.run(
            ["bash", "backup.sh", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=12,
            check=False,
            env={
                "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
                "HOME": str(self.root),
                "T": str(self.root),
                "FAIL": fail,
                "BACKUP_REMOTE": remote,
                "VERIFY_BACKEND_IMAGE": image,
            },
        )

    def test_missing_or_local_remote_still_saves_local_dump_but_fails_job(self):
        for remote in ("", "/tmp/local"):
            with self.subTest(remote=remote):
                self.assertNotEqual(self.invoke(remote=remote).returncode, 0)
                self.assertTrue(list((self.root / "backups").glob("*.dump")))

    def test_failed_dump_upload_or_readback_never_publishes_completion(self):
        for fail in ("pg_dump", "upload", "corrupt"):
            with self.subTest(fail=fail):
                self.assertNotEqual(self.invoke(fail=fail).returncode, 0)
                self.assertFalse(list(self.remote.glob("*.sha256")))
                self.assertFalse(list((self.root / "backups").glob("*.part")))

    def test_drill_requires_isolated_copy_and_checks_remote_contents(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(self.invoke("verify", source=True).returncode, 0)
        shutil.rmtree(self.root / "backups")
        result = self.invoke("verify")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "restored").read_text(), "fixture-content\n")
        self.assertNotIn("dropdb", self.ops.read_text())
        self.assertNotIn("--no-owner", self.ops.read_text())
        self.assertNotIn("--no-privileges", self.ops.read_text())
        self.assertIn("--network none", self.ops.read_text())
        self.assertIn("--network container:", self.ops.read_text())
        self.assertTrue((self.root / "stopped").exists())

    def test_restore_requires_an_immutable_verifier_image(self):
        self.assertEqual(self.invoke().returncode, 0)
        self.assertNotEqual(self.invoke("verify", image="fixture:latest").returncode, 0)
        self.assertNotIn("run ", self.ops.read_text())

    def test_corrupt_or_stale_dump_is_rejected_before_starting_postgres(self):
        self.assertEqual(self.invoke().returncode, 0)
        self.assertNotEqual(self.invoke("verify", fail="corrupt").returncode, 0)
        for f in self.remote.iterdir():
            f.rename(self.remote / ("fairmind-20000101T000000Z" + f.name[25:]))
        self.assertNotEqual(self.invoke("verify").returncode, 0)
        self.assertNotIn("run ", self.ops.read_text())

    def test_failed_restore_or_application_checks_are_not_accepted(self):
        self.assertEqual(self.invoke().returncode, 0)
        for fail in ("pg_restore", "sql", "ledger"):
            with self.subTest(fail=fail):
                self.assertNotEqual(self.invoke("verify", fail=fail).returncode, 0)
                self.assertTrue((self.root / "stopped").exists())
                (self.root / "stopped").unlink()
