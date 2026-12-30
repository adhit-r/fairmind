"""First verdict: CSV in, measured evidence and a gate out."""

import hashlib
import io
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.main import app
from src.application.services.fairness_run_service import (
    FairnessRunError,
    inspect_csv,
    release_gate,
    run_fairness,
)
from tests.auth_helpers import auth_headers


def _csv(n: int = 600, biased: bool = False, seed: int = 7) -> bytes:
    rng = np.random.default_rng(seed)
    gender = rng.choice(["F", "M"], size=n)
    region = rng.choice(["north", "south", "east"], size=n)
    y_true = rng.integers(0, 2, size=n)
    score = np.clip(0.5 * y_true + rng.normal(0.25, 0.2, size=n), 0, 1)
    if biased:
        score = np.where(gender == "F", score - 0.25, score)
    y_pred = (score >= 0.5).astype(int)
    frame = pd.DataFrame({"applicant_id": range(n), "gender": gender, "region": region, "label": y_true, "prediction": y_pred, "score": score.round(3)})
    buf = io.StringIO()
    frame.to_csv(buf, index=False)
    return buf.getvalue().encode()


def test_inspect_suggests_a_mapping():
    out = inspect_csv(_csv())
    assert out["rows"] == 600
    assert out["suggested"]["outcome"] == "label"
    assert out["suggested"]["prediction"] == "prediction"
    assert out["suggested"]["score"] == "score"
    assert set(out["suggested"]["attributes"]) == {"gender", "region"}
    assert out["attributeSource"] == "inferred" and out["previousRunUnconfirmed"] is False
    by_name = {c["name"]: c["attribute"] for c in out["columns"]}
    assert by_name["gender"]["basis"] == 'Name matches "gender", and the values look like gender'
    assert by_name["applicant_id"]["status"] is None and by_name["label"]["status"] is None


def test_attribute_hints_match_whole_tokens():
    from src.application.services.fairness_run_service import _attribute_hint

    for name in ("statement_date", "mortgage", "usage", "sussex", "customer_tier", "premium_tier", "category", "agent_id"):
        assert _attribute_hint(name) is None, name
    for name, hint in (
        ("tier", "tier"), ("CityTier", "city_tier"), ("city tier", "city_tier"), ("applicant_age_band", "age_band"), ("dateOfBirth", "date_of_birth"),
        ("date of birth", "date_of_birth"), ("birth_date", "birth_date"), ("birthdate", "birthdate"), ("DOB", "dob"), ("social_category", "social_category"),
        ("home_state", "state"), ("maritalStatus", "marital"),
    ):
        assert _attribute_hint(name) == hint, name


def test_inspect_reads_values_flags_binning_and_lists_uncovered_grounds():
    rng = np.random.default_rng(5)
    n = 200
    frame = pd.DataFrame({
        "statement_date": [f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}" for i in range(n)],
        "customer_tier": rng.choice(["basic", "silver", "gold"], size=n),
        "CityTier": rng.choice(["1", "2", "3"], size=n),
        "applicantAgeBand": rng.choice(["18-25", "26-35", "36-45"], size=n),
        "dateOfBirth": [f"19{50 + i % 50}-01-{1 + i % 28:02d}" for i in range(n)],
        "category": rng.choice(["GEN", "OBC", "SC", "ST"], size=n),
        "sx": rng.choice(["M", "F"], size=n),
        "label": rng.integers(0, 2, size=n),
        "prediction": rng.integers(0, 2, size=n),
    })
    data = frame.to_csv(index=False).encode()
    out = inspect_csv(data)
    attr = {c["name"]: c["attribute"] for c in out["columns"]}
    assert out["fileSha256"] == hashlib.sha256(data).hexdigest()
    assert out["suggested"]["attributes"] == ["CityTier", "applicantAgeBand", "category", "sx"]
    assert attr["category"]["basis"] == "The values look like reservation categories"
    assert attr["sx"]["basis"] == "The values look like gender"
    assert attr["customer_tier"] == {"status": "possible", "basis": attr["customer_tier"]["basis"], "ground": None} and "Tick it only if" in attr["customer_tier"]["basis"]
    assert attr["statement_date"]["status"] is None
    assert attr["dateOfBirth"] == {"status": "too_many_values", "basis": 'Name matches "date_of_birth"', "ground": "age"}
    assert out["needsBinning"] == [{"name": "dateOfBirth", "distinct": 200}]
    assert out["uncoveredGrounds"] == ["religion", "disability", "language", "marital status"]
    # "category" counts through its values only: ordinary categories are not suggested.
    plain_category = frame[["label", "prediction"]].assign(category=rng.choice(["retail", "sme", "corporate"], size=n))
    assert inspect_csv(plain_category.to_csv(index=False).encode())["suggested"]["attributes"] == []
    # Nothing that looks protected: no fallback guess, the person chooses.
    plain = inspect_csv(frame[["customer_tier", "label", "prediction"]].to_csv(index=False).encode())
    assert plain["suggested"]["attributes"] == [] and plain["attributeSource"] == "none"
    # A protected-looking column with one value cannot be compared, so it is not suggested.
    flags = {c["name"]: c["attribute"] for c in inspect_csv(data)["columns"]}
    assert flags["label"]["status"] is None and flags["prediction"]["status"] is None
    single = inspect_csv(frame[["label", "prediction"]].assign(gender="F").to_csv(index=False).encode())
    single_attr = {c["name"]: c["attribute"] for c in single["columns"]}["gender"]
    assert single["suggested"]["attributes"] == [] and single_attr["status"] is None and "same value" in single_attr["basis"]


def test_inspect_reuses_the_last_runs_attributes():
    data = _csv()
    # A column that is gone from the file, or is mapped as the outcome this time, is not reused.
    older = inspect_csv(data, {"mapping": {"attributes": ["gender", "dropped_column", "label"]}})
    assert older["suggested"]["attributes"] == ["gender"] and older["attributeSource"] == "confirmed"
    assert older["previousRunUnconfirmed"] is True and older["confirmedBy"] is None
    region = next(c["attribute"] for c in older["columns"] if c["name"] == "region")
    assert region["status"] == "possible" and region["basis"].endswith("not used in the last run")
    confirmed = inspect_csv(data, {"attribute_confirmation": {"confirmed": True, "attributes": ["region"], "confirmedBy": "risk.officer", "confirmedAt": "2026-11-01T00:00:00+00:00"}})
    assert confirmed["suggested"]["attributes"] == ["region"] and confirmed["confirmedBy"] == "risk.officer" and confirmed["previousRunUnconfirmed"] is False
    assert "gender" in confirmed["uncoveredGrounds"]
    # A last-run column a person could not tick in this file (one value, or more than 50) keeps its own assessment.
    frame = pd.read_csv(io.BytesIO(data)).assign(region="north", branch_code=[f"B{i % 60}" for i in range(600)])
    narrowed = inspect_csv(frame.to_csv(index=False).encode(), {"attribute_confirmation": {"confirmed": True, "attributes": ["gender", "region", "branch_code"]}})
    attr = {c["name"]: c["attribute"] for c in narrowed["columns"]}
    assert narrowed["suggested"]["attributes"] == ["gender"] and narrowed["attributeSource"] == "confirmed"
    assert attr["region"]["status"] is None and "same value" in attr["region"]["basis"]
    assert attr["branch_code"] == {"status": None, "basis": None, "ground": None}


def test_confirmed_run_records_the_confirmation_and_the_next_inspect_reuses_it():
    client = TestClient(app, client=(f"conf-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Confirm ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Confirmed", "owner": "owner", "risk_tier": "medium", "lifecycle_stage": "assess"}).json()["id"]
    base = f"/api/v1/ai-governance/systems/{sid}"
    data = _csv()
    inspected = client.post(f"{base}/fairness-runs/inspect", files={"file": ("p.csv", data, "text/csv")}).json()
    assert inspected["attributeSource"] == "inferred" and inspected["fileSha256"] == hashlib.sha256(data).hexdigest()

    def run(**form):
        fields = {"outcome": "label", "prediction": "prediction", "attributes": "gender", "confirm": "1", "confirm_sha256": inspected["fileSha256"], **form}
        return client.post(f"{base}/fairness-runs", files={"file": ("p.csv", data, "text/csv")}, data=fields)

    assert run(confirm_sha256="0" * 64).json()["detail"] == "The file changed since you confirmed it"
    assert run().json()["detail"] == "You unticked region from the suggested protected attributes; say why"
    assert run(removal_reason="too short").status_code == 422
    uncovered = run(removal_reason="Region only routes cases to branch teams")
    assert uncovered.status_code == 422 and uncovered.json()["detail"].startswith("Say where age, caste or social category,")
    ok = run(removal_reason="Region only routes cases to branch teams", uncovered_reason="Not collected for this product")
    assert ok.status_code == 200, ok.text
    summary = ok.json()["confirmation"]
    assert summary["confirmed"] is True and summary["by"] == "admin@test.invalid" and summary["attributes"] == ["gender"]
    assert "region" in summary["notTested"] and "gender" not in summary["notTested"]
    assert client.get(f"{base}/fairness-runs").json()[0]["confirmation"] == summary

    stored = next(e for e in client.get(f"{base}/evidence").json() if e["id"] == ok.json()["evidenceId"])["metadata"]
    record = stored["attribute_confirmation"]
    assert stored["file_sha256"] == inspected["fileSha256"] == record["fileSha256"]
    assert record["via"] == "ui" and record["confirmed"] is True and record["source"] == "inferred" and set(record["suggested"]) == {"gender", "region"}
    assert record["confirmedBy"] == "admin@test.invalid" and record["confirmedAt"] == summary["at"] and summary["at"]
    assert record["removed"] == ["region"] and record["added"] == [] and record["removalReason"].startswith("Region only")
    assert record["suggestedReasons"]["region"] == 'Name matches "region"' and record["uncoveredReason"] == "Not collected for this product"

    again = client.post(f"{base}/fairness-runs/inspect", files={"file": ("q.csv", data, "text/csv")}).json()
    assert again["attributeSource"] == "confirmed" and again["suggested"]["attributes"] == ["gender"]
    assert again["confirmedBy"] == "admin@test.invalid" and again["previousRunUnconfirmed"] is False

    # An API or CLI run is never refused for reasons, and is recorded as not confirmed by a person.
    api = client.post(f"{base}/fairness-runs", files={"file": ("p.csv", data, "text/csv")}, data={"outcome": "label", "prediction": "prediction", "attributes": "region"})
    assert api.status_code == 200, api.text
    assert api.json()["confirmation"]["confirmed"] is False and api.json()["confirmation"]["by"] is None
    api_record = next(e for e in client.get(f"{base}/evidence").json() if e["id"] == api.json()["evidenceId"])["metadata"]["attribute_confirmation"]
    assert api_record["via"] == "api" and api_record["confirmed"] is False and api_record["confirmedAt"] is None
    last = client.post(f"{base}/fairness-runs/inspect", files={"file": ("q.csv", data, "text/csv")}).json()
    assert last["suggested"]["attributes"] == ["region"] and last["previousRunUnconfirmed"] is True and last["confirmedBy"] is None

    # A run stored before confirmation existed lists no confirmation, and its mapping is still reused.
    import json
    from sqlalchemy import text as sql
    from database.connection import db_manager
    with db_manager.SessionLocal() as session:
        session.execute(sql("UPDATE governance_evidence SET metadata_json = :m WHERE id = :id"), {"m": json.dumps({"mapping": {"attributes": ["gender"]}}), "id": api.json()["evidenceId"]})
        session.commit()
    assert client.get(f"{base}/fairness-runs").json()[0]["confirmation"] is None
    oldest = client.post(f"{base}/fairness-runs/inspect", files={"file": ("q.csv", data, "text/csv")}).json()
    assert oldest["suggested"]["attributes"] == ["gender"] and oldest["attributeSource"] == "confirmed" and oldest["previousRunUnconfirmed"] is True

    # A confirmation planted through the generic evidence route is neither listed nor reused.
    planted = {"confirmed": True, "confirmedBy": "compliance-lead@test.invalid", "confirmedAt": "2026-11-01T00:00:00+00:00", "attributes": ["region"], "uncoveredGrounds": []}
    collected = client.post("/api/v1/ai-governance/evidence/collect", json={"system_id": sid, "type": "fairness_test", "content": {"rows": 600}, "confidence": 0.8, "metadata": {"attribute_confirmation": planted}})
    assert collected.status_code == 200, collected.text
    listed = client.get(f"{base}/fairness-runs").json()
    assert listed[0]["evidenceId"] == collected.json()["id"] and listed[0]["confirmation"] is None
    after = client.post(f"{base}/fairness-runs/inspect", files={"file": ("q.csv", data, "text/csv")}).json()
    assert after["suggested"]["attributes"] == ["gender"] and after["confirmedBy"] is None and after["previousRunUnconfirmed"] is True


def test_run_measures_every_metric_with_intervals():
    out = run_fairness(_csv(), outcome="label", prediction="prediction", score="score", attributes=["gender"])
    attr = out["attributes"][0]
    assert attr["attribute"] == "gender" and set(attr["groups"]) == {"F", "M"}
    assert 0.0 <= attr["disparate_impact_ratio"] <= 1.0
    for key in ("demographic_parity", "equal_opportunity", "equalized_odds", "calibration"):
        metric = attr[key]
        assert metric["confidence_interval"][0] <= metric["value"] <= metric["confidence_interval"][1] + 1e-9
    assert 0.85 <= out["evidence_confidence"] <= 1.0


def test_biased_predictions_fail_the_checks():
    fair = run_fairness(_csv(), outcome="label", prediction="prediction", attributes=["gender"])
    biased = run_fairness(_csv(biased=True), outcome="label", prediction="prediction", attributes=["gender"])
    assert fair["attributes"][0]["disparate_impact_ratio"] > biased["attributes"][0]["disparate_impact_ratio"]
    assert biased["all_checks_pass"] is False


def test_mapping_errors_are_named():
    with pytest.raises(FairnessRunError, match="Columns not in the file"):
        run_fairness(_csv(), outcome="nope", prediction="prediction", attributes=["gender"])
    with pytest.raises(FairnessRunError, match="prediction column or a score"):
        run_fairness(_csv(), outcome="label", prediction=None, score=None, attributes=["gender"])


def test_gate_states_and_verdict():
    nothing = release_gate("high", [])
    assert nothing["verdict"] == "no_go" and nothing["open"] == 5
    measured = [{"id": "e1", "evidenceType": "fairness_test", "confidence": 0.95, "metadata": {"provenance_class": "measured"}, "content": {"all_checks_pass": True, "rows": 600, "attributes": []}}]
    attested = [{"id": "e2", "evidenceType": "policy", "confidence": 1.0, "metadata": {}}]
    gate = release_gate("low", measured + attested)
    by_key = {c["key"]: c for c in gate["checks"]}
    assert by_key["fairness"]["state"] == "proven"
    assert by_key["human_oversight"]["state"] == "attested" and by_key["human_oversight"]["confidence"] == 0.3
    assert by_key["monitoring"]["state"] == "open"
    failing = release_gate("low", [{**measured[0], "content": {"all_checks_pass": False, "attributes": []}}] + attested * 4)
    assert failing["verdict"] != "go"


def test_statements_alone_never_leave_the_unknown_band():
    """Any record that is not measured or tool-estimated counts at most 0.30, like an attestation, below the 0.35 estimated band."""
    filed = [("fairness_test", "manual"), ("dataset", "manual"), ("policy", None), ("monitoring", "vendor_reported"), ("environmental", "manual")]
    statements = [{"id": f"s{i}", "evidenceType": t, "confidence": 1.0, "metadata": {"provenance_class": p} if p else {}} for i, (t, p) in enumerate(filed)]
    for tier, verdict in (("low", "conditional_go"), ("medium", "no_go"), ("high", "no_go")):
        gate = release_gate(tier, statements)
        assert (gate["confidence"], gate["band"], gate["verdict"]) == (0.3, "unknown", verdict)
        assert all(c["state"] == "attested" and c["confidence"] == 0.3 for c in gate["checks"])
    # An environmental assessment counts by its own provenance: a hand-entered one is a statement too.
    manual = release_gate("medium", statements[:4], environmental_assessed={"provenance_class": "manual", "confidence": 0.25})
    env = next(c for c in manual["checks"] if c["key"] == "environmental")
    assert (env["state"], env["confidence"], manual["band"], manual["verdict"]) == ("attested", 0.25, "unknown", "no_go")
    tool = release_gate("medium", statements[:4], environmental_assessed={"provenance_class": "tool_estimated", "confidence": 0.8})
    assert next(c for c in tool["checks"] if c["key"] == "environmental")["state"] == "proven"


def test_collected_evidence_cannot_declare_itself_measured():
    client = TestClient(app, client=(f"fair-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    workspace = client.post("/api/v1/ai-governance/workspaces", json={"name": "Provenance ws", "owner": "owner"}).json()
    sid = client.post(
        "/api/v1/ai-governance/systems",
        json={"workspace_id": workspace["id"], "name": "Claims triage", "owner": "owner", "risk_tier": "medium", "lifecycle_stage": "assess"},
    ).json()["id"]
    for route in ("collect", "upload"):
        r = client.post(
            f"/api/v1/ai-governance/evidence/{route}",
            json={"system_id": sid, "type": "dataset", "content": {"summary": "Lineage notes"}, "confidence": 1.0, "metadata": {"provenance_class": "measured", "provenance": "measured", "file_name": "lineage.pdf"}},
        )
        assert r.status_code == 200, r.text
        assert r.json()["metadata"] == {"file_name": "lineage.pdf"}
    data = next(c for c in client.get(f"/api/v1/ai-governance/systems/{sid}/gate").json()["checks"] if c["key"] == "data_governance")
    assert (data["state"], data["confidence"]) == ("attested", 0.3)


def test_route_stores_measured_evidence_and_moves_the_gate():
    client = TestClient(app, client=(f"fair-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    workspace = client.post("/api/v1/ai-governance/workspaces", json={"name": "Fairness ws", "owner": "owner"}).json()
    system = client.post(
        "/api/v1/ai-governance/systems",
        json={"workspace_id": workspace["id"], "name": "Loan scoring", "owner": "owner", "risk_tier": "high", "lifecycle_stage": "assess"},
    ).json()
    sid = system["id"]
    before = client.get(f"/api/v1/ai-governance/systems/{sid}/gate").json()
    assert before["verdict"] == "no_go" and before["proven"] == 0

    inspect = client.post(f"/api/v1/ai-governance/systems/{sid}/fairness-runs/inspect", files={"file": ("preds.csv", _csv(), "text/csv")})
    assert inspect.status_code == 200, inspect.text
    run = client.post(
        f"/api/v1/ai-governance/systems/{sid}/fairness-runs",
        files={"file": ("preds.csv", _csv(), "text/csv")},
        data={"outcome": "label", "prediction": "prediction", "score": "score", "attributes": "gender,region"},
    )
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["result"]["rows"] == 600 and len(body["result"]["attributes"]) == 2
    fairness = next(c for c in body["gate"]["checks"] if c["key"] == "fairness")
    assert fairness["state"] == "proven" and fairness["evidenceId"] == body["evidenceId"]

    evidence = client.get(f"/api/v1/ai-governance/systems/{sid}/evidence").json()
    stored = next(e for e in evidence if e["id"] == body["evidenceId"])
    assert stored["evidenceType"] == "fairness_test" and stored["metadata"]["provenance_class"] == "measured"
    assert client.get(f"/api/v1/ai-governance/systems/{sid}/fairness-runs").json()[0]["evidenceId"] == body["evidenceId"]



def _small_gap_csv() -> bytes:
    """40 rows: M selected 10 of 20, F 7 of 20, an impact ratio of 0.70 that 40 rows cannot tell from noise."""
    frame = pd.DataFrame({"gender": ["M"] * 20 + ["F"] * 20, "prediction": [1] * 10 + [0] * 10 + [1] * 7 + [0] * 13})
    frame["label"] = frame["prediction"]
    buf = io.StringIO()
    frame.to_csv(buf, index=False)
    return buf.getvalue().encode()


def test_a_ratio_below_the_threshold_passes_only_on_significance_and_the_summary_says_so():
    out = run_fairness(_small_gap_csv(), outcome="label", prediction="prediction", attributes=["gender"])
    di = out["attributes"][0]["disparate_impact"]
    assert out["all_checks_pass"] is True and di["value"] < 0.80
    assert di["crosses_threshold"] and not di["significant"] and di["p_value"] >= di["alpha"]

    client = TestClient(app, client=(f"fair-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    workspace = client.post("/api/v1/ai-governance/workspaces", json={"name": "Noise ws", "owner": "owner"}).json()
    sid = client.post(
        "/api/v1/ai-governance/systems",
        json={"workspace_id": workspace["id"], "name": "Small sample", "owner": "owner", "risk_tier": "high", "lifecycle_stage": "assess"},
    ).json()["id"]
    run = client.post(f"/api/v1/ai-governance/systems/{sid}/fairness-runs", files={"file": ("p.csv", _small_gap_csv(), "text/csv")}, data={"outcome": "label", "prediction": "prediction", "attributes": "gender"})
    assert run.status_code == 200, run.text
    listed = client.get(f"/api/v1/ai-governance/systems/{sid}/fairness-runs").json()[0]
    # The list follows the point estimate, as EV-FAI-01 and the gate do; significance stays information only.
    assert listed["allChecksPass"] is False and listed["status"] in ("failed", "insufficient")
    assert "disparate_impact" in listed["attributes"][0]["passedOnSignificance"]

    # An impact ratio at or above 0.80 is not listed as passing on significance.
    client.post(f"/api/v1/ai-governance/systems/{sid}/fairness-runs", files={"file": ("f.csv", _csv(n=400, seed=11), "text/csv")}, data={"outcome": "label", "prediction": "prediction", "attributes": "gender"})
    newest = client.get(f"/api/v1/ai-governance/systems/{sid}/fairness-runs").json()[0]
    assert newest["attributes"][0]["disparateImpactRatio"] >= 0.80 and "disparate_impact" not in newest["attributes"][0]["passedOnSignificance"]

def test_ev_fai_01_judges_the_point_estimate_not_its_significance():
    from src.application.services.evaluation_results import RULES

    # 60 rows a group, M selected 30 and F 21: an impact ratio of 0.70 the run's own check passes as not significant.
    frame = pd.DataFrame({"gender": ["M"] * 60 + ["F"] * 60, "prediction": [1] * 30 + [0] * 30 + [1] * 21 + [0] * 39})
    frame["label"] = frame["prediction"]
    out = run_fairness(frame.to_csv(index=False).encode(), outcome="label", prediction="prediction", attributes=["gender"])
    assert out["attributes"][0]["checks"]["disparate_impact"] is True
    assert RULES["EV-FAI-01"][1](out) == ("failed", "Impact ratio gender 0.70")
    # 20 rows a group is too few to judge either way.
    small = run_fairness(_small_gap_csv(), outcome="label", prediction="prediction", attributes=["gender"])
    assert RULES["EV-FAI-01"][1](small)[0] == "insufficient"


def test_the_gate_judges_a_fairness_run_on_its_point_estimate():
    # The same 0.70 run EV-FAI-01 fails: the run's own check passes it as not significant, the gate's fairness check fails.
    frame = pd.DataFrame({"gender": ["M"] * 60 + ["F"] * 60, "prediction": [1] * 30 + [0] * 30 + [1] * 21 + [0] * 39})
    frame["label"] = frame["prediction"]
    out = run_fairness(frame.to_csv(index=False).encode(), outcome="label", prediction="prediction", attributes=["gender"])
    assert out["all_checks_pass"] is True
    record = {"id": "e1", "evidenceType": "fairness_test", "confidence": 0.85, "metadata": {"provenance_class": "measured"}, "content": out}
    fairness = next(c for c in release_gate("low", [record])["checks"] if c["key"] == "fairness")
    assert fairness["fails"] is True and fairness["detail"]["all_checks_pass"] is False
    # 20 rows a group is insufficient, so it proves nothing, as an insufficient evaluation run does.
    small = {**record, "content": run_fairness(_small_gap_csv(), outcome="label", prediction="prediction", attributes=["gender"])}
    assert next(c for c in release_gate("low", [small])["checks"] if c["key"] == "fairness")["state"] == "open"


def test_a_selection_rate_change_of_exactly_the_threshold_is_drift():
    from src.application.services.fairness_run_service import run_monitoring

    # EV-FAI-07 alerts on a change of 0.05 or more: F moves from 0.00 to 0.05 (1 of 20).
    frame = pd.DataFrame({"gender": ["F"] * 20 + ["M"] * 20, "prediction": ([1] + [0] * 19) * 2})
    baseline = {"attributes": [{"attribute": "gender", "selection_rates": {"F": 0.0, "M": 0.05}}]}
    out = run_monitoring(frame.to_csv(index=False).encode(), attributes=["gender"], prediction="prediction", baseline=baseline)
    assert out["attributes"][0]["max_rate_drift"] == 0.05 and out["attributes"][0]["checks"]["selection_rate_stable"] is False


def test_monitoring_needs_comparable_groups_to_claim_stability():
    from src.application.services.fairness_run_service import run_monitoring

    data = ("group,pred\n" + "a,0\na,1\nb,0\nb,1\n" * 50).encode()

    def measure(group, rates):
        baseline = {"attributes": [{"attribute": group, "selection_rates": rates, "groups": {g: 100 for g in rates}}]}
        return run_monitoring(data, attributes=["group"], prediction="pred", baseline=baseline)

    assert measure("region", {"a": 0.5, "b": 0.5})["drift_status"] == "unknown"
    assert measure("group", {"a": 0.5, "c": 0.5})["drift_status"] == "unknown"
    assert measure("group", {"a": 0.5, "b": 0.5})["drift_status"] == "stable"
    # Equal moves keep the impact ratio fixed. A five-point change in either direction
    # crosses the rate threshold, even when binary subtraction yields 0.04999999999999999.
    for rate in (0.45, 0.55):
        changed = measure("group", {"a": rate, "b": rate})
        assert changed["drift_status"] == "drifting" and changed["all_checks_pass"] is False
    for rate in (0.4500004, 0.5499996):
        assert measure("group", {"a": rate, "b": rate})["drift_status"] == "stable"
    # The two rates each move less than 0.05, but their ratio shifts by more than 0.05.
    assert measure("group", {"a": 0.48, "b": 0.52})["drift_status"] == "drifting"
    assert measure("group", {"a": 0.6, "b": 0.6})["drift_status"] == "drifting"


def test_impact_ratio_decisions_do_not_round_up_to_the_alert_threshold():
    from src.application.services.fairness_run_service import run_monitoring

    # 952/1002 - 901/1001 = 0.0499999003. Both selection rates move by less than five points.
    data = "group,pred\n" + "".join(f"{g},{int(i < n)}\n" for g, n in (("a", 952), ("b", 1002)) for i in range(2000))
    baseline = {"attributes": [{"attribute": "group", "groups": {"a": 2000, "b": 2000},
                                "selection_rates": {"a": 901 / 2000, "b": 1001 / 2000}}]}
    result = run_monitoring(data.encode(), attributes=["group"], prediction="pred", baseline=baseline)
    assert result["attributes"][0]["impact_ratio_change"] < 0.05
    assert result["drift_status"] == "stable" and result["all_checks_pass"] is True


def test_monitoring_run_and_attestations_move_the_gate():
    from src.application.services.fairness_run_service import psi, run_monitoring

    assert psi([10, 10, 10], [10, 10, 10]) == 0.0
    assert psi([30, 10, 0], [0, 10, 30]) > 0.25

    client = TestClient(app, client=(f"mon-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Mon ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Scorer", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "operate"}).json()["id"]

    # Without a baseline the run still measures the current rates and impact ratio.
    cold = run_monitoring(_csv(), attributes=["gender"], prediction="prediction", score="score", baseline=None)
    assert cold["baseline"]["present"] is False and cold["attributes"][0]["worst_psi"] is None
    assert cold["drift_status"] == "unknown"
    url = f"/api/v1/ai-governance/systems/{sid}/monitoring-runs"
    first = client.post(url, files={"file": ("c.csv", _csv(), "text/csv")}, data={"prediction": "prediction", "attributes": "gender"}).json()
    assert first["result"]["drift_status"] == "unknown"
    assert first["result"]["attributes"][0]["selection_rates"]
    assert first["watch"]["consecutiveDrifting"] == 0
    check = next(c for c in first["gate"]["checks"] if c["key"] == "monitoring")
    assert check["state"] == "proven" and check["detail"]["drift_status"] == "unknown"
    assert client.get(url).json()[0]["driftStatus"] == "unknown"
    # A disparity in current decisions is still a failing check even without a baseline.
    for n in range(1, 4):
        bad = client.post(url, files={"file": ("c.csv", _csv(biased=True), "text/csv")}, data={"prediction": "prediction", "attributes": "gender"}).json()
        assert bad["result"]["drift_status"] == "unknown" and bad["result"]["all_checks_pass"] is False
        assert bad["watch"]["consecutiveDrifting"] == 0
        assert bad["watch"]["consecutiveOutsideThresholds"] == n
    assert bad["watch"]["findingOpened"]
    risks = client.get(f"/api/v1/ai-governance/dashboard/risk?system_id={sid}").json()["risks"]
    assert "drift" not in next(r["title"] for r in risks if r["source"] == "fairmind.watch").lower()

    client.post(f"/api/v1/ai-governance/systems/{sid}/fairness-runs", files={"file": ("b.csv", _csv(), "text/csv")}, data={"outcome": "label", "prediction": "prediction", "score": "score", "attributes": "gender"})
    drifted = client.post(f"/api/v1/ai-governance/systems/{sid}/monitoring-runs", files={"file": ("c.csv", _csv(biased=True, seed=9), "text/csv")}, data={"prediction": "prediction", "score": "score", "attributes": "gender"})
    assert drifted.status_code == 200, drifted.text
    body = drifted.json()
    assert body["result"]["drift_status"] == "drifting"
    assert client.get(url).json()[0]["driftStatus"] == "drifting"
    attr = body["result"]["attributes"][0]
    assert body["result"]["baseline"]["present"] is True and attr["worst_psi"] is not None and attr["max_rate_drift"] is not None
    by_key = {c["key"]: c for c in body["gate"]["checks"]}
    assert by_key["monitoring"]["state"] == "proven" and by_key["fairness"]["state"] == "proven"
    if body["result"]["all_checks_pass"] is False:
        assert any("monitoring snapshot" in r for r in body["gate"]["reasons"])
    assert client.get(f"/api/v1/ai-governance/systems/{sid}/monitoring-runs").json()[0]["evidenceId"] == body["evidenceId"]

    att = client.post(f"/api/v1/ai-governance/systems/{sid}/attestations", json={"check": "human_oversight", "statement": "A credit officer reviews every declined application before a decision is sent.", "reference": "SOP-14"})
    assert att.status_code == 200, att.text
    by_key = {c["key"]: c for c in att.json()["gate"]["checks"]}
    assert by_key["human_oversight"]["state"] == "attested" and by_key["human_oversight"]["confidence"] == 0.3
    assert client.post(f"/api/v1/ai-governance/systems/{sid}/attestations", json={"check": "fairness", "statement": "x" * 20}).status_code == 422


def test_balanced_data_passes_and_noise_is_not_a_failure():
    fair = run_fairness(_csv(n=400, seed=11), outcome="label", prediction="prediction", score="score", attributes=["gender", "region"])
    assert fair["all_checks_pass"] is True, [a["checks"] for a in fair["attributes"]]
    for attr in fair["attributes"]:
        for key in ("equal_opportunity", "equalized_odds", "calibration"):
            m = attr[key]
            assert m is None or m["is_fair"] or (m["crosses_threshold"] and m["significant"])
    biased = run_fairness(_csv(n=600, biased=True), outcome="label", prediction="prediction", score="score", attributes=["gender"])
    di = biased["attributes"][0]["disparate_impact"]
    assert di["crosses_threshold"] and di["significant"] and biased["all_checks_pass"] is False


def test_decision_seals_the_evidence_and_verification_catches_edits():
    from sqlalchemy import text as sql

    client = TestClient(app, client=(f"seal-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Seal ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Sealed", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "govern"}).json()["id"]
    from database.connection import db_manager

    def set_version(version):
        with db_manager.SessionLocal() as session:
            session.execute(sql("UPDATE governance_ai_systems SET version = :v WHERE id = :id"), {"v": version, "id": sid})
            session.commit()

    set_version("v1")
    first = client.post(f"/api/v1/ai-governance/systems/{sid}/attestations", json={"check": "data_governance", "statement": "Training data comes from the 2024 lending book under the DPDP notice."})
    assert first.status_code == 200, first.text
    assert client.get(f"/api/v1/ai-governance/systems/{sid}/seals").json() == []

    req = client.post(f"/api/v1/ai-governance/approval/system/{sid}/request", json={})
    assert req.status_code == 200, req.text
    decided = client.post(f"/api/v1/ai-governance/approval-requests/{req.json()['request']['id']}/decision", json={"decision": "rejected", "notes": "not yet"})
    assert decided.status_code == 200, decided.text
    seal = decided.json()["seal"]
    assert seal["evidenceCount"] == 1 and seal["verification"] == {"status": "intact", "changed": [], "missing": [], "addedSince": 0}
    assert seal["gate"]["verdict"] and len(seal["chainHead"]) == 64

    assert seal["gate"]["systemVersion"] == "v1"
    assert seal["evidenceIds"] == [first.json()["evidenceId"]]
    set_version("v2")
    # Evidence added after the decision is counted, not treated as tampering.
    client.post(f"/api/v1/ai-governance/systems/{sid}/attestations", json={"check": "human_oversight", "statement": "A credit officer reviews every declined application."})
    listed = client.get(f"/api/v1/ai-governance/systems/{sid}/seals").json()
    assert listed[0]["id"] == seal["id"] and listed[0]["verification"] == {"status": "intact", "changed": [], "missing": [], "addedSince": 1}

    assert listed[0]["gate"]["systemVersion"] == "v1" and listed[0]["evidenceIds"] == seal["evidenceIds"]

    # Editing a sealed record breaks the seal and names the record.
    with db_manager.SessionLocal() as session:
        session.execute(sql("UPDATE governance_evidence SET content_json = :c WHERE id = :id"), {"c": '{"statement": "edited later"}', "id": first.json()["evidenceId"]})
        session.commit()
    broken = client.get(f"/api/v1/ai-governance/systems/{sid}/seals").json()[0]["verification"]
    assert broken["status"] == "broken" and broken["changed"] == [first.json()["evidenceId"]] and broken["missing"] == []


def test_gate_decision_block_rule():
    from src.api.routers.ai_governance import _gate_decision_block

    checks = [{"label": "Fairness", "state": "open"}, {"label": "Oversight", "state": "attested"}]
    no_go = {"verdict": "no_go", "confidence": 0.1, "reasons": ["No fairness evidence"], "checks": checks}
    status, detail = _gate_decision_block(no_go, "looks fine to me")
    assert status == 409 and detail["gate"]["openChecks"] == ["Fairness"] and detail["gate"]["reasons"] == ["No fairness evidence"]
    conditional = {"verdict": "conditional_go", "confidence": 0.6, "reasons": [], "checks": checks}
    assert _gate_decision_block(conditional, "")[0] == 422
    assert _gate_decision_block(conditional, "   ")[0] == 422
    assert _gate_decision_block(conditional, "Approved after assurance review.")[0] == 422
    assert _gate_decision_block(conditional, "Re-test fairness in 30 days") is None
    assert _gate_decision_block({"verdict": "go", "checks": []}, "") is None


def test_approving_a_no_go_system_is_refused_but_rejecting_is_allowed():
    client = TestClient(app, client=(f"gate-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Gate ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Ungated", "owner": "owner", "risk_tier": "high", "lifecycle_stage": "govern"}).json()["id"]
    req = client.post(f"/api/v1/ai-governance/approval/system/{sid}/request", json={})
    assert req.status_code == 200, req.text
    url = f"/api/v1/ai-governance/approval-requests/{req.json()['request']['id']}/decision"
    refused = client.post(url, json={"decision": "approved", "notes": "ship it"})
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["gate"]["verdict"] == "no_go" and detail["gate"]["openChecks"]
    assert client.post(url, json={"decision": "rejected", "notes": "not ready"}).status_code == 200


def test_gate_reads_the_newest_record_per_check():
    now = datetime(2026, 11, 3, tzinfo=timezone.utc)
    run = lambda rid, days, conf, passing: {"id": rid, "evidenceType": "fairness_test", "confidence": conf, "metadata": {"provenance_class": "measured"}, "timestamp": (now - timedelta(days=days)).isoformat(), "content": {"all_checks_pass": passing, "attributes": []}}
    fairness = lambda gate: next(c for c in gate["checks"] if c["key"] == "fairness")
    gate = release_gate("low", [run("old-pass", 30, 0.97, True), run("new-fail", 1, 0.85, False)], now=now)
    assert fairness(gate)["evidenceId"] == "new-fail" and fairness(gate)["detail"]["all_checks_pass"] is False
    assert fairness(gate)["failureEvidenceIds"] == ["new-fail"]
    assert "Measured fairness checks fail on at least one attribute" in gate["reasons"]
    # A newer measured failure below 0.70 still replaces the older proven pass; it only lowers the state to attested.
    weak = release_gate("low", [run("old-pass", 30, 0.95, True), run("new-weak-fail", 1, 0.65, False)], now=now)
    assert fairness(weak)["evidenceId"] == "new-weak-fail" and fairness(weak)["state"] == "attested"
    assert "Measured fairness checks fail on at least one attribute" in weak["reasons"]
    # Same timestamp: the higher confidence breaks the tie.
    assert fairness(release_gate("low", [run("a", 1, 0.80, True), run("b", 1, 0.90, True)], now=now))["evidenceId"] == "b"


def test_a_rejected_release_decision_makes_the_gate_no_go():
    evidence = [{"id": "e1", "evidenceType": "fairness_test", "confidence": 0.95, "metadata": {"provenance_class": "measured"}, "content": {"all_checks_pass": True, "attributes": []}}]
    baseline = release_gate("low", evidence)
    assert baseline["approvalStatus"] == "not_requested" and baseline["verdict"] != "no_go"
    assert release_gate("low", evidence, approval_status="pending")["verdict"] == baseline["verdict"]
    rejected = release_gate("low", evidence, approval_status="rejected")
    assert rejected["verdict"] == "no_go" and rejected["reasons"][0].startswith("The last release decision was rejected")
    assert release_gate("low", evidence, approval_status="pending", last_decision="rejected")["verdict"] == "no_go"

    client = TestClient(app, client=(f"rej-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Reject ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Rejected", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "govern"}).json()["id"]
    gate = lambda: client.get(f"/api/v1/ai-governance/systems/{sid}/gate").json()
    assert gate()["approvalStatus"] == "not_requested"
    req = client.post(f"/api/v1/ai-governance/approval/system/{sid}/request", json={}).json()["request"]
    assert gate()["approvalStatus"] == "pending"
    assert client.post(f"/api/v1/ai-governance/approval-requests/{req['id']}/decision", json={"decision": "rejected", "notes": "no"}).status_code == 200
    after = gate()
    assert after["approvalStatus"] == "rejected" and after["verdict"] == "no_go"
    req = client.post(f"/api/v1/ai-governance/approval/system/{sid}/request", json={}).json()["request"]
    base = f"/api/v1/ai-governance/systems/{sid}"
    client.post(f"{base}/attestations", json={
        "check": "human_oversight", "statement": "A credit officer reviews every declined application.",
    }).raise_for_status()
    pending = gate()
    assert pending["approvalStatus"] == "pending" and pending["verdict"] == "no_go"
    assert pending["reviewVerdict"] == "conditional_go"
    url = f"/api/v1/ai-governance/approval-requests/{req['id']}/decision"
    assert client.post(url, json={"decision": "approved"}).status_code == 422
    approved = {"decision": "approved", "notes": "Review adverse impact monthly."}
    client.post(url, json=approved).raise_for_status()
    assert gate()["verdict"] == pending["reviewVerdict"]


@pytest.fixture
def attested_release_system():
    client = TestClient(app, client=(f"retire-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    api = "/api/v1/ai-governance"
    ws = client.post(f"{api}/workspaces", json={"name": "Release ws", "owner": "owner"}).raise_for_status().json()
    sid = client.post(f"{api}/systems", json={
        "workspace_id": ws["id"], "name": "Scorer", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "govern",
    }).raise_for_status().json()["id"]
    base = f"{api}/systems/{sid}"
    client.post(f"{base}/attestations", json={
        "check": "human_oversight", "statement": "A person checks every declined application.",
    }).raise_for_status()
    return client, api, sid, base


def test_go_still_awaits_review_in_reports_and_frozen_auditor_packs(attested_release_system):
    import csv
    import io

    client, api, sid, base = attested_release_system
    scores = {"file": ("scores.csv", _csv(n=400, seed=11), "text/csv")}
    columns = {"prediction": "prediction", "attributes": "gender"}
    client.post(f"{base}/fairness-runs", files=scores, data={**columns, "outcome": "label"}).raise_for_status()
    client.post(f"{base}/monitoring-runs", files=scores, data=columns).raise_for_status()
    client.post(f"{base}/attestations", json={
        "check": "data_governance", "statement": "The review covers all lending records from this period.",
    }).raise_for_status()
    req = client.post(f"{api}/approval/system/{sid}/request", json={}).raise_for_status().json()["request"]
    gate = client.get(f"{base}/gate").raise_for_status().json()
    assert (gate["verdict"], gate["approvalStatus"]) == ("go", "pending")

    def overview():
        return client.get(f"{api}/reports/overview", params={"role": "engineering"}).raise_for_status().json()

    report = overview()
    [row] = report["systems"]
    assert (row["id"], row["verdict"], row["approvalStatus"]) == (sid, "go", "pending")
    assert [check["evidenceClass"] for check in row["checks"]] == [c["evidenceClass"] for c in gate["checks"]]
    assert [c["evidenceId"] for c in row["checks"]] == [c["evidenceId"] for c in gate["checks"]]
    executive = client.get(f"{api}/reports/overview", params={"role": "executive"}).raise_for_status().json()
    [decision] = executive["decisions"]
    assert (decision["id"], decision["systemId"], decision["verdict"], decision["approvalStatus"]) == (req["id"], sid, "go", "pending")
    exec_draft = {"role": "executive", "expected_gate_revision": executive["gateRevision"]}
    exec_saved = client.post(f"{api}/reports/snapshots", json=exec_draft).raise_for_status().json()
    assert {p.get("fact"): p.get("value") for p in report["briefing"]["parts"]}["systems.pending"] == "1"
    draft = {"role": "engineering", "narrative": "Pending independent review.", "expected_gate_revision": report["gateRevision"]}
    sealed = client.post(f"{api}/reports/snapshots", json=draft).raise_for_status().json()
    audit = client.post(f"{api}/reports/generate", json={"system_id": sid, "report_type": "governance"}).raise_for_status().json()
    pack = client.post(f"{api}/packs", json={"title": "Release review", "frameworks": ["ISO42001"], "system_ids": [sid]}).raise_for_status().json()

    client.post(f"{api}/approval-requests/{req['id']}/decision", json={
        "decision": "approved", "notes": "Review decisions monthly.",
    }).raise_for_status()
    current = overview()
    assert current["systems"][0]["approvalStatus"] == "approved"
    assert current["gateRevision"] != report["gateRevision"]
    assert client.post(f"{api}/reports/snapshots", json=draft).status_code == 409
    assert client.post(f"{api}/reports/briefing", json=draft).status_code == 409
    assert client.post(f"{api}/reports/snapshots", json=exec_draft).status_code == 409
    assert {item["id"] for item in client.get(f"{api}/reports/snapshots").json()} == {sealed["id"], exec_saved["id"]}
    exec_csv = client.get(f"/api/v1/reports/snapshots/{exec_saved['id']}/csv").raise_for_status().content.decode("utf-8-sig")
    assert "Evidence ready" in exec_csv and "Awaiting reviewer" in exec_csv and "Approval recorded" not in exec_csv
    assert client.post(f"{api}/reports/snapshots", json={
        "role": "engineering", "expected_gate_revision": current["gateRevision"],
    }).status_code == 200
    download = f"{api}/packs/{pack['id']}/download"
    frozen = client.get(download).raise_for_status().json()["manifest"]["systems"][0]["gate"]
    assert (frozen["verdict"], frozen["approvalStatus"]) == ("go", "pending")
    content = client.get(download, params={"format": "csv"}).raise_for_status().content.decode("utf-8-sig")
    [export] = [r for r in csv.DictReader(io.StringIO(content)) if r["section"] == "gate"]
    assert (export["verdict"], export["approvalStatus"]) == ("go", "pending")
    for saved in (sealed, audit):
        export = client.get(f"/api/v1/reports/snapshots/{saved['id']}/csv").raise_for_status().content.decode("utf-8-sig")
        assert "Evidence ready" in export and "Awaiting reviewer" in export
        assert "Measured" in export and "Attested" in export and "Approval recorded" not in export


@pytest.mark.parametrize("active_verdict", ["conditional_go", "go"])
def test_retirement_blocks_release_even_after_approval(attested_release_system, active_verdict):
    client, api, sid, base = attested_release_system
    if active_verdict == "go":
        scores = {"file": ("scores.csv", _csv(n=400, seed=11), "text/csv")}
        columns = {"prediction": "prediction", "attributes": "gender"}
        client.post(f"{base}/fairness-runs", files=scores, data={**columns, "outcome": "label"}).raise_for_status()
        client.post(f"{base}/monitoring-runs", files=scores, data=columns).raise_for_status()
    req = client.post(f"{api}/approval/system/{sid}/request", json={}).raise_for_status().json()["request"]
    client.post(f"{api}/approval-requests/{req['id']}/decision", json={
        "decision": "approved", "notes": "Review decisions monthly.",
    }).raise_for_status()
    before = client.get(f"{base}/gate").raise_for_status().json()
    assert (before["verdict"], before["approvalStatus"]) == (active_verdict, "approved")
    seal, = client.get(f"{base}/seals").raise_for_status().json()

    client.post(f"{base}/retire", json={
        "reason": "not_needed", "lastDay": "2026-12-01", "retainYears": 3,
        "confirmed": ["stopped", "personal_data", "disconnected", "told"],
    }).raise_for_status()
    gate = client.get(f"{base}/gate").raise_for_status().json()
    assert gate["verdict"] == "no_go" and gate["retired"]
    assert "retired" in gate["reasons"][0]
    assert client.get(base).json()["lifecycleSummary"]["releaseRecommendation"] == "No-Go"
    path = gate["path"]
    assert path["target"] is None and path["options"] == [] and path["toGo"] is None
    assert path["ceiling"]["verdict"] == "no_go"
    assert any(b["key"] == "retired" and not b["met"] for b in path["approvalBlockers"])
    assert gate["approvalStatus"] == "approved" and gate["checks"] == before["checks"]
    history = client.get(f"{api}/approval/system/{sid}").raise_for_status().json()
    assert history["retired"] is True and history["request"]["status"] == "approved"
    after, = client.get(f"{base}/seals").raise_for_status().json()
    assert after["id"] == seal["id"] and after["gate"] == seal["gate"] and after["verification"]["status"] == "intact"


def test_material_change_blocks_reapproval_until_reopened_check_has_fresh_evidence(attested_release_system):
    client, api, sid, base = attested_release_system

    def measure():
        client.post(f"{base}/fairness-runs", files={"file": ("p.csv", _csv(n=400, seed=11), "text/csv")},
                    data={"outcome": "label", "prediction": "prediction", "attributes": "gender"}).raise_for_status()

    measure()
    client.post(f"{base}/changes", json={"parts": ["threshold"]}).raise_for_status()
    req = client.post(f"{api}/approval/system/{sid}/request", json={}).json()["request"]
    gate = client.get(f"{base}/gate").json()
    assert gate["verdict"] == gate["reviewVerdict"] == "no_go"
    assert gate["path"]["options"]
    for option in gate["path"]["options"]:
        assert any(step["check"] == "fairness" for step in option["steps"])
    decision = f"{api}/approval-requests/{req['id']}/decision"
    body = {"decision": "approved", "notes": "Check for drift weekly."}
    refused = client.post(decision, json=body)
    assert refused.status_code == 409, refused.text
    assert "fairness" in refused.json()["detail"]["message"].lower()
    assert client.get(f"{base}/seals").json() == []
    measure()
    assert client.get(f"{base}/gate").json()["approvalStatus"] == "pending"
    client.post(decision, json=body).raise_for_status()
    assert client.get(f"{base}/gate").json()["approvalStatus"] == "approved"


def test_clause_map_reads_the_gate_per_framework_clause():
    from src.application.services.clause_map_service import clause_map, framework_keys

    gate = release_gate("high", [
        {"id": "e1", "evidenceType": "fairness_test", "confidence": 0.95, "metadata": {"provenance_class": "measured"}, "content": {"all_checks_pass": True, "rows": 600, "attributes": []}},
        {"id": "e2", "evidenceType": "human_oversight", "confidence": 0.30, "metadata": {"provenance_class": "manual"}, "content": {}},
    ])
    out = clause_map(gate)
    by_key = {f["key"]: f for f in out["frameworks"]}
    assert [f["key"] for f in out["frameworks"]][:3] == ["EUAIA", "ISO42001", "NISTRMF"]
    eu = {c["control"]: c for c in by_key["EUAIA"]["clauses"]}
    # fairness only supports Art 10, so a proven fairness check makes it partial, not proven
    assert eu["Art 10"]["state"] == "partial" and any(ch["check"] == "fairness" for ch in eu["Art 10"]["checks"])
    assert eu["Art 14"]["state"] == "attested" and eu["Art 72"]["state"] == "open"
    controls = [c["control"] for c in by_key["EUAIA"]["clauses"]]
    assert controls.index("Art 10") < controls.index("Art 12") < controls.index("Art 53") < controls.index("Art 72")
    counts = by_key["EUAIA"]["counts"]
    assert counts["total"] == counts["proven"] + counts["partial"] + counts["attested"] + counts["open"] and counts["partial"] >= 1
    only_nist = clause_map(gate, frameworks=["NISTRMF"])
    assert [f["key"] for f in only_nist["frameworks"]] == ["NISTRMF"]
    assert {c["control"] for c in only_nist["frameworks"][0]["clauses"]} >= {"MEASURE 2.11", "MAP 3.5", "MANAGE 4.1"}

    rbi = by_key["RBIFREEAI"]
    order = [f["key"] for f in out["frameworks"]]
    assert order.index("RBIFREEAI") == order.index("INDAI") + 1
    rbi_clauses = {c["control"]: c for c in rbi["clauses"]}
    assert rbi_clauses["Sutra 4"]["title"] == "Fairness and equity" and rbi_clauses["Sutra 4"]["state"] == "partial"
    assert any(ch["check"] == "fairness" and ch["state"] == "proven" for ch in rbi_clauses["Sutra 4"]["checks"])
    assert rbi_clauses["Sutra 2"]["state"] == "attested" and rbi_clauses["Rec 15"]["state"] == "open"
    assert rbi["counts"]["total"] == len(rbi["clauses"]) and rbi["counts"]["partial"] >= 1
    for alias in ("rbi_free_ai", "RBI FREE-AI", "RBIFREEAI"):
        assert [f["key"] for f in clause_map(gate, frameworks=framework_keys([alias]))["frameworks"]] == ["RBIFREEAI"]

    client = TestClient(app, client=(f"cm-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Clause ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Mapped", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "govern"}).json()["id"]
    res = client.get(f"/api/v1/ai-governance/systems/{sid}/clause-map")
    assert res.status_code == 200, res.text
    assert res.json()["systemId"] == sid and all(c["state"] == "open" for f in res.json()["frameworks"] for c in f["clauses"])
    report = client.post("/api/v1/ai-governance/reports/generate", json={"system_id": sid, "report_type": "governance", "frameworks": ["eu_ai_act"]})
    assert report.status_code == 200, report.text
    assert [f["key"] for f in report.json()["data"]["clauseMap"]["frameworks"]] == ["EUAIA"] and report.json()["data"]["gate"]["verdict"]


def _snapshot(age_days: float, now: datetime, **extra) -> dict:
    return {"id": f"m-{age_days}", "evidenceType": "monitoring", "confidence": 0.9, "metadata": {"provenance_class": "measured"}, "timestamp": (now - timedelta(days=age_days)).isoformat(), "content": {"all_checks_pass": True, "attributes": []}, **extra}


def _rates_csv(selected, selected_b=None):
    # Exactly 100 decisions per group. Only selection rates change between uploads.
    counts = {"A": selected, "B": selected if selected_b is None else selected_b}
    rows = [f"{g},{i // 2 % 2},{i % 2},{int(i < n)}" for g, n in counts.items() for i in range(100)]
    return ("group,region,label,prediction\n" + "\n".join(rows)).encode()


@pytest.fixture
def monitoring_series(attested_release_system):
    client, _, _, base = attested_release_system

    def upload(endpoint, selected=50, *, selected_b=None, attributes="group", **options):
        data = _rates_csv(selected, selected_b)
        fields = {"attributes": attributes, "prediction": "prediction", **options}
        if endpoint == "fairness-runs":
            fields["outcome"] = "label"
        return client.post(
            f"{base}/{endpoint}", files={"file": ("rates.csv", data, "text/csv")}, data=fields,
        ).raise_for_status().json()

    return client, base, upload


def _latest_comparison(client, base, status, drift):
    snapshot = client.get(f"{base}/monitoring-runs").raise_for_status().json()[0]
    gate = client.get(f"{base}/gate").raise_for_status().json()
    assert (snapshot["comparisonStatus"], snapshot["driftStatus"]) == (status, drift)
    for key in ("evidenceId", "baselineEvidenceId", "comparisonStatus", "driftStatus", "recordedDriftStatus", "allChecksPass"):
        assert gate["monitoringSnapshot"][key] == snapshot[key]
    check = next(c for c in gate["checks"] if c["key"] == "monitoring")
    if check["detail"] is not None:
        assert check["detail"]["drift_status"] == drift
        assert check["detail"]["comparison_status"] == status
    return snapshot, check


def test_missing_baseline_attribute_prevents_stability_but_does_not_hide_drift(monitoring_series):
    client, base, upload = monitoring_series
    upload("fairness-runs", attributes="group,region")
    partial = upload("monitoring-runs")
    assert partial["result"]["drift_status"] == "unknown"
    _latest_comparison(client, base, "incomplete", "unknown")

    shifted = upload("monitoring-runs", 45)
    assert shifted["result"]["drift_status"] == "drifting"
    _latest_comparison(client, base, "current", "drifting")


@pytest.mark.parametrize("label", ["0", 0])
def test_monitoring_uses_the_baseline_favorable_label_and_rejects_conflicts(label):
    from src.application.services.fairness_run_service import run_monitoring

    mapping = {"attributes": ["group"], "prediction": "prediction"}
    baseline = run_fairness(_rates_csv(80), outcome="label", favorable_label=label, **mapping)
    result = run_monitoring(_rates_csv(20), baseline=baseline, **mapping)
    assert result["attributes"][0]["selection_rates"] == {"A": 0.8, "B": 0.8}
    assert result["attributes"][0]["max_rate_drift"] == pytest.approx(0.6)
    assert result["drift_status"] == "drifting"
    with pytest.raises(FairnessRunError, match="(?i)favou?rable"):
        run_monitoring(_rates_csv(20), baseline=baseline, favorable_label="1", **mapping)


@pytest.mark.parametrize("label", ["0", "1"])
def test_inherited_label_accepts_a_decimal_export_of_binary_predictions(label):
    from src.application.services.fairness_run_service import run_monitoring

    mapping = {"attributes": ["group"], "prediction": "prediction"}
    data = _rates_csv(80)
    baseline = run_fairness(data, outcome="label", favorable_label=label, **mapping)
    decimals = b"\n".join(line + b".0" if i else line for i, line in enumerate(data.splitlines()))
    result = run_monitoring(decimals, baseline=baseline, **mapping)
    assert result["drift_status"] == "stable"


def test_watch_does_not_count_unverifiable_legacy_label_comparisons(monitoring_series):
    import json
    from sqlalchemy import text
    from database.connection import db_manager

    client, base, upload = monitoring_series
    upload("fairness-runs", 80, favorable_label="0")
    for _ in range(2):
        run = upload("monitoring-runs", 20)
        content = run["result"]
        del content["mapping"]["favorable_label"]
        with db_manager.SessionLocal() as db:
            db.execute(text("UPDATE governance_evidence SET content_json = :raw WHERE id = :id"),
                       {"raw": json.dumps(content), "id": run["evidenceId"]})
            db.commit()
    snapshot, _ = _latest_comparison(client, base, "incomplete", "unknown")
    assert snapshot["recordedDriftStatus"] == "drifting"
    watch = upload("monitoring-runs", 20)["watch"]
    assert watch["consecutiveDrifting"] == watch["consecutiveOutsideThresholds"] == 1
    assert not watch["findingOpened"]


def test_monitoring_requires_a_new_baseline_after_a_model_change(monitoring_series):
    client, base, upload = monitoring_series
    first = upload("fairness-runs")
    upload("monitoring-runs")
    stable, _ = _latest_comparison(client, base, "current", "stable")
    assert stable["baselineEvidenceId"] == first["evidenceId"]

    client.post(f"{base}/changes", json={"parts": ["model"], "toVersion": "v2"}).raise_for_status()
    prior, check = _latest_comparison(client, base, "superseded", "unknown")
    assert prior["recordedDriftStatus"] == "stable" and check["state"] == "open"
    cold = upload("monitoring-runs")
    assert not cold["result"]["baseline"]["present"]
    assert cold["result"]["drift_status"] == "unknown"
    unpaired, _ = _latest_comparison(client, base, "no_baseline", "unknown")
    assert unpaired["baselineEvidenceId"] is None

    replacement = upload("fairness-runs")
    upload("monitoring-runs")
    current, _ = _latest_comparison(client, base, "current", "stable")
    assert current["baselineEvidenceId"] == replacement["evidenceId"]


def test_threshold_change_invalidates_the_baseline_even_when_monitoring_did_not_reopen(monitoring_series):
    client, base, upload = monitoring_series
    upload("fairness-runs")
    upload("monitoring-runs")
    client.post(f"{base}/changes", json={"parts": ["threshold"], "toVersion": "v2"}).raise_for_status()
    prior, _ = _latest_comparison(client, base, "superseded", "unknown")
    assert prior["recordedDriftStatus"] == "stable"
    assert client.get(f"{base}/gate").json()["monitoringBaselineId"] is None
    upload("monitoring-runs")
    _latest_comparison(client, base, "no_baseline", "unknown")
    upload("fairness-runs")
    _latest_comparison(client, base, "baseline_changed", "unknown")


def test_legacy_five_point_drop_is_corrected_on_read_without_rewriting_evidence(monitoring_series):
    import json
    from sqlalchemy import text
    from database.connection import db_manager

    client, base, upload = monitoring_series
    upload("fairness-runs")
    result = upload("monitoring-runs", 45)
    content = result["result"]
    content.update(drift_status="stable", all_checks_pass=True)
    attr = content["attributes"][0]
    attr["max_rate_drift"] = 0.5 - 0.45
    attr["checks"]["selection_rate_stable"] = True
    params = {"raw": json.dumps(content), "id": result["evidenceId"]}
    with db_manager.SessionLocal() as db:
        db.execute(text("UPDATE governance_evidence SET content_json = :raw WHERE id = :id"), params)
        db.commit()
    prior, check = _latest_comparison(client, base, "current", "drifting")
    assert prior["recordedDriftStatus"] == "stable" and prior["recordedAllChecksPass"] is True
    assert prior["allChecksPass"] is False and check["fails"] is True
    with db_manager.SessionLocal() as db:
        stored = db.execute(text("SELECT content_json FROM governance_evidence WHERE id = :id"), params).scalar_one()
    assert json.loads(stored) == content


def test_changed_baseline_preserves_recorded_failures_and_restarts_the_watch(monitoring_series):
    client, base, upload = monitoring_series
    first = upload("fairness-runs")
    for n in (1, 2):
        shifted = upload("monitoring-runs", 45)
        assert shifted["watch"]["consecutiveDrifting"] == n
    _latest_comparison(client, base, "current", "drifting")

    replacement = upload("fairness-runs", 60)
    prior, check = _latest_comparison(client, base, "baseline_changed", "unknown")
    assert prior["baselineEvidenceId"] == first["evidenceId"]
    assert prior["recordedDriftStatus"] == "drifting" and prior["allChecksPass"] is False
    assert check["fails"] is True
    watch = upload("monitoring-runs", 45)["watch"]
    assert watch["consecutiveDrifting"] == 1 and not watch["findingOpened"]
    current, _ = _latest_comparison(client, base, "current", "drifting")
    assert current["baselineEvidenceId"] == replacement["evidenceId"]


def test_replacing_the_baseline_does_not_reset_repeated_disparity_failures(monitoring_series):
    _, _, upload = monitoring_series
    # Identical rates throughout. Only the current impact ratio (0.30 / 0.50) fails.
    first = upload("fairness-runs", selected_b=30)
    for n in (1, 2):
        watch = upload("monitoring-runs", selected_b=30)["watch"]
        assert watch["consecutiveOutsideThresholds"] == n and not watch["findingOpened"]
    replacement = upload("fairness-runs", selected_b=30)
    assert replacement["evidenceId"] != first["evidenceId"]
    watch = upload("monitoring-runs", selected_b=30)["watch"]
    assert watch["consecutiveDrifting"] == 0
    assert watch["consecutiveOutsideThresholds"] == 3 and watch["findingOpened"]


@pytest.mark.parametrize("part,expected", [("threshold", 3), ("model", 1)])
def test_only_reopening_monitoring_resets_independent_disparities(monitoring_series, part, expected):
    client, base, upload = monitoring_series
    upload("fairness-runs", selected_b=30)
    for _ in range(2):
        upload("monitoring-runs", selected_b=30)
    client.post(f"{base}/changes", json={"parts": [part], "toVersion": "v2"}).raise_for_status()
    watch = upload("monitoring-runs", selected_b=30)["watch"]
    assert watch["consecutiveDrifting"] == 0
    assert watch["consecutiveOutsideThresholds"] == expected
    assert watch["findingOpened"] == (expected == 3)


def test_expired_snapshot_preserves_the_stable_comparison_only_as_history(monitoring_series):
    from sqlalchemy import text
    from database.connection import db_manager

    client, base, upload = monitoring_series
    baseline = upload("fairness-runs")
    snapshot = upload("monitoring-runs")
    now = datetime.now(timezone.utc)
    with db_manager.SessionLocal() as db:
        for run, days in ((baseline, 14), (snapshot, 12)):
            db.execute(text("UPDATE governance_evidence SET created_at = :at WHERE id = :id"),
                       {"at": (now - timedelta(days=days)).isoformat(), "id": run["evidenceId"]})
        db.commit()
    expired, check = _latest_comparison(client, base, "stale", "unknown")
    assert expired["recordedDriftStatus"] == "stable"
    assert check["state"] == "open" and check["stale"] is True


def test_stale_monitoring_is_not_proven():
    now = datetime(2026, 11, 3, tzinfo=timezone.utc)
    monitoring = lambda gate: next(c for c in gate["checks"] if c["key"] == "monitoring")

    fresh = release_gate("low", [_snapshot(9, now)], monitoring_cadence_hours=168, now=now)
    assert monitoring(fresh)["state"] == "proven"  # 9 days is inside 1.5 x 7

    stale = release_gate("low", [_snapshot(12, now), _snapshot(20, now)], monitoring_cadence_hours=168, now=now)
    assert monitoring(stale)["state"] == "open" and monitoring(stale)["stale"] is True
    assert "Latest monitoring snapshot is 12 days old; the cadence is 7 days" in stale["reasons"]
    assert not any(r.startswith("Nothing on file") and "Monitoring" in r for r in stale["reasons"])

    # The newest qualifying snapshot decides, however many old ones exist.
    assert monitoring(release_gate("low", [_snapshot(30, now), _snapshot(1, now)], monitoring_cadence_hours=168, now=now))["state"] == "proven"
    # No cadence given: behaviour is unchanged.
    assert monitoring(release_gate("low", [_snapshot(400, now)], now=now))["state"] == "proven"
    # An attestation alone has no age to judge.
    attested = {"id": "a", "evidenceType": "monitoring", "confidence": 0.3, "metadata": {"provenance_class": "manual"}, "timestamp": (now - timedelta(days=400)).isoformat()}
    assert monitoring(release_gate("low", [attested], monitoring_cadence_hours=168, now=now))["state"] == "attested"


def test_monitoring_policy_defaults_and_validation():
    client = TestClient(app, client=(f"pol-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Policy ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Watched", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "operate"}).json()["id"]
    url = f"/api/v1/ai-governance/systems/{sid}/monitoring-policy"

    default = client.get(url).json()
    assert default["cadenceHours"] == 168 and default["driftWindow"] == 3 and default["isDefault"] is True
    for bad in ({"cadenceHours": 0}, {"cadenceHours": 2161}, {"driftWindow": 1}, {"driftWindow": 11}):
        assert client.put(url, json=bad).status_code == 422, bad

    saved = client.put(url, json={"cadenceHours": 24, "driftWindow": 5})
    assert saved.status_code == 200, saved.text
    assert saved.json()["cadenceHours"] == 24 and saved.json()["driftWindow"] == 5 and saved.json()["isDefault"] is False
    assert client.put(url, json={"cadenceHours": 720}).json() == {**client.get(url).json()}
    after = client.get(url).json()
    assert after["cadenceHours"] == 720 and after["driftWindow"] == 5 and after["updatedBy"]


def test_sustained_drift_opens_exactly_one_finding():
    client = TestClient(app, client=(f"wat-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Watch ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Drifter", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "operate"}).json()["id"]
    base = f"/api/v1/ai-governance/systems/{sid}"
    client.post(f"{base}/fairness-runs", files={"file": ("b.csv", _csv(), "text/csv")}, data={"outcome": "label", "prediction": "prediction", "score": "score", "attributes": "gender"})

    def snapshot(biased: bool, seed: int) -> dict:
        res = client.post(f"{base}/monitoring-runs", files={"file": ("c.csv", _csv(biased=biased, seed=seed), "text/csv")}, data={"prediction": "prediction", "score": "score", "attributes": "gender"})
        assert res.status_code == 200, res.text
        return res.json()

    def watch_findings() -> list:
        return [r for r in client.get(f"/api/v1/ai-governance/dashboard/risk?system_id={sid}").json()["risks"] if r.get("source") == "fairmind.watch"]

    first, second = snapshot(True, 1), snapshot(True, 2)
    assert first["result"]["all_checks_pass"] is False
    assert first["watch"]["consecutiveDrifting"] == 1 and second["watch"]["consecutiveDrifting"] == 2
    assert second["watch"]["findingId"] is None and watch_findings() == []

    third = snapshot(True, 3)
    assert third["watch"]["consecutiveDrifting"] == 3 and third["watch"]["findingOpened"] is True
    finding = watch_findings()
    assert len(finding) == 1 and finding[0]["id"] == third["watch"]["findingId"]
    assert finding[0]["severity"] == "high" and "gender" in finding[0]["title"] and "impact ratio" in finding[0]["description"]

    fourth = snapshot(True, 4)
    assert fourth["watch"]["consecutiveDrifting"] == 4 and fourth["watch"]["findingOpened"] is False
    assert fourth["watch"]["findingId"] == third["watch"]["findingId"] and len(watch_findings()) == 1

    # A passing snapshot is reported and closes nothing.
    passing = snapshot(False, 5)
    assert passing["watch"]["consecutiveDrifting"] == 0 and passing["watch"]["findingId"] == third["watch"]["findingId"]
    assert len(watch_findings()) == 1


def _known_answer_csv(copies):
    # Group A: TPR 4/5, FPR 2/5, selection 6/10. Group B: TPR 2/5, FPR 1/5, selection 3/10.
    rows = ["label,prediction,gender"]
    for _ in range(copies):
        for group, tp, fp in (("A", 4, 2), ("B", 2, 1)):
            rows += [f"1,{int(i < tp)},{group}" for i in range(5)] + [f"0,{int(i < fp)},{group}" for i in range(5)]
    return "\n".join(rows).encode()


def test_fairness_metrics_match_the_hand_calculation():
    small, large = (run_fairness(_known_answer_csv(n), outcome="label", prediction="prediction", attributes=["gender"])["attributes"][0] for n in (1, 10))
    for a in (small, large):
        assert a["selection_rates"] == {"A": 0.6, "B": 0.3}
        assert a["disparate_impact_ratio"] == pytest.approx(0.5)  # 0.3 / 0.6
        assert a["equal_opportunity"]["value"] == pytest.approx(0.4)  # |0.8 - 0.4|
        assert a["equalized_odds"]["value"] == pytest.approx(0.4)  # max(|0.8 - 0.4|, |0.4 - 0.2|)
    # Ten rows per group cannot show the gap is real; two hundred rows can.
    assert all(small["checks"].values())
    assert not any(large["checks"].values())


def _eval_run(evaluation_id, status, at):
    return {"id": f"{evaluation_id}-{at}", "type": "evaluation_run", "confidence": 1.0, "metadata": {"provenance_class": "measured"},
            "timestamp": f"2026-11-06T{at}:00+00:00", "content": {"evaluationId": evaluation_id, "status": status}}


def test_a_failed_evaluation_run_stands_until_that_evaluation_passes_again():
    gate = lambda evidence: release_gate("low", evidence, include_environmental=False)  # noqa: E731
    check = lambda g, key: next(c for c in g["checks"] if c["key"] == key)  # noqa: E731
    # (a) a newer pass of another evaluation of the same control does not clear the failure
    other = gate([_eval_run("EV-FAI-05", "failed", "10:00"), _eval_run("EV-USE-01", "passed", "10:05")])
    assert check(other, "fairness")["fails"] is True and other["verdict"] != "go"
    assert check(other, "fairness")["failureEvidenceIds"] == ["EV-FAI-05-10:00"]
    assert any("EV-FAI-05 failed" in r for r in other["reasons"])
    # (b) nor does a newer attestation of the check
    attestation = {"id": "att", "evidenceType": "human_oversight", "confidence": 0.30, "metadata": {"provenance_class": "manual"}, "timestamp": "2026-11-06T10:05:00+00:00"}
    attested = gate([_eval_run("EV-OVS-01", "failed", "10:00"), attestation])
    assert check(attested, "human_oversight")["fails"] is True and attested["verdict"] != "go"
    # a newer pass of the same evaluation does
    again = gate([_eval_run("EV-FAI-05", "failed", "10:00"), _eval_run("EV-FAI-05", "passed", "10:05")])
    assert "fails" not in check(again, "fairness") and not any("failed" in r for r in again["reasons"])
    assert "failureEvidenceIds" not in check(again, "fairness")


def test_fairness_failure_sources_include_each_standing_failure():
    csv_failure = {
        "id": "csv-failure", "evidenceType": "fairness_test", "confidence": 0.9,
        "timestamp": "2026-11-06T09:00:00+00:00", "metadata": {"provenance_class": "measured"},
        "content": {"all_checks_pass": False, "attributes": []},
    }
    records = [csv_failure, _eval_run("EV-FAI-05", "failed", "10:00"), _eval_run("EV-USE-01", "passed", "10:05")]
    check = next(c for c in release_gate("low", records)["checks"] if c["key"] == "fairness")
    assert check["evidenceId"] == "EV-USE-01-10:05"
    assert check["failureEvidenceIds"] == ["EV-FAI-05-10:00", "csv-failure"]


def test_an_environmental_run_never_shadows_the_assessment():
    gate = release_gate("high", [_eval_run("EV-ENV-01", "failed", "10:00")], environmental_assessed={"provenance_class": "tool_estimated", "confidence": 0.85})
    env = next(c for c in gate["checks"] if c["key"] == "environmental")
    assert (env["state"], env["confidence"], env["evidenceClass"], env["evidenceId"]) == ("proven", 0.85, "tool_estimated", None) and "fails" not in env
    # the run still reaches its clauses through the clause map
    assert [r["evaluationId"] for r in gate["evaluations"]] == ["EV-ENV-01"]


def test_the_clause_map_keeps_every_evaluation_of_a_control():
    gate = release_gate("medium", [_eval_run("EV-SEC-01", "failed", "10:00"), _eval_run("EV-SEC-02", "passed", "10:05")])
    assert sorted((r["evaluationId"], r["status"]) for r in gate["evaluations"]) == [("EV-SEC-01", "failed"), ("EV-SEC-02", "passed")]
    from src.application.services.clause_map_service import clause_map

    reached = [c for fw in clause_map(gate)["frameworks"] for c in fw["clauses"] if any(ch["check"] == "EV-SEC-01" for ch in c["checks"])]
    assert reached and all(c["cell"] == "fails" and c["state"] != "proven" for c in reached)
