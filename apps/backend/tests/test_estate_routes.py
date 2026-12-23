"""Org-wide grid routes: every system's gate, one framework across systems, and the common controls."""

import json
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text as sql

from api.main import app
from src.application.services.clause_map_service import _catalogue, tracked_requirements
from tests import pg
from tests.auth_helpers import auth_headers
from tests.test_packs_routes import _org, _serving
import pytest

pytestmark = pytest.mark.usefixtures("environmental_gate_on")  # written for the five-check gate

AIG = "/api/v1/ai-governance"


def _client() -> TestClient:
    """A caller in a fresh org of its own."""
    return TestClient(app, client=(f"estate-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())


def _system(client: TestClient, name: str, tier: str) -> str:
    ws = client.post(f"{AIG}/workspaces", json={"name": f"{name} ws", "owner": "owner"}).json()
    return client.post(f"{AIG}/systems", json={"workspace_id": ws["id"], "name": name, "owner": "owner", "risk_tier": tier, "lifecycle_stage": "govern"}).json()["id"]


def _confirm(sid: str, *frameworks: str) -> None:
    from database.connection import db_manager

    applicability = {"tier": "high", "confirmedBy": "owner", "confirmedAt": "2026-11-07T00:00:00Z", "frameworks": [{"key": k, "name": k} for k in frameworks]}
    with db_manager.SessionLocal() as session:
        meta = json.loads(session.execute(sql("SELECT metadata_json FROM governance_ai_systems WHERE id = :id"), {"id": sid}).scalar() or "{}")
        session.execute(sql("UPDATE governance_ai_systems SET metadata_json = :m WHERE id = :id"), {"m": json.dumps({**meta, "applicability": applicability}), "id": sid})
        session.commit()


def test_estate_gates_never_return_another_orgs_system():
    mine, theirs = _client(), _client()
    sid = _system(mine, "Lending", "high")
    other = _system(theirs, "Elsewhere", "low")
    assert mine.post(f"{AIG}/systems/{sid}/attestations", json={"check": "human_oversight", "statement": "A reviewer reads every flagged case before it is actioned."}).status_code == 200

    rows = mine.get(f"{AIG}/estate/gates").json()
    assert [r["systemId"] for r in rows] == [sid]
    row = rows[0]
    assert set(row) == {"systemId", "verdict", "confidence", "band", "approvalStatus", "checks"}
    checks = {c["key"]: c for c in row["checks"]}
    assert list(checks) == ["fairness", "data_governance", "human_oversight", "monitoring", "environmental"]
    assert all("detail" not in c for c in row["checks"])
    assert checks["human_oversight"]["state"] == "attested" and checks["human_oversight"]["evidenceClass"] == "manual"
    assert checks["fairness"]["state"] == "open" and checks["fairness"]["evidenceClass"] is None
    assert [r["systemId"] for r in theirs.get(f"{AIG}/estate/gates").json()] == [other]


def test_framework_systems_keep_only_confirmed_systems_in_scope():
    client, stranger = _client(), _client()
    high = _system(client, "Underwriting", "high")
    critical = _system(client, "Collections", "critical")
    elsewhere = _system(client, "Chatbot", "medium")
    _system(client, "Unconfirmed", "low")
    _confirm(high, "EUAIA", "ISO42001")
    _confirm(critical, "EUAIA")
    _confirm(elsewhere, "ISO42001")
    _confirm(_system(stranger, "Foreign", "high"), "EUAIA")

    body = client.get(f"{AIG}/frameworks/EUAIA/systems").json()
    assert body["framework"] == {"key": "EUAIA", "name": _catalogue()["frameworks"]["EUAIA"]["name"]}
    assert body["systems"] == [{"id": critical, "name": "Collections", "riskTier": "critical"}, {"id": high, "name": "Underwriting", "riskTier": "high"}]
    assert (body["unconfirmed"], body["notInScope"]) == (1, 1)
    assert [r["key"] for r in body["requirements"]] == tracked_requirements("EUAIA")
    reached = [req for req in body["requirements"] if req["cells"][0] is not None]
    assert reached and len(reached) < len(body["requirements"])  # a requirement no check reaches has no cell
    for req in body["requirements"]:
        assert len(req["cells"]) == 2 and all(cell is None or cell["state"] == "open" for cell in req["cells"])
        assert all({"check", "label", "relation", "confidence", "evidenceId", "evidenceClass"} <= set(ch) for cell in req["cells"] if cell for ch in cell["checks"])

    assert client.get(f"{AIG}/frameworks/NOT-A-FRAMEWORK/systems").status_code == 404
    assert client.get(f"{AIG}/frameworks/EUAIA/systems", params={"org_id": str(uuid.uuid4())}).status_code == 404


def test_packs_controls_return_every_control_and_crosswalk_row():
    with _serving(pg.fresh_engine()) as engine:
        _, client = _org(engine)
        body = client.get("/api/v1/packs/controls").json()
    raw = _catalogue()
    assert len(body["controls"]) == len(raw["commonControls"]) == 29
    assert body["crosswalk"] == raw["crosswalk"] and len(body["crosswalk"]) == 922
    control = body["controls"][0]
    assert set(control) == {"id", "name", "objective", "workflows"}
    assert all(set(w) == {"id", "name", "approver", "scope"} for c in body["controls"] for w in c["workflows"])
    assert any(c["workflows"] for c in body["controls"])


def test_estate_frameworks_count_each_confirmed_framework_once_per_system():
    client, stranger = _client(), _client()
    high = _system(client, "Underwriting", "high")
    elsewhere = _system(client, "Chatbot", "medium")
    _system(client, "Unconfirmed", "low")
    _confirm(high, "EUAIA", "ISO42001")
    _confirm(elsewhere, "ISO42001")
    _confirm(_system(stranger, "Foreign", "high"), "NISTRMF")

    body = client.get(f"{AIG}/estate/frameworks").json()
    assert body["unconfirmed"] == 1
    rows = {r["key"]: r for r in body["frameworks"]}
    assert set(rows) == {"EUAIA", "ISO42001"}
    assert (rows["EUAIA"]["systems"], rows["ISO42001"]["systems"]) == (1, 2)
    for key, row in rows.items():
        assert row["tracked"] == len(tracked_requirements(key))
        # nothing is evidenced yet: every requirement a check reaches is open, the rest are reached by nothing
        assert set(row["states"]) == {"open", "none"} and sum(row["states"].values()) == row["tracked"]


def test_estate_overview_keeps_a_proven_clause_when_another_system_excludes_it():
    from database.connection import db_manager
    from database.governance_models import GovernanceEvidence
    from src.application.services.framework_catalog_service import FrameworkCatalogService
    from src.application.services.governance_assurance_service import GovernanceAssuranceService

    client = _client()
    tested = _system(client, "Tested", "high")
    excluded = _system(client, "Excluded", "medium")
    _confirm(tested, "ISO42001")
    _confirm(excluded, "ISO42001")
    with db_manager.SessionLocal() as session:
        org = session.execute(sql("SELECT org_id FROM governance_ai_systems WHERE id = :id"), {"id": tested}).scalar_one()
        version = FrameworkCatalogService(session).import_catalogue_framework("iso-42001", actor_id="test")
        assurance = GovernanceAssuranceService(session)
        assignment, _ = assurance.assign_framework(org, excluded, version.version_id)
        control = next(c for c in assurance.assignment_controls(org, assignment["id"]) if c["externalId"] == "A.6.2.4")
        assurance.update_assessment(org, control["id"], {"applicability": "not_applicable", "justification": "Outside this system's scope."})
        session.execute(GovernanceEvidence.__table__.insert().values(
            org_id=org, system_id=tested, evidence_type="evaluation_run", status="collected", confidence=1.0,
            content_json=json.dumps({"evaluationId": "EV-TST-01", "status": "passed"}),
            metadata_json=json.dumps({"provenance_class": "measured"}),
        ))
        session.commit()

    detail = client.get(f"{AIG}/frameworks/ISO42001/systems").json()
    clause = next(r for r in detail["requirements"] if r["key"] == "ISO42001|A.6.2.4")
    assert {c["state"] for c in clause["cells"]} == {"proven", "excluded"}
    [framework] = client.get(f"{AIG}/estate/frameworks").json()["frameworks"]
    assert framework["states"]["proven"] == 1
    assert framework["states"].get("excluded", 0) == 0


def _plan(sid: str, *frameworks: str) -> None:
    """Write the org's plan framework choice directly, as POST /plan/discovery stores it."""
    from database.connection import db_manager

    with db_manager.SessionLocal() as session:
        org = session.execute(sql("SELECT org_id FROM governance_ai_systems WHERE id = :id"), {"id": sid}).scalar()
        profile = json.dumps({"frameworks": {"value": list(frameworks), "source": "answer", "basis": "You answered"}})
        session.execute(
            sql("INSERT INTO governance_plans (org_id, status, profile_json, transcript_json, snapshot_json, created_by, created_at, updated_at) "
                "VALUES (:org, 'active', :p, '[]', '{}', 'owner', '2026-11-17T00:00:00Z', '2026-11-17T00:00:00Z')"),
            {"org": org, "p": profile},
        )
        session.commit()


def test_a_framework_chosen_in_the_plan_is_followed_and_unconfirmed_systems_inherit_it():
    client = _client()
    open_a = _system(client, "Assistant", "medium")
    open_b = _system(client, "Search", "low")
    opted_out = _system(client, "Lending", "high")
    _confirm(opted_out, "EUAIA")
    _plan(open_a, "ISO42001")

    body = client.get(f"{AIG}/estate/frameworks").json()
    assert body["plan"] == ["ISO42001"] and body["unconfirmed"] == 2
    rows = {r["key"]: r for r in body["frameworks"]}
    assert set(rows) == {"ISO42001", "EUAIA"}
    assert (rows["ISO42001"]["source"], rows["ISO42001"]["systems"], rows["ISO42001"]["inherited"]) == ("plan", 2, 2)
    assert (rows["EUAIA"]["source"], rows["EUAIA"]["systems"], rows["EUAIA"]["confirmed"]) == ("system", 1, 1)
    assert sum(rows["ISO42001"]["states"].values()) == rows["ISO42001"]["tracked"]

    detail = client.get(f"{AIG}/frameworks/ISO42001/systems").json()
    assert detail["followedByPlan"] is True and detail["inherited"] == 2 and detail["notInScope"] == 1
    assert {s["id"] for s in detail["systems"]} == {open_a, open_b}


def _evidence(sid: str, kind: str, content: dict, days_ago: int, source: str = "upload") -> None:
    from datetime import datetime, timedelta, timezone

    from database.connection import db_manager

    at = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
    with db_manager.SessionLocal() as session:
        session.execute(
            sql("INSERT INTO governance_evidence (id, system_id, evidence_type, source, content_json, created_at) VALUES (:id, :sid, :kind, :src, :c, :at)"),
            {"id": uuid.uuid4().hex, "sid": sid, "kind": kind, "src": source, "c": json.dumps(content), "at": at},
        )
        session.commit()


def test_failed_runs_by_week_count_only_failures_in_my_org():
    mine, theirs = _client(), _client()
    sid, other = _system(mine, "Lending", "high"), _system(theirs, "Elsewhere", "low")
    _evidence(sid, "evaluation_run", {"status": "failed"}, 0)
    _evidence(sid, "evaluation_run", {"status": "passed"}, 0)
    _evidence(sid, "evaluation_run", {"status": "insufficient"}, 0)
    _evidence(sid, "fairness_test", {"all_checks_pass": False}, 1)
    _evidence(sid, "monitoring", {"all_checks_pass": False}, 21, source="fairmind.monitoring")
    _evidence(sid, "monitoring", {"all_checks_pass": False}, 21, source="upload")  # not a FairMind monitoring run
    _evidence(sid, "evaluation_run", {"status": "failed"}, 400)  # older than the eight weeks
    _evidence(other, "evaluation_run", {"status": "failed"}, 0)

    rows = mine.get(f"{AIG}/estate/failed-runs").json()
    assert len(rows) == 8 and [r["weekStart"] for r in rows] == sorted(r["weekStart"] for r in rows)
    assert all(set(r) == {"weekStart", "failed"} for r in rows)
    assert sum(r["failed"] for r in rows) == 3  # this week's two and the monitoring run three weeks back
    assert rows[-1]["failed"] >= 1 and rows[-4]["failed"] >= 1
    assert sum(r["failed"] for r in theirs.get(f"{AIG}/estate/failed-runs").json()) == 1


@pytest.mark.parametrize("size", [10, 100, 1000])
def test_estate_and_system_lists_batch_queries_and_agree_with_detail(size):
    from sqlalchemy import event
    from database.connection import db_manager

    client = _client()
    sid = _system(client, "Reviewed", "high")
    assert client.post(f"{AIG}/systems/{sid}/attestations", json={
        "check": "human_oversight", "statement": "An operator reviews all flagged cases.",
    }).is_success
    assert client.post(f"{AIG}/systems/{sid}/changes", json={"parts": ["tools"]}).is_success
    with db_manager.engine.begin() as db:
        db.execute(sql(
            "INSERT INTO governance_ai_systems (id, workspace_id, org_id, name, owner, risk_tier, lifecycle_stage, created_at, updated_at) "
            "SELECT id || '-' || i, workspace_id, org_id, name, owner, risk_tier, lifecycle_stage, created_at, updated_at "
            "FROM governance_ai_systems CROSS JOIN generate_series(1, :additional) AS i WHERE id = :id"
        ), {"additional": size - 1, "id": sid})

    detail = client.get(f"{AIG}/systems/{sid}").raise_for_status().json()
    gate = client.get(f"{AIG}/systems/{sid}/gate").raise_for_status().json()
    queries = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().lower().startswith(("select", "with")):
            queries.append(statement)

    event.listen(db_manager.engine, "before_cursor_execute", record)
    try:
        estate = client.get(f"{AIG}/estate/gates").raise_for_status().json()
        assert len(estate) == size
        assert len(queries) <= 16
        row = next(r for r in estate if r["systemId"] == sid)
        for key in ("verdict", "confidence", "band", "approvalStatus"):
            assert row[key] == gate[key]
        assert row["checks"] == [{k: v for k, v in c.items() if k != "detail"} for c in gate["checks"]]
        queries.clear()
        systems = client.get(f"{AIG}/systems").raise_for_status().json()
        assert len(systems) == size
        assert len(queries) <= 18
        assert next(r for r in systems if r["id"] == sid) == detail
    finally:
        event.remove(db_manager.engine, "before_cursor_execute", record)
