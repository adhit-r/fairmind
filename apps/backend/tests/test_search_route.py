"""The palette search: org isolation, exact id first, a short query finds nothing."""

import json
import uuid

import pytest
from sqlalchemy import text

from database.governance_models import (
    GovernanceAISystem,
    GovernanceAuditReport,
    GovernanceEvaluationPlan,
    GovernanceEvaluationRun,
    GovernanceEvidence,
    GovernanceRisk,
    GovernanceWorkspace,
)
from tests import pg
from tests.test_packs_routes import _client, _new_org, _serving

SEARCH = "/api/v1/search"


@pytest.fixture
def engine():
    with _serving(pg.fresh_engine()) as e:
        yield e


def _seed(engine, org_id, tag: str) -> dict:
    """One system with a check, a finding, evidence, an approved report and a draft report, all named after tag."""
    org = str(org_id)
    ids = {k: str(uuid.uuid4()) for k in ("ws", "system", "plan", "run", "risk", "evidence", "approved", "draft")}
    with engine.begin() as conn:
        conn.execute(GovernanceWorkspace.__table__.insert().values(id=ids["ws"], org_id=org, name=f"{tag} ws"))
        conn.execute(GovernanceAISystem.__table__.insert().values(id=ids["system"], workspace_id=ids["ws"], org_id=org, name=f"{tag} lending"))
        conn.execute(GovernanceEvaluationPlan.__table__.insert().values(
            id=ids["plan"], org_id=org, workspace_id=ids["ws"], system_id=ids["system"], name=f"{tag} release check", target_kind="agent",
            lifecycle_phases_json="[]", delivery_mode="external_provider", suite_refs_json="[]", created_by="u", updated_by="u"))
        conn.execute(GovernanceEvaluationRun.__table__.insert().values(
            id=ids["run"], org_id=org, workspace_id=ids["ws"], system_id=ids["system"], plan_id=ids["plan"], trigger="manual", requested_by="u",
            overall_verdict="blocked"))
        conn.execute(GovernanceRisk.__table__.insert().values(id=ids["risk"], system_id=ids["system"], title=f"{tag} bias gap", severity="high"))
        conn.execute(GovernanceEvidence.__table__.insert().values(
            id=ids["evidence"], system_id=ids["system"], org_id=org, evidence_type="report", title=f"{tag} audit log"))
        for key, approved in (("approved", "2026-12-01T00:00:00Z"), ("draft", None)):
            conn.execute(GovernanceAuditReport.__table__.insert().values(
                id=ids[key], system_id=ids["system"], org_id=org, report_type="system-assurance", title=f"{tag} {key} report", approved_at=approved))
    return ids


def test_groups_name_their_system_and_status(engine):
    org = _new_org(engine)
    ids = _seed(engine, org, "acme")
    body = _client(engine, org).get(SEARCH, params={"q": "acme"}).json()
    assert list(body) == ["systems", "checks", "findings", "evidence", "reports"]
    assert [r["id"] for r in body["systems"]] == [ids["system"]]
    assert body["checks"][0] == {"id": ids["run"], "label": "acme release check", "systemId": ids["system"], "systemName": "acme lending", "status": "blocked"}
    assert body["findings"][0]["status"] == "open" and body["findings"][0]["systemName"] == "acme lending"
    assert body["evidence"][0]["id"] == ids["evidence"]
    assert [r["id"] for r in body["reports"]] == [ids["approved"]]  # the unapproved one is not found


def test_another_orgs_records_never_appear(engine):
    mine, theirs = _new_org(engine), _new_org(engine)
    _seed(engine, mine, "acme")
    other = _seed(engine, theirs, "acme")
    client = _client(engine, mine)
    body = client.get(SEARCH, params={"q": "acme"}).json()
    found = {r["id"] for rows in body.values() for r in rows}
    assert not found & {other[k] for k in ("system", "run", "risk", "evidence", "approved")}
    for key in ("system", "run", "risk", "evidence", "approved"):  # an exact id of theirs finds nothing either
        assert all(not rows for rows in client.get(SEARCH, params={"q": other[key]}).json().values())
    assert client.get(SEARCH, params={"q": "acme", "org_id": str(theirs)}).status_code == 404


def test_exact_id_comes_first(engine):
    org = _new_org(engine)
    ids = _seed(engine, org, "acme")
    with engine.begin() as conn:  # a newer finding whose title contains the first one's id
        conn.execute(GovernanceRisk.__table__.insert().values(
            id=str(uuid.uuid4()), system_id=ids["system"], title=f"mentions {ids['risk']}", severity="low", created_at="2999-01-01T00:00:00+00:00"))
    rows = _client(engine, org).get(SEARCH, params={"q": ids["risk"]}).json()["findings"]
    assert rows[0]["id"] == ids["risk"] and len(rows) == 2


def test_short_or_missing_query_is_empty_and_limit_caps_groups(engine):
    org = _new_org(engine)
    ids = _seed(engine, org, "acme")
    client = _client(engine, org)
    for q in ("", "a", " a "):
        assert all(rows == [] for rows in client.get(SEARCH, params={"q": q}).json().values())
    with engine.begin() as conn:
        for i in range(4):
            conn.execute(GovernanceRisk.__table__.insert().values(id=str(uuid.uuid4()), system_id=ids["system"], title=f"acme extra {i}", severity="low"))
    assert len(client.get(SEARCH, params={"q": "acme", "limit": 3}).json()["findings"]) == 3
    assert len(client.get(SEARCH, params={"q": "100%"}).json()["findings"]) == 0  # % is literal, not a wildcard
