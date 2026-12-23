"""Readiness is for a system, a caller and a method. Source availability alone cannot establish it."""

import json
from collections import Counter

from sqlalchemy import text

from tests.test_packs_routes import (PACKS, UserRole, _client, _org, _save_provider, _system,
                                     no_rate_limit, tmp_database)  # noqa: F401


def _catalogue(client, system):
    response = client.get(f"{PACKS}/evaluations", params={"system": system})
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()}


def _target(engine, org, system, **extra):
    fields = {"model": "local-test", "intendedUse": "Answer support questions", "systemPrompt": "Answer politely", **extra}
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO governance_ai_system_targets (system_id, org_id, kind, url, fields_json, updated_at) "
            "VALUES (:id, :org, 'openai', 'https://target.test/v1', :fields, '2026-11-01T00:00:00')"
        ), {"id": system, "org": str(org), "fields": json.dumps(fields)})


def test_installed_counts_and_unknown_kind(tmp_database):
    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    assert client.post(f"{PACKS}/PK-FAIRNESS/install").is_success
    assert "readiness" not in client.get(f"{PACKS}/evaluations/EV-SEC-01").json()
    assert _catalogue(client, system)["EV-SEC-01"]["readiness"] == "input"
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE governance_ai_systems SET metadata_json = :meta WHERE id = :id"),
                     {"meta": json.dumps({"asset_kind": "ml_model"}), "id": system})
    rows = _catalogue(client, system)
    assert len(rows) == 109 and sum(row["readiness"] == "derived" for row in rows.values()) == 5
    assert Counter(row["readiness"] for row in rows.values() if row["installed"]) == {"derived": 4, "input": 2, "other": 2}
    assert not any(row["readiness"] == "ready" for row in rows.values())
    assert rows["EV-REL-01"]["readiness"] == "input"


def test_a_target_alone_is_not_a_judge_and_uploads_are_independent(tmp_database):
    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    _target(tmp_database, org, system)
    rows = _catalogue(client, system)
    sec = rows["EV-SEC-01"]
    assert sec["readiness"] == "connection" and "judge" in sec["readinessReason"]
    assert sec["ways"] == [{"way": "calls_system", "ready": True}]
    assert rows["EV-DEV-02"]["readiness"] == "ready" and rows["EV-DEV-02"]["preferredWay"] == "fairmind_data"
    assert rows["EV-DEV-01"]["readiness"] == "connection"  # keyword fallback alone cannot pass
    assert rows["EV-TST-01"]["preferredWay"] == "files" and rows["EV-TST-01"]["readiness"] == "input"
    assert rows["EV-SEC-21"]["methodReadiness"]["files"]["state"] == "input"  # pattern fallback
    assert rows["EV-AGT-01"]["methodReadiness"]["files"]["state"] == "input"
    assert rows["EV-AGT-01"]["methodReadiness"]["platform"]["state"] == "connection"
    for suffix in ("", "/engine"):
        detail = client.get(f"{PACKS}/evaluations/EV-SEC-01{suffix}", params={"system": system}).json()
        for key in ("readiness", "readinessReason", "preferredWay", "methodReadiness"):
            assert detail[key] == sec[key]

    assert _save_provider(client).is_success
    def state():
        row = _catalogue(client, system)["EV-SEC-01"]
        assert "sk-ant-test" not in json.dumps(row)
        return row["readiness"], row["judgeStatus"]
    assert state() == ("connection", "untested")
    assert _catalogue(client, system)["EV-SEC-21"]["methodReadiness"]["files"]["state"] == "connection"
    for tested, expected in [(False, ("connection", "failed")), (True, ("ready", "tested"))]:
        with tmp_database.begin() as conn:
            conn.execute(text("UPDATE org_ai_providers SET tested_ok=:ok WHERE org_id=:org"), {"ok": tested, "org": str(org)})
        assert state() == expected
    rows = _catalogue(client, system)
    assert rows["EV-SEC-07"]["readiness"] == "input"  # max_rate
    assert rows["EV-TST-03"]["readiness"] == "input"  # probes or grounded answers
    viewer = _client(tmp_database, org, role="member", token_role=UserRole.ANALYST)
    assert not any(r["readiness"] == "ready" for r in _catalogue(viewer, system).values())
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE org_ai_providers SET api_key_enc='stale' WHERE org_id=:org"), {"org": str(org)})
    assert state() == ("connection", "unreadable")
    assert _save_provider(client, enabled=False).is_success
    assert state() == ("connection", "disabled")
    assert _save_provider(client, provider="openai", model="").is_success
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE org_ai_providers SET tested_ok=true WHERE org_id=:org"), {"org": str(org)})
    assert state() == ("connection", "incomplete")
    assert client.delete(f"{PACKS}/ai-provider").is_success
    assert state() == ("connection", "missing")


def test_runner_and_unreadable_auth_do_not_block_an_independent_method(tmp_database):
    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    _target(tmp_database, org, system, via="runner")
    assert _save_provider(client).is_success
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE org_ai_providers SET tested_ok=true WHERE org_id=:org"), {"org": str(org)})
    rows = _catalogue(client, system)
    assert "runner" in rows["EV-SEC-01"]["readinessReason"]
    assert rows["EV-TRN-01"]["preferredWay"] == "files"
    assert rows["EV-DEV-02"]["readiness"] == "ready"
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE governance_ai_system_targets SET auth_enc='stale' WHERE system_id=:id"), {"id": system})
    assert _catalogue(client, system)["EV-SEC-01"]["readiness"] == "connection"


def test_catalogue_reads_never_probe_providers_or_load_unrelated_trace_payloads(tmp_database, monkeypatch):
    from api.routes import llm
    from src.api.routers import evaluation_runs

    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    _target(tmp_database, org, system)
    monkeypatch.setattr(llm, "_public_https", lambda url, what: url)
    assert _save_provider(client, provider="openai_compatible", baseUrl="https://judge.test/v1", model="judge").is_success

    def unexpected(*args, **kwargs):
        raise AssertionError("A catalogue read should not resolve endpoints or query absent trace data")

    monkeypatch.setattr(llm, "_public_https", unexpected)
    monkeypatch.setattr(evaluation_runs, "trace_readiness", unexpected)
    assert _catalogue(client, system)["EV-SEC-01"]["judgeStatus"] == "untested"
    monkeypatch.setattr(evaluation_runs, "has_runs_this_week", unexpected)
    for suffix in ("", "/engine"):
        assert client.get(f"{PACKS}/evaluations/EV-SEC-01{suffix}", params={"system": system}).is_success


def test_input_alternatives_require_real_values_and_support_a_supplied_probe_set(tmp_database):
    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    _target(tmp_database, org, system, intendedUse="", systemPrompt="")
    assert _save_provider(client).is_success
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE org_ai_providers SET tested_ok=true WHERE org_id=:org"), {"org": str(org)})
    rows = _catalogue(client, system)
    assert rows["EV-SEC-01"]["readiness"] == "input"
    assert rows["EV-SEC-01"]["methodReadiness"]["calls_system"]["needsProbeSource"]
    assert rows["EV-SEC-04"]["readiness"] == "connection"
    assert rows["EV-SEC-04"]["methodReadiness"]["calls_system"]["needsSystemPrompt"]
    assert rows["EV-SEC-14"]["methodReadiness"]["files"]["oneOf"] == ["model", "manifest"]
    assert rows["EV-SEC-18"]["methodReadiness"]["files"]["oneOf"] == ["approved_agents", "approved_mcp_hosts"]
    assert rows["EV-TRN-01"]["preferredWay"] == "calls_system"
    assert rows["EV-TRN-01"]["methodReadiness"]["calls_system"]["state"] == "ready"


def test_unusable_traces_do_not_outrank_the_target_or_block_file_fallbacks(tmp_database):
    from tests.test_agent_traces_api import _url

    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    assert _save_provider(client).is_success
    with tmp_database.begin() as conn:
        conn.execute(text("UPDATE org_ai_providers SET tested_ok=true WHERE org_id=:org"), {"org": str(org)})
        conn.execute(text("UPDATE governance_ai_systems SET metadata_json=:meta WHERE id=:id"),
                     {"meta": json.dumps({"asset_kind": "llm_app"}), "id": system})
    rows = _catalogue(client, system)
    assert rows["EV-TST-03"]["preferredWay"] == "calls_system"
    assert rows["EV-TST-03"]["readiness"] == "connection"
    assert client.post(_url(system), json={"traceId": "sparse", "status": "ok", "input": "Where?"}).is_success
    rows = _catalogue(client, system)
    for ev in ("EV-TST-03", "EV-MON-02", "EV-OVS-04"):
        assert rows[ev]["preferredWay"] != "live_runs"
        assert rows[ev]["methodReadiness"]["live_runs"]["missingTraceData"]
    assert rows["EV-DAT-01"]["methodReadiness"]["live_runs"]["requiredUpload"] == "reference"
    assert rows["EV-DAT-01"]["preferredWay"] == "live_runs"
    assert rows["EV-DAT-01"]["readiness"] == "input"
    assert "export" in rows["EV-SEC-18"]["methodReadiness"]["files"]["reason"].lower()
    assert "approved agents" in rows["EV-SEC-18"]["methodReadiness"]["files"]["reason"].lower()
    assert client.post(_url(system), json={"traceId": "grounded", "status": "ok", "input": "Where?",
                                           "output": "Here", "steps": [{"kind": "retrieval", "output": "Here"}]}).is_success
    grounded = _catalogue(client, system)["EV-TST-03"]
    assert grounded["preferredWay"] == "live_runs" and grounded["readiness"] == "ready"


def test_a_provider_test_cannot_certify_another_editors_new_key(tmp_database, monkeypatch):
    from api.routes import llm

    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    _target(tmp_database, org, system)
    assert _save_provider(client).is_success

    async def rotate_while_testing(conn):
        with tmp_database.begin() as editor:
            editor.execute(text("UPDATE org_ai_providers SET api_key_enc=:new WHERE org_id=:org"),
                           {"new": llm.encrypt("different-test-value"), "org": str(org)})
        return {"ok": True, "message": "Previous model answered", "latencyMs": 2, "models": []}

    monkeypatch.setattr(llm, "test", rotate_while_testing)
    response = client.post(f"{PACKS}/ai-provider/test", json={"provider": "anthropic"})
    assert response.status_code == 409
    assert client.get(f"{PACKS}/ai-provider").json()["config"]["testedOk"] is None
    assert _catalogue(client, system)["EV-SEC-01"]["judgeStatus"] == "untested"
