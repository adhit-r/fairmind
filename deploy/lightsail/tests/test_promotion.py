"""Exercise the publisher with synthetic GitHub and registry responses only."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PUBLISH = Path(__file__).resolve().parents[1] / "publish-release.sh"
SHA = "a" * 40
BACKEND, FRONTEND = ("sha256:" + letter * 64 for letter in ("b", "c"))


class PromotionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {
            "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
            "GITHUB_REPOSITORY": "example/fairmind",
            "GITHUB_SHA": SHA,
            "BACKEND_DIGEST": BACKEND,
            "FRONTEND_DIGEST": FRONTEND,
            "CHECK_TRIES": "2",
            "CHECK_PAUSE": "0",
        }
        self.output = self.root / "release"
        for cmd, body in {
            "gh": """
[ ! -f flaky ] || { rm flaky; exit 7; }
[ ! -f down ] || exit 7
case "$*" in
    *workflows/tests.yml/runs*) cat tests.json;;
    *workflows/e2e-tests.yml/runs*) cat e2e.json; [ ! -f retry.json ] || mv retry.json e2e.json;;
    *) exit 7;;
esac
""",
            "docker": 'printf "%s\\n" "$@" > release; cat >> release',
        }.items():
            path = self.root / cmd
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(0o755)
        self.response("tests")
        self.response("e2e")

    def response(self, name, **fields):
        run = {
            "head_sha": SHA,
            "head_branch": "main",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
        }
        (self.root / (name + ".json")).write_text(
            json.dumps({"workflow_runs": [run | fields]})
        )

    def publish(self):
        return subprocess.run(
            ["bash", str(PUBLISH)],
            cwd=self.root,
            env=self.env,
            timeout=8,
            check=False,
            text=True,
            capture_output=True,
        )

    def test_builds_alone_do_not_promote(self):
        for check in ("tests", "e2e"):
            for mismatch in (
                {"head_sha": "d" * 40},
                {"head_branch": "dev"},
                {"event": "pull_request"},
                {"status": "queued"},
                {"conclusion": "cancelled"},
                {"conclusion": "failure"},
            ):
                with self.subTest(check=check, mismatch=mismatch):
                    self.response(check, **mismatch)
                    self.assertNotEqual(self.publish().returncode, 0)
                    self.assertFalse(self.output.exists())
            self.response(check)

    def test_waits_for_both_and_publishes_exact_pair(self):
        self.response("e2e", status="in_progress", conclusion=None)
        self.response("retry")
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "retry.json").exists())
        manifest = self.output.read_text()
        self.assertIn("ghcr.io/example/fairmind-backend:release-" + SHA, manifest)
        self.assertIn("io.fairmind.backend=" + BACKEND, manifest)
        self.assertIn("io.fairmind.frontend=" + FRONTEND, manifest)

    def test_incomplete_image_or_missing_workflow_cannot_promote(self):
        self.env["FRONTEND_DIGEST"] = ""
        self.assertNotEqual(self.publish().returncode, 0)
        self.env["FRONTEND_DIGEST"] = FRONTEND
        (self.root / "tests.json").write_text('{"workflow_runs": []}')
        self.assertNotEqual(self.publish().returncode, 0)
        self.assertFalse(self.output.exists())

    def test_an_api_error_is_retried_and_never_promotes_alone(self):
        (self.root / "flaky").touch()
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.output.exists())
        self.output.unlink()
        (self.root / "down").touch()
        self.assertNotEqual(self.publish().returncode, 0)
        self.assertFalse(self.output.exists())
