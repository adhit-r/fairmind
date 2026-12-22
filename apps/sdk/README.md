# fairmind (Python SDK)

A small typed client for the FairMind API: read the release gate, run fairness tests, record monitoring snapshots and attestations. One dependency, `httpx`.

```bash
pip install fairmind          # or: uv add fairmind; from a checkout: pip install ./apps/sdk
export FAIRMIND_API_URL=https://fairmind.example.com
export FAIRMIND_API_KEY=...   # minted at POST /api/v1/auth/api-keys
```

```python
from fairmind import FairMind, FairMindError

fm = FairMind()  # reads FAIRMIND_API_URL and FAIRMIND_API_KEY

system = fm.systems()[0]["id"]
run = fm.run_fairness(system, "predictions.csv", outcome="repaid", prediction="approved", attributes=["gender", "region"])
gate = run["gate"]
print(gate["verdict"], gate["confidence"])
for check in gate["checks"]:
    print(check["label"], check["state"])
```

## Check the intended release in CI

This example assumes a strict pipeline that needs a fresh passing fairness run and human approval. Save the `evidenceId` returned by the successful upload with the candidate build. Stop the job if the upload fails. After review, have CI compare the stored ID with the current check for that same system.

```python
import os
from fairmind import FairMind

system = os.environ["SYSTEM_ID"]
expected = os.environ["FAIRNESS_EVIDENCE_ID"]
with FairMind() as fm:
    gate = fm.gate(system)
checks = gate.get("checks", [])
fairness = next((c for c in checks if c["key"] == "fairness"), None)
if not expected or not fairness or fairness.get("evidenceId") != expected:
    raise SystemExit("The gate does not reference this build's fairness result")
if fairness.get("state") != "proven" or any(c.get("fails") or c.get("stale") for c in checks):
    raise SystemExit("Review the failing, stale or unproven result")
if gate.get("verdict") != "go" or gate.get("approvalStatus") != "approved":
    raise SystemExit("A go verdict and approval are both required")
```

The release pipeline owns deployment and rollback. Run the check again immediately before deployment. A check can have strong evidence (`state=proven`) and still fail (`fails=true`). A low-risk system can therefore have a conditional verdict even with a measured failure. The example deliberately stops on that verdict. Approval status is a separate system-level decision. Keep the reviewed build and evidence identifiers in the release record.

## Methods

| Method | Endpoint |
| --- | --- |
| `systems()` | `GET /systems` |
| `gate(system_id)` | `GET /systems/{id}/gate` |
| `clause_map(system_id, frameworks=None)` | `GET /systems/{id}/clause-map`; `frameworks` (for example `["EUAIA", "ISO42001"]`) filters the result |
| `seals(system_id)` | `GET /systems/{id}/seals` |
| `inspect_csv(system_id, path)` | `POST /systems/{id}/fairness-runs/inspect` |
| `run_fairness(system_id, path, *, outcome, attributes, prediction=None, score=None, favorable_label=None)` | `POST /systems/{id}/fairness-runs` |
| `fairness_runs(system_id)` | `GET /systems/{id}/fairness-runs` |
| `run_monitoring(system_id, path, *, attributes, prediction=None, score=None, favorable_label=None)` | `POST /systems/{id}/monitoring-runs` |
| `monitoring_runs(system_id)` | `GET /systems/{id}/monitoring-runs` |
| `attest(system_id, check, statement, reference=None)` | `POST /systems/{id}/attestations` |
| `evaluations(query=None, pillar=None)` | `GET /api/v1/packs/evaluations` |
| `evaluation_engine(evaluation_id)` | `GET /api/v1/packs/evaluations/{id}/engine`: the files and params it takes |
| `run_evaluation(system_id, evaluation_id, files=None, params=None, live=False, source="upload")` | `POST /api/v1/packs/evaluations/{id}/runs`; waits for behaviour-test jobs and returns the stored run |
| `evaluation_runs(evaluation_id, system_id=None)` | `GET /api/v1/packs/evaluations/{id}/runs` |

The evaluation methods act in the organisation from `FAIRMIND_ORG_ID`, or the key's first organisation when it is unset.

`attributes` is a list or a comma-separated string. `run_fairness` and `run_monitoring` need `prediction` (a 0/1 column) or `score` (a 0 to 1 column). Responses are plain dicts typed with `TypedDict`s (`Gate`, `GateCheck`, `ClauseMap`, `FairnessRun`, `MonitoringRun`, ...).

Every failure raises `FairMindError` with `status_code` (`None` when the server could not be reached) and `message` (the server's `detail` when it sent one).

## Tests

```bash
cd apps/sdk && uv run --with pytest pytest -q -p no:cacheprovider tests
```
