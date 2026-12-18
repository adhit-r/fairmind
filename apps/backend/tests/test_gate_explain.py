"""The gate explains its verdict and prices the honest path to the next one; a lowered tier waits for a second person."""

import json
import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import text as sql

from api.main import app
from src.application.services.fairness_run_service import effective_tier, gate_explain, path_forward, release_gate, tier_reasons
from tests.auth_helpers import auth_headers
import pytest

pytestmark = pytest.mark.usefixtures("environmental_gate_on")  # written for the five-check gate

NOW = datetime(2026, 11, 7, tzinfo=timezone.utc)
PASSING_RUN = {"id": "run", "evidenceType": "fairness_test", "confidence": 0.95, "metadata": {"provenance_class": "measured"}, "timestamp": "2026-11-06T00:00:00+00:00", "content": {"all_checks_pass": True, "attributes": []}}
NO_ASSESSMENT = [{"key": "environmental_assessment", "text": "An environmental impact assessment is on file", "met": False}, {"key": "open_findings", "text": "No open high or critical findings", "met": True}]


def _steps(option):
    return [(s["check"], s["action"]) for s in option["steps"]]


def test_medium_first_verdict_path():
    assert (release_gate("medium", [PASSING_RUN], now=NOW)["confidence"], release_gate("medium", [PASSING_RUN], now=NOW)["verdict"]) == (0.19, "no_go")
    path = path_forward("medium", [PASSING_RUN], approval_blockers=NO_ASSESSMENT, now=NOW)
    assert path["target"] == "conditional_go"
    measured, attested = path["options"]
    assert measured["kind"] == "measured_first" and _steps(measured) == [("environmental", "environmental_assessment")]
    assert measured["steps"][0] == {"check": "environmental", "action": "environmental_assessment", "evidenceClass": "tool_estimated", "counts": 0.85, "gain": 0.17, "note": "also required before anyone can approve"}
    assert (measured["confidenceAfter"], measured["verdictAfter"], measured["approvalReady"]) == (0.36, "conditional_go", True)
    assert attested["kind"] == "attestations" and sorted(_steps(attested)) == [("data_governance", "attest"), ("human_oversight", "attest"), ("monitoring", "attest")]
    assert (attested["confidenceAfter"], attested["verdictAfter"], attested["approvalReady"]) == (0.37, "conditional_go", False)
    assert path["approvalBlockers"][0] == {"key": "verdict", "text": "The release gate verdict is conditional go or better", "met": False}
    assert any(n.startswith("Medium, high and critical systems never get a plain go") for n in path["notes"])


def test_high_tier_reaches_conditional_go_through_catalogue_evaluations():
    # Catalogue evaluation runs are the measured route for data governance, human oversight and monitoring (1.0 each).
    live = path_forward("high", [PASSING_RUN], lifecycle_stage="operate", now=NOW)
    assert live["target"] == "conditional_go" and live["toGo"] is None  # high never gets a plain go
    assert _steps(live["options"][0]) == [("data_governance", "evaluation_run"), ("human_oversight", "evaluation_run"), ("monitoring", "evaluation_run")]
    assert (live["options"][0]["confidenceAfter"], live["options"][0]["verdictAfter"]) == (0.79, "conditional_go")
    assert live["ceiling"] == {"confidence": 0.96, "verdict": "conditional_go"}  # 0.95 + 1.0 * 3 + 0.85
    assert not any("no measured route today" in n for n in live["notes"])
    # Before release there are no shadow or live decisions, so no monitoring snapshot is offered; an evaluation still is.
    early = path_forward("high", [PASSING_RUN], now=NOW)
    assert early["ceiling"] == {"confidence": 0.96, "verdict": "conditional_go"}
    assert ("monitoring", "monitoring_snapshot") not in [st for o in early["options"] for st in _steps(o)]


def test_proven_and_attested_checks_get_no_weaker_steps():
    attested = {"id": "ho", "evidenceType": "human_oversight", "confidence": 0.30, "metadata": {"provenance_class": "manual"}, "timestamp": "2026-11-06T00:00:00+00:00"}
    path = path_forward("low", [PASSING_RUN, attested], now=NOW)
    assert path["target"] == "go"
    steps = [step for option in path["options"] for step in _steps(option)]
    assert steps and not any(check == "fairness" for check, _ in steps)
    assert ("human_oversight", "attest") not in steps and ("environmental", "attest") not in steps
    assert ("monitoring", "monitoring_snapshot") not in steps
    # one step each: a measured evaluation run beats a tool-estimated assessment
    assert _steps(path["options"][0]) == [("data_governance", "evaluation_run")] and path["options"][0]["verdictAfter"] == "go"
    assert sorted(_steps(path["options"][1])) == [("data_governance", "attest"), ("monitoring", "attest")]
    assert path["toGo"] == path["options"][0]  # the next verdict up is go, so the go path is the same route
    # Nothing left to raise: a proven environmental check gets no step and the target is already met.
    assert path_forward("medium", [PASSING_RUN], environmental_assessed=True, now=NOW)["target"] is None


def test_an_existing_monitoring_run_allows_a_snapshot_and_ties_go_to_the_approvable_route():
    stale = {"id": "mon", "evidenceType": "monitoring", "confidence": 0.90, "metadata": {"provenance_class": "measured"}, "timestamp": "2026-10-01T00:00:00+00:00", "content": {"all_checks_pass": True}}
    path = path_forward("medium", [PASSING_RUN, stale], monitoring_cadence_hours=168, approval_blockers=NO_ASSESSMENT, now=NOW)
    # A snapshot and an assessment each reach 0.36; only the assessment also clears the approval blocker.
    assert _steps(path["options"][0]) == [("environmental", "environmental_assessment")] and path["options"][0]["approvalReady"] is True
    assert path["ceiling"]["confidence"] == 0.96 and path["ceiling"]["verdict"] == "conditional_go"  # 0.95 + 1.0 * 3 + 0.85


def test_a_manual_assessment_on_file_still_leaves_a_tool_assessment_step():
    manual = {"provenance_class": "manual", "confidence": 0.25}
    path = path_forward("medium", [PASSING_RUN], environmental_assessed=manual, approval_blockers=NO_ASSESSMENT, now=NOW)
    assert path["target"] == "conditional_go"  # 0.95 + 0.25 = 0.24, unknown
    assert _steps(path["options"][0]) == [("environmental", "environmental_assessment")] and path["options"][0]["confidenceAfter"] == 0.36


def test_a_low_tier_at_no_go_also_gets_the_shortest_path_to_go():
    path = path_forward("low", [], approval_blockers=NO_ASSESSMENT, now=NOW)
    assert path["target"] == "conditional_go"
    assert _steps(path["options"][0]) == [("environmental", "environmental_assessment")] and path["options"][0]["verdictAfter"] == "conditional_go"
    # An evaluation run (1.0) and an assessment (0.85) reach 0.37, past 0.35, with no manual step; data governance
    # beats the other evaluation-run checks only by name.
    go = path["toGo"]
    assert _steps(go) == [("data_governance", "evaluation_run"), ("environmental", "environmental_assessment")]
    assert (go["kind"], go["confidenceAfter"], go["verdictAfter"], go["approvalReady"]) == ("measured_first", 0.37, "go", True)


def test_equal_paths_prefer_measured_evidence_over_a_tool_estimate():
    attested = {"id": "mon", "evidenceType": "monitoring", "confidence": 0.30, "metadata": {"provenance_class": "manual"}, "timestamp": "2026-11-06T00:00:00+00:00"}
    path = path_forward("medium", [PASSING_RUN, attested], lifecycle_stage="operate", now=NOW)
    # One step each and nothing else blocks approval: a measured evaluation run (0.45) beats the assessment (0.42),
    # and outranks the measured snapshot (0.36) on confidence.
    assert _steps(path["options"][0]) == [("data_governance", "evaluation_run")]
    assert path["options"][0]["confidenceAfter"] == 0.45 and path["toGo"] is None


def test_go_is_not_promised_past_a_failing_measured_check():
    failing = {**PASSING_RUN, "content": {"all_checks_pass": False, "attributes": []}}
    path = path_forward("low", [failing], environmental_assessed=True, now=NOW)
    assert path["target"] == "go" and path["options"] == []
    assert "Go is not reachable while a measured check fails; it needs a passing re-run." in path["notes"]


def test_each_check_names_the_class_of_the_record_it_read():
    manual = {"id": "ho", "evidenceType": "human_oversight", "confidence": 0.30, "metadata": {"provenance_class": "manual"}, "timestamp": "2026-11-06T00:00:00+00:00"}
    checks = {c["key"]: c for c in release_gate("medium", [PASSING_RUN, manual], environmental_assessed=True, now=NOW)["checks"]}
    assert (checks["fairness"]["evidenceClass"], checks["human_oversight"]["evidenceClass"], checks["monitoring"]["evidenceClass"]) == ("measured", "manual", None)
    assert checks["environmental"]["evidenceClass"] == "tool_estimated" and checks["environmental"]["evidenceId"] is None  # classed from its assessment


def test_effective_tier_explain_and_reasons():
    lowered = {"suggestedTier": "high", "tier": "medium", "tierBelowSuggestion": True, "overrideAcceptedBy": None, "confirmedBy": "a@x.in", "confirmedAt": "2026-11-07T00:00:00Z", "reason": "Only used for internal triage.", "tierRules": [{"id": "T1"}]}
    assert effective_tier("medium", lowered) == "high"
    assert effective_tier("medium", {**lowered, "overrideAcceptedBy": "b@x.in"}) == "medium"
    assert effective_tier("medium", None) == "medium" and effective_tier("minimal", None) == "high"
    # A record that claims a lowered tier but suggests a looser one never relaxes the stored tier.
    assert effective_tier("high", {**lowered, "suggestedTier": "low"}) == "high"

    explain = gate_explain("medium", lowered)
    assert (explain["tier"], explain["effectiveTier"], explain["impact"], explain["perCheck"]) == ("medium", "high", "high", 0.2)
    assert explain["tierNote"] == "Tier lowered to medium by a@x.in: Only used for internal triage. The gate keeps using the suggested high until another person accepts the change."
    assert explain["tierSource"] == {"suggestedTier": "high", "ruleIds": ["T1"], "confirmedBy": "a@x.in", "confirmedAt": "2026-11-07T00:00:00Z", "tierBelowSuggestion": True, "overrideAcceptedBy": None}
    assert gate_explain("medium", None)["row"] == [
        {"band": "measured", "from": 0.70, "to": None, "verdict": "conditional_go"},
        {"band": "estimated", "from": 0.35, "to": 0.70, "verdict": "conditional_go"},
        {"band": "unknown", "from": 0.0, "to": 0.35, "verdict": "no_go"},
    ]
    assert gate_explain("minimal", None)["tierNote"] == "Stored tier 'minimal' is not a FairMind tier, so the gate reads it as high."
    assert gate_explain("critical", None)["tierNote"] == "Critical is read as high by the gate." and gate_explain("critical", None)["tierSource"] is None

    assert tier_reasons("high", None) == ["Risk tier high was not confirmed by a person"]
    assert tier_reasons("medium", lowered) == ["Risk tier medium is below the suggested high; the gate uses high until another person accepts the change"]
    assert tier_reasons("high", {**lowered, "tierBelowSuggestion": False}) == []


def _set_applicability(sid: str, applicability: dict) -> None:
    from database.connection import db_manager

    with db_manager.SessionLocal() as session:
        meta = json.loads(session.execute(sql("SELECT metadata_json FROM governance_ai_systems WHERE id = :id"), {"id": sid}).scalar() or "{}")
        session.execute(sql("UPDATE governance_ai_systems SET metadata_json = :m WHERE id = :id"), {"m": json.dumps({**meta, "applicability": applicability}), "id": sid})
        session.commit()


def test_a_lowered_tier_gates_on_the_suggestion_until_another_person_accepts_it():
    client = TestClient(app, client=(f"tier-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Tier ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Triage", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "govern"}).json()["id"]
    gate = lambda: client.get(f"/api/v1/ai-governance/systems/{sid}/gate").json()  # noqa: E731
    fresh = gate()
    assert "Risk tier low was not confirmed by a person" in fresh["reasons"] and fresh["explain"]["tierSource"] is None
    assert fresh["path"]["target"] == "conditional_go" and fresh["path"]["approvalBlockers"][1] == {"key": "environmental_assessment", "text": "An environmental impact assessment is on file", "met": False}
    unscoped = client.get(f"/api/v1/ai-governance/systems/{sid}/clause-map").json()
    assert unscoped["scoped"] is False and unscoped["confirmed"] == []

    assert client.post(f"/api/v1/ai-governance/systems/{sid}/attestations", json={"check": "human_oversight", "statement": "A reviewer reads every flagged case before it is actioned."}).status_code == 200
    lowered = {"suggestedTier": "medium", "tier": "low", "tierBelowSuggestion": True, "overrideAcceptedBy": None, "confirmedBy": "owner", "confirmedAt": "2026-11-07T00:00:00Z", "reason": "Only ranks internal tickets.", "tierRules": [{"id": "T3"}], "frameworks": [{"key": "RBIFREEAI", "name": "RBI FREE-AI"}]}
    _set_applicability(sid, lowered)
    held = gate()
    assert held["riskTier"] == "low" and held["explain"]["effectiveTier"] == "medium" and held["verdict"] == "no_go"  # 0.06 is conditional go for low, no go for medium
    assert "Risk tier low is below the suggested medium; the gate uses medium until another person accepts the change" in held["reasons"]
    scoped = client.get(f"/api/v1/ai-governance/systems/{sid}/clause-map").json()
    assert scoped["scoped"] is True and [f["key"] for f in scoped["frameworks"]] == ["RBIFREEAI"]
    assert scoped["confirmed"] == [{"key": "RBIFREEAI", "name": "RBI FREE-AI"}]

    req = client.post(f"/api/v1/ai-governance/approval/system/{sid}/request", json={}).json()["request"]
    url = f"/api/v1/ai-governance/approval-requests/{req['id']}/decision"
    refused = client.post(url, json={"decision": "approved", "notes": "Re-test fairness in 30 days"})
    assert refused.status_code == 409 and refused.json()["detail"]["gate"]["verdict"] == "no_go"

    _set_applicability(sid, {**lowered, "overrideAcceptedBy": "second@x.in"})
    accepted = gate()
    assert accepted["explain"]["effectiveTier"] == "low" and accepted["verdict"] == "conditional_go"
    # The approval route now passes the gate on the low tier and stops at the next check: no environmental assessment.
    past_gate = client.post(url, json={"decision": "approved", "notes": "Re-test fairness in 30 days"})
    assert past_gate.status_code == 409 and "environmentalGate" in past_gate.json()["detail"]

    # A confirmed framework with no crosswalk to the gate checks is still named, with no clauses.
    _set_applicability(sid, {**lowered, "frameworks": [{"key": "ATLAS", "name": "MITRE ATLAS"}]})
    unmapped = client.get(f"/api/v1/ai-governance/systems/{sid}/clause-map").json()
    # a confirmed framework no check reaches is still read clause by clause, every clause open
    assert unmapped["scoped"] is True and unmapped["confirmed"] == [{"key": "ATLAS", "name": "MITRE ATLAS"}]
    assert [f["key"] for f in unmapped["frameworks"]] == ["ATLAS"] and unmapped["frameworks"][0]["counts"]["open"] == unmapped["frameworks"][0]["counts"]["total"]


def test_a_failing_warning_rule_keeps_the_path_from_promising_go(monkeypatch):
    from src.application.services.fairness_run_service import ACTION_NOTES
    from src.application.services.policy_service import PolicyService

    assert ACTION_NOTES["evidence_upload"] == "an uploaded document"  # the step's counts already shows the cap
    client = TestClient(app, client=(f"warn-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())
    ws = client.post("/api/v1/ai-governance/workspaces", json={"name": "Warn ws", "owner": "owner"}).json()
    sid = client.post("/api/v1/ai-governance/systems", json={"workspace_id": ws["id"], "name": "Triage", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "govern"}).json()["id"]
    assert client.post(f"/api/v1/ai-governance/systems/{sid}/attestations", json={"check": "human_oversight", "statement": "A reviewer reads every flagged case before it is actioned."}).status_code == 200
    gate = lambda: client.get(f"/api/v1/ai-governance/systems/{sid}/gate").json()  # noqa: E731
    clean = gate()
    assert clean["verdict"] == "conditional_go" and clean["path"]["target"] == "go" and clean["path"]["options"][0]["verdictAfter"] == "go"

    def warning_for_system(self, org_id, ids):
        assert ids == [sid]
        return {sid: {"blocking": [], "warnings": [{"ruleTitle": "Bias review", "policyName": "Lending policy"}]}}

    monkeypatch.setattr(PolicyService, "release_checks", warning_for_system)
    warned = gate()
    assert warned["verdict"] == "conditional_go" and warned["path"]["target"] == "go"
    assert warned["path"]["options"] and all(o["verdictAfter"] == "conditional_go" for o in warned["path"]["options"])
    assert warned["path"]["ceiling"]["verdict"] == "conditional_go" and clean["path"]["toGo"] and warned["path"]["toGo"] is None
    assert "A failing warning-level policy rule keeps the verdict at conditional go until the rule passes; evidence steps do not change that." in warned["path"]["notes"]
