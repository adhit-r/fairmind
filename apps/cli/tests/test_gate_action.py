"""Run the composite Action's Bash and installed CLI against a local FairMind API."""

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import subprocess
import sys
import threading

import pytest
import yaml

ACTION = yaml.safe_load((Path(__file__).resolve().parents[3] / ".github/actions/fairmind-gate/action.yml").read_text())
SYSTEM = "/api/v1/ai-governance/systems/sys-1"
UPLOAD = ("POST", SYSTEM + "/fairness-runs")
READ = ("GET", SYSTEM + "/gate")


def gate(verdict="go", approval="approved", evidence="fresh"):
    return {
        "systemId": "sys-1", "verdict": verdict, "approvalStatus": approval,
        "confidence": 0.91, "band": "measured", "proven": 1, "attested": 0, "open": 0,
        "checks": [{"key": "fairness", "label": "Fairness measured", "state": "proven",
                    "confidence": 0.91, "evidenceId": evidence}],
        "reasons": [],
    }


def run_result(**changes):
    return {
        "runId": "new-run", "systemId": "sys-1", "evidenceId": "fresh",
        "result": {"all_checks_pass": True, "rows": 500, "evidence_confidence": 0.91, "attributes": []},
        "gate": gate(), **changes,
    }


@pytest.fixture
def action(tmp_path):
    """Keep an older approved GO available for every unexpected GET."""
    requests = []
    responses = {}

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            requests.append((self.command, self.path))
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            code, body = responses.get(requests[-1], (404, {}))
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        do_POST = do_GET = respond

    def execute(*, csv="predictions file.csv", upload=None, status=200, read=None, require=None, allow=None):
        responses[READ] = (200, read or gate(evidence="old"))
        responses[UPLOAD] = (status, upload if upload is not None else run_result())
        (tmp_path / "predictions file.csv").write_text("region,expected,predicted\nA,1,1\nB,1,0\n")
        output = tmp_path / "outputs"
        output.touch()
        inputs = {
            "api-url": f"http://127.0.0.1:{server.server_port}", "api-key": "test", "system": "sys-1",
            "predictions": csv, "prediction": "predicted", "outcome": "expected", "attributes": "region",
        }
        for key, value in (("allow-conditional", allow), ("require-approval", require)):
            inputs[key] = ACTION["inputs"][key]["default"] if value is None else str(value).lower()
        # The test environment already has the CLI from this checkout installed.
        for step in ACTION["runs"]["steps"][1:]:
            if step.get("if") == "inputs.predictions != ''" and not csv:
                continue
            env = {k: inputs.get(v.removeprefix("${{ inputs.").removesuffix(" }}"), "") for k, v in step["env"].items()}
            result = subprocess.run(
                ["bash", "-eo", "pipefail", "-c", step["run"]], cwd=tmp_path,
                env={**env, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
                     "GITHUB_OUTPUT": str(output)},
                text=True, capture_output=True, timeout=10,
            )
            if result.returncode:
                break
        return result, output.read_text().splitlines(), requests

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.01,))
        worker.start()
        try:
            yield execute
        finally:
            server.shutdown()
            worker.join()


def test_missing_csv_cannot_use_a_previous_approval(action):
    result, outputs, requests = action(csv="absent.csv", require=True)
    assert result.returncode == 3 and "No such file" in result.stderr
    assert not outputs and not requests


@pytest.mark.parametrize("status,body", [
    (422, {"detail": "wrong column"}),
    (503, ["temporarily unavailable"]),
    (302, run_result()),
    (200, run_result(gate={**gate(), "checks": [{**gate()["checks"][0], "stale": True}]})),
    (200, run_result(evidenceId=" ")),
    (200, run_result(systemId="different")),
    (200, run_result(gate={**gate(), "systemId": "different"})),
    (200, run_result(gate=gate(evidence="old"))),
    (200, run_result(gate={**gate(), "checks": []})),
    (200, run_result(gate=None)),
    (200, run_result(gate=gate(verdict="unknown"))),
    (200, run_result(gate={**gate(), "retired": True})),
    (200, run_result(result={})),
])
def test_prediction_gate_requires_a_valid_submission_and_matching_evidence(action, status, body):
    result, outputs, requests = action(status=status, upload=body)
    assert result.returncode == 3, result.stderr
    assert requests == [UPLOAD] and not outputs


@pytest.mark.parametrize("verdict,approval,allow,require,expected", [
    ("go", "approved", False, True, 0),
    ("go", "pending", True, True, 1),
    ("no_go", "approved", True, True, 1),
    ("conditional_go", "approved", False, True, 0),
    ("conditional_go", "pending", True, False, 0),
    ("conditional_go", "pending", True, True, 1),
    ("conditional_go", "approved", None, None, 1),
])
def test_gate_log_outputs_and_decision_use_the_same_upload(action, verdict, approval, allow, require, expected):
    body = run_result(gate=gate(verdict, approval))
    result, outputs, requests = action(upload=body, allow=allow, require=require)
    assert result.returncode == expected, result.stderr
    assert requests == [UPLOAD]
    assert outputs == [f"verdict={verdict}", f"approval={approval}"]
    assert "evidence fresh" in result.stdout and verdict.upper().replace("_", " ") in result.stdout


def test_completed_measurement_outside_thresholds_still_uses_gate_policy(action):
    body = run_result(gate=gate("conditional_go"))
    body["result"]["all_checks_pass"] = False
    result, outputs, requests = action(upload=body, allow=True)
    assert result.returncode == 0, result.stderr
    assert "outside thresholds" in result.stdout
    assert requests == [UPLOAD] and outputs == ["verdict=conditional_go", "approval=approved"]


@pytest.mark.parametrize("require,expected", [(None, 0), (True, 1)])
def test_no_predictions_reads_gate_once_and_respects_required_approval(action, require, expected):
    result, outputs, requests = action(csv="", read=gate(approval="pending"), require=require)
    assert result.returncode == expected, result.stderr
    assert requests == [READ] and outputs == ["verdict=go", "approval=pending"]
    assert result.stdout.count("GO  confidence") == 1


@pytest.mark.parametrize("allow", [None, True])
@pytest.mark.parametrize("require", [None, True])
def test_retirement_blocks_release_even_with_a_recorded_approval(action, allow, require):
    retired = gate("no_go", approval="approved", evidence="previous")
    retired["retired"] = True
    retired["reasons"] = ["This system is retired and cannot be released."]
    result, outputs, requests = action(csv="", read=retired, allow=allow, require=require)
    assert result.returncode == 1, result.stderr
    assert requests == [READ] and outputs == ["verdict=no_go", "approval=approved"]
    assert "NO GO" in result.stdout and retired["reasons"][0] in result.stdout
    assert "approved before retirement" in result.stdout


def test_retired_system_rejects_upload_without_falling_back_to_an_older_go(action):
    detail = "This AI system is retired; its file is read only"
    result, outputs, requests = action(status=409, upload={"detail": detail}, allow=True, require=True)
    assert result.returncode == 3 and detail in result.stderr
    assert requests == [UPLOAD] and not outputs
