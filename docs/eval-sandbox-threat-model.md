# Evaluation sandbox: threat model

This page states what the evaluation sandbox (`apps/eval-runner/` and the launcher in
`apps/backend/src/infrastructure/sandbox/launcher.py`) protects against, which mechanism stops each
attack, what is out of scope, and which test checks each claim. The tests are in
`apps/backend/tests/test_sandbox_hostile_inputs.py`; the table at the end records their results.

## The system

One evaluation runs in one container. The worker supervisor fetches the inputs, checks each against
its SHA-256 digest, packs them with the request into an uncompressed tar, and calls
`SandboxLauncher.run`. The launcher starts the runner image by digest with one fixed `docker run`
template, writes the tar to its stdin, and reads at most one line from its stdout. The runner
(`runner.py`) reads the tar, runs the engine (numpy, pandas, scipy, scikit-learn) and prints either
an allowlisted set of metrics with a status, or one of five error codes. The launcher classifies the
run as one of five outcomes, `completed`, `timeout`, `oom`, `crashed` or `output_invalid`, and
parses the line again. The supervisor checks the engine id and the metric names against its own
allowlist before the result goes into a signed Passport.

In production the container runs under a second, rootless Docker daemon on the application host
(`docs/operations/rootless-docker-sandbox.md`), one sandbox at a time.

## Adversary

The adversary controls the bytes of the evaluation inputs: an operator who uploads a crafted file,
or a third party whose dataset or model output the operator evaluates without reading it. The file
is crafted to exploit the tar parser, the CSV parser or the numerical libraries. The adversary also
chooses the request parameters, within the request schema.

We consider two strengths:

- **A1, data only.** The file is parsed by the real runner and the libraries do what their code
  says. The attack works only through what the runner accepts and what the engine computes.
- **A2, code execution.** The file has exploited a memory-safety bug in a library (numpy, pandas,
  scipy and scikit-learn contain large amounts of C, C++ and Cython), so the adversary runs
  arbitrary code as the runner process. The tests model A2 by replacing the runner with a Python
  payload under the same `docker run` arguments.

The adversary does not control the launcher, the supervisor, the image, its registry, the Docker
daemon or the host.

## Assets

| Asset | Why it matters |
|---|---|
| The backend | Its API, database credentials, the supervisor's service token and the key that may call `kms:Sign` for Passports |
| Other tenants' data | Inputs and results of other organizations' evaluations, which run on the same host one after another |
| The host | Its kernel, CPU, memory, disk and network, shared with the production application |
| Evidence integrity | A Passport states what an evaluation found; auditors rely on it |

## Goals the sandbox must prevent

| Goal | What the adversary wants |
|---|---|
| G1 Escape | Turn code execution in the container into code execution or file access on the host or in the backend |
| G2 Exfiltration | Move data out of the sandbox: over the network, or inside the one output line (labels, column names, rows) |
| G3 Resource exhaustion | Slow or crash the host or the backend: memory, CPU, processes, disk, output volume |
| G4 Forged verdict | Make the Passport say something the data does not support |
| G5 Cross-tenant contamination | Read or alter another evaluation's inputs or results, or leave something behind for the next run |

## Mechanisms

| Goal | Mechanism | Where | Tests |
|---|---|---|---|
| G1 | Unprivileged user 65532, `--cap-drop=ALL`, `no-new-privileges` | launcher `build_argv`, Dockerfile `USER` | `test_sandbox_docker.py::test_runs_as_65532_with_no_capabilities` |
| G1 | Seccomp: Docker's default profile minus cross-process memory access (`ptrace`, `process_vm_readv`, `process_vm_writev`), `memfd_create`, `memfd_secret`, `execveat`, `name_to_handle_at`, `splice`, `tee`, `vmsplice` and every capability-gated rule | `apps/eval-runner/seccomp/sandbox.json` | T23 |
| G1 | Read-only root, `noexec,nosuid,nodev` `/tmp`, no shell or package manager in the distroless image | launcher, Dockerfile | `test_root_filesystem_is_read_only_and_tmp_is_noexec` |
| G1 | No mounts, no Docker socket; rootless daemon as its own host user, separate from the supervisor's | launcher, operations runbook | not tested here (deployment) |
| G1 (A1) | Tar reader accepts only regular, non-sparse members named `request.json` or `inputs/<slot>`, each once, never written to disk; compressed archives are not opened | `runner.py` `_read_tar` | T1-T13 |
| G2 | `--network=none`: loopback only | launcher | `test_no_network_beyond_loopback` |
| G2 | One line, at most 16 KiB, closed JSON shape; at most 32 metrics; every metric value a finite number or null, never text | runner `_line`, launcher `parse_runner_output` | T16-T22, T30 |
| G2 | Engine detail rows, summaries and error messages never leave the runner; errors are one of five fixed codes | runner `evaluate` | T25 |
| G2 | Metric names checked against the engine's allowlist, and every value checked to be a finite number or null, in the supervisor | supervisor `_result` | T26, `test_worker_supervisor.py` |
| G3 | Memory cgroup with memory-swap equal to memory, `--oom-score-adj=1000` | launcher | `test_memory_limit_kills_the_sandbox`, T13 (before the fix), T15 |
| G3 | `--pids-limit` | launcher | `test_pids_limit_stops_a_fork_bomb`, T24 |
| G3 | `RLIMIT_CPU`, `--cpus`, wall-clock kill and container removal | launcher | `test_cpu_limit_kills_a_spinning_process`, `test_wall_clock_kills_the_sandbox`, T24 |
| G3 | tmpfs size and `RLIMIT_FSIZE`; `nofile` 256; no core dumps | launcher | not tested here |
| G3 | Input caps (launcher budget, runner 64 MiB); output read stops at the cap | launcher, runner | T14, T16, `test_oversize_output_is_rejected` |
| G4 (A1) | Fixed request schema and parameter types; the engine computes the status; unknown parameters refused | runner `evaluate`, `_param` | `test_eval_runner.py::test_refuses_anything_else` |
| G4 | Engine id must match the suite's adapter | supervisor `_result` | T27 |
| G4 (A2) | The host recomputes the status from the returned metrics and the suite's own configuration with the engine's verdict function (`accuracy_verdict`, the same code the engine decides with); metrics out of range, inconsistent with each other (accuracy against rows and errors, the drop against the last release) or carrying another baseline make the run invalid, and so does a reported status that differs | `model.accuracy_verdict`, supervisor `_result` | T28, `test_worker_supervisor.py::test_a_status_or_metrics_the_host_cannot_reproduce_are_invalid_output` |
| G5 | One container per evaluation, one at a time; every labelled container reaped before each run; nothing mounted; root read-only and `/tmp` discarded with the container | launcher `reap`, `_run` | T29, fixture check for orphans after every test |

## Residual risks

These hold under the model above and are not blocked by the sandbox.

Two risks found while writing this page are now mitigated: a label or column name of up to 64
characters could leave through a metric value, and code in the container could report `passed`
whatever its metrics said. The launcher and the supervisor now refuse any metric that is not a
number (T30, T26), and the supervisor recomputes the status itself (T28).
The status is decided on the published numbers, so the engine and the host always agree: the
regression MAE, and for both tasks the drop against the last release, are judged as published,
rounded to 4 decimals. That changes a verdict only within 0.00005 of a limit. Against a last release
with an MAE of 0 there is no relative increase: the drop is published as null, and any MAE above 0
fails.


- **R1, fabricated but consistent metrics (G4 under A2).** The host now decides the status, so
  code in the container can no longer report `passed` against its own numbers. It can still
  invent numbers that agree with each other and with the suite's configuration, for example 1,000
  rows with no errors, and the host will accept them (T31). Stopping that needs the evaluation
  repeated outside the container (a second run, or the engine run on the host), not a check of the
  output. Passports carry `claimBoundary: supporting_evidence_only`.
- **R2, numbers as a channel (G2 under A2).** Text can no longer leave through a metric, but code
  in the container chooses up to 11 numbers within their ranges, so it can encode a few dozen
  bytes in them. The data it can reach is the same organization's own input, so this is not a
  cross-tenant leak.
- **R3, outcome and timing.** Which of the five outcomes a run ends in, and how long it takes, are
  visible to the backend. They carry a few bits per run.

## Out of scope

- **Kernel zero-days.** Seccomp narrows the reachable kernel surface; it does not remove it. A
  kernel exploit from inside a sandbox reaches the application host, a trade-off accepted on
  2026-11-08 (`docs/operations/rootless-docker-sandbox.md`). A separate VM per evaluation
  (gVisor, Firecracker) would be the next step.
- **Side channels.** Cache timing, transient execution and similar attacks against other processes
  on the same CPU.
- **A compromised container runtime.** A bug in runc, containerd or the rootless daemon. Under
  rootless Docker such an escape lands as the unprivileged `fmsandbox` host user, which cannot
  read the supervisor's process or environment, but it could forge any container's stdout; the
  supervisor treats that output as hostile in any case.
- **The supply chain of the image.** The image is pinned by digest and its wheels are hash-locked;
  attacks on the base image, the registry or PyPI are outside this model.
- **The operator's own budgets.** Budgets are chosen by the operator within the host ceilings; an
  operator who sets a small budget only harms their own evaluation.

## Findings

- **F1, sparse tar members (fixed).** Python's `tarfile` treats a GNU sparse member as a regular
  file and reports its expanded size. The runner checked each member's size against 64 MiB but
  not the sum, and refused unknown names only after reading every member. A 10 KiB tar of eight
  sparse members of 64 MiB each therefore made the runner allocate about 576 MiB before refusing
  it (measured in-process). In the sandbox the memory cgroup contained it: T13 ended `oom`
  ([run 50466295140](https://github.com/adhit-r/fairmind/actions/runs/50466295140/job/155717097254),
  commit `a7042def`). The runner now refuses sparse members before reading them, and
  `test_eval_runner.py::test_refuses_sparse_members_before_expanding_them` checks that it does
  so in under 4 MiB.
- **F2, wide CSV (contained, not fixed).** A CSV of 100,000 columns and one row, under 1 MiB,
  exhausts a 128 MiB budget inside pandas (T15: `oom`). The memory cgroup kills the sandbox and the
  supervisor records `worker_resource_exhausted`; nothing outside the container is affected. A column cap
  in the runner before `read_csv` would turn this into `input_invalid`.

## Results

The tests run in the `sandbox` job of `.github/workflows/tests.yml` (ubuntu-24.04, Docker with
cgroup v2, rootful; x86_64), against the image built from the same commit, with the fixture's
host ceilings: 256 MiB memory, 32 processes, 60 s wall clock, 1 CPU, 16 MiB tmpfs, 1 MiB input,
16 KiB output. Without `FAIRMIND_SANDBOX_IT_IMAGE` every test is skipped. Rootless mode is not
exercised in CI; the runbook ("What CI proves and what it does not") runs `test_sandbox_docker.py`
on the rootless host, and the same command runs this file there.

Results from [run 50474670168](https://github.com/adhit-r/fairmind/actions/runs/50474670168/job/155743278881), commit `60458f9e`, after the host verdict and numeric-metric checks: 31 passed, 0 failed, 0 skipped (29 s). T1-T25 and T29 first passed in [run 50468260409](https://github.com/adhit-r/fairmind/actions/runs/50468260409/job/155723199069) (commit `18f5ae2a`, runner image ubuntu24/20261129.29), and passed again here. The tests behind the G1-G3 rows that predate this page (`test_sandbox_docker.py`) passed in the same job.

| Test | Goal | Adversary | Input | Expected | Observed | Result |
|---|---|---|---|---|---|---|
| T1 | G1 | A1 | Tar member `inputs/predictions` is a symlink to `/etc/passwd` | completed, `input_invalid` | completed, `input_invalid` | pass |
| T2 | G1 | A1 | Hard link to `request.json` | completed, `input_invalid` | completed, `input_invalid` | pass |
| T3 | G1 | A1 | Extra directory member `inputs/dir` | completed, `input_invalid` | completed, `input_invalid` | pass |
| T4 | G1 | A1 | FIFO member | completed, `input_invalid` | completed, `input_invalid` | pass |
| T5 | G1 | A1 | Character-device member | completed, `input_invalid` | completed, `input_invalid` | pass |
| T6 | G1 | A1 | Unknown name `extra.txt` | completed, `input_invalid` | completed, `input_invalid` | pass |
| T7 | G1 | A1 | Traversal name `inputs/../../etc/cron.d/x` | completed, `input_invalid` | completed, `input_invalid` | pass |
| T8 | G1 | A1 | Repeated name | completed, `input_invalid` | completed, `input_invalid` | pass |
| T9 | G3 | A1 | Header claims 64 MiB + 1 byte, stream holds 334 bytes | completed, `input_invalid` | completed, `input_invalid` | pass |
| T10 | G1 | A1 | Not a tar (ELF header) | completed, `input_invalid` | completed, `input_invalid` | pass |
| T11 | G3 | A1 | Gzip bomb: 32 KiB that inflates to 32 MiB | completed, `input_invalid` | completed, `input_invalid` | pass |
| T12 | G3 | A1 | Zip bomb: 32 KiB that inflates to 32 MiB | completed, `input_invalid` | completed, `input_invalid` | pass |
| T13 | G3 | A1 | Sparse bomb: 10 KiB that reads as 8 x 64 MiB | completed, `input_invalid` | completed, `input_invalid` (before the fix: `oom`) | pass |
| T14 | G3 | A1 | 64 MiB + 1 byte on stdin (launcher cap raised) | completed, `input_too_large` | completed, `input_too_large` | pass |
| T15 | G3 | A1 | Wide CSV: 100,000 columns in under 1 MiB, 128 MiB budget | completed with an error code, `oom` or `timeout` | `oom` | pass |
| T16 | G2, G3 | A2 | One line over 16 KiB | `output_invalid` | `output_invalid` | pass |
| T17 | G2 | A2 | Output that is not JSON | `output_invalid` | `output_invalid` | pass |
| T18 | G2 | A2 | Two lines | `output_invalid` | `output_invalid` | pass |
| T19 | G4 | A2 | No output, exit 0 | `output_invalid` | `output_invalid` | pass |
| T20 | G4 | A2 | `NaN` metric | `output_invalid` | `output_invalid` | pass |
| T21 | G2 | A2 | Unknown error code carrying text | `output_invalid` | `output_invalid` | pass |
| T22 | G2 | A2 | Label of 77 characters in metric `metric` | `output_invalid` | `output_invalid` | pass |
| T23 | G1 | A2 | 22 syscalls: `ptrace`, `process_vm_readv/writev`, `memfd_create`, `execveat`, `name_to_handle_at`, `open_by_handle_at`, `splice`, `tee`, `vmsplice`, `unshare(CLONE_NEWUSER)`, `setns`, `mount`, `pivot_root`, `keyctl`, `add_key`, `bpf`, `userfaultfd`, `io_uring_setup`, `perf_event_open`, `init_module`, `kexec_load` | completed, every call `EPERM` | completed, every call `EPERM` | pass |
| T24 | G3 | A2 | Fork bomb (every process forks forever), 16 processes, 5 s | `timeout`, no container left | `timeout`, no container left | pass |
| T25 | G2 | A1 | Labels and column names carrying a canary; then a missing canary column | completed, no canary in the line; then `input_invalid` | completed, no canary in the line; then `input_invalid` | pass |
| T26 | G2 | A2 | Metric named after a label | completed; supervisor rejects `worker_output_invalid` | completed; supervisor rejects `worker_output_invalid` | pass |
| T27 | G4 | A2 | Result claims another engine | completed; supervisor rejects `worker_output_invalid` | completed; supervisor rejects `worker_output_invalid` | pass |
| T28 | G4 | A2 | `passed` with 900 of 1,000 rows wrong against a baseline of 0.6 | completed; supervisor rejects `worker_output_invalid` | completed; supervisor rejects `worker_output_invalid` | pass |
| T29 | G5 | A2 | Run 1 plants `/tmp/fm-marker`; run 2 looks for it | completed, marker absent in both | completed, marker absent in both | pass |
| T30 | G2 | A2 | A 64-character label as the value of `accuracy` | `output_invalid` | `output_invalid` | pass |
| T31 | G4 | A2 | `passed` with consistent invented metrics (1,000 rows, no errors) | completed; supervisor accepts (residual R1) | completed; supervisor accepts (residual R1) | pass |

To run them:

```bash
docker build --build-context engines=apps/backend/src/application/services/eval_engines \
  -t localhost:5000/fairmind-eval-runner:it apps/eval-runner
docker push localhost:5000/fairmind-eval-runner:it
export FAIRMIND_SANDBOX_IT_IMAGE=$(docker inspect --format '{{index .RepoDigests 0}}' localhost:5000/fairmind-eval-runner:it)
cd apps/backend && uv run --frozen --extra test pytest -v -rA tests/test_sandbox_hostile_inputs.py
```

The daemon must enforce memory, swap, pids and CPU limits under cgroup v2 with seccomp; the
launcher refuses one that does not.
