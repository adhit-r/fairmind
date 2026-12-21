"""Tests for AI Governance phase-1 routes."""

from datetime import datetime, timezone
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from api.main import app
from tests import pg
from config.auth import User as AuthUser, UserRole, auth_manager
from config.settings import Settings, settings
from database.connection import get_db
from database.models import Organization, OrganizationMember, User


client = TestClient(app)


@pytest.fixture(autouse=True)
def authenticated_org_database(monkeypatch):
    monkeypatch.setattr(
        settings,
        "untrusted_external_evidence_linking_enabled",
        False,
    )
    engine = pg.fresh_engine()
    session_factory = sessionmaker(bind=engine)
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    session = session_factory()
    session.execute(
        User.__table__.insert().values(
            password_hash="",
            id=user_id, email="governance@example.test", username="governance-owner"
        )
    )
    session.execute(
        Organization.__table__.insert().values(
            id=org_id,
            name="Governance test organization",
            slug=f"governance-{org_id}",
            owner_id=user_id,
        )
    )
    session.execute(
        OrganizationMember.__table__.insert().values(
            id=uuid.uuid4(),
            org_id=org_id,
            user_id=user_id,
            role="owner",
            status="active",
        )
    )
    session.commit()
    session.close()

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    now = datetime.now(timezone.utc)
    access_token = auth_manager.create_access_token(
        AuthUser(
            id=str(user_id),
            email="governance@example.test",
            username="governance-owner",
            role=UserRole.ADMIN,
            created_at=now,
            permissions=["*"],
        )
    )

    app.dependency_overrides[get_db] = override_db
    client.headers["Authorization"] = f"Bearer {access_token}"
    try:
        yield {
            "session_factory": session_factory,
            "org_id": str(org_id),
            "user_id": str(user_id),
        }
    finally:
        client.headers.pop("Authorization", None)
        app.dependency_overrides.clear()
        engine.dispose()


def _scope_system(test_context, system_id: str) -> None:
    session = test_context["session_factory"]()
    session.execute(
        text("UPDATE governance_ai_systems SET org_id = :org_id WHERE id = :system_id"),
        {"org_id": test_context["org_id"], "system_id": system_id},
    )
    session.commit()
    session.close()


def _create_scoped_system(test_context, name: str) -> str:
    workspace = client.post(
        "/api/v1/ai-governance/workspaces",
        json={"name": f"{name} workspace", "owner": "governance@example.test"},
    )
    system = client.post(
        "/api/v1/ai-governance/systems",
        json={
            "workspace_id": workspace.json()["id"],
            "name": name,
            "owner": "governance@example.test",
            "risk_tier": "high",
            "lifecycle_stage": "onboard",
            "metadata": {},
        },
    )
    system_id = system.json()["id"]
    _scope_system(test_context, system_id)
    return system_id


UNTRUSTED_LINKING_DISABLED_DETAIL = {
    "code": "untrusted_external_evidence_linking_disabled",
    "message": "Untrusted external evidence linking is disabled.",
    "nextAction": (
        "Remove the external URL or direct entity link, or use the Assurance V2 "
        "evidence-admission workflow."
    ),
}


def _assert_untrusted_linking_disabled(response) -> None:
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == UNTRUSTED_LINKING_DISABLED_DETAIL


def test_untrusted_external_evidence_linking_setting_defaults_disabled() -> None:
    assert (
        Settings.model_fields["untrusted_external_evidence_linking_enabled"].default
        is False
    )


def test_ai_governance_workspace_and_system_registry():
    workspace_resp = client.post(
        "/api/v1/ai-governance/workspaces",
        json={
            "name": f"Acme Workspace {uuid.uuid4().hex[:6]}",
            "owner": "owner@acme.ai",
        },
    )
    assert workspace_resp.status_code == 200
    workspace = workspace_resp.json()
    assert workspace["name"].startswith("Acme Workspace")

    system_resp = client.post(
        "/api/v1/ai-governance/systems",
        json={
            "workspace_id": workspace["id"],
            "name": "Acme Credit Underwriting",
            "owner": "risk-ml@acme.ai",
            "risk_tier": "high",
            "lifecycle_stage": "onboard",
            "metadata": {"region": "us", "model_type": "tabular"},
        },
    )
    assert system_resp.status_code == 200
    system = system_resp.json()
    assert system["workspaceId"] == workspace["id"]
    assert system["riskTier"] == "high"
    assert system["lifecycleStage"] == "onboard"
    assert system["metadata"]["region"] == "us"

    workspace_list = client.get("/api/v1/ai-governance/workspaces")
    assert workspace_list.status_code == 200
    assert any(item["id"] == workspace["id"] for item in workspace_list.json())

    system_list = client.get(f"/api/v1/ai-governance/systems?workspace_id={workspace['id']}")
    assert system_list.status_code == 200
    systems = system_list.json()
    assert any(item["id"] == system["id"] for item in systems)

    get_system = client.get(f"/api/v1/ai-governance/systems/{system['id']}")
    assert get_system.status_code == 200
    fetched_system = get_system.json()
    assert fetched_system["id"] == system["id"]
    assert fetched_system["workspaceId"] == workspace["id"]
    assert "readiness" in fetched_system
    assert "lifecycleSummary" in fetched_system
    assert fetched_system["lifecycleSummary"]["stage"] == fetched_system["lifecycleStage"]


def test_replaying_a_create_with_its_client_id_returns_the_row_it_made(authenticated_org_database):
    workspace_body = {"id": str(uuid.uuid4()), "name": f"Replay {uuid.uuid4().hex[:6]}", "owner": "owner@acme.ai"}
    workspaces = [client.post("/api/v1/ai-governance/workspaces", json=workspace_body) for _ in range(2)]
    assert [r.status_code for r in workspaces] == [200, 200]
    assert {r.json()["id"] for r in workspaces} == {workspace_body["id"]}
    listed = client.get("/api/v1/ai-governance/workspaces").json()
    assert [w["id"] for w in listed if w["name"] == workspace_body["name"]] == [workspace_body["id"]]

    system_body = {
        "id": str(uuid.uuid4()),
        "workspace_id": workspace_body["id"],
        "name": "Replay system",
        "owner": "risk-ml@acme.ai",
        "risk_tier": "high",
        "lifecycle_stage": "onboard",
    }
    systems = [client.post("/api/v1/ai-governance/systems", json=system_body) for _ in range(2)]
    assert [r.status_code for r in systems] == [200, 200]
    assert {r.json()["id"] for r in systems} == {system_body["id"]}
    in_workspace = client.get(f"/api/v1/ai-governance/systems?workspace_id={workspace_body['id']}").json()
    assert [s["id"] for s in in_workspace] == [system_body["id"]]

    session = authenticated_org_database["session_factory"]()
    foreign_id = str(uuid.uuid4())
    session.execute(
        text(
            "INSERT INTO governance_workspaces (id, org_id, name, created_at, updated_at) "
            "VALUES (:id, :org_id, 'Another org', :now, :now)"
        ),
        {"id": foreign_id, "org_id": str(uuid.uuid4()), "now": datetime.now(timezone.utc).isoformat()},
    )
    session.commit()
    session.close()
    taken = client.post("/api/v1/ai-governance/workspaces", json={"id": foreign_id, "name": "Mine"})
    assert taken.status_code == 409


def test_ai_governance_new_system_without_evidence_reads_zero_readiness_everywhere(
    authenticated_org_database,
):
    workspace = client.post(
        "/api/v1/ai-governance/workspaces",
        json={"name": "Readiness workspace", "owner": "owner@acme.ai"},
    ).json()
    created = client.post(
        "/api/v1/ai-governance/systems",
        json={
            "workspace_id": workspace["id"],
            "name": "Brand new system",
            "owner": "risk@acme.ai",
            "risk_tier": "high",
            "lifecycle_stage": "onboard",
            "metadata": {"business_line": "Retail"},
        },
    )
    assert created.status_code == 200
    system_id = created.json()["id"]
    _scope_system(authenticated_org_database, system_id)

    # The create response carries the same readiness as every later read, so the
    # client never has to estimate one.
    assert created.json()["readiness"] == 0
    assert created.json()["lifecycleSummary"]["readiness"] == 0
    listed = client.get("/api/v1/ai-governance/systems").json()
    assert [item["readiness"] for item in listed if item["id"] == system_id] == [0]
    assert client.get(f"/api/v1/ai-governance/systems/{system_id}").json()["readiness"] == 0
    assert client.get(f"/api/v1/ai-governance/lifecycle/{system_id}/summary").json()["readiness"] == 0


@pytest.mark.usefixtures("environmental_gate_on")
def test_ai_governance_lifecycle_summary_persists_stage_progression(authenticated_org_database):
    workspace_resp = client.post(
        "/api/v1/ai-governance/workspaces",
        json={
            "name": f"Lifecycle Workspace {uuid.uuid4().hex[:6]}",
            "owner": "owner@acme.ai",
        },
    )
    workspace = workspace_resp.json()

    system_resp = client.post(
        "/api/v1/ai-governance/systems",
        json={
            "workspace_id": workspace["id"],
            "name": "Lifecycle Test System",
            "owner": "risk@acme.ai",
            "risk_tier": "low",
            "lifecycle_stage": "onboard",
            "metadata": {},
        },
    )
    system = system_resp.json()
    system_id = system["id"]
    _scope_system(authenticated_org_database, system_id)

    initial_summary = client.get(f"/api/v1/ai-governance/lifecycle/{system_id}/summary")
    assert initial_summary.status_code == 200
    assert initial_summary.json()["stage"] == "onboard"

    risk_resp = client.post(
        "/api/v1/ai-governance/risks/assess",
        json={
            "systemId": system_id,
            "riskType": "bias",
            "severity": "medium",
            "description": "Approval disparity detected.",
        },
    )
    assert risk_resp.status_code == 200

    govern_summary = client.get(f"/api/v1/ai-governance/lifecycle/{system_id}/summary")
    assert govern_summary.status_code == 200
    assert govern_summary.json()["stage"] == "govern"

    persisted_govern = client.get(f"/api/v1/ai-governance/systems/{system_id}")
    assert persisted_govern.status_code == 200
    assert persisted_govern.json()["lifecycleStage"] == "govern"

    remediation_resp = client.post(
        "/api/v1/ai-governance/remediation",
        json={
            "system_id": system_id,
            "title": "Fix fairness threshold",
            "description": "Adjust threshold and rerun validation.",
            "source_type": "risk",
            "source_id": "risk-1",
            "linked_risk_ids": ["risk-1"],
            "owner": "ml@example.com",
            "priority": "high",
            "retest_required": True,
            "notes": "Queued.",
        },
    )
    assert remediation_resp.status_code == 200

    remediate_summary = client.get(f"/api/v1/ai-governance/lifecycle/{system_id}/summary")
    assert remediate_summary.status_code == 200
    assert remediate_summary.json()["stage"] == "remediate"

    approval_req = client.post(
        f"/api/v1/ai-governance/approval/system/{system_id}/request",
        json={"requested_by": "owner@fairmind.ai"},
    )
    assert approval_req.status_code == 200
    request_id = approval_req.json()["request"]["id"]

    environmental_resp = client.post(
        "/api/v1/ai-governance/organizations/"
        f"{authenticated_org_database['org_id']}/systems/{system_id}"
        "/environmental-impact/assess",
        json={
            "assessment": {
                "boundary_json": {"scope": "release gate"},
                "lifecycle_phase": "training",
                "functional_unit": "one run",
                "metrics": {
                    "total_kwh": 1200.0,
                    "total_kg_co2e_location": 12_000.0,
                    "total_kg_co2e_market": 9_000.0,
                    "kg_co2e_per_1m_tokens": 5.0,
                },
                "measurement_source": "hardware_telemetry",
                "provenance_class": "measured",
                "uncertainty_pct": 8.0,
                "confidence_score": 0.92,
                "mitigation_readiness": "planned",
                "exception": {
                    "owner": "platform",
                    "expiry": "2099-12-31",
                    "rationale": "Next run moves to a lower-carbon region; reviewed.",
                },
            },
        },
    )
    assert environmental_resp.status_code == 200

    approval_decision = client.post(
        f"/api/v1/ai-governance/approval-requests/{request_id}/decision",
        json={
            "decision": "approved",
            "notes": "Gate cleared.",
            "decided_by": "approver@fairmind.ai",
        },
    )
    assert approval_decision.status_code == 200

    operate_summary = client.get(f"/api/v1/ai-governance/lifecycle/{system_id}/summary")
    assert operate_summary.status_code == 200
    assert operate_summary.json()["stage"] == "operate"
    assert operate_summary.json()["approvalStatus"] == "approved"

    persisted_operate = client.get(f"/api/v1/ai-governance/systems/{system_id}")
    assert persisted_operate.status_code == 200
    assert persisted_operate.json()["lifecycleStage"] == "operate"


def test_ai_governance_open_high_risk_puts_system_in_remediate(authenticated_org_database):
    system_id = _create_scoped_system(authenticated_org_database, "High finding system")
    risk_resp = client.post(
        "/api/v1/ai-governance/risks/assess",
        json={
            "systemId": system_id,
            "riskType": "bias",
            "severity": "high",
            "description": "Approval disparity detected.",
        },
    )
    assert risk_resp.status_code == 200

    # SYSTEM_JOURNEY.md: Remediate lasts until no open high or critical risk remains,
    # so the spine and Today (both read the system list) count it there, not under Govern.
    assert client.get(f"/api/v1/ai-governance/lifecycle/{system_id}/summary").json()["stage"] == "remediate"
    listed = client.get("/api/v1/ai-governance/systems").json()
    assert [item["lifecycleStage"] for item in listed if item["id"] == system_id] == ["remediate"]


def test_ai_governance_workflow_and_request_decision(authenticated_org_database):
    system_id = _create_scoped_system(authenticated_org_database, "Workflow decision system")
    workflow_resp = client.post(
        "/api/v1/ai-governance/approval-workflows",
        json={
            "name": "AI System Approval Flow",
            "entity_type": "ai_system",
            "steps": [{"order": 1, "role": "reviewer"}, {"order": 2, "role": "approver"}],
        },
    )
    assert workflow_resp.status_code == 200
    workflow = workflow_resp.json()

    request_resp = client.post(
        f"/api/v1/ai-governance/approval-workflows/{workflow['id']}/requests",
        json={
            "entity_type": "ai_system",
            "entity_id": system_id,
            "requested_by": "qa@fairmind.ai",
        },
    )
    assert request_resp.status_code == 200
    approval_request = request_resp.json()
    assert approval_request["status"] == "pending"

    decision_resp = client.post(
        f"/api/v1/ai-governance/approval-requests/{approval_request['id']}/decision",
        json={
            "decision": "rejected",
            "notes": "Evidence gap remains",
            "decided_by": "approver@fairmind.ai",
        },
    )
    assert decision_resp.status_code == 200
    decision = decision_resp.json()
    assert decision["status"] == "rejected"

    get_request_resp = client.get(
        f"/api/v1/ai-governance/approval-requests/{approval_request['id']}"
    )
    assert get_request_resp.status_code == 200
    request_data = get_request_resp.json()
    assert request_data["id"] == approval_request["id"]
    assert request_data["status"] == "rejected"
    assert request_data["decision_notes"] == "Evidence gap remains"

    decisions_resp = client.get(
        f"/api/v1/ai-governance/approval-requests/{approval_request['id']}/decisions"
    )
    assert decisions_resp.status_code == 200
    trail = decisions_resp.json()
    assert len(trail) >= 1
    assert trail[-1]["decision"] == "rejected"
    assert trail[-1]["notes"] == "Evidence gap remains"
    assert trail[-1]["decided_by"] == "governance@example.test"


def test_ai_governance_system_approval_request_flow(authenticated_org_database, monkeypatch):
    from src.application.services import reviewer_notify

    messages = []
    monkeypatch.setattr(reviewer_notify, "send_in_background", lambda _to, _subject, html: messages.append(html))
    system_id = _create_scoped_system(authenticated_org_database, "System approval flow")

    initial_resp = client.get(f"/api/v1/ai-governance/approval/system/{system_id}")
    assert initial_resp.status_code == 200
    initial_payload = initial_resp.json()
    assert initial_payload["systemId"] == system_id
    assert initial_payload["request"] is None

    create_resp = client.post(
        f"/api/v1/ai-governance/approval/system/{system_id}/request",
        json={"requested_by": "owner@fairmind.ai"},
    )
    assert create_resp.status_code == 200
    created_payload = create_resp.json()
    assert created_payload["request"]["entity_type"] == "ai_system"
    assert created_payload["request"]["entity_id"] == system_id
    assert created_payload["request"]["status"] == "pending"

    list_resp = client.get(
        f"/api/v1/ai-governance/approval-requests?entity_type=ai_system&entity_id={system_id}"
    )
    assert list_resp.status_code == 200
    request_list = list_resp.json()
    assert len(request_list) == 1
    request_id = request_list[0]["id"]

    assert len(messages) == 1
    assert f'/systems/{system_id}?decide={request_id}"' in messages[0]
    repeat = client.post(f"/api/v1/ai-governance/approval/system/{system_id}/request", json={})
    assert repeat.json()["request"]["id"] == request_id
    assert len(messages) == 1

    decision_resp = client.post(
        f"/api/v1/ai-governance/approval-requests/{request_id}/decision",
        json={
            "decision": "rejected",
            "notes": "Release evidence is incomplete.",
            "decided_by": "approver@fairmind.ai",
        },
    )
    assert decision_resp.status_code == 200
    assert decision_resp.json()["status"] == "rejected"

    latest_resp = client.get(f"/api/v1/ai-governance/approval/system/{system_id}")
    assert latest_resp.status_code == 200
    latest_payload = latest_resp.json()
    assert latest_payload["request"]["status"] == "rejected"
    assert latest_payload["request"]["decision_notes"] == "Release evidence is incomplete."
    assert latest_payload["decisions"][-1]["decision"] == "rejected"


def test_ai_governance_evidence_endpoints_require_authentication(authenticated_org_database):
    system_id = f"model-abc-{uuid.uuid4().hex[:8]}"
    authorization = client.headers.pop("Authorization")
    try:
        collect_resp = client.post(
            "/api/v1/ai-governance/evidence/collect",
            json={
                "system_id": system_id,
                "type": "audit_log",
                "content": {"entries": 12},
                "confidence": 0.93,
                "metadata": {"source": "monitoring"},
            },
        )
        assert collect_resp.status_code == 401
        assert client.get(f"/api/v1/ai-governance/evidence-v2/{system_id}").status_code == 401
        assert client.get(f"/api/v1/ai-governance/evidence/{system_id}/summary").status_code == 401
        assert client.post(
            f"/api/v1/ai-governance/systems/{system_id}/evidence",
            json={"evidence_type": "policy", "content": {}},
        ).status_code == 401
    finally:
        client.headers["Authorization"] = authorization


def test_scoped_evidence_item_requires_the_original_system(authenticated_org_database):
    system_id = _create_scoped_system(authenticated_org_database, "Measured system")
    other_id = _create_scoped_system(authenticated_org_database, "Other accessible system")
    evidence = client.post(
        "/api/v1/ai-governance/evidence/collect-v2",
        json={"system_id": system_id, "type": "review_note", "title": "Original record",
              "confidence": 0.8, "content": {"text": "System review"}},
    )
    assert evidence.status_code == 200, evidence.text
    path = f"/api/v1/ai-governance/evidence-item/{evidence.json()['id']}"
    scoped = client.get(path, params={"system_id": system_id, "org_id": authenticated_org_database["org_id"]})
    assert scoped.status_code == 200, scoped.text
    assert scoped.json()["title"] == "Original record"
    assert client.get(path, params={"system_id": other_id}).status_code == 404


def test_untrusted_external_evidence_writes_default_deny_without_persistence(
    authenticated_org_database,
):
    system_id = _create_scoped_system(
        authenticated_org_database,
        "Default-off external evidence",
    )
    narrative = client.post(
        "/api/v1/ai-governance/evidence/collect-v2",
        json={
            "system_id": system_id,
            "confidence": 0.8,
            "type": "review_note",
            "title": "Scoped narrative",
            "content": {"text": "Collected without an external pointer."},
            "artifact_kind": "narrative",
        },
    )
    assert narrative.status_code == 200, narrative.text
    evidence_id = narrative.json()["id"]
    opaque_url_content = client.post(
        "/api/v1/ai-governance/evidence/collect-v2",
        json={
            "system_id": system_id,
            "confidence": 0.8,
            "type": "machine_observation",
            "title": "Opaque URL-shaped content",
            "content": {"url": "urn:internal:observation"},
            "artifact_kind": "narrative",
        },
    )
    assert opaque_url_content.status_code == 200, opaque_url_content.text
    opaque_url_content_id = opaque_url_content.json()["id"]

    responses = [
        client.post(
            "/api/v1/ai-governance/evidence/collect-v2",
            json={
                "system_id": system_id,
                "confidence": 0.8,
                "type": "external_report",
                "title": "External report",
                "content": {"url": "https://untrusted.example.test/report"},
                "artifact_kind": "url",
                "file_url": "https://untrusted.example.test/report",
            },
        ),
        client.post(
            "/api/v1/ai-governance/evidence/collect-v2",
            json={
                "system_id": system_id,
                "confidence": 0.8,
                "type": "external_report",
                "title": "Split-field external report",
                "content": {"url": "https://untrusted.example.test/split-v2"},
                "artifact_kind": "url",
                "file_url": "",
            },
        ),
        client.post(
            "/api/v1/ai-governance/evidence/collect",
            json={
                "system_id": system_id,
                "confidence": 0.8,
                "type": "external_report",
                "content": {},
                "metadata": {"file_url": "https://untrusted.example.test/v1"},
            },
        ),
        client.post(
            "/api/v1/ai-governance/evidence/collect",
            json={
                "system_id": system_id,
                "confidence": 0.8,
                "type": "external_report",
                "content": {"url": "https://untrusted.example.test/split-v1"},
                "metadata": {"artifact_kind": "url"},
            },
        ),
        client.post(
            "/api/v1/ai-governance/evidence/upload",
            json={
                "system_id": system_id,
                "confidence": 0.8,
                "type": "external_report",
                "content": {},
                "metadata": {"file_url": "https://untrusted.example.test/upload"},
            },
        ),
        client.post(
            "/api/v1/ai-governance/evidence/upload",
            json={
                "system_id": system_id,
                "confidence": 0.8,
                "type": "external_report",
                "content": {"url": "https://untrusted.example.test/split-upload"},
                "metadata": {"artifact_kind": "url"},
            },
        ),
        client.patch(
            f"/api/v1/ai-governance/evidence-item/{evidence_id}",
            json={"file_url": "https://untrusted.example.test/patch"},
        ),
        client.patch(
            f"/api/v1/ai-governance/evidence-item/{opaque_url_content_id}",
            json={"artifact_kind": "url"},
        ),
        client.post(
            f"/api/v1/ai-governance/evidence-item/{evidence_id}/links",
            json={"entity_type": "policy", "entity_id": "policy-1"},
        ),
        client.post(
            "/api/v1/ai-governance/evidence/collections",
            json={
                "evidence_id": evidence_id,
                "entity_type": "policy",
                "entity_id": "policy-1",
            },
        ),
        client.post(
            f"/api/v1/ai-governance/systems/{system_id}/evidence",
            json={
                "control_id": "control-1",
                "evidence_type": "review_note",
                "content": {},
            },
        ),
    ]

    for response in responses:
        _assert_untrusted_linking_disabled(response)

    renamed = client.patch(
        f"/api/v1/ai-governance/evidence-item/{evidence_id}",
        json={"title": "Renamed narrative"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title"] == "Renamed narrative"

    session = authenticated_org_database["session_factory"]()
    try:
        assert session.execute(
            text("SELECT id FROM governance_evidence ORDER BY id")
        ).fetchall() == sorted([(evidence_id,), (opaque_url_content_id,)])
        assert session.execute(
            text("SELECT id FROM governance_evidence_links")
        ).fetchall() == []
    finally:
        session.close()


def test_historical_untrusted_evidence_remains_readable_and_removable(
    authenticated_org_database,
):
    system_id = _create_scoped_system(
        authenticated_org_database,
        "Historical external evidence",
    )
    evidence_id = str(uuid.uuid4())
    link_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    session = authenticated_org_database["session_factory"]()
    try:
        session.execute(
            text(
                "INSERT INTO governance_evidence "
                "(id, system_id, org_id, evidence_type, title, content_json, confidence, "
                "status, metadata_json, captured_at, created_at) "
                "VALUES (:id, :system_id, :org_id, 'external_report', 'Historical report', "
                ":content_json, 0.5, 'draft', :metadata_json, :now, :now)"
            ),
            {
                "id": evidence_id,
                "system_id": system_id,
                "org_id": authenticated_org_database["org_id"],
                "content_json": (
                    '{"url":"https://legacy.example.test/content-report"}'
                ),
                "metadata_json": (
                    '{"artifact_kind":"url","file_url":'
                    '"https://legacy.example.test/report"}'
                ),
                "now": now,
            },
        )
        session.execute(
            text(
                "INSERT INTO governance_evidence_links "
                "(id, evidence_id, entity_type, entity_id, created_at) "
                "VALUES (:id, :evidence_id, 'policy', 'policy-legacy', :now)"
            ),
            {"id": link_id, "evidence_id": evidence_id, "now": now},
        )
        session.commit()
    finally:
        session.close()

    fetched = client.get(f"/api/v1/ai-governance/evidence-item/{evidence_id}")
    assert fetched.status_code == 200
    assert fetched.json()["fileUrl"] == "https://legacy.example.test/report"
    assert fetched.json()["linkedEntities"][0]["id"] == link_id

    for body in (
        {"title": "Edited historical report"},
        {"artifact_kind": "narrative"},
        {"file_url": ""},
    ):
        _assert_untrusted_linking_disabled(
            client.patch(f"/api/v1/ai-governance/evidence-item/{evidence_id}", json=body)
        )

    unchanged = client.get(f"/api/v1/ai-governance/evidence-item/{evidence_id}")
    assert unchanged.status_code == 200
    assert unchanged.json()["title"] == "Historical report"
    assert unchanged.json()["artifactKind"] == "url"
    assert unchanged.json()["fileUrl"] == "https://legacy.example.test/report"

    cleared = client.patch(
        f"/api/v1/ai-governance/evidence-item/{evidence_id}",
        json={"artifact_kind": "narrative", "file_url": ""},
    )
    assert cleared.status_code == 200
    assert cleared.json()["artifactKind"] == "narrative"
    assert cleared.json()["fileUrl"] == ""

    removed = client.delete(
        f"/api/v1/ai-governance/evidence-item/{evidence_id}/links/{link_id}"
    )
    assert removed.status_code == 200
    assert removed.json() == {"deleted": True, "id": link_id}


def test_reviewed_untrusted_linking_capability_can_be_explicitly_enabled(
    authenticated_org_database,
    monkeypatch,
):
    monkeypatch.setattr(
        settings,
        "untrusted_external_evidence_linking_enabled",
        True,
    )
    system_id = _create_scoped_system(
        authenticated_org_database,
        "Reviewed external evidence",
    )

    collected = client.post(
        "/api/v1/ai-governance/evidence/collect-v2",
        json={
            "system_id": system_id,
            "confidence": 0.8,
            "type": "external_report",
            "title": "Reviewed source",
            "content": {"url": "https://reviewed.example.test/report"},
            "artifact_kind": "url",
            "file_url": "https://reviewed.example.test/report",
        },
    )
    assert collected.status_code == 200, collected.text

    linked = client.post(
        f"/api/v1/ai-governance/evidence-item/{collected.json()['id']}/links",
        json={"entity_type": "policy", "entity_id": "policy-reviewed"},
    )
    assert linked.status_code == 200, linked.text

    edited = client.patch(
        f"/api/v1/ai-governance/evidence-item/{collected.json()['id']}",
        json={"title": "Reviewed source, edited"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["title"] == "Reviewed source, edited"
    assert edited.json()["fileUrl"] == "https://reviewed.example.test/report"


def test_ai_governance_risk_dashboard_and_assessment(authenticated_org_database, monkeypatch):
    # The MIT and IBM library files are not in the repository, so the test brings its own two entries.
    library = [
        {"library_id": f"{source}-1", "source": source, "title": f"{source} library risk", "description": "",
         "severity": "high", "likelihood": "possible", "risk_categories": [], "risk_score": 0.5}
        for source in ("mit", "ibm")
    ]
    monkeypatch.setattr("api.routes.ai_governance._load_risk_library", lambda: library)
    system_id = _create_scoped_system(authenticated_org_database, "Acme credit")
    dashboard_resp = client.get(f"/api/v1/ai-governance/dashboard/risk?system_id={system_id}")
    assert dashboard_resp.status_code == 200
    dashboard = dashboard_resp.json()
    # A new system has no findings: library suggestions are listed apart and never counted.
    assert dashboard["risks"] == []
    assert {s["title"] for s in dashboard["suggested"]} == {"mit library risk", "ibm library risk"}
    assert dashboard["summary"]["total"] == dashboard["summary"]["open"] == 0
    assert dashboard["summary"]["suggested"] == len(dashboard["suggested"])
    org_wide = client.get("/api/v1/ai-governance/dashboard/risk").json()
    assert org_wide["risks"] == [] and org_wide["suggested"] == []

    create_resp = client.post(
        "/api/v1/ai-governance/risks/assess",
        json={
            "systemId": system_id,
            "riskType": "bias",
            "severity": "high",
            "description": "Approval disparity detected for older applicants.",
        },
    )
    assert create_resp.status_code == 200
    created = create_resp.json()
    assert created["systemId"] == system_id
    assert created["severity"] == "high"
    assert created["source"] == "manual_assessment"
    assert isinstance(created["automation"]["recommendedRisks"], list)

    refreshed_resp = client.get(f"/api/v1/ai-governance/dashboard/risk?system_id={system_id}")
    assert refreshed_resp.status_code == 200
    refreshed = refreshed_resp.json()
    assert [risk["id"] for risk in refreshed["risks"]] == [created["id"]]
    assert refreshed["summary"]["open"] == 1 and refreshed["summary"]["automated"] == 0


def test_ai_governance_remediation_task_loop(authenticated_org_database):
    system_id = _create_scoped_system(authenticated_org_database, "Acme remediation")
    create_resp = client.post(
        "/api/v1/ai-governance/remediation",
        json={
            "system_id": system_id,
            "title": "Close fairness gaps in approval flow",
            "description": "Rebalance thresholds and rerun validation before sign-off.",
            "source_type": "risk",
            "source_id": "risk-123",
            "linked_risk_ids": ["risk-123", "risk-456"],
            "owner": "ml@example.com",
            "priority": "high",
            "due_date": "2026-03-31",
            "retest_required": True,
            "notes": "Initial triage completed.",
        },
    )
    assert create_resp.status_code == 200
    task = create_resp.json()
    assert task["systemId"] == system_id
    assert task["sourceType"] == "risk"
    assert task["sourceId"] == "risk-123"
    assert task["linkedRiskIds"] == ["risk-123", "risk-456"]
    assert task["status"] == "open"
    assert task["retestRequired"] is True
    assert task["retestStatus"] == "not_started"

    list_resp = client.get(f"/api/v1/ai-governance/remediation?system_id={system_id}")
    assert list_resp.status_code == 200
    payload = list_resp.json()
    assert payload["summary"]["systemId"] == system_id
    assert payload["summary"]["totalTasks"] == 1
    assert payload["summary"]["activeTasks"] == 1
    assert payload["summary"]["retestRequiredTasks"] == 1
    assert payload["summary"]["linkedRiskRefs"] == 2
    assert payload["summary"]["byPriority"]["high"] == 1
    assert payload["summary"]["byStatus"]["open"] == 1
    assert payload["tasks"][0]["id"] == task["id"]

    update_resp = client.patch(
        f"/api/v1/ai-governance/remediation/{task['id']}",
        json={
            "status": "ready_for_retest",
            "notes": "Fixed threshold drift; queued for validation rerun.",
        },
    )
    assert update_resp.status_code == 200
    updated = update_resp.json()
    assert updated["id"] == task["id"]
    assert updated["status"] == "ready_for_retest"
    assert updated["notes"] == "Fixed threshold drift; queued for validation rerun."

    refreshed_list = client.get(f"/api/v1/ai-governance/remediation?system_id={system_id}")
    assert refreshed_list.status_code == 200
    refreshed_payload = refreshed_list.json()
    assert refreshed_payload["summary"]["totalTasks"] == 1
    assert refreshed_payload["summary"]["activeTasks"] == 1
    assert refreshed_payload["summary"]["byStatus"]["ready_for_retest"] == 1
    assert refreshed_payload["tasks"][0]["status"] == "ready_for_retest"
    assert refreshed_payload["tasks"][0]["notes"] == "Fixed threshold drift; queued for validation rerun."


def test_remediation_summary_counts_status_and_priority():
    from src.api.routers.ai_governance import _summarize_remediation_tasks

    summary = _summarize_remediation_tasks(
        [
            {"status": "open", "priority": "high", "retestRequired": True, "linkedRiskIds": ["r1", "r2"]},
            {"status": "blocked"},
            {"status": "closed", "priority": "low"},
        ],
        "sys-1",
    )

    assert summary["systemId"] == "sys-1"
    assert (summary["totalTasks"], summary["activeTasks"], summary["completedTasks"]) == (3, 2, 1)
    assert summary["retestRequiredTasks"] == 1
    assert summary["linkedRiskRefs"] == 2
    assert summary["byPriority"] == {"low": 1, "medium": 1, "high": 1, "critical": 0}


def test_compliance_frameworks_come_from_the_pack_catalogue(authenticated_org_database):
    from api.routes.pack_catalogue import FRAMEWORK_KEYS, FRAMEWORKS

    response = client.get("/api/v1/ai-governance/compliance/frameworks")
    assert response.status_code == 200
    body = {f["id"]: f for f in response.json()}
    assert set(body) == set(FRAMEWORKS)
    assert body["ISO42001"]["controls"] == sorted(FRAMEWORK_KEYS["ISO42001"])
    assert body["NISTRMF"]["name"] == FRAMEWORKS["NISTRMF"].name
    assert body["ISO42001"]["priority"] == "P0"


def test_evidence_summary_missing_signals_follow_the_release_gate():
    from api.routes.ai_governance import _summarize_evidence

    assert _summarize_evidence([], "s")["missingSignals"] == [
        "fairness evidence", "data governance evidence", "human oversight evidence", "monitoring evidence",
    ]
    records = [{"type": "Policy", "confidence": 0.3}, {"type": "monitoring_snapshot", "confidence": 0.9, "linkedEntityCount": 1}, {"type": "audit_log"}]
    assert _summarize_evidence(records, "s")["missingSignals"] == ["fairness evidence", "data governance evidence"]
