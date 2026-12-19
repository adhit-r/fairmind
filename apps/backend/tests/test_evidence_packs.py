"""Inspection packs: build, hash, share with a token, verify."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text as sql

from api.main import app
from database.connection import db_manager
from src.application.services.evidence_pack_service import canonical_bytes, manifest_digest, verify_manifest
from tests.auth_helpers import auth_headers

GOV = "/api/v1/ai-governance"


def _client(prefix: str, headers=None) -> TestClient:
    return TestClient(app, client=(f"{prefix}-{uuid.uuid4().hex[:8]}", 50000), headers=headers or auth_headers())


def _system_with_attestation(client: TestClient) -> str:
    ws = client.post(f"{GOV}/workspaces", json={"name": "Pack ws", "owner": "owner"}).json()
    sid = client.post(f"{GOV}/systems", json={"workspace_id": ws["id"], "name": "Packed", "owner": "owner", "risk_tier": "low", "lifecycle_stage": "govern"}).json()["id"]
    att = client.post(f"{GOV}/systems/{sid}/attestations", json={"check": "data_governance", "statement": "Training data comes from the 2024 lending book under the DPDP notice."})
    assert att.status_code == 200, att.text
    return sid


def _pack(client: TestClient, sid: str) -> dict:
    res = client.post(f"{GOV}/packs", json={"title": "Q3 inspection", "frameworks": ["EUAIA", "ISO42001"], "system_ids": [sid]})
    assert res.status_code == 200, res.text
    return res.json()


def test_pack_hash_matches_verify_manifest_and_tampering_is_caught():
    client = _client("pack")
    sid = _system_with_attestation(client)
    pack = _pack(client, sid)
    detail = client.get(f"{GOV}/packs/{pack['id']}").json()
    manifest = detail["manifest"]
    assert manifest["version"] == 3 and manifest["frameworks"] == ["EUAIA", "ISO42001"]
    system = manifest["systems"][0]
    assert system["system"]["id"] == sid and len(system["evidence"]) == 1 and len(system["chainHead"]) == 64
    assert {f["key"] for f in system["clauseMap"]["frameworks"]} <= {"EUAIA", "ISO42001"}
    result = verify_manifest(manifest, detail["manifestHash"])
    assert result["intact"] and result["hashMatches"] and result["systems"][0]["chainIntact"]
    assert [p["id"] for p in client.get(f"{GOV}/packs").json()] == [pack["id"]]

    downloaded = client.get(f"{GOV}/packs/{pack['id']}/download")
    assert "attachment" in downloaded.headers["content-disposition"]
    body = downloaded.json()
    assert body["manifestHash"] == detail["manifestHash"] and canonical_bytes(body["manifest"]) == canonical_bytes(manifest)

    manifest["systems"][0]["evidence"][0]["hash"] = "0" * 64
    tampered = verify_manifest(manifest, detail["manifestHash"])
    assert not tampered["intact"] and not tampered["hashMatches"] and not tampered["systems"][0]["chainIntact"]


def test_the_organisation_ledger_is_in_the_pack_and_a_changed_entry_is_caught():
    from src.application.services import ledger_service

    client = _client("pack-ledger")
    sid = _system_with_attestation(client)
    with db_manager.SessionLocal() as session:
        org_id = session.execute(sql("SELECT org_id FROM governance_ai_systems WHERE id = :id"), {"id": sid}).scalar()
        ledger_service.append(session, str(org_id), "view.sealed", "shared_view", "v1", "u1", {"readers": 2})
        ledger_service.append(session, str(org_id), "view.revoked", "shared_view", "v1", "u1", {})
        session.commit()
    detail = client.get(f"{GOV}/packs/{_pack(client, sid)['id']}").json()
    ledger = detail["manifest"]["ledger"]
    assert [e["kind"] for e in ledger] == ["view.sealed", "view.revoked"] and ledger[1]["prev_hash"] == ledger[0]["hash"]
    result = verify_manifest(detail["manifest"], detail["manifestHash"])
    assert result["intact"] and result["ledger"] == {"valid": True, "count": 2, "head": ledger[1]["hash"], "brokenAt": None}

    changed = json.loads(json.dumps(detail["manifest"]))
    changed["ledger"][0]["payload"]["readers"] = 9
    outside = verify_manifest(changed, manifest_digest(changed))  # the pack hash recomputed, so only the ledger can show it
    assert outside["hashMatches"] and not outside["intact"] and outside["ledger"]["brokenAt"] == 1


def _browser_round_trip(manifest: dict) -> dict:
    """JSON.parse then JSON.stringify, as a browser saves a file: 0.0 comes back as 0."""
    return json.loads(json.dumps(manifest), parse_float=lambda v: int(float(v)) if float(v).is_integer() else float(v))


def test_pack_carries_records_and_decisions_and_survives_a_browser_round_trip():
    client = _client("pack-detail")
    sid = _system_with_attestation(client)
    req = client.post(f"{GOV}/approval/system/{sid}/request", json={}).json()["request"]
    assert client.post(f"{GOV}/approval-requests/{req['id']}/decision", json={"decision": "approved", "notes": "Fairness gap accepted until Q4"}).status_code == 200
    detail = client.get(f"{GOV}/packs/{_pack(client, sid)['id']}").json()
    system = detail["manifest"]["systems"][0]

    record = system["evidence"][0]
    assert record["type"] == "data_governance" and record["title"] and json.loads(record["content"])
    seal = system["seals"][0]
    assert seal["notes"] == "Fairness gap accepted until Q4" and seal["decisionId"] and seal["gate"]["verdict"] and "effectiveTier" in seal["gate"]

    # open checks carry confidence 0.0; the browser writes 0, and the pack still verifies
    assert any(c["state"] == "open" for c in system["gate"]["checks"])
    with_float = {**detail["manifest"], "probe": 0.0}
    assert verify_manifest(_browser_round_trip(with_float), manifest_digest(with_float))["intact"]
    assert not verify_manifest(_browser_round_trip({**with_float, "version": 1}), manifest_digest({**with_float, "version": 1}))["intact"]

    record["title"] = "edited"
    result = verify_manifest(detail["manifest"], detail["manifestHash"])
    assert not result["intact"] and result["systems"][0]["entriesNotMatchingHash"] == [record["id"]] and result["systems"][0]["chainIntact"]


def test_plan_attestations_for_organisation_controls_are_hashed_into_the_pack():
    client = _client("pack-org")
    sid = _system_with_attestation(client)
    with db_manager.SessionLocal() as session:
        org_id = session.execute(sql("SELECT org_id FROM governance_ai_systems WHERE id = :id"), {"id": sid}).scalar()
        session.execute(
            sql("INSERT INTO plan_attestations (id, org_id, task_key, statement, reference, attested_by, created_at) "
                "VALUES (:id, :org, 'control:FMC-GOV-01', 'Board approved the AIMS scope', 'Board minutes', 'owner', '2026-11-03T10:00:00+00:00')"),
            {"id": str(uuid.uuid4()), "org": org_id},
        )
        session.commit()
    detail = client.get(f"{GOV}/packs/{_pack(client, sid)['id']}").json()
    [attestation] = detail["manifest"]["organisation"]["attestations"]
    assert attestation["task_key"] == "control:FMC-GOV-01" and attestation["reference"] == "Board minutes"
    assert verify_manifest(detail["manifest"], detail["manifestHash"])["hashMatches"]


def test_pack_carries_the_statement_of_applicability_risks_remediation_links_policies_and_workflows():
    from database.governance_models import (
        GovernanceEvidenceLink, GovernancePolicy, GovernancePolicyVersion, GovernanceRemediationTask, GovernanceRisk, WorkflowRun,
    )
    from src.application.services.framework_catalog_service import FrameworkCatalogService
    from src.application.services.governance_assurance_service import GovernanceAssuranceService

    org = str(uuid.uuid4())
    client = _client("pack-soa", auth_headers(org_id=org))
    approver = _client("pack-soa-approver", auth_headers(org_id=org))
    sid = _system_with_attestation(client)
    with db_manager.SessionLocal() as session:
        org_id = session.execute(sql("SELECT org_id FROM governance_ai_systems WHERE id = :id"), {"id": sid}).scalar()
        evidence_id = session.execute(sql("SELECT id FROM governance_evidence WHERE system_id = :id"), {"id": sid}).scalar()
        version_id = FrameworkCatalogService(session).import_catalogue_framework("iso-42001", actor_id="test").version_id
        assurance = GovernanceAssuranceService(session)
        assignment, _ = assurance.assign_framework(org_id, sid, version_id)
        [excluded] = [c for c in assurance.assignment_controls(org_id, assignment["id"]) if c["externalId"] == "A.10.4"]
        assurance.update_assessment(org_id, excluded["id"], {"applicability": "not_applicable", "justification": "No customers use the system."})
        policy_id, risk_id = str(uuid.uuid4()), str(uuid.uuid4())
        for table, values in (
            (GovernanceRisk, {"id": risk_id, "system_id": sid, "title": "Toxicity check failed", "severity": "high", "status": "open"}),
            (GovernanceRemediationTask, {"system_id": sid, "title": "Retrain the filter", "source_type": "risk", "source_id": risk_id, "owner": "ml-lead"}),
            (GovernanceEvidenceLink, {"evidence_id": evidence_id, "entity_type": "control", "entity_id": "ISO42001|A.7.2"}),
            (GovernancePolicy, {"id": policy_id, "org_id": org_id, "name": "AI policy", "framework": "ISO42001", "status": "approved", "version": 2, "approver": "ceo"}),
            (GovernancePolicyVersion, {"policy_id": policy_id, "version": 1, "name": "AI policy", "framework": "ISO42001", "status": "draft", "changed_by": "owner"}),
            (WorkflowRun, {"org_id": org_id, "workflow_id": "ai_policy_review", "workflow_version": "1", "status": "done"}),
        ):
            session.execute(table.__table__.insert().values(**values))
        session.commit()
    # Acceptance takes two people: one proposes, a different one approves
    proposed = client.patch(f"{GOV}/risks/{risk_id}", json={"status": "accepted", "rationale": "Filter retrain is scheduled", "owner": "risk-lead"})
    assert proposed.status_code == 200, proposed.text
    treated = approver.post(f"{GOV}/risks/{risk_id}/acceptance/approve", json={"proposalId": proposed.json()["proposalId"]})
    assert treated.status_code == 200, treated.text

    detail = client.get(f"{GOV}/packs/{_pack(client, sid)['id']}").json()
    system, org = detail["manifest"]["systems"][0], detail["manifest"]["organisation"]
    soa = {row["control"]: row for row in system["controlApplicability"]}
    assert len(soa) == 65 and soa["A.10.4"]["applicability"] == "not_applicable"
    assert soa["A.10.4"]["justification"] == "No customers use the system." and soa["6.1.3"]["accepted_evidence"] == []
    assert [r["status"] for r in system["risks"]] == ["accepted"] and system["remediation"][0]["owner"] == "ml-lead"
    decision = system["risks"][0]["decision"]
    assert (decision["decision"], decision["rationale"], decision["owner"]) == ("accepted", "Filter retrain is scheduled", "risk-lead")
    assert (decision["proposedBy"], decision["approvedBy"]) == (treated.json()["proposedBy"], treated.json()["approvedBy"])
    assert system["controlLinks"][0]["entity_id"] == "ISO42001|A.7.2"
    [policy] = org["policies"]
    assert (policy["version"], policy["approver"], [v["version"] for v in policy["versions"]]) == (2, "ceo", [1])
    assert [(w["workflow_id"], bool(w["name"])) for w in org["workflows"]] == [("ai_policy_review", True)]
    assert verify_manifest(detail["manifest"], detail["manifestHash"])["intact"]


def _publish_policy(service, org_id, policy_id):
    service.transition(org_id, policy_id, "author", "submit")
    service.transition(org_id, policy_id, "reviewer", "approve")
    return service.transition(org_id, policy_id, "publisher", "publish")


RELEASE_POLICY = {
    "name": "AI release policy",
    "summary": "Every release requires an owner and approval.",
    "rules": [
        {"id": "owner", "title": "Named owner", "check": {"fact": "system.owner", "op": "exists"}},
        {"id": "approval", "title": "Approved", "enforcement": "block",
         "check": {"fact": "approval.status", "op": "eq", "value": "approved"}},
    ],
}


def test_pack_exports_the_published_policy_and_only_the_selected_systems_latest_results():
    import csv
    import io

    from src.application.services.policy_service import PolicyService

    org = str(uuid.uuid4())
    client = _client("policy-pack", auth_headers(org_id=org))
    sid = _system_with_attestation(client)
    _system_with_attestation(client)  # The same policy applies, but this system is outside the pack.
    with db_manager.SessionLocal() as session:
        service = PolicyService(session)
        pid = service.create(org, "author", RELEASE_POLICY)["id"]
        published = _publish_policy(service, org, pid)
        service.acknowledge(org, pid, "private-reader")
        run = service.enforce(org, policy_id=pid, system_id=sid)
        assert run["passed"] == run["failed"] == 1
        service.create(org, "author", {"name": "Never published"})
        other = str(uuid.uuid4())
        other_id = service.create(other, "author", RELEASE_POLICY)["id"]
        _publish_policy(service, other, other_id)

    pack = _pack(client, sid)
    download = f"{GOV}/packs/{pack['id']}/download"
    body = client.get(download).json()
    manifest = body["manifest"]
    assert verify_manifest(manifest, body["manifestHash"])["intact"]
    [policy] = manifest["organisation"]["policies"]
    assert policy["id"] == pid and policy["source"] == "policy_centre"
    assert policy["name"] == RELEASE_POLICY["name"] and policy["version"] == 1
    assert policy["approver"] == "reviewer" and policy["approved_at"] == published["approvedAt"]
    assert policy["acknowledged_count"] == 1 and "private-reader" not in json.dumps(policy)
    [version] = policy["versions"]
    assert version["id"] and version["changed_by"] == "publisher" and version["published_at"] == policy["published_at"]
    results = policy["rule_results"]
    assert [(r["system_id"], r["run_id"], r["rule_id"], r["outcome"]) for r in results] == [
        (sid, run["runId"], "approval", "fail"), (sid, run["runId"], "owner", "pass"),
    ]
    assert results[0]["enforcement"] == "block"

    csv_body = client.get(download, params={"format": "csv"}).content.decode("utf-8-sig")
    [row] = [r for r in csv.DictReader(io.StringIO(csv_body)) if r["section"] == "policies"]
    assert row["id"] == pid and row["acknowledged_count"] == "1"
    assert json.loads(row["versions"]) == [version] and json.loads(row["rule_results"]) == results
    results[0]["outcome"] = "pass"
    assert not verify_manifest(manifest, body["manifestHash"])["intact"]


@pytest.mark.parametrize("change", ["missing", "duplicate", {"rule_id": "unknown"}, {"enforcement": "warn"}, {"severity": "low"}])
def test_pack_refuses_inconsistent_latest_rule_results(change):
    from database.governance_models import OrgPolicyEvaluation
    from src.application.services.policy_service import PolicyService

    org = str(uuid.uuid4())
    client = _client("policy-results", auth_headers(org_id=org))
    sid = _system_with_attestation(client)
    with db_manager.SessionLocal() as session:
        service = PolicyService(session)
        pid = service.create(org, "author", RELEASE_POLICY)["id"]
        _publish_policy(service, org, pid)  # The complete first run must not fill gaps in the next one.
        run = service.enforce(org, policy_id=pid, system_id=sid)
        results = OrgPolicyEvaluation.__table__
        approval = results.select().where(results.c.run_id == run["runId"], results.c.rule_id == "approval")
        row = session.execute(approval).mappings().one()
        assert row["outcome"] == "fail"
        if change == "duplicate":
            session.execute(results.insert(), {**row, "id": str(uuid.uuid4())})
        else:
            mutation = results.delete() if change == "missing" else results.update().values(**change)
            session.execute(mutation.where(results.c.id == row["id"]))
        session.commit()

    res = client.post(f"{GOV}/packs", json={"title": "Inspection", "frameworks": ["ISO42001"], "system_ids": [sid]})
    assert res.status_code == 409, res.text
    assert client.get(f"{GOV}/packs").json() == []


def test_pack_keeps_an_unevaluated_system_distinct_from_an_incomplete_run():
    from src.application.services.policy_service import PolicyService

    org = str(uuid.uuid4())
    client = _client("policy-unevaluated", auth_headers(org_id=org))
    sid = _system_with_attestation(client)
    with db_manager.SessionLocal() as session:
        service = PolicyService(session)
        pid = service.create(org, "author", RELEASE_POLICY)["id"]
        _publish_policy(service, org, pid)
        session.execute(sql("DELETE FROM org_policy_evaluations WHERE policy_id = :pid AND rule_id = 'approval'"), {"pid": pid})
        session.commit()

    # The new system has no recorded run. The incomplete one belongs to a different system.
    new_sid = _system_with_attestation(client)
    pack = _pack(client, new_sid)
    [policy] = client.get(f"{GOV}/packs/{pack['id']}").json()["manifest"]["organisation"]["policies"]
    assert policy["id"] == pid and policy["rule_results"] == []
    res = client.post(f"{GOV}/packs", json={"title": "Inspection", "frameworks": ["ISO42001"], "system_ids": [new_sid, sid]})
    assert res.status_code == 409, res.text


def test_release_gate_and_pack_acknowledgements_use_the_same_published_policy_title():
    from src.application.services.policy_service import PolicyService

    org = str(uuid.uuid4())
    client = _client("policy-revision", auth_headers(org_id=org))
    sid = _system_with_attestation(client)
    with db_manager.SessionLocal() as session:
        service = PolicyService(session)
        pid = service.create(org, "author", {
            "name": "Published release policy",
            "rules": [{"id": "risk-owner", "title": "Risk lead required", "enforcement": "block",
                       "check": {"fact": "system.owner", "op": "eq", "value": "risk-lead"}}],
        })["id"]
        _publish_policy(service, org, pid)
        service.acknowledge(org, pid, "reader")
        service.transition(org, pid, "author", "revise")
        service.update(org, pid, "author", {"name": "Unpublished revision", "rules": []})

    gate = client.get(f"{GOV}/systems/{sid}/gate").json()
    [blocking] = gate["policy"]["blocking"]
    assert (blocking["policyName"], blocking["policyVersion"]) == ("Published release policy", 1)
    download = f"{GOV}/packs/{_pack(client, sid)['id']}/download"
    manifest = client.get(download).json()["manifest"]
    [system] = manifest["systems"]
    acknowledgement = "Published release policy: acknowledged by 1"
    reason = "Policy rule 'Risk lead required' (Published release policy) fails"
    assert reason in system["gate"]["reasons"]
    assert any(
        check["label"] == acknowledgement
        for framework in system["clauseMap"]["frameworks"]
        for clause in framework["clauses"] if clause["key"] == "ISO42001|5.2"
        for check in clause["checks"]
    )
    assert "Unpublished revision" not in json.dumps(manifest)
    csv_body = client.get(download, params={"format": "csv"}).content.decode("utf-8-sig")
    assert reason in csv_body and acknowledgement in csv_body
    assert "Unpublished revision" not in csv_body


def test_policy_revisions_use_published_history_and_leave_existing_packs_frozen():
    from database.governance_models import GovernancePolicy
    from src.application.services.policy_service import PolicyService

    org = str(uuid.uuid4())
    client = _client("policy-history", auth_headers(org_id=org))
    sid = _system_with_attestation(client)

    def get_policy(pack):
        body = client.get(f"{GOV}/packs/{pack['id']}/download").json()
        assert verify_manifest(body["manifest"], body["manifestHash"])["intact"]
        [policy] = body["manifest"]["organisation"]["policies"]
        return policy

    with db_manager.SessionLocal() as session:
        service = PolicyService(session)
        pid = service.create(org, "author", {"name": "First", "body": "First release."})["id"]
        _publish_policy(service, org, pid)
        service.acknowledge(org, pid, "reader")
        # A transitional legacy record must not double the current policy.
        session.execute(GovernancePolicy.__table__.insert().values(id=pid, org_id=org, name="Legacy", framework="ISO42001"))
        session.commit()
        first = _pack(client, sid)
        original = get_policy(first)
        assert original["name"] == "First" and original["rule_results"] == []
        service.transition(org, pid, "author", "revise")
        service.update(org, pid, "author", {"name": "Second", "owner": "revision owner", "summary": "Draft wording"})
        service.transition(org, pid, "author", "submit")
        service.transition(org, pid, "second reviewer", "approve")

        # Approval for v2 cannot be attributed to v1. Approval time is not
        # stored in the immutable version, so it is unknown during revision.
        interim = get_policy(_pack(client, sid))
        assert interim == {**original, "approved_at": None}
        service.transition(org, pid, "publisher", "publish")
        later = get_policy(_pack(client, sid))
        assert later["version"] == 2 and later["name"] == "Second"
        assert later["approver"] == "second reviewer" and later["acknowledged_count"] == 0
        assert [(v["version"], v["acknowledged_count"]) for v in later["versions"]] == [(1, 1), (2, 0)]
        service.transition(org, pid, "author", "retire")
        assert get_policy(_pack(client, sid))["status"] == "retired"
        assert get_policy(first) == original


@pytest.mark.parametrize("missing_version", [1, 2])
def test_pack_refuses_an_inconsistent_published_policy_instead_of_omitting_it(missing_version):
    from src.application.services.policy_service import PolicyService

    org = str(uuid.uuid4())
    client = _client("policy-mismatch", auth_headers(org_id=org))
    sid = _system_with_attestation(client)
    with db_manager.SessionLocal() as session:
        service = PolicyService(session)
        pid = service.create(org, "author", {"name": "Published", "body": "Release rules."})["id"]
        _publish_policy(service, org, pid)
        service.acknowledge(org, pid, "reader")
        service.transition(org, pid, "author", "revise")
        _publish_policy(service, org, pid)
        session.execute(
            sql("DELETE FROM org_policy_versions WHERE policy_id = :id AND version = :version"),
            {"id": pid, "version": missing_version},
        )
        session.commit()
    res = client.post(f"{GOV}/packs", json={"title": "Inspection", "frameworks": ["ISO42001"], "system_ids": [sid]})
    assert res.status_code == 409, res.text
    assert client.get(f"{GOV}/packs").json() == []


def test_share_token_public_fetch_wrong_token_expiry_and_revoke():
    client = _client("share")
    sid = _system_with_attestation(client)
    pack = _pack(client, sid)
    anon = _client("anon", headers={})
    assert anon.get(f"/api/v1/public/packs/{pack['id']}").status_code == 404

    share = client.post(f"{GOV}/packs/{pack['id']}/share")
    assert share.status_code == 200, share.text
    token = share.json()["token"]
    detail = client.get(f"{GOV}/packs/{pack['id']}").json()
    assert detail["share"]["shared"] is True and token not in json.dumps(detail)
    with db_manager.SessionLocal() as session:
        stored = session.execute(sql("SELECT share_token_hash FROM governance_evidence_packs WHERE id = :id"), {"id": pack["id"]}).scalar()
    assert stored and stored != token

    ok = anon.get(f"/api/v1/public/packs/{pack['id']}", params={"t": token})
    assert ok.status_code == 200, ok.text
    assert ok.json()["manifestHash"] == pack["manifestHash"]
    assert verify_manifest(ok.json()["manifest"], ok.json()["manifestHash"])["intact"]
    assert anon.get(f"/api/v1/public/packs/{pack['id']}", params={"t": token + "x"}).status_code == 404
    assert anon.get(f"/api/v1/public/packs/{uuid.uuid4()}", params={"t": token}).status_code == 404

    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with db_manager.SessionLocal() as session:
        session.execute(sql("UPDATE governance_evidence_packs SET share_expires_at = :e WHERE id = :id"), {"e": past, "id": pack["id"]})
        session.commit()
    assert anon.get(f"/api/v1/public/packs/{pack['id']}", params={"t": token}).status_code == 410

    token = client.post(f"{GOV}/packs/{pack['id']}/share").json()["token"]
    assert anon.get(f"/api/v1/public/packs/{pack['id']}", params={"t": token}).status_code == 200
    assert client.delete(f"{GOV}/packs/{pack['id']}/share").status_code == 200
    assert anon.get(f"/api/v1/public/packs/{pack['id']}", params={"t": token}).status_code == 404


def test_a_user_without_access_cannot_include_a_system_or_read_the_pack():
    owner = _client("owner")
    sid = _system_with_attestation(owner)
    pack = _pack(owner, sid)
    outsider = _client("outsider")
    denied = outsider.post(f"{GOV}/packs", json={"title": "Nope", "frameworks": ["EUAIA"], "system_ids": [sid]})
    assert denied.status_code == 404
    assert outsider.get(f"{GOV}/packs/{pack['id']}").status_code == 404
    assert outsider.post(f"{GOV}/packs/{pack['id']}/share").status_code == 404
    assert outsider.get(f"{GOV}/packs").json() == []
    unknown = owner.post(f"{GOV}/packs", json={"title": "Bad", "frameworks": ["NOPE"], "system_ids": [sid]})
    assert unknown.status_code == 422


def test_pack_csv_has_a_row_per_record_matching_the_json_pack():
    import csv
    import io

    client = _client("pack-csv")
    sid = _system_with_attestation(client)
    pack = _pack(client, sid)
    system = client.get(f"{GOV}/packs/{pack['id']}").json()["manifest"]["systems"][0]
    res = client.get(f"{GOV}/packs/{pack['id']}/download", params={"format": "csv"})
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/csv") and ".csv" in res.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(res.content.decode("utf-8-sig"))))
    by_section = lambda name: [r for r in rows if r["section"] == name]
    [evidence] = by_section("evidence")
    assert (evidence["id"], evidence["hash"], evidence["system_id"]) == (system["evidence"][0]["id"], system["evidence"][0]["hash"], sid)
    assert len(by_section("clauses")) == sum(len(fw["clauses"]) for fw in system["clauseMap"]["frameworks"])
    assert len(by_section("gate_checks")) == len(system["gate"]["checks"]) and by_section("gate")[0]["chainHead"] == system["chainHead"]


def test_pack_csv_cells_that_would_run_as_spreadsheet_formulas_are_quoted():
    from src.application.services.evidence_pack_service import manifest_csv

    out = manifest_csv({"organisation": {"attestations": [{"statement": "=HYPERLINK(1)", "n": -1, "ok": True}]}, "systems": []})
    assert out.splitlines()[1].endswith("'=HYPERLINK(1),-1,true")
