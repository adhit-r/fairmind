"""Org AI policies: lifecycle, policy-as-code enforcement, distribution, framework coverage."""

from sqlalchemy import func, select

from database.governance_models import GovernanceApprovalRequest, GovernanceApprovalWorkflow, GovernanceAISystem, OrgPolicyEvaluation
from src.application.services.framework_catalog_service import FrameworkCatalogService
from src.application.services.policy_service import evaluate_rule, validate_rules
from tests.test_framework_catalog_service import OECD_PRINCIPLES
from tests.test_governance_assurance_routes import (  # noqa: F401  (fixture)
    ORG_A,
    ORG_B,
    USER_A,
    USER_B,
    _seed_catalog_and_system,
    _seed_org,
    _token,
    assurance_client,
)

BASE = f"/api/v1/ai-governance/organizations/{ORG_A}/policies"
APPROVAL_RULE = {
    "id": "high-risk-approval",
    "title": "High-risk systems need a release approval",
    "severity": "high",
    "enforcement": "block",
    "when": {"fact": "system.risk_tier", "op": "in", "value": ["high"]},
    "check": {"fact": "approval.status", "op": "eq", "value": "approved"},
    "controls": ["aiuc-1:A001.1"],
}
OWNER_RULE = {
    "id": "named-owner",
    "title": "Every system has a named owner",
    "check": {"fact": "system.owner", "op": "exists"},
}


def test_rule_language_is_validated_and_evaluated():
    for bad, message in [
        ([{"id": "x", "title": "t", "check": {"fact": "nope", "op": "eq", "value": 1}}], "unknown fact"),
        ([{"id": "x", "title": "t", "check": {"fact": "risks.open", "op": "in", "value": 1}}], "list value"),
        ([OWNER_RULE, OWNER_RULE], "duplicate id"),
    ]:
        try:
            validate_rules(bad)
        except ValueError as error:
            assert message in str(error)
        else:
            raise AssertionError(f"accepted {bad}")
    rule = validate_rules([{**APPROVAL_RULE, "check": {"all": [APPROVAL_RULE["check"], {"fact": "risks.open_critical", "op": "lte", "value": 0}]}}])[0]
    assert evaluate_rule(rule, {"system.risk_tier": "minimal"})[0] == "not_applicable"
    assert evaluate_rule(rule, {"system.risk_tier": "high", "approval.status": "approved", "risks.open_critical": 0})[0] == "pass"
    outcome, detail = evaluate_rule(rule, {"system.risk_tier": "high", "approval.status": "none", "risks.open_critical": 2})
    assert outcome == "fail" and "approval.status" in detail and "risks.open_critical" in detail
    meta = validate_rules([{"id": "m", "title": "t", "check": {"fact": "system.metadata.dpia.done", "op": "eq", "value": True}}])[0]
    assert evaluate_rule(meta, {"system.metadata": {"dpia": {"done": True}}})[0] == "pass"


def test_policy_lifecycle_enforcement_distribution_and_coverage(assurance_client):
    client, session_factory, active = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        _seed_org(session, ORG_B, USER_B, role="admin")
        _seed_catalog_and_system(session)
        session.execute(
            GovernanceAISystem.__table__.update().where(GovernanceAISystem.__table__.c.id == "system-a").values(risk_tier="high")
        )
        session.commit()

    assert client.post(BASE, json={"name": "P", "rules": [{**APPROVAL_RULE, "controls": ["aiuc-1:Z9"]}]}).status_code == 422
    created = client.post(BASE, json={"name": "AI use policy", "body": "We govern AI.", "rules": [APPROVAL_RULE]})
    assert created.status_code == 201, created.text
    policy = created.json()
    assert policy["status"] == "draft" and policy["controlRefs"] == ["aiuc-1:A001.1"]
    url = f"{BASE}/{policy['id']}"
    coverage = lambda: client.get(f"{BASE}/coverage").json()[0]  # noqa: E731
    control = lambda: next(c for c in coverage()["controls"] if c["ref"] == "aiuc-1:A001.1")  # noqa: E731
    # A draft maps to nothing yet: only the published, enforced version counts.
    assert coverage()["coveredControls"] == 0 and control()["status"] == "unmapped"

    act = lambda action: client.post(f"{url}/actions", json={"action": action})  # noqa: E731
    assert act("publish").status_code == 409
    for action in ("submit", "approve", "publish"):
        assert act(action).status_code == 200, action
    published = client.get(url).json()
    assert published["enforced"] and published["publishedVersion"] == 1
    assert client.patch(url, json={"name": "x"}).status_code == 409

    # Publishing enforced the policy at once: the high-risk system has no approval.
    results = client.get(f"{url}/evaluations").json()
    assert [(r["systemId"], r["outcome"]) for r in results] == [("system-a", "fail")]
    gate = client.get(f"{BASE}/gate/system-a").json()
    assert gate["allowed"] is False and gate["blocking"][0]["ruleId"] == "high-risk-approval"
    assert control()["status"] == "failing" and coverage()["failingControls"] == 1

    with session_factory() as session:
        session.execute(GovernanceApprovalWorkflow.__table__.insert().values(id="wf", name="wf", entity_type="ai_system", steps_json="[]"))
        session.execute(
            GovernanceApprovalRequest.__table__.insert().values(
                id="req", workflow_id="wf", entity_type="ai_system", entity_id="system-a", status="approved"
            )
        )
        session.commit()
    # Results are read live, so the approval shows at once, before any enforcement run.
    assert [r["outcome"] for r in client.get(f"{url}/evaluations").json()] == ["pass"]
    assert client.get(f"{BASE}/gate/system-a").json()["allowed"] is True
    assert control()["status"] == "passing" and control()["coveredBy"][0]["passingSystems"] == 1

    # Distribution: the published version is acknowledged per member.
    assert published["acknowledgement"] == {"required": 1, "acknowledged": 0, "mine": False}
    assert client.post(f"{url}/acknowledge").json()["acknowledgement"]["mine"] is True
    assert client.get(f"{url}/acknowledgements").json()[0]["acknowledgedAt"]

    # Revising keeps the published version enforced while the draft changes.
    revised = act("revise").json()
    assert revised["status"] == "draft" and revised["version"] == 2 and revised["enforced"]
    assert client.patch(url, json={"rules": [APPROVAL_RULE, OWNER_RULE]}).status_code == 200
    assert client.delete(url).status_code == 409

    totals = coverage()
    assert (totals["totalControls"], totals["coveredControls"], totals["passingControls"]) == (2, 1, 1)

    # Another org cannot see or act on it.
    active["value"] = _token(USER_B)
    assert client.get(url).status_code == 403
    assert client.get(f"/api/v1/ai-governance/organizations/{ORG_B}/policies/{policy['id']}").status_code == 404
    assert client.get(f"/api/v1/ai-governance/organizations/{ORG_B}/policies/gate/system-a").status_code == 404


def test_live_policy_facts_follow_the_system_stage_and_current_approval(assurance_client):
    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        sid, _, _ = _seed_catalog_and_system(session)
        session.execute(
            GovernanceAISystem.__table__.update().where(GovernanceAISystem.id == sid)
            .values(risk_tier="high", lifecycle_stage="onboard")
        )
        session.commit()

    system = f"/api/v1/ai-governance/systems/{sid}"
    stage_rule = {
        "id": "operate", "title": "Check the operating stage", "enforcement": "warn",
        "check": {"fact": "system.lifecycle_stage", "op": "eq", "value": "operate"},
    }
    policy = client.post(BASE, json={"name": "Current release", "rules": [APPROVAL_RULE, stage_rule]}).raise_for_status().json()
    url = f"{BASE}/{policy['id']}"
    for action in ("submit", "approve", "publish"):
        client.post(f"{url}/actions", json={"action": action}).raise_for_status()

    def outcomes():
        return {r["ruleId"]: r["outcome"] for r in client.get(f"{url}/evaluations").raise_for_status().json()}

    with session_factory() as session:
        session.execute(GovernanceApprovalWorkflow.__table__.insert().values(id="wf", name="wf", entity_type="ai_system", steps_json="[]"))
        session.execute(GovernanceApprovalRequest.__table__.insert().values(
            id="req", workflow_id="wf", entity_type="ai_system", entity_id=sid, status="approved",
        ))
        session.commit()

    client.post(f"{system}/changes", json={"parts": ["docs"]}).raise_for_status()
    assert client.get(system).json()["lifecycleStage"] == "operate"
    assert outcomes() == {"high-risk-approval": "pass", "operate": "pass"}
    # The historical decision remains accessible but no longer satisfies the live rules.
    changed = client.post(f"{system}/changes", json={"parts": ["threshold"]}).raise_for_status().json()
    assert changed["gate"]["approvalStatus"] == "not_requested"
    assert client.get(system).json()["lifecycleStage"] == "onboard"
    assert outcomes() == {"high-risk-approval": "fail", "operate": "fail"}
    # A release simulation assumes approval, yet the lifecycle condition still sees the current stage.
    assert changed["gate"]["policy"]["blocking"] == []
    assert [w["ruleId"] for w in changed["gate"]["policy"]["warnings"]] == ["operate"]


def test_latest_policy_gate_distinguishes_empty_history_from_an_unknown_system(assurance_client):
    client, session_factory, active = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A)
        _seed_org(session, ORG_B, USER_B)
        _seed_catalog_and_system(session)

    url = f"{BASE}/gate/system-a/latest"
    history = client.get(url)
    assert history.status_code == 200, history.text
    assert history.json() is None
    assert client.get(f"{BASE}/gate/system-b/latest").status_code == 404
    assert client.get(f"{BASE}/gate/system-missing/latest").status_code == 404
    active["value"] = _token(USER_B)
    assert client.get(url).status_code == 403
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(OrgPolicyEvaluation)) == 0


def test_latest_policy_gate_reads_the_stored_run_without_recording(assurance_client):
    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        _seed_catalog_and_system(session)
        session.execute(
            GovernanceAISystem.__table__.update().where(GovernanceAISystem.__table__.c.id == "system-a").values(risk_tier="high")
        )
        session.commit()

    created = client.post(BASE, json={"name": "AI use policy", "body": "We govern AI.", "rules": [APPROVAL_RULE]})
    assert created.status_code == 201, created.text
    policy = created.json()
    url = f"{BASE}/{policy['id']}"
    for action in ("submit", "approve", "publish"):
        assert client.post(f"{url}/actions", json={"action": action}).status_code == 200, action

    def stored_rows() -> int:
        with session_factory() as session:
            return session.execute(select(func.count()).select_from(OrgPolicyEvaluation.__table__)).scalar_one()

    # The live gate records a run: the high-risk system has no approval.
    gate = client.get(f"{BASE}/gate/system-a").json()
    assert gate["allowed"] is False and gate["blocking"][0]["ruleId"] == "high-risk-approval"
    assert stored_rows() > 0
    before = stored_rows()

    latest = client.get(f"{BASE}/gate/system-a/latest")
    assert latest.status_code == 200, latest.text
    body = latest.json()
    assert body["allowed"] is False
    assert body["blocking"][0]["ruleId"] == "high-risk-approval"
    assert body["blocking"][0]["ruleTitle"] == "High-risk systems need a release approval"
    assert body["blocking"][0]["policyName"] == "AI use policy"
    assert body["runId"] == gate["runId"] and body["evaluatedAt"] == gate["evaluatedAt"]
    assert stored_rows() == before  # reading the latest gate records nothing

    # A second live run moves the latest read with it.
    with session_factory() as session:
        session.execute(GovernanceApprovalWorkflow.__table__.insert().values(id="wf", name="wf", entity_type="ai_system", steps_json="[]"))
        session.execute(
            GovernanceApprovalRequest.__table__.insert().values(
                id="req", workflow_id="wf", entity_type="ai_system", entity_id="system-a", status="approved"
            )
        )
        session.commit()
    assert client.get(f"{BASE}/gate/system-a").json()["allowed"] is True
    latest = client.get(f"{BASE}/gate/system-a/latest").json()
    assert (
        latest["allowed"] is True
        and latest["blocking"] == []
        and latest["warnings"] == []
    )

    # A retained evaluation must not make a deleted system visible.
    with session_factory() as session:
        session.execute(GovernanceAISystem.__table__.delete().where(GovernanceAISystem.id == "system-a"))
        session.commit()
    assert stored_rows() > 0
    assert client.get(f"{BASE}/gate/system-a/latest").status_code == 404


def test_members_without_mutation_rights_can_read_and_acknowledge_only(assurance_client):
    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="member")
    assert client.get(BASE).status_code == 200
    assert client.post(BASE, json={"name": "P"}).status_code == 403
    assert client.post(f"{BASE}/enforce", json={}).status_code == 403


def test_membership_matches_user_ids_stored_as_text(assurance_client):
    """users.id and org_members.user_id are varchar, holding dashed or plain-hex ids."""
    from sqlalchemy import text

    from src.application.services.governance_assurance_service import GovernanceAssuranceService

    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        service = GovernanceAssuranceService(session)
        hex_id = USER_A.replace("-", "")
        session.execute(
            text(
                "INSERT INTO users (id, email, username, password_hash) SELECT :id, :id || '@hex.test', :id, '' "
                "WHERE NOT EXISTS (SELECT 1 FROM users WHERE CAST(id AS TEXT) = :id)"
            ),
            {"id": hex_id},
        )
        for stored in (USER_A, hex_id):
            session.execute(text("UPDATE org_members SET user_id = :u"), {"u": stored})
            session.commit()
            assert service.membership(ORG_A, USER_A).role == "admin", stored
        assert service.membership(ORG_A, USER_B) is None
    assert client.get(BASE).status_code == 200


def test_rules_map_to_oecd_ai_principles(assurance_client):
    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        FrameworkCatalogService(session).import_principles_json(OECD_PRINCIPLES, actor_id="test")

    assert client.post(BASE, json={"name": "P", "rules": [{**OWNER_RULE, "controls": ["oecd-ai:2.1"]}]}).status_code == 422
    created = client.post(BASE, json={"name": "P", "rules": [{**OWNER_RULE, "controls": ["oecd-ai:1.5"]}]})
    assert created.status_code == 201, created.text
    oecd = next(f for f in client.get(f"{BASE}/coverage").json() if f["frameworkKey"] == "oecd-ai")
    assert (oecd["name"], oecd["versionLabel"], oecd["totalControls"]) == ("OECD AI Principles", "May 2024", 5)
    accountability = next(c for c in oecd["controls"] if c["ref"] == "oecd-ai:1.5")
    assert accountability["title"] == "Accountability"


def test_release_gate_enforces_published_blocking_rules(assurance_client):
    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        _seed_catalog_and_system(session)
    release_gate = "/api/v1/ai-governance/systems/system-a/gate"
    dpia = {
        "id": "dpia",
        "title": "A DPIA is on file",
        "enforcement": "block",
        "check": {"fact": "system.metadata.dpia", "op": "eq", "value": True},
    }
    # A rule on the approval itself must not block the approval it asks for.
    for rules in ([APPROVAL_RULE], [dpia, {**OWNER_RULE, "enforcement": "warn"}]):
        policy = client.post(BASE, json={"name": rules[0]["id"], "rules": rules}).json()
        for action in ("submit", "approve", "publish"):
            assert client.post(f"{BASE}/{policy['id']}/actions", json={"action": action}).status_code == 200
    gate = client.get(release_gate).json()
    assert [r["ruleId"] for r in gate["policy"]["blocking"]] == ["dpia"]
    assert [r["ruleId"] for r in gate["policy"]["warnings"]] == ["named-owner"]
    assert gate["verdict"] == "no_go" and gate["reasons"][0] == "Policy rule 'A DPIA is on file' (dpia) fails"

    with session_factory() as session:
        session.execute(
            GovernanceAISystem.__table__.update()
            .where(GovernanceAISystem.__table__.c.id == "system-a")
            .values(metadata_json='{"dpia": true}', owner="Risk office")
        )
        session.commit()
    gate = client.get(release_gate).json()
    assert gate["policy"] == {"blocking": [], "warnings": []}
    assert not any(r.startswith("Policy rule") for r in gate["reasons"])


def test_release_checks_batch_published_rules_and_assigned_controls(assurance_client):
    from sqlalchemy import event
    from src.application.services.governance_assurance_service import GovernanceAssuranceService
    from src.application.services.policy_service import PolicyService

    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        system, other_org, version = _seed_catalog_and_system(session)
        ids = [system] + [f"extra-{i}" for i in range(99)]
        session.execute(GovernanceAISystem.__table__.insert(), [
            {"id": sid, "workspace_id": "workspace-a", "org_id": ORG_A, "name": sid, "owner": "Review team"}
            for sid in ids[1:]
        ])
        for sid in ids[:5]:
            assert GovernanceAssuranceService(session).assign_framework(ORG_A, sid, version)[1]

    rule = {"id": "evidence", "title": "No missing evidence", "enforcement": "block",
            "check": {"fact": "controls.missing_evidence", "op": "eq", "value": 0}}
    policy = client.post(BASE, json={"name": "Release", "rules": [
        rule, {**OWNER_RULE, "enforcement": "warn"}, APPROVAL_RULE,
    ]}).raise_for_status().json()
    for action in ("submit", "approve", "publish"):
        client.post(f"{BASE}/{policy['id']}/actions", json={"action": action}).raise_for_status()

    with session_factory() as session:
        service = PolicyService(session)
        reads = []

        @event.listens_for(session.connection(), "before_cursor_execute")
        def record(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().lower().startswith(("select", "with")):
                reads.append(statement)

        checks = service.release_checks(ORG_A, [*ids, other_org])
        assert set(checks) == set(ids)
        assert [sid for sid in ids if checks[sid]["blocking"]] == ids[:5]
        assert [sid for sid in ids if checks[sid]["warnings"]] == [system]
        assert len(reads) <= 12
        for sid in (system, ids[1], ids[-1]):
            assert checks[sid] == service.release_check(ORG_A, sid)


def test_policy_results_are_evidence_for_assigned_framework_controls(assurance_client):
    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        system_id, _, version_id = _seed_catalog_and_system(session)
    org = f"/api/v1/ai-governance/organizations/{ORG_A}"
    assignment = client.post(
        f"{org}/systems/{system_id}/framework-assignments", json={"frameworkVersionId": version_id}
    ).json()["id"]
    controls = lambda: {c["externalId"]: c for c in client.get(f"{org}/framework-assignments/{assignment}/controls").json()}  # noqa: E731
    readiness = lambda: client.get(f"{org}/framework-assignments/{assignment}/readiness").json()  # noqa: E731
    assert controls()["A001.1"]["evidenceTrace"] == [] and readiness()["missingEvidence"] == 2

    policy = client.post(BASE, json={"name": "Ownership", "rules": [{**OWNER_RULE, "controls": ["aiuc-1:A001.1"]}]}).json()
    for action in ("submit", "approve", "publish"):
        assert client.post(f"{BASE}/{policy['id']}/actions", json={"action": action}).status_code == 200
    failing = controls()["A001.1"]
    assert [(e["kind"], e["state"]) for e in failing["evidenceTrace"]] == [("Policy rule", "failing")]
    assert failing["acceptedEvidenceCount"] == 0 and failing["freshness"] == "missing"

    with session_factory() as session:
        session.execute(
            GovernanceAISystem.__table__.update().where(GovernanceAISystem.__table__.c.id == system_id).values(owner="Risk office")
        )
        session.commit()
    passing = controls()["A001.1"]
    assert passing["evidenceTrace"][0]["label"] == "Every system has a named owner (Ownership v1)"
    assert (passing["acceptedEvidenceCount"], passing["freshness"]) == (1, "current")
    assert controls()["A001.2"]["evidenceTrace"] == [] and readiness()["missingEvidence"] == 1


def test_ai_drafts_a_policy_with_only_valid_rules(assurance_client, monkeypatch):
    from types import SimpleNamespace

    from api.routes import policy_center

    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        _seed_catalog_and_system(session)
    brief = {"brief": "We screen loan applications with a credit model."}
    refused = client.post(f"{BASE}/draft", json=brief)
    assert refused.status_code == 409 and "Organisation settings" in refused.json()["detail"]

    sent = {}

    async def complete(conn, system, user, schema):
        sent.update(system=system, user=user, schema=schema)
        rule = {"severity": "high", "enforcement": "block", "when": [], "controls": ["aiuc-1:A001.1", "aiuc-1:Z9"]}
        return {
            "name": "Credit model policy",
            "summary": "Rules for the credit model.",
            "body": "## Purpose\nGovern the credit model.",
            "rules": [
                {**rule, "id": "owner", "title": "Each system has an owner", "check": [{"fact": "system.owner", "op": "exists", "value": None}]},
                {**rule, "id": "made-up", "title": "Uses a fact that does not exist", "check": [{"fact": "system.vibes", "op": "eq", "value": 1}]},
                {**rule, "id": "owner", "title": "Duplicate id", "check": [{"fact": "risks.open", "op": "eq", "value": 0}]},
            ],
        }, {"model": "test-model", "latencyMs": 1, "usage": {}}

    monkeypatch.setattr(policy_center, "_org_model", lambda db, org: SimpleNamespace(provider=SimpleNamespace(id="anthropic")))
    monkeypatch.setattr(policy_center.llm, "complete", complete)
    drafted = client.post(f"{BASE}/draft", json=brief)
    assert drafted.status_code == 201, drafted.text
    policy = drafted.json()
    assert (policy["name"], policy["status"]) == ("Credit model policy", "draft")
    assert [r["id"] for r in policy["rules"]] == ["owner"]
    assert policy["rules"][0]["check"] == {"fact": "system.owner", "op": "exists"}
    assert policy["controlRefs"] == ["aiuc-1:A001.1"]
    assert policy["draft"]["model"] == "test-model" and len(policy["draft"]["dropped"]) == 2
    assert "credit model" in sent["user"] and "aiuc-1:A001.1" in sent["user"] and "System A" in sent["user"]




def test_newly_failing_rules_raise_one_alert_and_email_the_owner_once(assurance_client):
    import asyncio

    from src.application.services.policy_service import PolicyService, sweep_policy_alerts

    client, session_factory, _ = assurance_client
    with session_factory() as session:
        _seed_org(session, ORG_A, USER_A, role="admin")
        _seed_catalog_and_system(session)
    rule = {**OWNER_RULE, "title": "Every system has a <b>named</b> owner", "enforcement": "block"}
    policy = client.post(BASE, json={"name": "Ownership", "owner": "risk@org-a.test", "rules": [rule]}).json()
    for action in ("submit", "approve", "publish"):
        assert client.post(f"{BASE}/{policy['id']}/actions", json={"action": action}).status_code == 200

    sent = []

    async def send(to, subject, html):
        sent.append((to, subject, html))
        return True

    sweep = lambda: asyncio.run(sweep_policy_alerts(session_factory, send, "https://app.test"))  # noqa: E731
    assert sweep() == 1 and sweep() == 0
    to, subject, html = sent[0]
    assert to == "risk@org-a.test" and "System A" in subject
    assert "&lt;b&gt;named&lt;/b&gt;" in html and "<b>named</b>" not in html
    assert f"https://app.test/policies/{policy['id']}" in html
    with session_factory() as session:
        assert PolicyService(session).sync_alerts(ORG_A) == 0  # already open: never raised twice

    alerts = client.get(f"{BASE}/alerts").json()
    assert [(a["systemName"], a["ruleId"], a["status"]) for a in alerts] == [("System A", "named-owner", "open")]
    assert alerts[0]["notifiedAt"] is not None
    acked = client.post(f"{BASE}/alerts/{alerts[0]['id']}/acknowledge").json()
    assert acked["acknowledgedAt"] is not None
    assert client.post(f"{BASE}/alerts/missing/acknowledge").status_code == 404

    with session_factory() as session:
        session.execute(
            GovernanceAISystem.__table__.update().where(GovernanceAISystem.__table__.c.id == "system-a").values(owner="Risk office")
        )
        session.commit()
    assert sweep() == 0 and client.get(f"{BASE}/alerts").json() == []
    resolved = client.get(f"{BASE}/alerts", params={"include_resolved": "true"}).json()
    assert resolved[0]["status"] == "resolved" and resolved[0]["resolvedAt"] is not None
