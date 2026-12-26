"""Findings keep the actual source of closure and only accept actions on the reviewed revision."""

import json
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

from api.routes import ai_governance
from database.governance_models import GovernanceRisk
from database.models import OrganizationMember
from tests.test_engine_runs_api import _acceptance_records, _csv, _run
from tests.test_packs_routes import PACKS, _client, _new_org, _org, _system, tmp_database  # noqa: F401

GOV = "/api/v1/ai-governance"
TASKS = f"{GOV}/remediation"


def _ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def _finding(client, system):
    dashboard = _ok(client.get(f"{GOV}/dashboard/risk", params={"system_id": system}))
    [finding] = dashboard["risks"]
    return finding


def _assess(client, system):
    return _ok(client.post(f"{GOV}/risks/assess", json={
        "systemId": system, "riskType": "bias", "severity": "high", "description": "Unequal outcomes",
    }))["id"]


def _task(client, system, risk):
    return _ok(client.post(TASKS, json={
        "system_id": system, "source_type": "risk", "source_id": risk, "linked_risk_ids": [risk],
        "title": "Review cohort", "description": "Check the training data",
    }))["id"]


def _change(client, task, status):
    assert _ok(client.patch(f"{TASKS}/{task}", json={"status": status}))["status"] == status


def test_only_the_last_linked_task_resolves_a_finding_and_new_work_reopens_it(tmp_database):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    first = _task(author, system, risk)
    second = _task(author, system, risk)
    _change(author, first, "closed")
    _change(author, second, "ready_for_retest")
    assert _finding(author, system)["status"] == "open"
    _change(author, second, "resolved")
    closed = _finding(author, system)
    resolution = closed["metadata"]["resolution"]
    assert closed["status"] == "resolved" and resolution["method"] == "tasks"
    assert resolution["at"] == closed["updatedAt"]
    assert sorted(resolution["taskIds"]) == sorted([first, second])
    assert not _acceptance_records(tmp_database, system)

    third = _task(author, system, risk)
    reopened = _finding(author, system)
    assert reopened["status"] == "open" and "resolution" not in reopened["metadata"]
    _change(author, third, "closed")
    assert third in _finding(author, system)["metadata"]["resolution"]["taskIds"]
    _change(author, first, "blocked")
    assert _finding(author, system)["status"] == "open"


def test_concurrent_task_completions_record_both_tasks(tmp_database):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    tasks = [_task(author, system, risk) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in [pool.submit(_change, author, task, "closed") for task in tasks]:
            future.result()
    finding = _finding(author, system)
    assert finding["status"] == "resolved"
    assert sorted(finding["metadata"]["resolution"]["taskIds"]) == sorted(tasks)


def test_stale_task_updates_cannot_close_a_blocked_task(tmp_database):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    task = _task(author, system, risk)
    [loaded] = _ok(author.get(TASKS, params={"system_id": system}))["tasks"]
    url = f"{TASKS}/{task}"
    blocked = _ok(_client(tmp_database, org).patch(url, json={
        "status": "blocked", "notes": "Missing source records", "expectedUpdatedAt": loaded["updatedAt"],
    }))
    for edit in ({"status": "resolved"}, {"notes": "Stale note"}):
        assert author.patch(url, json={**edit, "expectedUpdatedAt": loaded["updatedAt"]}).status_code == 409
    assert _ok(author.get(TASKS, params={"system_id": system}))["tasks"] == [blocked]
    assert _finding(author, system)["status"] == "open"
    _ok(author.patch(url, json={"status": "resolved", "expectedUpdatedAt": blocked["updatedAt"]}))
    assert _finding(author, system)["status"] == "resolved"


def test_a_failed_retest_invalidates_work_completed_under_an_earlier_proposal(tmp_database):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    assert _ok(_run(author, system, 1.0))["status"] == "failed"
    risk = _finding(author, system)["id"]
    task = _task(author, system, risk)
    url = f"{GOV}/risks/{risk}"
    request = {"status": "accepted", "rationale": "Residual risk"}
    _ok(author.patch(url, json=request))
    _change(author, task, "closed")
    assert _finding(author, system)["status"] == "acceptance_pending"
    failed = _ok(_run(author, system, 1.0))
    assert failed["status"] == "failed"
    replacement = _ok(author.patch(url, json=request))
    _ok(author.post(f"{url}/acceptance/withdraw", json={"proposalId": replacement["proposalId"]}))
    finding = _finding(author, system)
    assert finding["status"] == "open" and "resolution" not in finding["metadata"]
    assert finding["metadata"]["retestEvidenceId"] == failed["id"]
    _change(author, task, "resolved")  # Changing one terminal label to another is not new work.
    assert _finding(author, system)["status"] == "open"
    _change(author, task, "in_progress")
    _change(author, task, "resolved")
    assert _finding(author, system)["metadata"]["resolution"]["taskIds"] == [task]


def test_a_legacy_resolution_does_not_become_task_based_without_a_record(tmp_database):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE governance_risks SET status = 'resolved' WHERE id = :id"), {"id": risk})
    historical = _finding(author, system)
    assert "resolution" not in historical["metadata"]
    task = _task(author, system, risk)
    _change(author, task, "blocked")
    assert _finding(author, system) == historical


def test_mitigation_cannot_overwrite_a_retest_that_left_the_finding_open(tmp_database, monkeypatch):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    assert _ok(_run(author, system, 1.0))["status"] == "failed"
    reviewed = _finding(author, system)
    updated = {**reviewed["metadata"], "retestEvidenceId": str(uuid.uuid4())}
    check_access = ai_governance._require_system_access

    def change_after_read(*args, **kwargs):
        with tmp_database.begin() as conn:
            conn.execute(text("UPDATE governance_risks SET metadata_json = :meta WHERE id = :id"),
                         {"meta": json.dumps(updated), "id": reviewed["id"]})
        return check_access(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(ai_governance, "_require_system_access", change_after_read)
        response = author.patch(f"{GOV}/risks/{reviewed['id']}", json={
            "status": "mitigated", "rationale": "Based on initial run", "expectedUpdatedAt": reviewed["updatedAt"],
        })
    assert response.status_code == 409
    assert _finding(author, system)["metadata"] == updated
    assert not _acceptance_records(tmp_database, system)


@pytest.mark.parametrize("decision, method", [("mitigated", "mitigation"), ("accepted", "acceptance")])
def test_manual_decisions_link_to_their_own_evidence_and_survive_task_changes(tmp_database, decision, method):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    url = f"{GOV}/risks/{risk}"
    body = {"status": decision, "owner": "Operations", "rationale": "Independent sampling complete"}
    record = _ok(author.patch(url, json={**body, "expectedUpdatedAt": _finding(author, system)["updatedAt"]}))
    if decision == "accepted":
        pending = _finding(author, system)
        assert pending["status"] == "acceptance_pending" and "resolution" not in pending["metadata"]
        reviewed = {"proposalId": record["proposalId"], "expectedUpdatedAt": pending["updatedAt"]}
        record = _ok(_client(tmp_database, org).post(f"{url}/acceptance/approve", json=reviewed))

    closed = _finding(author, system)
    resolution = closed["metadata"]["resolution"]
    assert closed["status"] == decision and resolution["method"] == method
    assert resolution["at"] == record["decidedAt"]
    assert resolution["rationale"] == body["rationale"] and resolution["owner"] == body["owner"]
    assert resolution["decidedBy"] == record["decidedBy"]
    report = _ok(author.get(f"{GOV}/reports/overview", params={"role": "risk", "system_id": system}))["risk"]
    assert not report["acceptanceWaiting"]
    assert [(r["id"], r["owner"]) for r in report["risks"]] == [(risk, body["owner"])]
    if decision == "accepted":
        assert resolution["proposalId"] == reviewed["proposalId"]
        assert resolution["proposedBy"] == record["proposedBy"] != resolution["decidedBy"]
    item = _ok(author.get(f"{GOV}/evidence-item/{resolution['evidenceId']}", params={"system_id": system}))
    assert item["type"] == "risk_acceptance" and item["content"]["riskId"] == risk
    assert item["content"]["decision"] == decision and item["content"]["rationale"] == body["rationale"]
    task = _task(author, system, risk)
    _change(author, task, "in_progress")
    assert _finding(author, system)["metadata"]["resolution"] == resolution
    assert _finding(author, system)["status"] == decision


@pytest.mark.parametrize("task_statuses, expected", [
    (["blocked"], "open"),
    (["closed"], "resolved"),
    (["closed", "open"], "open"),
    (["closed", "resolved"], "resolved"),
])
def test_withdrawing_a_proposal_reconciles_work_completed_during_review(tmp_database, task_statuses, expected):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    url = f"{GOV}/risks/{risk}"
    before = _finding(author, system)["updatedAt"]
    task = _task(author, system, risk)
    proposal = {"status": "accepted", "rationale": "Seasonal variation"}
    assert author.patch(url, json={**proposal, "expectedUpdatedAt": before}).status_code == 409
    proposed = _ok(author.patch(url, json=proposal))
    old = {"proposalId": proposed["proposalId"], "expectedUpdatedAt": _finding(author, system)["updatedAt"]}
    for status in task_statuses:
        _change(author, task, status)
    pending = _finding(author, system)
    assert pending["status"] == "acceptance_pending" and pending["updatedAt"] != old["expectedUpdatedAt"]
    reviewer = _client(tmp_database, org)
    for action in ("approve", "withdraw"):
        assert reviewer.post(f"{url}/acceptance/{action}", json=old).status_code == 409
    latest = {**old, "expectedUpdatedAt": pending["updatedAt"]}
    assert _ok(author.post(f"{url}/acceptance/withdraw", json=latest))["status"] == expected
    finding = _finding(author, system)
    assert finding["status"] == expected and "pendingAcceptance" not in finding["metadata"]
    if expected == "resolved":
        assert finding["metadata"]["resolution"]["taskIds"] == [task]
    else:
        assert "resolution" not in finding["metadata"]
    assert not _acceptance_records(tmp_database, system)


@pytest.mark.parametrize("rows, shift, params, verdict", [
    (300, 1.0, {}, "failed"),
    (10, 0.0, {}, "insufficient"),
    (300, 1.0, {"psi_limit": 1000}, "passed"),  # A relaxed threshold cannot settle the finding.
    (300, 0.0, {}, "passed"),
])
def test_a_new_retest_supersedes_the_proposal_based_on_the_old_evidence(tmp_database, rows, shift, params, verdict):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    assert _ok(_run(author, system, 1.0))["status"] == "failed"
    risk = _finding(author, system)["id"]
    url = f"{GOV}/risks/{risk}"
    proposal = _ok(author.patch(url, json={"status": "accepted", "rationale": "Rare cases"}))
    result = _ok(author.post(
        f"{PACKS}/evaluations/EV-DAT-01/runs",
        data={"system_id": system, "params": json.dumps(params)},
        files={"reference": ("r.csv", _csv(300)), "current": ("c.csv", _csv(rows, shift, seed=1))},
    ))
    assert result["status"] == verdict
    reviewer = _client(tmp_database, org)
    assert reviewer.post(f"{url}/acceptance/approve", json={"proposalId": proposal["proposalId"]}).status_code == 409
    finding = _finding(author, system)
    assert "pendingAcceptance" not in finding["metadata"] and not _acceptance_records(tmp_database, system)
    assert finding["metadata"]["retestEvidenceId"] == result["id"]
    if verdict == "passed" and not params:
        task = _task(author, system, risk)
        _change(author, task, "blocked")
        closed = _finding(author, system)
        assert closed["status"] == "resolved"
        assert closed["metadata"]["resolution"]["method"] == "retest"
        assert closed["metadata"]["resolution"]["evidenceId"] == result["id"]
    else:
        assert finding["status"] == "open" and "resolution" not in finding["metadata"]


@pytest.mark.parametrize("legacy", [False, True])
def test_same_reviewer_cannot_approve_an_alternate_uuid_spelling(tmp_database, legacy):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    url = f"{GOV}/risks/{risk}"
    proposal = _ok(author.patch(url, json={"status": "accepted", "rationale": "Temporary variance"}))
    metadata = _finding(author, system)["metadata"]
    pending = metadata["pendingAcceptance"]
    proposer = uuid.UUID(pending["proposedById"])
    pending["proposedById"] = proposer.hex if legacy else str(proposer).upper()
    if legacy:
        del pending["proposalId"]
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE governance_risks SET metadata_json = :metadata WHERE id = :id"),
                     {"metadata": json.dumps(metadata), "id": risk})

    body = {"proposalId": proposal["proposedAt" if legacy else "proposalId"]}
    assert author.post(f"{url}/acceptance/approve", json=body).status_code == 403
    assert not _acceptance_records(tmp_database, system)
    approved = _ok(_client(tmp_database, org).post(f"{url}/acceptance/approve", json=body))
    assert approved["decision"] == "accepted" and approved["proposalId"] == body["proposalId"]


def test_missing_proposer_identity_allows_withdrawal_but_not_approval(tmp_database):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    url = f"{GOV}/risks/{risk}"
    proposal = _ok(author.patch(url, json={"status": "accepted", "rationale": "Temporary variance"}))
    metadata = _finding(author, system)["metadata"]
    del metadata["pendingAcceptance"]["proposedById"]
    del metadata["pendingAcceptance"]["proposalId"]  # Legacy proposals use the creation timestamp.
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE governance_risks SET metadata_json = :metadata WHERE id = :id"),
                     {"metadata": json.dumps(metadata), "id": risk})
    body = {"proposalId": proposal["proposedAt"]}
    assert _client(tmp_database, org).post(f"{url}/acceptance/approve", json=body).status_code == 409
    assert _ok(author.post(f"{url}/acceptance/withdraw", json=body))["status"] == "open"
    assert not _acceptance_records(tmp_database, system)


def test_other_membership_cannot_redirect_a_finding_or_task_action(tmp_database):
    org, author = _org(tmp_database)
    other = _new_org(tmp_database)
    with tmp_database.begin() as conn:
        member = OrganizationMember.__table__
        user = conn.scalar(member.select().with_only_columns(member.c.user_id).where(member.c.org_id == org))
        conn.execute(member.insert().values(id=uuid.uuid4(), org_id=other, user_id=user, role="owner", status="active"))
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    task = _task(author, system, risk)
    wrong = {"org_id": str(other)}
    url = f"{GOV}/risks/{risk}"
    proposal = {"status": "accepted", "rationale": "Seasonal variation"}
    assert author.get(f"{GOV}/dashboard/risk", params={**wrong, "system_id": system}).status_code == 404
    assert author.get(TASKS, params={**wrong, "system_id": system}).status_code == 404
    assert author.post(TASKS, params=wrong, json={
        "system_id": system, "source_type": "risk", "source_id": risk, "linked_risk_ids": [risk],
        "title": "Other membership", "description": "Out of scope",
    }).status_code == 404
    assert author.patch(url, params=wrong, json=proposal).status_code == 404
    assert author.patch(f"{TASKS}/{task}", params=wrong, json={"status": "resolved"}).status_code == 404
    proposed = _ok(author.patch(url, json=proposal))
    reviewed = {"proposalId": proposed["proposalId"]}
    assert author.post(f"{url}/acceptance/withdraw", params=wrong, json=reviewed).status_code == 404
    assert _finding(author, system)["status"] == "acceptance_pending"
    sibling = _system(tmp_database, org)
    for source, linked in [(risk, []), ("manual", [risk])]:
        response = author.post(TASKS, json={
            "system_id": sibling, "title": "Incorrect system", "description": "Inspect",
            "source_type": "risk" if source == risk else "manual", "source_id": source, "linked_risk_ids": linked,
        })
        assert response.status_code == 404
    assert not _ok(author.get(TASKS, params={"system_id": sibling}))["tasks"]


def test_search_and_review_queue_follow_exact_proposal_without_publishing_its_notes(tmp_database):
    org, author = _org(tmp_database)
    reviewer = _client(tmp_database, org)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    url = f"{GOV}/risks/{risk}"
    proposal = _ok(author.patch(url, json={"status": "accepted", "rationale": "Private justification"}))
    # The organisation dashboard only returns 50 rows. A pending decision still belongs in the queue.
    with tmp_database.begin() as conn:
        conn.execute(GovernanceRisk.__table__.insert(), [
            {"id": str(uuid.uuid4()), "system_id": system, "title": f"Other {n}", "severity": "critical",
             "status": "open", "risk_score": 100.0} for n in range(50)
        ])
    assert risk not in {r["id"] for r in _ok(reviewer.get(f"{GOV}/dashboard/risk"))["risks"]}
    findings = _ok(reviewer.get(f"{GOV}/dashboard/risk", params={"system_id": system}))["risks"]
    current = next(r for r in findings if r["id"] == risk)
    [entry] = _ok(reviewer.get(f"{GOV}/systems"))
    [waiting] = entry["pendingRiskReviews"]
    [hit] = _ok(reviewer.get("/api/v1/search", params={"q": risk}))["findings"]
    assert "Private justification" not in json.dumps([entry, hit])
    assert entry["id"] == hit["systemId"] == system
    assert waiting["proposedById"] == proposal["proposedById"]
    for row in (waiting, hit):
        assert row["id"] == risk and row["proposalId"] == proposal["proposalId"]
        assert row["updatedAt"] == current["updatedAt"]

    _ok(reviewer.post(f"{url}/acceptance/approve", json={
        "proposalId": waiting["proposalId"], "expectedUpdatedAt": waiting["updatedAt"],
    }))
    [refreshed] = _ok(reviewer.get(f"{GOV}/systems"))
    [result] = _ok(reviewer.get("/api/v1/search", params={"q": risk}))["findings"]
    assert not refreshed.get("pendingRiskReviews")
    assert result["status"] == "accepted" and "proposalId" not in result


def test_retired_system_keeps_pending_finding_for_history_but_drops_review_action(tmp_database):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)
    url = f"{GOV}/risks/{risk}"
    proposal = _ok(author.patch(url, json={"status": "accepted", "rationale": "Within tolerance"}))
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE governance_ai_systems SET lifecycle_stage = 'retired' WHERE id = :id"), {"id": system})
    reviewer = _client(tmp_database, org)
    [entry] = _ok(reviewer.get(f"{GOV}/systems"))
    assert entry["lifecycleStage"] == "retired" and not entry.get("pendingRiskReviews")
    assert reviewer.post(f"{url}/acceptance/approve", json={"proposalId": proposal["proposalId"]}).status_code == 409
    assert _finding(reviewer, system)["status"] == "acceptance_pending"


def test_only_open_findings_count_against_system_readiness(tmp_database):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    risk = _assess(author, system)

    def summary():
        return _ok(author.get(f"{GOV}/systems/{system}"))["lifecycleSummary"]

    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE governance_risks SET severity='critical' WHERE id=:id"), {"id": risk})
    before = summary()
    task = _task(author, system, risk)
    _change(author, task, "resolved")
    after = summary()
    assert before["openRisks"] == 1 and after["openRisks"] == 0
    assert before["criticalBlockers"] == after["criticalBlockers"] + 1
    _change(author, task, "open")
    assert summary()["criticalBlockers"] == before["criticalBlockers"]


def test_retest_invalidates_a_stale_task_form_even_when_the_task_is_unchanged(tmp_database):
    org, author = _org(tmp_database)
    system = _system(tmp_database, org)
    assert _ok(_run(author, system, 1.0))["status"] == "failed"
    risk = _finding(author, system)["id"]
    task = _task(author, system, risk)
    [loaded] = _ok(author.get(TASKS, params={"system_id": system}))["tasks"]
    previous = {"id": risk, "updatedAt": _finding(author, system)["updatedAt"]}
    assert _ok(_run(_client(tmp_database, org), system, 1.0))["status"] == "failed"
    latest = _finding(author, system)
    assert latest["updatedAt"] != previous["updatedAt"]
    update = {"status": "closed", "expectedUpdatedAt": loaded["updatedAt"], "expectedFinding": previous}
    create = {
        "system_id": system, "source_type": "risk", "source_id": risk, "linked_risk_ids": [risk],
        "title": "Old form", "description": "Based on old evidence", "expectedFinding": previous,
    }
    assert author.patch(f"{TASKS}/{task}", json=update).status_code == 409
    assert author.post(TASKS, json=create).status_code == 409
    assert _ok(author.get(TASKS, params={"system_id": system}))["tasks"] == [loaded]
    assert _finding(author, system) == latest
    update["expectedFinding"] = {"id": "other", "updatedAt": latest["updatedAt"]}
    assert author.patch(f"{TASKS}/{task}", json=update).status_code == 409
    update["expectedFinding"]["id"] = risk
    _ok(author.patch(f"{TASKS}/{task}", json=update))
    assert _finding(author, system)["metadata"]["resolution"]["method"] == "tasks"
