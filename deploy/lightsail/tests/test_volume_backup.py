"""Exercise volume backup and isolated restore with synthetic mounts and storage."""

import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "volume_backup.py"
VOLUMES = ["uploads", "datasets", "models"]
DOCKER = """#!/bin/sh
set -eu
echo "$*" >> docker.log
case "$*" in
  "compose ps "*) echo backend-container;;
  "inspect "*.Image*) printf 'sha256:%064d\\n' 1;;
  "inspect "*.Mounts*) cat mounts.json;;
  "run "*)
    cat fixture.tar
    [ "$FAIL" != changed ];;
  *) exit 19;;
esac
"""
RCLONE = """#!/bin/sh
set -eu
case "$1" in
  copyto)
    [ "$FAIL" != upload ]
    [ "$4" = --immutable ]
    cp "$2" "objects/${3##*/}";;
  lsf) ls -1 objects;;
  cat)
    cat "objects/${2##*/}"
    if [ "$FAIL" = corrupt ]; then echo corrupt; fi;;
  *) exit 20;;
esac
"""


class VolumeBackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.remote = self.root / "objects"
        self.remote.mkdir()
        self.mounts = self.root / "mounts.json"
        self.mounts.write_text(
            json.dumps(
                [
                    {"Type": "volume", "Name": "test_" + v, "Destination": "/app/" + v}
                    for v in VOLUMES
                ]
            )
        )
        self.fixture = self.root / "fixture.tar"
        with tarfile.open(self.fixture, "w") as archive:
            for volume in VOLUMES:
                directory = self.root / volume
                directory.mkdir()
                (directory / "nested").mkdir()
                (directory / "nested" / "sample file").write_bytes(volume.encode())
                archive.add(directory, arcname=volume)
        for tool, body in (("docker", DOCKER), ("rclone", RCLONE)):
            path = self.root / tool
            path.write_text(body)
            path.chmod(0o755)

    def invoke(self, mode, fail="", remote="independent:volumes"):
        return subprocess.run(
            ["python3", str(SCRIPT), mode],
            check=False,
            cwd=self.root,
            timeout=15,
            capture_output=True,
            text=True,
            env={
                "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
                "VOLUME_BACKUP_REMOTE": remote,
                "FAIL": fail,
                "HOME": str(self.root),
                "TMPDIR": str(self.root),
            },
        )

    def test_round_trip_uses_read_only_mounts_and_no_docker_for_verify(self):
        saved = self.invoke("snapshot")
        self.assertEqual(saved.returncode, 0, saved.stderr)
        log = self.root / "docker.log"
        self.assertIn("--volumes-from backend-container:ro", log.read_text())
        self.assertIn("--network none", log.read_text())
        self.assertIn("uploads datasets models", log.read_text())
        log.unlink()
        self.fixture.unlink()
        verified = self.invoke("verify")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertFalse(log.exists())
        for volume in VOLUMES:
            self.assertIn(f"{volume}: 1 files", verified.stdout)
            self.assertEqual(
                (self.root / volume / "nested" / "sample file").read_bytes(),
                volume.encode(),
            )

    def test_missing_volume_or_invalid_remote_fails_before_capture(self):
        for remote in ("", "/local"):
            self.assertNotEqual(self.invoke("snapshot", remote=remote).returncode, 0)
        self.mounts.write_text(json.dumps(json.loads(self.mounts.read_text())[:-1]))
        self.assertNotEqual(self.invoke("snapshot").returncode, 0)
        self.assertNotIn("run ", (self.root / "docker.log").read_text())
        self.assertFalse(list(self.remote.iterdir()))

    def test_readback_or_capture_errors_do_not_publish(self):
        for failure in ("changed", "upload", "corrupt"):
            with self.subTest(failure=failure):
                self.assertNotEqual(self.invoke("snapshot", failure).returncode, 0)
                self.assertFalse(list(self.remote.glob("*.sha256")))

    def test_missing_corrupt_or_stale_snapshot_fails(self):
        self.assertNotEqual(self.invoke("verify").returncode, 0)
        saved = self.invoke("snapshot")
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertNotEqual(self.invoke("verify", "corrupt").returncode, 0)
        for path in self.remote.iterdir():
            path.rename(
                self.remote / ("volumes-20000101T000000Z" + "".join(path.suffixes))
            )
        result = self.invoke("verify")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("age", result.stderr)

    def test_paths_links_and_missing_roots_are_rejected_even_with_matching_digest(self):
        saved = self.invoke("snapshot")
        self.assertEqual(saved.returncode, 0, saved.stderr)
        data = next(self.remote.glob("*.tar"))
        for name in ("uploads/../../escape", "models/link", "datasets/only"):
            with self.subTest(name=name):
                with tarfile.open(data, "w") as archive:
                    entry = tarfile.TarInfo(name)
                    if name.endswith("/link"):
                        entry.type = tarfile.SYMTYPE
                        entry.linkname = "/tmp"
                    else:
                        entry.size = 1
                    archive.addfile(entry, io.BytesIO(b"x"))
                data.with_suffix(".tar.sha256").write_text(
                    hashlib.sha256(data.read_bytes()).hexdigest()
                )
                self.assertNotEqual(self.invoke("verify").returncode, 0)
                self.assertFalse((self.root / "escape").exists())
