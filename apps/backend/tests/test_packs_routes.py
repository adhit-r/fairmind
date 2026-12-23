"""Tests for agentic pack routes, on a fresh PostgreSQL database with real organizations and members."""

import asyncio
import copy
import hashlib
import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Boolean, create_engine, text
from sqlalchemy.orm import sessionmaker

from api.main import app
from api.routes import pack_catalogue
from config.auth import User as AuthUser, UserRole, auth_manager
from database.connection import Base, get_db
from database.governance_models import GovernanceApprovalWorkflow
from database.models import Organization, OrganizationMember, User
from middleware.security import RateLimitMiddleware
from tests import pg

PACKS = "/api/v1/packs"
FOUNDATION = "PK-FOUNDATION"
WORKFLOW = "ai_policy_review"  # in PK-FOUNDATION
MONITORING = "PK-MONITORING"
ASK_STEP = "ask"


@pytest.fixture(scope="module", autouse=True)
def no_rate_limit():
    """This module makes enough calls to exhaust the shared per-IP budget other test modules rely on."""

    async def _allow(self, client_ip, current_time):
        return False, self.requests_per_minute, current_time + self.window_size

    original = RateLimitMiddleware.check_rate_limit
    RateLimitMiddleware.check_rate_limit = _allow
    yield
    RateLimitMiddleware.check_rate_limit = original


@contextmanager
def _serving(engine):
    """Build every table from the models on engine and point the app at it."""
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    yield engine
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture(autouse=True)
def tmp_database():
    with _serving(pg.fresh_engine()) as engine:
        yield engine


@pytest.fixture
def pg_database():
    """A fresh schema on FAIRMIND_TEST_POSTGRES_URL, built from the models alone as a new install does."""
    database_url = os.getenv("FAIRMIND_TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("requires FAIRMIND_TEST_POSTGRES_URL pointing to disposable PostgreSQL")
    schema = f"fairmind_packs_{uuid.uuid4().hex}"
    admin = create_engine(database_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        with _serving(create_engine(database_url, connect_args={"options": f"-csearch_path={schema}"})) as engine:
            yield engine
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def _client(engine, org_id: uuid.UUID, role: str = "owner", token_role: UserRole = UserRole.ADMIN) -> TestClient:
    """A member of org_id with the given org role, signed in with a real access token."""
    user_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(User.__table__.insert().values(password_hash="", id=user_id, email=f"{user_id}@packs.test", username=str(user_id)))
        conn.execute(
            OrganizationMember.__table__.insert().values(
                id=uuid.uuid4(), org_id=org_id, user_id=user_id, role=role, status="active"
            )
        )
    token = auth_manager.create_access_token(
        AuthUser(
            id=str(user_id),
            email=f"{user_id}@packs.test",
            username=str(user_id),
            role=token_role,
            created_at=datetime.now(timezone.utc),
            permissions=["*"],
        )
    )
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    client.params = {"org_id": str(org_id)}
    return client


def _new_org(engine) -> uuid.UUID:
    org_id, owner_id = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(User.__table__.insert().values(password_hash="", id=owner_id, email=f"{owner_id}@packs.test", username=str(owner_id)))
        conn.execute(
            Organization.__table__.insert().values(id=org_id, name="Packs test org", slug=f"packs-{org_id}", owner_id=owner_id)
        )
    return org_id


def _org(engine, **kw):
    org_id = _new_org(engine)
    return org_id, _client(engine, org_id, **kw)


def _installed_org(engine):
    org_id, client = _org(engine)
    assert client.post(f"{PACKS}/{FOUNDATION}/install").status_code == 200
    return org_id, client


def _start(client, workflow=WORKFLOW, **body):
    response = client.post(f"{PACKS}/workflows/{workflow}/runs", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _submit(client, run, **body):
    body = {"summary": "Reviewed and recorded", "expected_event_seq": run["events"][-1]["seq"], **body}
    response = client.post(f"{PACKS}/runs/{run['id']}/steps/{run['currentStep']}/output", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _to_gate(client, workflow=WORKFLOW):
    run = _start(client, workflow)
    while run["waitingFor"] == "input":
        run = _submit(client, run)
    return run


def _decide(client, run, decision, notes=""):
    response = client.post(
        f"{PACKS}/runs/{run['id']}/decision",
        json={"decision": decision, "notes": notes, "approval_request_id": run["approvalRequestId"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _kinds(run):
    return [(e["kind"], e["stepId"]) for e in run["events"]]


def _approval_count(engine, run_id):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT COUNT(*) FROM governance_approval_requests WHERE entity_type = 'workflow_run' AND entity_id = :id"),
            {"id": run_id},
        ).scalar()


def test_catalogue_counts(tmp_database):
    _, client = _org(tmp_database)
    body = client.get(f"{PACKS}/catalogue").json()
    assert body["counts"] == {"packs": 21, "patterns": 38, "workflows": 90, "evaluations": 109, "frameworks": 51, "requirements": 539}
    assert [p["id"] for p in body["pillars"]] == ["GOVERN", "EVALUATE", "SECURE", "COMPLY"]
    assert sum(p["packs"] for p in body["pillars"]) == 21
    packs = client.get(PACKS).json()
    assert len(packs) == 21 and FOUNDATION in {p["id"] for p in packs}


def test_catalogue_engine_status_matches_the_code():
    """'Engine exists' means runnable; rerun scripts/export_pack_catalogue.py when an engine is added."""
    from src.application.services.evaluation_results import RULES
    from src.application.services.eval_engines import REGISTRY

    catalogue = json.loads((Path(__file__).resolve().parents[1] / "src/api/routers/pack_catalogue_data/catalogue.json").read_text())
    exists = {e["id"] for e in catalogue["evaluations"] if e["engine"] == "Engine exists"}
    assert exists == set(REGISTRY) | set(RULES)


def test_catalogue_code_location_is_the_registered_engine():
    """An evaluation with a file engine and a live variant points at the file engine, the one in REGISTRY."""
    from src.application.services.eval_engines import ALTERNATES, REGISTRY

    catalogue = json.loads((Path(__file__).resolve().parents[1] / "src/api/routers/pack_catalogue_data/catalogue.json").read_text())
    where = {e["id"]: e["codeLocation"] for e in catalogue["evaluations"] if e["engine"] == "Engine exists"}
    for evaluation_id in ALTERNATES:
        if REGISTRY[evaluation_id].run:
            assert where[evaluation_id].endswith(REGISTRY[evaluation_id].run.__module__.rsplit(".", 1)[1] + ".py")


def test_install_and_uninstall_toggle(tmp_database):
    _, client = _org(tmp_database)
    assert client.post(f"{PACKS}/{FOUNDATION}/install").json()["installed"] is True
    assert {p["id"]: p["installed"] for p in client.get(PACKS).json()}[FOUNDATION] is True
    assert client.delete(f"{PACKS}/{FOUNDATION}/install").json()["installed"] is False
    assert {p["id"]: p["installed"] for p in client.get(PACKS).json()}[FOUNDATION] is False
    assert client.post(f"{PACKS}/nope/install").status_code == 404


def test_installed_pack_ids_missing_from_catalogue_are_ignored(tmp_database):
    org_id, client = _org(tmp_database)
    client.get(PACKS)  # creates the tables
    with tmp_database.begin() as conn:
        conn.execute(
            text("INSERT INTO pack_installs (id, org_id, pack_id, installed_by, created_at) VALUES (:id, :org, 'iso_42001', 'x', 'now')"),
            {"id": str(uuid.uuid4()), "org": str(org_id)},
        )
    assert all(not p["installed"] for p in client.get(PACKS).json())
    assert client.get(f"{PACKS}/journeys/ISO42001").status_code == 200


def test_bundle_install_installs_its_packs(tmp_database):
    _, client = _org(tmp_database)
    bundle = client.get(f"{PACKS}/bundles").json()[0]
    assert bundle["installedCount"] == 0
    done = client.post(f"{PACKS}/bundles/{bundle['id']}/install").json()
    assert done["installedCount"] == len(done["packs"]) == len(bundle["packs"]) and all(p["installed"] for p in done["packs"])
    assert {p["id"] for p in client.get(PACKS).json() if p["installed"]} == {p["id"] for p in bundle["packs"]}
    # Installing covers nothing yet: a workflow covers once a run of it is done, an evaluation tests once a result passes.
    assert all(t["coveredInstalled"] == 0 < t["coveredAll"] for t in done["targets"])
    assert client.post(f"{PACKS}/bundles/nope/install").status_code == 404


def test_journey_requirement_moves_from_available_to_covered_once_its_workflow_is_done(tmp_database):
    _, client = _org(tmp_database)
    key = sorted(pack_catalogue._C.covers[WORKFLOW])[0]  # a requirement PK-FOUNDATION's policy review covers
    framework = pack_catalogue.REQUIREMENTS[key].framework

    def status():
        journey = client.get(f"{PACKS}/journeys/{framework}").json()
        return journey, {r["key"]: r["status"] for g in journey["groups"] for r in g["requirements"]}[key]

    before, state = status()
    assert state == "available" and before["coveredInstalled"] == 0
    client.post(f"{PACKS}/{FOUNDATION}/install")
    installed, state = status()
    assert state == "available" and installed["coveredInstalled"] == 0  # installing is not doing the work
    assert _submit(client, _decide(client, _to_gate(client), "approve"))["status"] == "done"
    after, state = status()
    assert state == "covered" and after["coveredInstalled"] > 0
    assert after["coveredAll"] == before["coveredAll"]
    assert [s["installed"] for s in after["steps"] if s["pack"] == FOUNDATION] == [True]
    assert FOUNDATION in {j["contributingPacks"][0] for j in client.get(f"{PACKS}/journeys").json() if j["key"] == framework}


def test_a_rejected_run_does_not_cover_and_a_rerun_keeps_coverage(tmp_database):
    _, client = _org(tmp_database)
    key = sorted(pack_catalogue._C.covers[WORKFLOW])[0]
    framework = pack_catalogue.REQUIREMENTS[key].framework

    def status():
        journey = client.get(f"{PACKS}/journeys/{framework}").json()
        return {r["key"]: r["status"] for g in journey["groups"] for r in g["requirements"]}[key]

    client.post(f"{PACKS}/{FOUNDATION}/install")
    run = _decide(client, _to_gate(client), "reject")
    while run["status"] != "done":
        run = _submit(client, run)
    assert status() == "available"  # risk accepted is not the work done
    assert _submit(client, _decide(client, _to_gate(client), "approve"))["status"] == "done"
    assert status() == "covered"
    _start(client)  # a re-run in progress does not take the coverage away
    assert status() == "covered"


def test_journeys_list_has_five_active_requirements_each(tmp_database):
    _, client = _org(tmp_database)
    journeys = client.get(f"{PACKS}/journeys").json()
    assert journeys and all(j["active"] >= 5 for j in journeys)
    assert [j["name"] for j in journeys] == sorted(j["name"] for j in journeys)
    assert all(j["type"] for j in journeys)
    owasp = client.get(f"{PACKS}/journeys/OWASPLLM").json()
    assert owasp["type"] == "Risk taxonomy"
    assert client.get(f"{PACKS}/journeys/nope").status_code == 404


def test_evaluations_filter_by_pillar_and_engine(tmp_database):
    _, client = _org(tmp_database)
    everything = client.get(f"{PACKS}/evaluations").json()
    assert len(everything) == 109
    sources = {e["id"]: e["derivedFrom"] for e in everything if e["derivedFrom"]}
    assert sources == {
        "EV-FAI-01": "fairness_test", "EV-FAI-02": "fairness_test", "EV-FAI-06": "fairness_test",
        "EV-FAI-07": "monitoring", "EV-ENV-01": "environmental_impact",
    }
    assert all(not e["runnable"] for e in everything if e["derivedFrom"])
    assert client.get(f"{PACKS}/evaluations/EV-FAI-01").json()["derivedFrom"] == "fairness_test"
    secure = client.get(f"{PACKS}/evaluations", params={"pillar": "SECURE", "engine": "Engine exists"}).json()
    assert secure and all(e["pillar"] == "SECURE" and e["engine"] == "Engine exists" for e in secure)
    assert client.get(f"{PACKS}/evaluations", params={"engine": "Partial"}).json() == []
    drift = client.get(f"{PACKS}/evaluations", params={"q": "data drift"}).json()
    assert [e["id"] for e in drift] == ["EV-DAT-01"] and drift[0]["tests"] and drift[0]["installed"] is False
    assert client.get(f"{PACKS}/evaluations/EV-DAT-01").json()["pack"]["id"] == drift[0]["pack"]["id"]
    assert client.get(f"{PACKS}/evaluations/nope").status_code == 404


def test_library_and_workflow_detail(tmp_database):
    _, client = _org(tmp_database)
    library = client.get(f"{PACKS}/library/{FOUNDATION}").json()
    assert library["patterns"] and library["frameworks"]
    assert any(w["id"] == WORKFLOW for p in library["patterns"] for w in p["workflows"])
    assert client.get(f"{PACKS}/library/nope").status_code == 404
    detail = client.get(f"{PACKS}/workflows/{WORKFLOW}").json()
    assert detail["pack"]["id"] == FOUNDATION and detail["mappings"] and detail["steps"][0]["kind"] == "trigger"


def test_start_run_requires_install_and_known_workflow(tmp_database):
    _, client = _org(tmp_database)
    assert client.post(f"{PACKS}/workflows/{WORKFLOW}/runs", json={}).status_code == 409
    assert client.post(f"{PACKS}/workflows/nope/runs", json={}).status_code == 404


def test_run_starts_and_waits_on_the_first_step_that_needs_a_person(tmp_database):
    _, client = _installed_org(tmp_database)
    run = _start(client)
    assert (run["status"], run["currentStep"], run["waitingFor"]) == ("waiting", "collect", "input")
    assert _kinds(run) == [
        ("run.created", None),
        ("step.started", "trigger"),
        ("step.completed", "trigger"),
        ("step.started", "collect"),
    ]
    assert run["chainValid"] and run["events"][0]["prevHash"] == "0" * 64
    assert client.get(f"{PACKS}/workflows/{WORKFLOW}").json()["latestRun"]["id"] == run["id"]
    assert [r["id"] for r in client.get(f"{PACKS}/runs?status=waiting").json()] == [run["id"]]


def test_approval_workflow_is_active_matches_the_postgresql_boolean_contract():
    column = GovernanceApprovalWorkflow.__table__.c.is_active
    assert isinstance(column.type, Boolean) and column.default.arg is True
    migration = (Path(__file__).parents[1] / "migrations/008_governance_canonical.sql").read_text()
    assert "is_active BOOLEAN NOT NULL DEFAULT TRUE" in migration


def test_a_model_built_postgres_database_opens_the_approval_gate(pg_database):
    _, client = _installed_org(pg_database)
    run = _to_gate(client)
    assert (run["currentStep"], run["waitingFor"]) == (ASK_STEP, "approval")
    assert _approval_count(pg_database, run["id"]) == 1


def test_approved_run_acts_files_evidence_and_completes(tmp_database):
    _, client = _installed_org(tmp_database)
    run = _to_gate(client)
    assert (run["currentStep"], run["waitingFor"]) == (ASK_STEP, "approval")
    assert run["approval"]["status"] == "pending" and _approval_count(tmp_database, run["id"]) == 1
    assert run["events"][-2]["payload"]["summary"] == "Reviewed and recorded"

    run = _decide(client, run, "approve", "ok")
    assert (run["currentStep"], run["waitingFor"]) == ("record", "input")
    assert run["approval"] == {"status": "approved", "decisionNotes": "ok"}

    run = _submit(client, run)
    assert run["status"] == "done" and run["finishedAt"] and run["currentStep"] is None and run["chainValid"]
    sealed = run["events"][-2]
    assert (sealed["kind"], sealed["stepId"]) == ("step.completed", "file-evidence")
    assert sealed["payload"]["sealedHeadHash"] == run["events"][-3]["hash"]
    assert _kinds(run)[-1] == ("run.completed", None)


def test_reject_files_evidence_and_completes(tmp_database):
    _, client = _installed_org(tmp_database)
    run = _decide(client, _to_gate(client), "reject", "no")
    assert run["status"] == "done" and run["approval"]["status"] == "rejected"
    assert ("step.completed", "record") not in _kinds(run)


def test_run_detail_allows_readers_but_excludes_an_overlapping_claim(tmp_database):
    from api.routes import packs

    _, client = _installed_org(tmp_database)
    gate = _to_gate(client)
    # Try to claim the same row from another connection without blocking the test.
    statement = text("SELECT id FROM workflow_runs WHERE id = :id FOR UPDATE SKIP LOCKED")
    params = {"id": gate["id"]}
    with sessionmaker(bind=tmp_database)() as reader, tmp_database.begin() as writer:
        assert packs._run_json(reader, gate["id"]) == gate
        assert client.get(f"{PACKS}/runs/{gate['id']}").json() == gate
        assert writer.execute(statement, params).first() is None
        reader.rollback()
        assert writer.execute(statement, params).scalar() == gate["id"]


@pytest.mark.parametrize("action", ["read", "stale_output"])
def test_run_lock_released_before_session_cleanup(tmp_database, monkeypatch, action):
    _, client = _installed_org(tmp_database)
    run = _start(client)
    url = f"{PACKS}/runs/{run['id']}"
    with sessionmaker(bind=tmp_database)() as db, tmp_database.begin() as writer:
        # Keep the request's session open to check the lock before dependency teardown.
        monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
        if action == "read":
            assert client.get(url).json() == run
        else:
            stale = {"summary": "Obsolete", "expected_event_seq": run["events"][-1]["seq"] - 1}
            assert client.post(f"{url}/steps/collect/output", json=stale).status_code == 409
        statement = text("SELECT status FROM workflow_runs WHERE id = :id FOR UPDATE SKIP LOCKED")
        assert writer.execute(statement, {"id": run["id"]}).scalar() == "waiting"


@pytest.mark.asyncio
async def test_agent_waiting_for_run_detail_does_not_block_the_event_loop(tmp_database, monkeypatch):
    from api.routes import packs

    _, client = _installed_org(tmp_database)
    run = _start(client)
    url = f"{PACKS}/runs/{run['id']}"
    loop = asyncio.get_running_loop()
    reading, release = asyncio.Event(), Event()
    run_json, claim = packs._run_json, packs._claim

    def hold_reader(db, run_id):
        snapshot = run_json(db, run_id)
        if not release.is_set():
            loop.call_soon_threadsafe(reading.set)
            assert release.wait(timeout=5)
        return snapshot

    def claim_while_reading(db, *args, **kwargs):
        # If the UPDATE blocks this loop, the reader cannot release its shared lock.
        db.execute(text("SET LOCAL lock_timeout = '2s'"))
        loop.call_soon_threadsafe(release.set)
        return claim(db, *args, **kwargs)

    monkeypatch.setattr(packs, "_run_json", hold_reader)
    monkeypatch.setattr(packs, "_claim", claim_while_reading)
    async with AsyncClient(
        transport=ASGITransport(app, raise_app_exceptions=False),
        base_url=str(client.base_url),
        headers=dict(client.headers),
        params=dict(client.params),
    ) as api:
        reader = asyncio.create_task(api.get(url))
        await asyncio.wait_for(reading.wait(), timeout=5)
        response = await api.post(f"{url}/steps/collect/agent")
        assert (await reader).json() == run
        assert response.status_code == 200, response.text
        assert _completed(response.json(), "collect")["source"] == "agent"


def test_first_visit_allows_legacy_clients_but_never_an_incorrect_pin(tmp_database):
    _, client = _installed_org(tmp_database)
    run = _start(client)
    url = f"{PACKS}/runs/{run['id']}"
    wrong = {"expected_event_seq": run["events"][-1]["seq"] - 1}
    assert client.post(f"{url}/steps/collect/draft", json=wrong).status_code == 409
    stale = client.post(f"{url}/steps/collect/output", json={"summary": "Stale", **wrong})
    assert stale.status_code == 409 and client.get(url).json() == run
    while run["waitingFor"] == "input":
        run = client.post(f"{url}/steps/{run['currentStep']}/output", json={"summary": "Recorded"}).json()
    stale = client.post(f"{url}/decision", json={"decision": "reject", "approval_request_id": "different"})
    assert stale.status_code == 409 and client.get(url).json() == run
    assert client.post(f"{url}/decision", json={"decision": "approve"}).status_code == 200


def test_decision_cannot_approve_a_replacement_gate_at_the_same_step(tmp_database):
    org_id, author = _installed_org(tmp_database)
    reviewer = _client(tmp_database, org_id)
    original = _to_gate(author)
    changed = _decide(reviewer, original, "request_changes")
    replacement = _submit(author, changed, summary="Revised scope")
    assert original["currentStep"] == replacement["currentStep"] == ASK_STEP
    assert original["approvalRequestId"] != replacement["approvalRequestId"]
    url = f"{PACKS}/runs/{original['id']}"
    for pin in ({"approval_request_id": original["approvalRequestId"]}, {}):
        response = reviewer.post(f"{url}/decision", json={"decision": "approve", **pin})
        assert response.status_code == 409
        assert reviewer.get(url).json() == replacement
    waiting = reviewer.get(f"{PACKS}/runs?status=waiting").json()
    assert waiting[0]["approvalRequestId"] == replacement["approvalRequestId"]
    approved = _decide(reviewer, replacement, "approve")
    assert approved["approval"]["status"] == "approved" and approved["chainValid"]
    decided = [e["payload"]["approvalRequestId"] for e in approved["events"] if e["kind"] == "gate.decided"]
    assert decided == [original["approvalRequestId"], replacement["approvalRequestId"]]


def test_gate_replaced_between_validation_and_claim_cannot_be_decided(tmp_database, monkeypatch):
    from api.routes import packs

    org_id, client = _installed_org(tmp_database)
    other = _client(tmp_database, org_id)
    original = _to_gate(client)
    claim = packs._claim
    replacement = None

    def replace_gate_then_claim(*args, **kwargs):
        nonlocal replacement
        monkeypatch.setattr(packs, "_claim", claim)
        replacement = _submit(other, _decide(other, original, "request_changes"))
        claim(*args, **kwargs)

    monkeypatch.setattr(packs, "_claim", replace_gate_then_claim)
    url = f"{PACKS}/runs/{original['id']}"
    response = client.post(f"{url}/decision", json={"decision": "approve", "approval_request_id": original["approvalRequestId"]})
    assert response.status_code == 409
    assert client.get(url).json() == replacement


def test_old_step_output_cannot_advance_a_new_revision_of_the_same_step(tmp_database):
    _, client = _installed_org(tmp_database)
    first = _decide(client, _to_gate(client), "request_changes")
    second = _decide(client, _submit(client, first), "request_changes")
    assert first["currentStep"] == second["currentStep"] == "revise"
    url = f"{PACKS}/runs/{first['id']}"
    step = f"{url}/steps/revise"
    for pin in ({"expected_event_seq": first["events"][-1]["seq"]}, {}):
        response = client.post(f"{step}/output", json={"summary": "Stale", **pin})
        assert response.status_code == 409
        assert client.post(f"{step}/draft", json=pin).status_code == 409
        assert client.get(url).json() == second
    draft = client.post(f"{step}/draft", json={"expected_event_seq": second["events"][-1]["seq"]})
    assert draft.status_code == 200 and draft.json()["summary"]
    assert client.get(url).json() == second
    review = _submit(client, second, summary="Current revision")
    assert review["currentStep"] == ASK_STEP and review["chainValid"]
    assert _completed(review, "revise")["summary"] == "Current revision"


def test_revision_draft_only_uses_the_latest_request_for_changes(tmp_database):
    _, client = _installed_org(tmp_database)
    gate = _to_gate(client)
    url = f"{PACKS}/runs/{gate['id']}/steps/revise/draft"
    for notes in ("Tighten the retention period", "", "   "):
        revision = _decide(client, gate, "request_changes", notes)
        draft = client.post(url, json={"expected_event_seq": revision["events"][-1]["seq"]})
        assert draft.status_code == 200
        summary = draft.json()["summary"]
        if notes.strip():
            assert f"Changes asked: {notes}" in summary
        else:
            assert "Changes asked:" not in summary
        gate = _submit(client, revision)


@pytest.mark.parametrize("endpoint", ["draft", "agent"])
def test_model_response_cannot_cross_a_revision_while_it_is_generated(tmp_database, monkeypatch, endpoint):
    from api.routes import llm

    org_id, client = _installed_org(tmp_database)
    other = _client(tmp_database, org_id)
    first = _decide(client, _to_gate(client), "request_changes")
    assert _save_provider(client).status_code == 200
    replacement = None

    async def answer(conn, system, user, schema):
        nonlocal replacement
        # The model runs outside the transaction. Another tab can finish this step
        # and request more changes before the model answers.
        replacement = _decide(other, _submit(other, first), "request_changes")
        return {"summary": "Outdated response", "route": "", "confidence": "high"}, {
            "model": conn.model, "latencyMs": 12, "usage": {},
        }

    monkeypatch.setattr(llm, "complete", answer)
    url = f"{PACKS}/runs/{first['id']}"
    response = client.post(f"{url}/steps/revise/{endpoint}")
    assert response.status_code == 409
    assert replacement["currentStep"] == "revise"
    assert client.get(url).json() == replacement


def test_changes_loop_through_revise_then_escalate_after_three_rounds(tmp_database):
    _, client = _installed_org(tmp_database)
    run = _to_gate(client)
    for _ in range(3):
        run = _decide(client, run, "request_changes", "tighten scope")
        assert (run["currentStep"], run["waitingFor"]) == ("revise", "input")
        run = _submit(client, run)
        assert (run["currentStep"], run["waitingFor"]) == (ASK_STEP, "approval")
    run = _decide(client, run, "request_changes", "still not right")
    assert run["events"][-4]["payload"]["escalated"]
    assert ("step.completed", "escalate") in _kinds(run)
    # The ledger says who was told; it never claims a message nobody sent.
    told = next(e["payload"] for e in run["events"] if (e["kind"], e["stepId"]) == ("step.completed", "escalate"))
    assert told["notificationSent"] == (told["recipients"] > 0)
    assert told["notificationSent"] or told["reason"]
    assert (run["currentStep"], run["waitingFor"]) == (ASK_STEP, "approval")
    assert _approval_count(tmp_database, run["id"]) == 5


def test_step_output_and_decision_rules(tmp_database):
    _, client = _installed_org(tmp_database)
    run = _start(client)
    url = f"{PACKS}/runs/{run['id']}"
    assert client.post(f"{url}/steps/check/output", json={"summary": "x"}).status_code == 409
    assert client.post(f"{url}/steps/nope/output", json={"summary": "x"}).status_code == 404
    assert client.post(f"{url}/steps/collect/output", json={"summary": ""}).status_code == 422
    assert client.post(f"{url}/decision", json={"decision": "approve"}).status_code == 409

    run = _to_gate(client)
    url = f"{PACKS}/runs/{run['id']}"
    assert client.post(f"{url}/steps/{ASK_STEP}/output", json={"summary": "x"}).status_code == 409
    _decide(client, run, "approve")
    assert client.post(f"{url}/decision", json={"decision": "approve"}).status_code == 409


def test_branching_step_needs_a_route(tmp_database):
    _, client = _org(tmp_database)
    client.post(f"{PACKS}/{MONITORING}/install")
    workflow = "agent_activity_monitoring"  # its suggest step branches to routine or exception
    run = _start(client, workflow)
    run = _submit(client, _submit(client, run))
    assert run["currentStep"] == "suggest"
    missing = client.post(f"{PACKS}/runs/{run['id']}/steps/suggest/output", json={"summary": "x"})
    assert missing.status_code == 422
    assert _submit(client, run, route="routine")["currentStep"] == "record"

    exception = _start(client, workflow)
    exception = _submit(client, _submit(client, _submit(client, exception)), route="exception")
    assert (exception["currentStep"], exception["waitingFor"]) == ("ask", "approval")


def test_decision_must_be_one_the_gate_offers(tmp_database):
    _, client = _installed_org(tmp_database)
    run = _to_gate(client, "ai_ethics_committee_review")  # a decide step: no rejected branch
    response = client.post(f"{PACKS}/runs/{run['id']}/decision", json={"decision": "reject"})
    assert response.status_code == 422
    assert _decide(client, run, "approve")["currentStep"] == "record"


def test_tampered_event_breaks_chain(tmp_database):
    _, client = _installed_org(tmp_database)
    run = _start(client)
    with tmp_database.begin() as conn:
        conn.execute(
            text("UPDATE workflow_run_events SET payload_json = :p WHERE run_id = :id AND seq = 1"),
            {"p": '{"x":1}', "id": run["id"]},
        )
    assert client.get(f"{PACKS}/runs/{run['id']}").json()["chainValid"] is False


def test_other_org_cannot_read_or_decide_run(tmp_database):
    _, client = _installed_org(tmp_database)
    run = _to_gate(client)
    _, other = _org(tmp_database)
    assert other.get(f"{PACKS}/runs/{run['id']}").status_code == 404
    assert other.post(f"{PACKS}/runs/{run['id']}/decision", json={"decision": "approve"}).status_code == 404
    assert other.post(f"{PACKS}/runs/{run['id']}/steps/collect/output", json={"summary": "x"}).status_code == 404
    assert other.get(f"{PACKS}/runs").json() == []


def test_foreign_system_id_is_404(tmp_database):
    _, client = _installed_org(tmp_database)
    response = client.post(f"{PACKS}/workflows/{WORKFLOW}/runs", json={"system_id": "not-in-this-org"})
    assert response.status_code == 404


def _raw():
    return copy.deepcopy(json.loads(pack_catalogue.DATA_FILE.read_text(encoding="utf-8")))


def test_loader_accepts_the_shipped_catalogue():
    assert len(pack_catalogue.load(_raw()).workflows) == 90


def test_loader_rejects_unknown_workflow_in_pattern():
    raw = _raw()
    raw["patterns"][0]["workflows"].append("missing")
    with pytest.raises(ValueError, match="unknown workflow"):
        pack_catalogue.load(raw)


def test_loader_rejects_unknown_next_step():
    raw = _raw()
    raw["workflows"][0]["steps"][0]["next"] = [{"to": "zzz", "label": None}]
    with pytest.raises(ValueError, match="unknown step"):
        pack_catalogue.load(raw)


def test_loader_rejects_unknown_requirement_and_orphans():
    raw = _raw()
    raw["workflows"][0]["mappings"][0]["key"] = "NOPE|1"
    with pytest.raises(ValueError, match="unknown requirement"):
        pack_catalogue.load(raw)
    raw = _raw()
    raw["packs"][0]["patterns"].pop()
    with pytest.raises(ValueError, match="is in no pack"):
        pack_catalogue.load(raw)


def test_requires_org_membership(tmp_database):
    org_id = _new_org(tmp_database)
    outsider = _client(tmp_database, _new_org(tmp_database))
    outsider.params = {"org_id": str(org_id)}
    assert outsider.get(PACKS).status_code == 404
    outsider.params = {}
    assert outsider.get(PACKS).status_code == 422
    assert TestClient(app).get(PACKS, params={"org_id": str(org_id)}).status_code in (401, 403)


def test_plain_member_can_read_but_not_change(tmp_database):
    org_id = _new_org(tmp_database)
    member = _client(tmp_database, org_id, role="member", token_role=UserRole.ANALYST)
    assert member.get(PACKS).status_code == 200
    assert member.post(f"{PACKS}/{FOUNDATION}/install").status_code == 403
    assert member.post(f"{PACKS}/bundles/BN-GENAI-COPILOT/install").status_code == 403
    _, owner = org_id, _client(tmp_database, org_id)
    owner.post(f"{PACKS}/{FOUNDATION}/install")
    run = _start(owner)
    assert member.post(f"{PACKS}/runs/{run['id']}/steps/collect/output", json={"summary": "x"}).status_code == 403


# --- builder ---------------------------------------------------------------


def _without_check(steps):
    """The policy review with its check step removed: collect goes straight to suggest."""
    steps = [s for s in steps if s["id"] != "check"]
    next(s for s in steps if s["id"] == "collect")["next"] = [{"to": "suggest", "label": None}]
    return steps


def test_published_version_drives_new_runs_and_old_runs_keep_theirs(tmp_database):
    _, client = _installed_org(tmp_database)
    url = f"{PACKS}/workflows/{WORKFLOW}"
    draft = client.post(f"{url}/draft").json()
    assert (draft["version"], draft["basedOn"], draft["problems"]) == (1, "2.3", [])
    assert client.post(f"{url}/draft").json()["version"] == 1  # one draft at a time

    saved = client.put(f"{url}/draft", json={"steps": _without_check(draft["steps"])})
    assert saved.status_code == 200 and saved.json()["problems"] == []
    detail = client.get(url).json()
    assert detail["version"] == "2.3" and detail["draft"]["version"] == 1  # a draft is not live
    old_run = _start(client)

    published = client.post(f"{url}/draft/publish").json()
    assert published["version"] == "org-1" and published["draft"] is None
    assert "check" not in [s["id"] for s in published["steps"]]
    assert [v["status"] for v in client.get(f"{url}/versions").json()] == ["published"]

    new_run = _start(client)
    assert new_run["version"] == "org-1"
    assert _submit(client, new_run)["currentStep"] == "suggest"
    assert _submit(client, old_run)["currentStep"] == "check"  # started on 2.3, stays on 2.3

    assert client.post(f"{url}/draft").json()["basedOn"] == "org-1"


def test_publish_refuses_a_draft_with_problems(tmp_database):
    _, client = _installed_org(tmp_database)
    url = f"{PACKS}/workflows/{WORKFLOW}"
    steps = client.post(f"{url}/draft").json()["steps"]
    steps = [s for s in steps if s["kind"] != "file"]
    for s in steps:
        s["next"] = [e for e in s["next"] if e["to"] != "file-evidence"]
    ask = next(s for s in steps if s["id"] == ASK_STEP)
    ask["next"] = [e for e in ask["next"] if not (e["label"] or "").startswith("approved")]
    steps.append({"id": "orphan", "kind": "check", "title": "Orphan check", "detail": "", "next": []})

    problems = client.put(f"{url}/draft", json={"steps": steps}).json()["problems"]
    assert "Keep a file evidence step so every run is sealed." in problems
    assert any("approves" in p for p in problems)
    assert "Orphan check cannot be reached from the start." in problems
    response = client.post(f"{url}/draft/publish")
    assert response.status_code == 422 and response.json()["detail"]["problems"] == problems
    assert client.get(url).json()["version"] == "2.3"


def test_draft_rules(tmp_database):
    org_id, client = _org(tmp_database)
    url = f"{PACKS}/workflows/{WORKFLOW}"
    assert client.post(f"{url}/draft").status_code == 409  # pack not installed
    client.post(f"{PACKS}/{FOUNDATION}/install")
    assert client.get(f"{url}/draft").status_code == 404
    client.post(f"{url}/draft")
    member = _client(tmp_database, org_id, role="member", token_role=UserRole.ANALYST)
    assert member.get(f"{url}/draft").status_code == 200
    assert member.post(f"{url}/draft/publish").status_code == 403
    _, other = _org(tmp_database)
    assert other.get(f"{url}/draft").status_code == 404
    assert client.put(f"{url}/draft", json={"steps": []}).status_code == 422
    assert client.delete(f"{url}/draft").status_code == 200
    assert client.get(f"{url}/draft").status_code == 404


def test_adding_a_framework_installs_its_packs_and_journeys_show_waiting_runs(tmp_database):
    _, client = _org(tmp_database)
    before = next(j for j in client.get(f"{PACKS}/journeys").json() if j["key"] == "ISO42001")
    assert before["workflows"] == [] and before["waiting"] == 0

    assert client.post(f"{PACKS}/journeys/ISO42001/install").status_code == 200
    installed = {p["id"] for p in client.get(PACKS).json() if p["installed"]}
    assert installed == set(before["contributingPacks"])

    run = _start(client)  # the AI policy review waits for its collect step
    after = next(j for j in client.get(f"{PACKS}/journeys").json() if j["key"] == "ISO42001")
    policy = next(w for w in after["workflows"] if w["id"] == WORKFLOW)
    assert policy["status"] == "waiting" and policy["stage"] and after["waiting"] == 1
    # A waiting run covers nothing: workflows cover once a run is done, evaluations once a result passes.
    assert after["coveredInstalled"] == 0

    journey = client.get(f"{PACKS}/journeys/ISO42001").json()
    assert all(w["stage"] for g in journey["groups"] for r in g["requirements"] for w in r["workflows"])
    assert client.post(f"{PACKS}/journeys/NOPE/install").status_code == 404
    assert run["status"] == "waiting"


def test_a_plain_member_cannot_add_a_framework(tmp_database):
    org_id = _new_org(tmp_database)
    member = _client(tmp_database, org_id, role="member", token_role=UserRole.ANALYST)
    assert member.post(f"{PACKS}/journeys/ISO42001/install").status_code == 403
# --- evaluation results ----------------------------------------------------
# Runs are produced by the real fairness engine and stored the way its router stores them.


def _system(engine, org_id, name="Credit model"):
    from database.governance_models import GovernanceAISystem, GovernanceWorkspace

    workspace_id, system_id = str(uuid.uuid4()), str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(GovernanceWorkspace.__table__.insert().values(id=workspace_id, org_id=str(org_id), name="Workspace"))
        conn.execute(GovernanceAISystem.__table__.insert().values(id=system_id, workspace_id=workspace_id, org_id=str(org_id), name=name))
    return system_id


def test_system_journey_returns_only_its_own_workflow_run(tmp_database):
    org_id, client = _installed_org(tmp_database)
    first = _system(tmp_database, org_id)
    second = _system(tmp_database, org_id)
    first_run = _start(client, system_id=first)
    key = sorted(pack_catalogue._C.covers[WORKFLOW])[0]
    url = f"{PACKS}/journeys/{pack_catalogue.REQUIREMENTS[key].framework}"

    def latest(system=None):
        response = client.get(url, params={"system": system} if system else {})
        assert response.status_code == 200, response.text
        return next(w["latestRun"] for g in response.json()["groups"] for r in g["requirements"]
                    if r["key"] == key for w in r["workflows"] if w["id"] == WORKFLOW)

    assert latest(second) is None
    second_run = _start(client, system_id=second)
    org_run = _start(client)
    waiting = client.get(f"{PACKS}/runs?status=waiting").json()
    assert {row["id"]: row["systemId"] for row in waiting} == {
        first_run["id"]: first, second_run["id"]: second, org_run["id"]: None,
    }
    assert latest(first)["systemId"] == first
    assert latest(first)["id"] == first_run["id"]
    assert latest(second)["id"] == second_run["id"]
    assert latest()["id"] == org_run["id"]
    other = _system(tmp_database, _new_org(tmp_database))
    for system in [other, "unknown", ""]:
        assert client.get(url, params={"system": system}).status_code == 404



def test_pack_and_workflow_read_latest_run_for_the_requested_system(tmp_database):
    org_id, client = _installed_org(tmp_database)
    first = _system(tmp_database, org_id)
    second = _system(tmp_database, org_id)
    first_run = _start(client, system_id=first)

    def latest(system=None):
        params = {"system": system} if system else {}
        library = client.get(f"{PACKS}/library/{FOUNDATION}", params=params)
        workflow = client.get(f"{PACKS}/workflows/{WORKFLOW}", params=params)
        assert library.status_code == workflow.status_code == 200
        ref = next(w for p in library.json()["patterns"] for w in p["workflows"] if w["id"] == WORKFLOW)
        assert ref["latestRun"] == workflow.json()["latestRun"]
        return ref["latestRun"]

    assert latest(second) is None
    second_run = _start(client, system_id=second)
    org_run = _start(client)
    assert latest(first)["id"] == first_run["id"]
    assert latest(second)["id"] == second_run["id"]
    assert latest()["id"] == org_run["id"]
    foreign = _system(tmp_database, _new_org(tmp_database))
    for path in [f"library/{FOUNDATION}", f"workflows/{WORKFLOW}", "journeys"]:
        for bad_id in [foreign, "unknown", ""]:
            assert client.get(f"{PACKS}/{path}", params={"system": bad_id}).status_code == 404


def _store(engine, org_id, system_id, evidence_type, content, at, *, source=None, baseline_id=None, provenance=None):
    from database.governance_models import GovernanceEvidence

    evidence_id = str(uuid.uuid4())
    metadata = {"provenance_class": provenance} if provenance else {}
    if baseline_id:
        metadata["baseline_evidence_id"] = baseline_id
    with engine.begin() as conn:
        conn.execute(
            GovernanceEvidence.__table__.insert().values(
                id=evidence_id, system_id=system_id, org_id=str(org_id), evidence_type=evidence_type,
                content_json=json.dumps(content), status="collected", created_at=at, source=source,
                metadata_json=json.dumps(metadata),
            )
        )
    return evidence_id


def _decisions(fair: bool, attribute="gender") -> bytes:
    rows = ["y_true,y_pred," + attribute]
    for i in range(400):
        group = "a" if i % 2 else "b"
        pred = (i // 2) % 2 if fair else int(group == "a")
        rows.append(f"{(i // 2) % 2},{pred},{group}")
    return "\n".join(rows).encode()


def _fairness(fair: bool, attribute="gender"):
    from src.application.services.fairness_run_service import run_fairness

    return run_fairness(_decisions(fair, attribute), outcome="y_true", prediction="y_pred", attributes=[attribute], favorable_label=1)


def _requirement(client, framework, key):
    journey = client.get(f"{PACKS}/journeys/{framework}").json()
    return next(r for g in journey["groups"] for r in g["requirements"] if r["key"] == key)


def test_a_passing_fairness_run_marks_its_requirements_tested(tmp_database):
    org_id, client = _org(tmp_database)
    key = "NISTRMF|MEASURE 2.11"  # tested by EV-FAI-01 and EV-FAI-02
    assert _requirement(client, "NISTRMF", key)["status"] == "available"
    assert client.get(f"{PACKS}/evaluations/EV-FAI-01").json()["results"]["status"] == "not_run"

    _store(tmp_database, org_id, _system(tmp_database, org_id), "fairness_test", _fairness(True), "2026-11-01T10:00:00")
    result = client.get(f"{PACKS}/evaluations/EV-FAI-01").json()["results"]
    assert result["status"] == "passed"
    assert result["systems"][0]["systemName"] == "Credit model" and result["systems"][0]["detail"].startswith("Impact ratio gender")
    requirement = _requirement(client, "NISTRMF", key)
    assert requirement["status"] == "tested"
    assert {e["id"]: e["result"] for e in requirement["evaluations"]}["EV-FAI-01"] == "passed"

    _, other = _org(tmp_database)
    assert other.get(f"{PACKS}/evaluations/EV-FAI-01").json()["results"]["status"] == "not_run"


def test_a_failing_system_fails_the_evaluation_and_the_latest_run_counts(tmp_database):
    org_id, client = _org(tmp_database)
    fair, unfair = _system(tmp_database, org_id, "Fair model"), _system(tmp_database, org_id, "Skewed model")
    _store(tmp_database, org_id, fair, "fairness_test", _fairness(True), "2026-11-01T10:00:00")
    _store(tmp_database, org_id, unfair, "fairness_test", _fairness(False), "2026-11-01T11:00:00")
    assert client.get(f"{PACKS}/evaluations/EV-FAI-01").json()["results"]["status"] == "failed"
    assert _requirement(client, "NISTRMF", "NISTRMF|MEASURE 2.11")["status"] == "available"

    _store(tmp_database, org_id, unfair, "fairness_test", _fairness(True), "2026-11-02T09:00:00")  # fixed and re-run
    assert client.get(f"{PACKS}/evaluations/EV-FAI-01").json()["results"]["status"] == "passed"


def test_india_bias_needs_an_india_attribute_and_drift_needs_a_baseline(tmp_database):
    from src.application.services.fairness_run_service import MONITORING_SOURCE, run_monitoring

    org_id, client = _org(tmp_database)
    system = _system(tmp_database, org_id)
    _store(tmp_database, org_id, system, "fairness_test", _fairness(True, "gender"), "2026-11-01T10:00:00")
    assert client.get(f"{PACKS}/evaluations/EV-FAI-06").json()["results"]["status"] == "not_run"
    _store(tmp_database, org_id, system, "fairness_test", _fairness(True, "caste"), "2026-11-01T11:00:00")
    assert client.get(f"{PACKS}/evaluations/EV-FAI-06").json()["results"]["status"] == "passed"

    monitoring = run_monitoring(_decisions(True), prediction="y_pred", attributes=["gender"], favorable_label=1)
    unpaired = _system(tmp_database, org_id, "Unpaired monitoring")
    _store(tmp_database, org_id, unpaired, "monitoring", monitoring, datetime.now(timezone.utc).isoformat(),
           source=MONITORING_SOURCE, provenance="measured")
    drift = client.get(f"{PACKS}/evaluations/EV-FAI-07").json()["results"]
    assert drift["status"] == "insufficient" and drift["systems"][0]["detail"] == "No baseline run to compare against"
    assert client.get(f"{PACKS}/evaluations/EV-SEC-22").json()["results"]["status"] == "not_run"  # engine since Nov 2026, not run yet
    assert client.get(f"{PACKS}/evaluations/EV-TST-01").json()["results"]["status"] == "not_run"  # has an engine, not run yet


@pytest.fixture
def drift_catalogue(tmp_database):
    from src.application.services.fairness_run_service import MONITORING_SOURCE, RUN_SOURCE

    org_id, client = _org(tmp_database)
    system = _system(tmp_database, org_id)
    now = datetime.now(timezone.utc)

    def store(kind, content, age, baseline_id=None, **kwargs):
        kwargs.setdefault("source", {"fairness_test": RUN_SOURCE, "monitoring": MONITORING_SOURCE}[kind])
        kwargs.setdefault("provenance", "measured")
        return _store(tmp_database, org_id, system, kind, content, (now - timedelta(days=age)).isoformat(),
                      baseline_id=baseline_id, **kwargs)

    def result():
        return client.get(f"{PACKS}/evaluations/EV-FAI-07").raise_for_status().json()["results"]

    def snapshot():
        return client.get(f"/api/v1/ai-governance/systems/{system}/gate").raise_for_status().json()["monitoringSnapshot"]

    return store, result, snapshot


def test_drift_catalogue_needs_a_current_snapshot_and_the_same_measured_baseline(drift_catalogue):
    from src.application.services.fairness_run_service import run_monitoring

    store, result, _ = drift_catalogue
    baseline = _fairness(True)
    stable = run_monitoring(_decisions(True), prediction="y_pred", attributes=["gender"], baseline=baseline, favorable_label=1)
    first = store("fairness_test", baseline, 14)
    store("monitoring", stable, 12, first)
    assert result()["status"] == "insufficient"  # outside 1.5 cadences
    store("monitoring", stable, 4, first)
    assert result()["status"] == "passed"
    replacement = store("fairness_test", baseline, 3)
    assert result()["status"] == "insufficient"  # old result cannot prove today's baseline
    store("monitoring", stable, 2, replacement)
    assert result()["status"] == "passed"
    shifted = run_monitoring(_decisions(False), prediction="y_pred", attributes=["gender"], baseline=baseline, favorable_label=1)
    newest = store("monitoring", shifted, 1, replacement)
    assert result()["status"] == "failed"
    assert result()["systems"][0]["evidenceId"] == newest


def test_drift_catalogue_explains_a_rate_alert_when_the_impact_ratio_passes(drift_catalogue):
    from src.application.services.fairness_run_service import run_monitoring

    store, result, snapshot = drift_catalogue
    baseline = _fairness(True)
    first = store("fairness_test", baseline, 2)
    # Both groups move from 50% to 45%. The impact ratio remains 1.
    data = "gender,y_pred\n" + "".join(f"{g},{int(i < 45)}\n" for g in ("a", "b") for i in range(100))
    measured = run_monitoring(data.encode(), prediction="y_pred", attributes=["gender"], baseline=baseline)
    newest = store("monitoring", measured, 1, first)
    gate = snapshot()
    system, = result()["systems"]
    assert gate["evidenceId"] == system["evidenceId"] == newest
    assert gate["driftStatus"] == "drifting" and system["status"] == "passed"
    assert "impact-ratio change 0.000" in system["detail"]
    assert "Monitoring detected drift in selection rates" in system["detail"]


def test_drift_catalogue_requires_every_attribute_to_pass_even_during_a_rate_alert(drift_catalogue):
    from src.application.services.fairness_run_service import run_monitoring

    store, result, snapshot = drift_catalogue
    baseline = _fairness(True)
    baseline["attributes"].append({**baseline["attributes"][0], "attribute": "region"})
    first = store("fairness_test", baseline, 3)
    for age, count_b, expected in [(2, 45, "insufficient"), (1, 50, "failed")]:
        data = "gender,y_pred\n" + "".join(f"{g},{int(i < n)}\n" for g, n in [("a", 45), ("b", count_b)] for i in range(100))
        measured = run_monitoring(data.encode(), prediction="y_pred", attributes=["gender"], baseline=baseline)
        store("monitoring", measured, age, first)
        system, = result()["systems"]
        assert snapshot()["driftStatus"] == "drifting"
        assert system["status"] == expected
        assert "Monitoring detected drift in selection rates" in system["detail"]


def test_drift_catalogue_ignores_imports_and_keeps_the_latest_incomplete_measurement(drift_catalogue):
    from src.application.services.fairness_run_service import MONITORING_SOURCE, RUN_SOURCE, run_monitoring

    store, result, snapshot = drift_catalogue
    baseline = _fairness(True)
    first = store("fairness_test", baseline, 7)
    stable = run_monitoring(_decisions(True), prediction="y_pred", attributes=["gender"], baseline=baseline)
    newest = store("monitoring", stable, 6, first)
    store("fairness_test", baseline, 5, provenance=None)
    store("fairness_test", baseline, 4, source=MONITORING_SOURCE)
    store("monitoring", stable, 3, first, provenance=None)
    store("monitoring", stable, 2, first, source=RUN_SOURCE)
    system, = result()["systems"]
    assert system["evidenceId"] == snapshot()["evidenceId"] == newest
    assert system["status"] == "passed" and "no drift" in system["detail"]
    incomplete = store("monitoring", {"attributes": []}, 1, first)
    system, = result()["systems"]
    assert system["evidenceId"] == incomplete and system["status"] == "insufficient"


def test_drift_catalogue_rejects_a_legacy_ratio_over_different_groups(drift_catalogue):
    from src.application.services.fairness_run_service import run_monitoring

    store, result, _ = drift_catalogue
    baseline = _fairness(True)
    first = store("fairness_test", baseline, 2)
    # The shared group's rate changed. Early monitoring also stored a numeric ratio
    # for a/c against a/b, before the engine checked that both populations matched.
    data = "gender,y_pred\n" + "".join(f"{g},{int(i < 45)}\n" for g in ("a", "c") for i in range(100))
    legacy = run_monitoring(data.encode(), prediction="y_pred", attributes=["gender"], baseline=baseline)
    legacy.pop("drift_status")
    attr, = legacy["attributes"]
    attr["impact_ratio_change"] = 0.0
    attr["checks"].pop("impact_ratio_stable", None)
    newest = store("monitoring", legacy, 1, first)
    system, = result()["systems"]
    assert system["evidenceId"] == newest and system["status"] == "insufficient"


def test_deciding_on_your_own_proposal_is_recorded_not_blocked(tmp_database):
    org_id, author = _installed_org(tmp_database)
    run = _to_gate(author)
    submitted = [e["payload"]["submittedBy"] for e in run["events"] if e["kind"] == "step.completed" and "submittedBy" in e["payload"]]
    assert run["proposalBy"] == submitted[-1]

    decided = _decide(author, run, "approve")  # allowed: a one-person organisation must still be able to decide
    gate = next(e for e in reversed(decided["events"]) if e["kind"] == "gate.decided")
    assert gate["payload"]["selfReview"] is True

    reviewer = _client(tmp_database, org_id)
    other = _decide(reviewer, _to_gate(author), "approve")
    gate = next(e for e in reversed(other["events"]) if e["kind"] == "gate.decided")
    assert "selfReview" not in gate["payload"]


# --- the agent and the organisation's model -------------------------------------


def _agent(client, run):
    response = client.post(f"{PACKS}/runs/{run['id']}/steps/{run['currentStep']}/agent")
    assert response.status_code == 200, response.text
    return response.json()


def _completed(run, step_id):
    return next(e["payload"] for e in reversed(run["events"]) if e["kind"] == "step.completed" and e["stepId"] == step_id)


def _save_provider(client, **body):
    return client.put(f"{PACKS}/ai-provider", json={"provider": "anthropic", "apiKey": "sk-ant-test-key-wxyz", **body})


def test_without_a_provider_the_agent_does_steps_by_rules(tmp_database):
    org_id, client = _installed_org(tmp_database)
    system = _system(tmp_database, org_id)
    _store(tmp_database, org_id, system, "fairness_test", _fairness(False), "2026-11-01T10:00:00")
    run = _start(client, system_id=system)
    collected = _agent(client, run)
    payload = _completed(collected, "collect")
    assert (payload["mode"], payload["source"], payload["submittedBy"]) == ("rules", "agent", "agent")
    assert payload["requestedBy"] and "Evidence on file: 1 records (1 fairness_test)" in payload["summary"]
    assert "failed" in payload["summary"] and collected["currentStep"] != "collect"
    while collected["waitingFor"] == "input":
        collected = _agent(client, collected)
    assert collected["waitingFor"] == "approval" and collected["proposalBy"] == "agent"


def test_reviewing_a_draft_does_not_advance_or_choose_the_branch(tmp_database):
    _, client = _org(tmp_database)
    client.post(f"{PACKS}/{MONITORING}/install")
    workflow = "agent_activity_monitoring"
    steps = client.get(f"{PACKS}/workflows/{workflow}").json()["steps"]
    assert {s["execution"] for s in steps} == {"input", "automatic", "decision"}
    run = _submit(client, _submit(client, _start(client, workflow)))
    url = f"{PACKS}/runs/{run['id']}"
    step = f"{url}/steps/suggest"
    draft = client.post(f"{step}/draft").json()
    assert draft["mode"] == "rules" and draft["route"] == "exception" and draft["summary"]
    assert client.get(url).json()["events"] == run["events"]
    edited = {"summary": "Checked the record", "route": "routine", "draft_mode": "rules"}
    accepted = client.post(f"{step}/output", json=edited).json()
    assert accepted["currentStep"] == "record"
    assert _completed(accepted, "suggest")["summary"] == edited["summary"]
    assert _completed(accepted, "suggest")["source"] == "manual"
    assert client.post(f"{step}/output", json=edited).status_code == 409
    record = f"{url}/steps/record/output"
    claim = {"summary": "Filed ticket", "external_completed": True, "external_reference": " "}
    assert client.post(record, json=claim).status_code == 422
    assert client.get(url).json()["events"] == accepted["events"]
    claim["external_reference"] = "CASE-42"
    filed = client.post(record, json=claim).json()
    assert _completed(filed, "record")["externalReference"] == "CASE-42"
    gate = _submit(client, _submit(client, _submit(client, _start(client, workflow))), route="exception")
    assert client.post(f"{PACKS}/runs/{gate['id']}/steps/ask/draft").status_code == 409


def test_rules_send_a_run_with_gaps_down_the_exception_branch(tmp_database):
    org_id, client = _org(tmp_database)
    client.post(f"{PACKS}/{MONITORING}/install")
    run = _start(client, "agent_activity_monitoring")  # no system and no evidence: a gap
    while run["currentStep"] != "suggest":
        run = _agent(client, run)
    run = _agent(client, run)
    assert _completed(run, "suggest")["route"] == "exception" and run["currentStep"] == "ask"


def test_a_saved_provider_never_returns_its_key_and_keeps_it_when_left_blank(tmp_database):
    org_id, client = _org(tmp_database)
    providers = {p["id"] for p in client.get(f"{PACKS}/ai-providers").json()}
    assert {"anthropic", "openai", "azure_openai", "bedrock", "google", "sarvam", "ollama"} <= providers
    assert client.get(f"{PACKS}/ai-provider").json() == {"config": None}

    config = _save_provider(client).json()["config"]
    assert (config["provider"], config["model"], config["keyHint"], config["hasKey"]) == ("anthropic", "claude-opus-5-5", "...wxyz", True)
    assert "sk-ant-test-key-wxyz" not in json.dumps(config)
    with tmp_database.connect() as conn:
        stored = conn.execute(text("SELECT api_key_enc FROM org_ai_providers")).scalar()
    assert stored and "sk-ant-test-key-wxyz" not in stored

    kept = client.put(f"{PACKS}/ai-provider", json={"provider": "anthropic", "model": "claude-sonnet-5-5"}).json()["config"]
    assert (kept["model"], kept["keyHint"]) == ("claude-sonnet-5-5", "...wxyz")
    assert client.put(f"{PACKS}/ai-provider", json={"provider": "openai"}).status_code == 422  # a new provider needs its own key

    member = _client(tmp_database, org_id, role="member", token_role=UserRole.ANALYST)
    assert member.get(f"{PACKS}/ai-provider").json()["config"]["keyHint"] == "...wxyz"
    assert _save_provider(member).status_code == 403
    assert client.delete(f"{PACKS}/ai-provider").json() == {"config": None}


def test_endpoints_must_be_public_https(tmp_database):
    _, client = _org(tmp_database)
    for url in ("http://models.example.com/v1", "https://localhost:11434/v1", "https://127.0.0.1/v1", "https://169.254.169.254/v1"):
        response = client.put(f"{PACKS}/ai-provider", json={"provider": "ollama", "baseUrl": url, "model": "llama3"})
        assert response.status_code == 422, url
    assert client.put(f"{PACKS}/ai-provider", json={"provider": "bedrock", "apiKey": "k" * 12, "region": "nowhere"}).status_code == 422


def test_testing_a_provider_reports_the_result_and_records_it(tmp_database, monkeypatch):
    from api.routes import llm

    _, client = _org(tmp_database)
    _save_provider(client)

    async def models(conn):
        assert conn.api_key == "sk-ant-test-key-wxyz"  # the stored key, since the form left it blank
        return ["claude-opus-5-5", "claude-sonnet-5-5"]

    async def answer(conn, system, user, schema):
        return {"ok": True}, {"model": conn.model, "latencyMs": 1, "usage": {}}

    monkeypatch.setattr(llm, "list_models", models)
    monkeypatch.setattr(llm, "complete", answer)
    result = client.post(f"{PACKS}/ai-provider/test", json={"provider": "anthropic"}).json()
    assert result["ok"] and result["models"] == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert client.get(f"{PACKS}/ai-provider").json()["config"]["testedOk"] is True

    async def rejected(conn):
        raise llm.LLMError("Anthropic rejected the key")

    monkeypatch.setattr(llm, "list_models", rejected)
    result = client.post(f"{PACKS}/ai-provider/test", json={"provider": "anthropic"}).json()
    assert (result["ok"], result["message"]) == (False, "Anthropic rejected the key")
    assert client.get(f"{PACKS}/ai-provider").json()["config"]["testMessage"] == "Anthropic rejected the key"


def test_the_grok_cli_stands_in_for_the_saved_provider_where_it_is_enabled_and_is_never_saved(tmp_database, monkeypatch, tmp_path):
    from config.settings import settings
    from tests.grok_helpers import fake_grok, recorded, stream

    _, client = _org(tmp_database)
    monkeypatch.setattr(settings, "grok_cli_enabled", False)
    assert "grok_cli" not in {p["id"] for p in client.get(f"{PACKS}/ai-providers").json()}
    for path, call in ((f"{PACKS}/ai-provider", client.put), (f"{PACKS}/ai-provider/test", client.post)):
        response = call(path, json={"provider": "grok_cli"})
        assert (response.status_code, response.json()["detail"]) == (422, "The Grok CLI is not enabled on this server")
    _save_provider(client)
    with tmp_database.connect() as conn:
        saved = conn.execute(text("SELECT * FROM org_ai_providers")).mappings().one()

    agent = '{"summary": "Model output", "route": "", "confidence": "high"}'
    calls = fake_grok(monkeypatch, tmp_path, out=stream(agent))
    assert "grok_cli" in {p["id"] for p in client.get(f"{PACKS}/ai-providers").json()}
    config = client.get(f"{PACKS}/ai-provider").json()["config"]
    assert (config["provider"], config["providerName"], config["model"], config["enabled"], config["hasKey"]) == (
        "grok_cli", "Grok CLI (local)", "grok-4.7", True, False)
    for response in (client.put(f"{PACKS}/ai-provider", json={"provider": "grok_cli"}), client.delete(f"{PACKS}/ai-provider")):
        assert response.status_code == 409 and "saves nothing" in response.json()["detail"]
    client.post(f"{PACKS}/{MONITORING}/install")
    payload = _completed(_agent(client, _start(client, "agent_activity_monitoring")), "collect")
    assert (payload["mode"], payload["provider"], payload["model"], payload["summary"]) == ("llm", "grok_cli", "grok-4.7", "Model output")
    assert '"workflow"' in recorded(calls)[-1]["prompt"]

    fake_grok(monkeypatch, tmp_path)
    result = client.post(f"{PACKS}/ai-provider/test", json={"provider": "grok_cli"}).json()
    assert (result["ok"], result["message"], result["models"]) == (True, "grok-4.7 answered", ["grok-4.7", "grok-4.6", "grok-4.5"])
    with tmp_database.connect() as conn:
        assert conn.execute(text("SELECT * FROM org_ai_providers")).mappings().one() == saved  # the saved key and test are untouched

    monkeypatch.setattr(settings, "grok_cli_enabled", False)
    assert client.get(f"{PACKS}/ai-provider").json()["config"]["provider"] == "anthropic"


def test_a_saved_grok_cli_row_reads_as_off_where_the_cli_is_not_enabled(tmp_database, monkeypatch):
    from config.settings import settings

    org_id, client = _installed_org(tmp_database)
    monkeypatch.setattr(settings, "grok_cli_enabled", False)
    with tmp_database.begin() as conn:  # as an earlier build saved it
        conn.execute(
            text("INSERT INTO org_ai_providers (org_id, provider, model, fields_json, enabled, updated_by, updated_at) "
                 "VALUES (:org, 'grok_cli', 'grok-4.7', '{}', TRUE, 'u', '2026-11-07T10:00:00')"),
            {"org": org_id},
        )
    config = client.get(f"{PACKS}/ai-provider").json()["config"]
    assert (config["provider"], config["enabled"]) == ("grok_cli", False)
    assert _completed(_agent(client, _start(client)), "collect")["mode"] == "rules"


def test_with_a_provider_the_model_does_the_step_and_the_trace_is_on_the_ledger(tmp_database, monkeypatch):
    from api.routes import llm

    org_id, client = _org(tmp_database)
    client.post(f"{PACKS}/{MONITORING}/install")
    _save_provider(client)
    seen = {}

    async def answer(conn, system, user, schema):
        seen["facts"] = json.loads(user)
        route = "routine" if seen["facts"]["step"]["branches"] else ""
        return {"summary": "Model output", "route": route, "confidence": "high"}, {
            "model": conn.model, "latencyMs": 12, "usage": {"inputTokens": 10, "outputTokens": 5}}

    monkeypatch.setattr(llm, "complete", answer)
    run = _start(client, "agent_activity_monitoring")
    run = _agent(client, run)
    payload = _completed(run, "collect")
    assert (payload["mode"], payload["model"], payload["confidence"], payload["summary"]) == ("llm", "claude-opus-5-5", "high", "Model output")
    assert len(payload["promptHash"]) == 64 and seen["facts"]["workflow"]["name"]
    while run["currentStep"] != "suggest":
        run = _agent(client, run)
    run = _agent(client, run)
    assert _completed(run, "suggest")["route"] == "routine" and run["currentStep"] == "record"
    assert run["chainValid"]

    async def failing(conn, system, user, schema):
        raise llm.LLMError("Anthropic is rate limiting this key")

    monkeypatch.setattr(llm, "complete", failing)
    waiting = _start(client, "agent_activity_monitoring")
    response = client.post(f"{PACKS}/runs/{waiting['id']}/steps/collect/agent")
    assert response.status_code == 502 and response.json()["detail"] == "Anthropic is rate limiting this key"
    assert client.get(f"{PACKS}/runs/{waiting['id']}").json()["currentStep"] == "collect"

    client.put(f"{PACKS}/ai-provider", json={"provider": "anthropic", "enabled": False})
    assert _completed(_agent(client, waiting), "collect")["mode"] == "rules"  # switched off: rules again


def test_the_agent_only_does_a_step_that_is_waiting_for_output(tmp_database):
    _, client = _installed_org(tmp_database)
    gate = _to_gate(client)
    assert client.post(f"{PACKS}/runs/{gate['id']}/steps/{gate['currentStep']}/agent").status_code == 409


def test_ask_counts_the_fleet_and_labels_limited_details(tmp_database, monkeypatch):
    from api.routes import llm

    org, client = _installed_org(tmp_database)
    _save_provider(client)
    for i in range(61):
        _system(tmp_database, org, f"System {i:02d}")
    for _ in range(31):
        _start(client)
    other, other_client = _installed_org(tmp_database)
    _system(tmp_database, other, "Another organisation")
    _start(other_client)
    prompts = []

    async def answer(conn, system_prompt, user, schema):
        prompts.append(json.loads(user)["facts"])
        return {"answer": "Some systems need review."}, {"model": conn.model}

    monkeypatch.setattr(llm, "complete", answer)

    def ask(question):
        response = client.post(f"{PACKS}/ask", json={"question": question})
        assert response.status_code == 200, response.text
        return response.json()

    assert ask("How many AI systems do we have?")["answer"] == "61 registered systems."
    assert ask("How many workflow runs are waiting?")["answer"] == "31 waiting workflow runs."
    combined = ask("How many systems and waiting runs are there?")
    assert combined["scope"]["exactCounts"] and combined["answer"] == "61 registered systems and 31 waiting workflow runs."
    assert ask("How many systems are in our portfolio?")["answer"] == "61 registered systems."
    assert not prompts

    body = ask("How many systems have missing evidence?")
    assert body["answer"] == "Some systems need review."
    assert body["systemsRead"] == 60 and body["runsRead"] == 30
    assert body["scope"] == prompts[0]["scope"]
    assert body["scope"]["systemsTotal"] == 61 and body["scope"]["waitingRunsTotal"] == 31
    assert body["scope"]["systemsTruncated"] and body["scope"]["waitingRunsTruncated"]
    assert [s["name"] for s in prompts[0]["systems"]] == [f"System {i:02d}" for i in range(60)]
    assert len(prompts[0]["waitingRuns"]) == 30


def test_ask_answers_from_the_estate_and_cites_only_this_orgs_systems(tmp_database, monkeypatch):
    from api.routes import llm

    org_id, client = _org(tmp_database)
    assert client.post(f"{PACKS}/ask", json={"question": "Which systems are blocked?"}).status_code == 409  # no provider yet
    system = _system(tmp_database, org_id)
    _store(tmp_database, org_id, system, "fairness_test", _fairness(False), "2026-11-01T10:00:00")
    _save_provider(client)
    seen = {}

    async def answer(conn, system_prompt, user, schema):
        seen["prompt"] = json.loads(user)
        seen["system"] = system_prompt
        seen["schema"] = schema
        return {"answer": "Credit model fails fairness.", "board": '  root = Board([m])\nm = ReleaseMatrix("failing")  ', "systems": [{"id": system, "reason": "Fairness fails"}, {"id": "not-ours", "reason": "x"}]}, {
            "model": conn.model, "latencyMs": 5, "usage": {}}

    monkeypatch.setattr(llm, "complete", answer)
    body = client.post(f"{PACKS}/ask", json={"question": "Which systems are blocked?"}).json()
    assert body["answer"] == "Credit model fails fairness."
    assert body["systems"] == [{"id": system, "name": "Credit model", "reason": "Fairness fails"}]
    assert body["systemsRead"] == 1 and seen["prompt"]["question"] == "Which systems are blocked?"
    assert body["scope"]["systemsTotal"] == 1 and body["scope"]["waitingRunsTotal"] == 0
    assert not body["scope"]["systemsTruncated"] and not body["scope"]["waitingRunsTruncated"]
    assert body["board"] == 'root = Board([m])\nm = ReleaseMatrix("failing")'  # trimmed, passed on for the page to check
    assert "ReleaseMatrix(filter:" in seen["system"] and "board" in seen["schema"]["required"]  # the model is told the widgets
    assert "choose it even if the facts do not answer" in seen["system"]  # a widget may answer what the facts lack
    assert "how FairMind works" in seen["system"]  # but how-to questions stay plain prose
    gate = seen["prompt"]["facts"]["systems"][0]
    assert gate["verdict"] and any(c["label"] for c in gate["checks"])

    async def failing(conn, system_prompt, user, schema):
        raise llm.LLMError("Anthropic is rate limiting this key")

    async def prose_only(conn, system_prompt, user, schema):
        return {"answer": "Nothing is blocked.", "systems": []}, {"model": conn.model, "latencyMs": 5, "usage": {}}

    monkeypatch.setattr(llm, "complete", prose_only)
    assert client.post(f"{PACKS}/ask", json={"question": "Anything?"}).json()["board"] == ""  # a model that skips the board still answers

    monkeypatch.setattr(llm, "complete", failing)
    failed = client.post(f"{PACKS}/ask", json={"question": "Anything?"})
    assert failed.status_code == 502 and failed.json()["detail"] == "Anthropic is rate limiting this key"
    assert client.post(f"{PACKS}/ask", json={"question": ""}).status_code == 422


def test_pinned_boards_are_private_to_the_person_and_capped(tmp_database):
    from src.api.routers.packs import BOARDS_MAX

    org_id, mine = _org(tmp_database)
    colleague = _client(tmp_database, org_id)  # same organisation, another person
    stranger = _org(tmp_database)[1]  # another organisation
    board = {"question": "Which systems fail?", "board": 'root = Board([m])\nm = ReleaseMatrix("failing")'}

    pinned = mine.post(f"{PACKS}/boards", json=board)
    assert pinned.status_code == 200 and pinned.json()["question"] == board["question"]
    assert [b["id"] for b in mine.get(f"{PACKS}/boards").json()["boards"]] == [pinned.json()["id"]]
    assert colleague.get(f"{PACKS}/boards").json()["boards"] == []
    assert stranger.get(f"{PACKS}/boards").json()["boards"] == []
    assert colleague.delete(f"{PACKS}/boards/{pinned.json()['id']}").status_code == 404  # not theirs to unpin
    assert stranger.delete(f"{PACKS}/boards/{pinned.json()['id']}").status_code == 404
    assert mine.post(f"{PACKS}/boards", json={"question": "", "board": "x"}).status_code == 422
    assert mine.post(f"{PACKS}/boards", json={"question": "q", "board": ""}).status_code == 422

    for _ in range(BOARDS_MAX - 1):
        assert mine.post(f"{PACKS}/boards", json=board).status_code == 200
    assert mine.post(f"{PACKS}/boards", json=board).status_code == 409
    assert mine.delete(f"{PACKS}/boards/{pinned.json()['id']}").status_code == 200
    assert mine.post(f"{PACKS}/boards", json=board).status_code == 200  # room again


def _finish(client, workflow, **body):
    """Run a workflow with no branching step to done, approving at its gate."""
    run = _start(client, workflow, **body)
    while run["status"] != "done":
        run = _decide(client, run, "approve") if run["waitingFor"] == "approval" else _submit(client, run)
    return run


def _gate_check(engine, system_id, check):
    from sqlalchemy.orm import Session
    from api.routes.fairness_runs import _gate_payload

    with Session(bind=engine) as db:
        return next(c for c in _gate_payload(db, system_id, "high")["checks"] if c["key"] == check)


def test_a_completed_oversight_run_attests_the_gate_check_and_a_rejected_one_does_not(tmp_database):
    org_id, client = _org(tmp_database)
    client.post(f"{PACKS}/PK-OVERSIGHT/install")
    system = _system(tmp_database, org_id)
    rejected = _start(client, "human_oversight_effectiveness", system_id=system)
    while rejected["waitingFor"] == "input":
        rejected = _submit(client, rejected)
    assert _decide(client, rejected, "reject")["status"] == "done"
    assert _gate_check(tmp_database, system, "human_oversight")["state"] == "open"

    run = _finish(client, "human_oversight_effectiveness", system_id=system)
    check = _gate_check(tmp_database, system, "human_oversight")
    assert (check["state"], check["evidenceClass"]) == ("attested", "manual")
    with tmp_database.connect() as conn:
        content = conn.execute(text("SELECT content_json FROM governance_evidence WHERE id = :id"), {"id": check["evidenceId"]}).scalar()
    assert json.loads(content) == {"runId": run["id"], "workflowId": "human_oversight_effectiveness", "sealedHeadHash": run["events"][-1]["hash"]}


def test_a_completed_run_does_not_shadow_a_measured_evaluation_run_of_its_check(tmp_database):
    from database.governance_models import GovernanceEvidence

    org_id, client = _org(tmp_database)
    client.post(f"{PACKS}/PK-OVERSIGHT/install")
    system = _system(tmp_database, org_id)
    with tmp_database.begin() as conn:
        conn.execute(GovernanceEvidence.__table__.insert().values(
            id=str(uuid.uuid4()), system_id=system, org_id=str(org_id), evidence_type="evaluation_run", confidence=1.0, status="collected",
            content_json=json.dumps({"evaluationId": "EV-OVS-01", "status": "passed"}), metadata_json=json.dumps({"provenance_class": "measured"}),
            created_at=datetime.now(timezone.utc).isoformat(),
        ))
    assert _gate_check(tmp_database, system, "human_oversight")["state"] == "proven"
    _finish(client, "human_oversight_effectiveness", system_id=system)
    check = _gate_check(tmp_database, system, "human_oversight")
    assert (check["state"], check["evidenceClass"]) == ("proven", "measured")


def _change(engine, org_id, system_id, reopens, number=1):
    from database.governance_models import GovernanceSystemChange

    with engine.begin() as conn:
        conn.execute(GovernanceSystemChange.__table__.insert().values(
            system_id=system_id, org_id=str(org_id), number=number, parts_json='["threshold"]', reopens_json=json.dumps(reopens),
            material=True, recorded_by="owner", seal="x",
        ))


def test_a_run_a_change_superseded_is_labelled_reopened_and_does_not_block_the_attestation(tmp_database):
    from sqlalchemy.orm import Session
    from api.routes.ai_governance import _fetch_evidence_records, _summarize_evidence
    from api.routes.fairness_runs import _gate_payload
    from database.governance_models import GovernanceEvidence

    org_id, client = _org(tmp_database)
    client.post(f"{PACKS}/PK-OVERSIGHT/install")
    system = _system(tmp_database, org_id)
    with tmp_database.begin() as conn:
        conn.execute(GovernanceEvidence.__table__.insert().values(
            id=str(uuid.uuid4()), system_id=system, org_id=str(org_id), evidence_type="evaluation_run", confidence=1.0, status="collected",
            content_json=json.dumps({"evaluationId": "EV-OVS-01", "status": "passed"}), metadata_json=json.dumps({"provenance_class": "measured"}),
            created_at="2026-11-01T10:00:00+00:00",
        ))
    _change(tmp_database, org_id, system, ["fairness"])  # reopens fairness only, but makes every earlier evaluation run stale
    with Session(bind=tmp_database) as db:
        gate = _gate_payload(db, system, "high")
        summary = _summarize_evidence(_fetch_evidence_records(db, system), system, db)
    check = next(c for c in gate["checks"] if c["key"] == "human_oversight")
    assert (check["state"], check.get("reopenedBy")) == ("open", 1) and "Change 1 reopened human oversight" in gate["reasons"]
    assert "human oversight evidence" in summary["missingSignals"]  # the file says what the gate says
    _finish(client, "human_oversight_effectiveness", system_id=system)
    check = _gate_check(tmp_database, system, "human_oversight")
    assert (check["state"], check["evidenceClass"]) == ("attested", "manual")


def test_a_system_view_and_its_agent_see_only_that_systems_results(tmp_database):
    from sqlalchemy.orm import Session
    from api.routes import packs

    org_id, client = _org(tmp_database)
    tested, untested = _system(tmp_database, org_id, "Tested model"), _system(tmp_database, org_id, "Untested model")
    _store(tmp_database, org_id, tested, "fairness_test", _fairness(True), "2026-11-01T10:00:00")
    key = "NISTRMF|MEASURE 2.11"
    org_wide = {e["id"]: e["result"] for e in _requirement(client, "NISTRMF", key)["evaluations"]}
    journey = client.get(f"{PACKS}/journeys/NISTRMF", params={**client.params, "system": untested}).json()
    mine = {e["id"]: e["result"] for g in journey["groups"] for r in g["requirements"] if r["key"] == key for e in r["evaluations"]}
    assert org_wide["EV-FAI-01"] == "passed" and mine["EV-FAI-01"] == "not_run"

    client.post(f"{PACKS}/{FOUNDATION}/install")
    started = _start(client, WORKFLOW, system_id=untested)
    with Session(bind=tmp_database) as db:
        run = db.execute(text("SELECT * FROM workflow_runs WHERE id = :id"), {"id": started["id"]}).mappings().fetchone()
        facts = packs._agent_facts(db, run, packs._run_steps(db, run)[1], [])
    assert facts["evaluations"] == []  # the other system's pass is not this system's


def test_inspection_pack_carries_each_done_runs_event_chain_and_a_changed_event_is_caught(tmp_database, monkeypatch):
    from api.routes import llm
    from sqlalchemy.orm import sessionmaker
    from src.application.services.evidence_pack_service import build_manifest, manifest_csv, manifest_digest, verify_manifest

    org_id, client = _org(tmp_database)
    client.post(f"{PACKS}/{MONITORING}/install")
    _save_provider(client)

    async def answer(conn, system, user, schema):
        return {"summary": "Model output", "route": "not-a-branch", "confidence": "high"}, {
            "model": conn.model, "latencyMs": 12, "usage": {"inputTokens": 10, "outputTokens": 5}}

    monkeypatch.setattr(llm, "complete", answer)
    run = _start(client, "agent_activity_monitoring")
    while run["waitingFor"] == "input":
        run = _agent(client, run)
    run = _decide(client, run, "approve", "Checked by the reviewer")
    while run["status"] != "done":
        run = _submit(client, run)

    with sessionmaker(bind=tmp_database)() as db:
        manifest = build_manifest(db, org_id=str(org_id), title="Runs", frameworks=[], systems=[], created_by=None)
    [packed] = manifest["organisation"]["workflows"]
    events = packed["events"]
    assert manifest["version"] == 4 and packed["id"] == run["id"] and [e["hash"] for e in events] == [e["hash"] for e in run["events"]]
    drafted = [e["payload"] for e in events if e["kind"] == "step.completed" and e["payload"].get("source") == "agent"]
    assert drafted and all(p["mode"] == "llm" and p["submittedBy"] == "agent" for p in drafted)
    assert next(p for p in drafted if "route" in p)["routeBy"] == "rules"  # the model named no branch; rules chose it
    decided = next(e["payload"] for e in events if e["kind"] == "gate.decided")
    manual = [e["payload"] for e in events if e["kind"] == "step.completed" and e["payload"].get("source") == "manual"]
    assert decided["decidedBy"] and manual and all(p["submittedBy"] == decided["decidedBy"] for p in manual)

    result = verify_manifest(manifest, manifest_digest(manifest))
    assert result["intact"] and result["runs"] == [{"id": run["id"], "events": len(events), "head": events[-1]["hash"], "valid": True, "brokenAt": None, "onLedger": True}]
    [anchor] = [e for e in manifest["ledger"] if e["kind"] == "workflow_run.completed"]
    assert (anchor["subject_id"], anchor["payload"]) == (run["id"], {"events": len(events), "head": events[-1]["hash"]})
    csv_text = manifest_csv(manifest)
    assert csv_text.count("\nworkflow_events,") == len(events) and '"events"' not in csv_text.splitlines()[0]

    changed = json.loads(json.dumps(manifest))
    first = next(e for e in changed["organisation"]["workflows"][0]["events"] if e["payload"].get("mode") == "llm")
    first["payload"]["mode"] = "rules"  # claim a person-free rules draft was an LLM one, or the reverse
    outside = verify_manifest(changed, manifest_digest(changed))  # the pack hash recomputed, so only the run chain shows it
    assert outside["hashMatches"] and not outside["intact"] and outside["runs"][0]["brokenAt"] == first["seq"]

    from src.application.services.run_events import canonical
    prev = events[first["seq"] - 2]["hash"]
    for e in changed["organisation"]["workflows"][0]["events"][first["seq"] - 1:]:  # every later hash recomputed too
        e["prev_hash"] = prev
        e["hash"] = prev = hashlib.sha256(canonical(e["run_id"], e["seq"], e["kind"], e["step_id"], e["payload"], e["created_at"], prev).encode()).hexdigest()
    recomputed = verify_manifest(changed, manifest_digest(changed))
    assert not recomputed["intact"] and recomputed["runs"][0]["brokenAt"] is None and recomputed["runs"][0]["onLedger"] is False
