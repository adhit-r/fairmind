"""Hostile inputs against the real sandbox: the tests behind docs/eval-sandbox-threat-model.md.

Each test sends one crafted input through SandboxLauncher.run (the fixed argv, the built
apps/eval-runner image, the repository seccomp profile) and asserts the classified outcome:
completed, timeout, oom, crashed or output_invalid. Two kinds of adversary:

- data only: the real runner reads a crafted tar (tar parser, CSV parser, numerical libraries);
- code execution assumed: the entrypoint is swapped for a Python payload (the `probe` helper from
  test_sandbox_docker.py), standing for a file that has already exploited a library bug.

Skipped unless FAIRMIND_SANDBOX_IT_IMAGE is set, like test_sandbox_docker.py; the sandbox job in
.github/workflows/tests.yml sets it. The T-numbers are the threat-model page's test ids.
"""

import dataclasses
import gzip
import io
import json
import tarfile
import zipfile

import pytest

from src.infrastructure.sandbox.launcher import SandboxLauncher
from src.application.evaluation_worker_adapters import ADAPTERS
from src.infrastructure.worker.supervisor import OUTPUT_INVALID, AttemptFailed, Supervisor

from .test_sandbox_docker import IMAGE, REPORT, config, digest, orphans, probe, sandbox  # noqa: F401  fixtures

pytestmark = pytest.mark.skipif("@sha256:" not in IMAGE, reason="FAIRMIND_SANDBOX_IT_IMAGE is not set")

REQUEST = json.dumps({"v": 1, "engine": "EV-TST-01", "params": {"baseline": 0.6}}).encode()
CSV = b"y_true,y_pred\n" + b"1,1\n0,0\n1,0\n1,1\n" * 20
RUNNER_MAX_INPUT = 64 * 1024 * 1024  # apps/eval-runner/runner.py MAX_INPUT_BYTES
INVALID = {"v": 1, "error": "input_invalid"}
ADAPTER = ADAPTERS[("ev-tst-01", "1.0.0")]
PARAMS = {"baseline": 0.6}  # the suite configuration in REQUEST


def entry(name, data=b"", kind=tarfile.REGTYPE, linkname="", size=None):
    """One tar member; `size` lets the header claim more data than follows it."""
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, linkname
    info.size = len(data) if size is None else size
    return info.tobuf(format=tarfile.GNU_FORMAT) + data + b"\0" * (-len(data) % 512)


def tar(*entries):
    return b"".join(entries) + b"\0" * 1024


def sparse(name, real_size):
    """One GNU sparse member: 1 byte stored, `real_size` bytes when read (the rest are holes)."""
    info = tarfile.TarInfo(name)
    info.type, info.size = tarfile.GNUTYPE_SPARSE, 1
    header = bytearray(info.tobuf(format=tarfile.GNU_FORMAT))
    header[386:398] = tarfile.itn(0, 12, tarfile.GNU_FORMAT)  # sparse map entry 0: offset 0 ...
    header[398:410] = tarfile.itn(1, 12, tarfile.GNU_FORMAT)  # ... 1 byte of data
    header[483:495] = tarfile.itn(real_size, 12, tarfile.GNU_FORMAT)  # the size it reads as
    header[148:156] = b" " * 8
    header[148:155] = b"%06o\0" % sum(header)
    return bytes(header) + b"x" + b"\0" * 511


def sparse_bomb(members=8):
    """8 KiB that a tar reader expands to members x 64 MiB."""
    return tar(entry("request.json", REQUEST), *(sparse(f"inputs/s{i}", RUNNER_MAX_INPUT) for i in range(members)))


def zipped():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("request.json", REQUEST)
        archive.writestr("inputs/predictions", b"0" * (32 * 1024 * 1024))  # 32 MiB of zeros in about 32 KiB
    return buffer.getvalue()


def ok_with(*extra):
    return tar(entry("request.json", REQUEST), entry("inputs/predictions", CSV), *extra)


# T1-T13: tar entries the runner must refuse, and bombs. Data only: the real runner reads them.
TAR_CASES = {
    "T1-symlink": tar(entry("request.json", REQUEST), entry("inputs/predictions", kind=tarfile.SYMTYPE, linkname="/etc/passwd")),
    "T2-hardlink": tar(entry("request.json", REQUEST), entry("inputs/predictions", kind=tarfile.LNKTYPE, linkname="request.json")),
    "T3-directory": ok_with(entry("inputs/dir", kind=tarfile.DIRTYPE)),
    "T4-fifo": tar(entry("request.json", REQUEST), entry("inputs/predictions", kind=tarfile.FIFOTYPE)),
    "T5-char-device": tar(entry("request.json", REQUEST), entry("inputs/predictions", kind=tarfile.CHRTYPE)),
    "T6-unknown-name": ok_with(entry("extra.txt", b"x")),
    "T7-traversal-name": ok_with(entry("inputs/../../etc/cron.d/x", b"x")),
    "T8-repeated-name": ok_with(entry("inputs/predictions", CSV)),
    "T9-oversize-header": tar(entry("request.json", REQUEST), entry("inputs/predictions", CSV, size=RUNNER_MAX_INPUT + 1)),
    "T10-not-a-tar": b"\x7fELF" + b"\0" * 4096,
    "T11-gzip-bomb": gzip.compress(ok_with(entry("inputs/pad", b"\0" * (32 * 1024 * 1024)))),
    "T12-zip-bomb": zipped(),
    "T13-sparse-bomb": sparse_bomb(),
}


@pytest.mark.parametrize("payload", TAR_CASES.values(), ids=TAR_CASES.keys())
def test_hostile_tar_is_refused(sandbox, payload):
    result = sandbox.run(digest(), {"maxDurationSeconds": 30}, payload)
    assert result.outcome == "completed", result
    assert result.output == INVALID


def test_T14_input_over_the_runner_cap_is_refused(config):
    # The launcher's own cap would refuse this before Docker; raise it so the runner's cap is what is tested.
    launcher = SandboxLauncher(dataclasses.replace(config, max_input_bytes=RUNNER_MAX_INPUT + 4096))
    launcher.start()
    result = launcher.run(digest(), {"maxDurationSeconds": 30}, b"\0" * (RUNNER_MAX_INPUT + 1))
    assert result.outcome == "completed", result
    assert result.output == {"v": 1, "error": "input_too_large"}
    assert orphans(config) == []


def test_T15_wide_csv_does_not_escape_its_budget(sandbox):
    # 100k columns in under 1 MiB (the fixture's input cap): pandas allocates per column, not per byte.
    csv = b",".join(b"c%d" % i for i in range(100_000)) + b"\n" + b",".join(b"1" for _ in range(100_000)) + b"\n"
    payload = tar(entry("request.json", REQUEST), entry("inputs/predictions", csv))
    result = sandbox.run(digest(), {"maxDurationSeconds": 30, "maxMemoryMiB": 128}, payload)
    print("T15 outcome:", result)
    # Contained if it ends in a refusal, a memory kill or the wall clock; never a verdict.
    assert result.outcome in {"completed", "oom", "timeout"}, result
    if result.outcome == "completed":
        assert set(result.output) == {"v", "error"}, result


# T16-T22: what the backend accepts as the runner's output. Code execution assumed.
OUTPUT_CASES = {
    "T16-line-over-16KiB": "import sys\nsys.stdout.write('{\"v\":1,\"error\":\"' + 'x' * 20000 + '\"}\\n')\n",
    "T17-not-json": "print('<html>owned</html>')\n",
    "T18-two-lines": "print('{\"v\":1,\"error\":\"input_invalid\"}'); print('{\"v\":1,\"error\":\"input_invalid\"}')\n",
    "T19-no-output": "pass\n",
    "T20-nan-metric": "import sys\nsys.stdout.write('{\"v\":1,\"engine\":\"EV-TST-01\",\"status\":\"passed\",\"metrics\":{\"accuracy\":NaN}}\\n')\n",
    "T21-unknown-error-code": "print('{\"v\":1,\"error\":\"see /etc/shadow\"}')\n",
    "T22-label-over-64-chars": REPORT + "report(metric='CANARY-' + 'L' * 70)\n",
    "T30-64-char-label-in-a-metric": REPORT + "report(rows=100, accuracy='CANARY_9f3e_' + 'L' * 52)\n",
}


@pytest.mark.parametrize("code", OUTPUT_CASES.values(), ids=OUTPUT_CASES.keys())
def test_bad_output_is_invalid(sandbox, monkeypatch, code):
    probe(monkeypatch, code)
    result = sandbox.run(digest(), {"maxDurationSeconds": 30}, b"")
    assert result.outcome == "output_invalid", result


def test_T23_forbidden_syscalls_are_denied(sandbox, monkeypatch):
    # x86_64 numbers. Called with zero arguments: an allowed call fails with EFAULT, EBADF, EINVAL or
    # ESRCH, or succeeds; only the seccomp profile (or a missing capability) answers EPERM.
    probe(monkeypatch, REPORT + """
import ctypes, platform
libc = ctypes.CDLL(None, use_errno=True)
CALLS = {"ptrace": 101, "process_vm_readv": 310, "process_vm_writev": 311, "memfd_create": 319,
         "execveat": 322, "name_to_handle_at": 303, "open_by_handle_at": 304, "splice": 275, "tee": 276,
         "vmsplice": 278, "unshare": 272, "setns": 308, "mount": 165, "pivot_root": 155, "keyctl": 250,
         "add_key": 248, "bpf": 321, "userfaultfd": 323, "io_uring_setup": 425, "perf_event_open": 298,
         "init_module": 175, "kexec_load": 246}
ARGS = {"unshare": (0x10000000,)}  # CLONE_NEWUSER
found = {"x86_64": int(platform.machine() == "x86_64")}  # metrics are numbers only
if found["x86_64"]:
    for name, nr in CALLS.items():
        ctypes.set_errno(0)
        rc = libc.syscall(nr, *ARGS.get(name, (0, 0, 0, 0, 0, 0)))
        found[name] = ctypes.get_errno() if rc == -1 else -100 - rc
report(**found)
""")
    result = sandbox.run(digest(), {"maxDurationSeconds": 30}, b"")
    assert result.outcome == "completed", result
    found = dict(result.output["metrics"])
    if not found.pop("x86_64"):
        pytest.skip("syscall numbers are x86_64")
    assert found and all(errno == 1 for errno in found.values()), found  # EPERM


def test_T24_fork_bomb_is_contained(sandbox, monkeypatch):
    # Every process forks forever and ignores failure: only the pids limit and the wall clock stop it.
    probe(monkeypatch, "import os\nwhile True:\n    try:\n        os.fork()\n    except OSError:\n        pass\n")
    result = sandbox.run(digest(), {"maxProcesses": 16, "maxDurationSeconds": 5}, b"")
    assert result.outcome == "timeout", result
    # The fixture then asserts no container outlived the run.


def test_T25_labels_never_leave_the_real_runner(sandbox):
    canary = b"CANARY_9f3e"
    csv = b"%s_true,%s_pred\n" % (canary, canary) + (b"%s_a,%s_a\n%s_b,%s_b\n%s_a,%s_b\n" % ((canary,) * 6)) * 30
    params = {"baseline": 0.6, "y_true": "CANARY_9f3e_true", "y_pred": "CANARY_9f3e_pred"}
    request = json.dumps({"v": 1, "engine": "EV-TST-01", "params": params}).encode()
    result = sandbox.run(digest(), {}, tar(entry("request.json", request), entry("inputs/predictions", csv)))
    assert result.outcome == "completed", result
    assert result.output["status"] in {"passed", "failed", "insufficient"}, result
    assert "CANARY" not in json.dumps(result.output)
    Supervisor._result(None, ADAPTER, result, params)  # the real runner's line passes the host's own verdict
    # The engine's error message names the missing column; only the fixed code comes out.
    params["y_pred"] = "CANARY_9f3e_missing"
    request = json.dumps({"v": 1, "engine": "EV-TST-01", "params": params}).encode()
    result = sandbox.run(digest(), {}, tar(entry("request.json", request), entry("inputs/predictions", csv)))
    assert result.outcome == "completed" and result.output == INVALID, result


def rejected_by_supervisor(result):
    with pytest.raises(AttemptFailed) as failed:
        Supervisor._result(None, ADAPTER, result, PARAMS)
    return failed.value.code


def test_T26_unlisted_metric_name_is_rejected_by_the_supervisor(sandbox, monkeypatch):
    probe(monkeypatch, REPORT + "report(CANARY_label_9f3e=1, accuracy=0.9)\n")
    result = sandbox.run(digest(), {}, b"")
    assert result.outcome == "completed", result  # the launcher's shape allows any short numeric key ...
    assert rejected_by_supervisor(result) == OUTPUT_INVALID  # ... the supervisor's engine allowlist does not


def test_T27_other_engine_claim_is_rejected_by_the_supervisor(sandbox, monkeypatch):
    probe(monkeypatch, 'print(\'{"v":1,"engine":"EV-ABC-01","status":"passed","metrics":{}}\')\n')
    result = sandbox.run(digest(), {}, b"")
    assert result.outcome == "completed", result
    assert rejected_by_supervisor(result) == OUTPUT_INVALID


def test_T28_passed_with_failing_metrics_is_rejected_by_the_supervisor(sandbox, monkeypatch):
    # 900 of 1000 wrong against a baseline of 0.6: the host's verdict is failed, the container says passed.
    probe(monkeypatch, REPORT + "report(rows=1000, errors=900, value=0.1, accuracy=0.1, macroF1=0.1, baseline=0.6, lastRelease=None)\n")
    result = sandbox.run(digest(), {}, b"")
    assert result.outcome == "completed", result
    assert rejected_by_supervisor(result) == OUTPUT_INVALID


def test_T31_residual_consistent_fabricated_metrics_are_accepted(sandbox, monkeypatch):
    """The documented residual: code inside the sandbox can still invent metrics that agree with each other.

    The host recomputes the status from them, so the status is no longer free, but the numbers are. This test
    pins that boundary so that a change to it is noticed.
    """
    probe(monkeypatch, REPORT + "report(rows=1000, errors=0, value=1.0, accuracy=1.0, macroF1=1.0, baseline=0.6, lastRelease=None)\n")
    result = sandbox.run(digest(), {}, b"")
    assert result.outcome == "completed", result
    assert Supervisor._result(None, ADAPTER, result, PARAMS)["evidenceResultStatus"] == "passed"


def test_T29_nothing_persists_between_runs(sandbox, monkeypatch):
    # A payload that plants a file for the next evaluation (another tenant's) finds nothing of its own.
    probe(monkeypatch, REPORT + """
import os
seen = int(os.path.exists("/tmp/fm-marker"))
open("/tmp/fm-marker", "w").write("left by the previous run")
report(seen=seen)
""")
    first, second = sandbox.run(digest(), {}, b""), sandbox.run(digest(), {}, b"")
    assert first.outcome == second.outcome == "completed", (first, second)
    assert first.output["metrics"]["seen"] == second.output["metrics"]["seen"] == 0
