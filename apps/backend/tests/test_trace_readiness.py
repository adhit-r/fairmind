"""Catalogue trace readiness should agree with the default live-run readers."""

from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.routes import agent_traces
from tests.test_agent_traces_api import _age, _url
from tests.test_packs_routes import _org, _system, no_rate_limit, tmp_database  # noqa: F401 (fixtures)


def _check(engine, system, ready):
    with Session(engine) as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        with patch.object(db, "execute", wraps=db.execute) as execute:
            reasons = agent_traces.trace_readiness(db, system)
            assert execute.call_count == 1
        assert reasons.keys() == agent_traces.TRACE_READERS.keys()
        assert {ev for ev, reason in reasons.items() if reason is None} == ready
        for ev, reason in reasons.items():
            # Compare with the real readers, without running engines or contacting providers.
            try:
                agent_traces.read_live_runs(db, ev, system, {})
            except HTTPException as exc:
                assert exc.status_code == 422 and reason, ev
            else:
                assert reason is None, ev
        return reasons


def test_each_reader_requires_its_own_data_and_time_window(tmp_database):
    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    other = _system(tmp_database, org)
    trace = {
        "status": "ok", "input": "When was it paid?", "output": "Monday", "rationale": "The receipt date",
        "expectedCalls": [{"tool": "lookup"}], "steps": [{"kind": "tool", "name": "lookup", "output": "Monday"}],
    }
    assert client.post(_url(other), json={**trace, "traceId": "foreign"}).is_success
    assert client.post(_url(system), json={**trace, "traceId": "expired"}).is_success
    _age(tmp_database, "expired", 36)
    _check(tmp_database, system, set())

    assert client.post(_url(system), json={**trace, "traceId": "today"}).is_success
    reasons = _check(tmp_database, system, set(agent_traces.TRACE_READERS) - {"EV-DAT-01", "EV-MON-02"})
    assert reasons["EV-DAT-01"].upload == "reference" and "baseline" in reasons["EV-MON-02"].reason
    assert client.post(_url(system), json={**trace, "traceId": "before"}).is_success
    _age(tmp_database, "before", 12)
    _check(tmp_database, system, set(agent_traces.TRACE_READERS))


def test_unfinished_and_sparse_traces_only_enable_matching_readers(tmp_database):
    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    trace = {"traceId": "a", "expectedCalls": [], "input": "", "output": " \t", "steps": [{"kind": "tool"}]}
    assert client.post(_url(system), json=trace).is_success
    _check(tmp_database, system, set())
    assert client.post(_url(system), json={"traceId": "a", "steps": [{"kind": "other", "error": "Timeout"}]}).is_success
    _check(tmp_database, system, {"EV-SEC-16"})
    assert client.post(_url(system), json={"traceId": "a", "status": "error"}).is_success
    _check(tmp_database, system, {"EV-SEC-16", "EV-TST-06"})


def test_decision_and_source_must_belong_to_the_matching_run(tmp_database):
    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    steps = [
        {"kind": "retrieval", "output": "Source"},
        {"kind": "decision", "output": "First", "rationale": "Superseded"},
        {"kind": "decision", "output": "Final"},
    ]
    assert client.post(_url(system), json={"traceId": "a", "status": "ok", "input": "Question", "steps": steps}).is_success
    assert client.post(_url(system), json={"traceId": "b", "status": "ok", "output": "Answer", "rationale": "Reason"}).is_success
    _check(tmp_database, system, {"EV-SEC-16"})
    assert client.post(_url(system), json={"traceId": "a", "rationale": "Final reason"}).is_success
    _check(tmp_database, system, {"EV-SEC-16", "EV-OVS-04"})
    assert client.post(_url(system), json={"traceId": "a", "output": "Answer"}).is_success
    _check(tmp_database, system, {"EV-SEC-16", "EV-OVS-04", "EV-TST-03"})


def test_readiness_respects_the_readers_candidate_limits(tmp_database, monkeypatch):
    org, client = _org(tmp_database)
    system = _system(tmp_database, org)
    previous = {
        "traceId": "previous", "status": "ok", "input": "Question", "output": "Answer", "rationale": "Reason",
        "steps": [{"kind": "retrieval", "output": "Source"}],
    }
    assert client.post(_url(system), json=previous).is_success
    _age(tmp_database, "previous", 1)
    for i in range(5):
        assert client.post(_url(system), json={"traceId": str(i), "status": "ok", "input": "", "output": ""}).is_success
    _check(tmp_database, system, {"EV-SEC-16", "EV-OVS-04", "EV-TST-03"})

    monkeypatch.setattr(agent_traces, "MAX_CONTEXT_RUNS", 1)
    monkeypatch.setattr(agent_traces, "MAX_GROUNDED", 1)
    monkeypatch.setattr(agent_traces, "MAX_EXPLAINED", 1)
    _check(tmp_database, system, set())
