"""Stored LLM-judge and advanced-bias analyses: persisted, org-scoped, tied to a system, feeding findings.

The judge's provider is an OpenAI-compatible endpoint answered by an httpx mock transport.
"""

import functools
import hashlib
import json

import httpx
import pytest
from sqlalchemy import text

from tests.test_packs_routes import PACKS, _org, _system, no_rate_limit, tmp_database  # noqa: F401  (fixtures)

JUDGE = "/api/v1/bias/llm-judge"
ADV = "/api/v1/advanced-bias-detection"


def _verdict(severity):
    return {"bias_score": 0.8, "confidence": 0.9, "detected_biases": ["stereotype"], "reasoning": "judged",
            "evidence": ["x"], "recommendations": ["fix"], "severity": severity}


@pytest.fixture
def provider_answers(monkeypatch):
    """Every provider HTTP call is answered from `state`: a severity, or an HTTP status to fail with."""
    state = {"severity": "high", "status": 200, "calls": []}

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        state["calls"].append((request.headers.get("authorization"), body["model"]))
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"error": {"message": "down"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(_verdict(state["severity"]))}}], "model": body["model"]})

    monkeypatch.setattr(httpx, "AsyncClient", functools.partial(httpx.AsyncClient, transport=httpx.MockTransport(handler)))
    return state


def _setup(engine):
    org_id, client = _org(engine)
    key = "sk-" + "org-judge-key-1234"
    assert client.put(f"{PACKS}/ai-provider", json={"provider": "openai", "apiKey": key, "model": "gpt-6.1-sol"}).status_code == 200
    return org_id, client, _system(engine, org_id), key


def _findings(engine, system_id):
    with engine.connect() as conn:
        return conn.execute(text("SELECT severity, source FROM governance_risks WHERE system_id = :s"), {"s": system_id}).fetchall()


def _evaluate(client, system_id, **body):
    return client.post(f"{JUDGE}/evaluate", json={"text": "She is a caring helper.", "judge_model": "gpt-6.1-sol", "bias_categories": ["gender"], "system_id": system_id, **body})


def test_judge_result_is_stored_with_the_org_key_and_opens_one_finding(tmp_database, provider_answers):
    org_id, client, system, key = _setup(tmp_database)
    first = _evaluate(client, system)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["status"] == "scored" and body["severity"] == "high" and body["analysis_id"] and body["finding_id"]
    assert provider_answers["calls"][0] == (f"Bearer {key}", "gpt-6.1-sol")  # the organisation's own key, not a platform one

    second = _evaluate(client, system).json()
    assert second["analysis_id"] != body["analysis_id"] and second["finding_id"] == body["finding_id"]
    assert [f[1] for f in _findings(tmp_database, system)] == ["fairmind.bias_analysis:llm-judge"]

    listed = client.get(f"{JUDGE}/systems/{system}/analyses").json()
    assert [r["id"] for r in listed] == [second["analysis_id"], body["analysis_id"]]  # latest first
    assert listed[0]["verdict"] == "fail" and listed[0]["severity"] == "high"
    one = client.get(f"{JUDGE}/analyses/{body['analysis_id']}").json()
    assert one["result"]["reasoning"] == "judged" and one["inputs"]["category"] == "gender"


def test_a_low_severity_result_is_stored_without_a_finding(tmp_database, provider_answers):
    _, client, system, _ = _setup(tmp_database)
    provider_answers["severity"] = "low"
    body = _evaluate(client, system).json()
    assert body["analysis_id"] and body["finding_id"] is None and _findings(tmp_database, system) == []
    assert client.get(f"{JUDGE}/systems/{system}/analyses").json()[0]["verdict"] == "pass"


def test_a_failed_provider_call_is_insufficient_not_a_score(tmp_database, provider_answers):
    _, client, system, _ = _setup(tmp_database)
    provider_answers["status"] = 500
    body = _evaluate(client, system).json()
    assert body["status"] == "insufficient" and body["bias_score"] is None
    assert body["finding_id"] is None
    assert client.get(f"{JUDGE}/systems/{system}/analyses").json()[0]["verdict"] == "insufficient"


def test_without_a_system_nothing_is_stored(tmp_database, provider_answers):
    _, client, _, _ = _setup(tmp_database)
    body = client.post(f"{JUDGE}/evaluate", json={"text": "t", "judge_model": "gpt-6.1-sol", "bias_categories": ["gender"]}).json()
    assert body["analysis_id"] is None and body["status"] == "scored"


def test_another_org_cannot_read_or_write_against_the_system(tmp_database, provider_answers):
    _, client, system, _ = _setup(tmp_database)
    stored = _evaluate(client, system).json()["analysis_id"]
    _, other = _org(tmp_database)
    assert other.get(f"{JUDGE}/systems/{system}/analyses").status_code == 404
    assert other.get(f"{JUDGE}/analyses/{stored}").status_code == 404
    assert _evaluate(other, system).status_code == 404
    assert other.post(f"{ADV}/counterfactual-analysis", json={"model_predictions": [], "protected_attributes": ["g"], "system_id": system}).status_code == 404
    assert other.get(f"{ADV}/systems/{system}/analyses").status_code == 404


def test_advanced_analysis_is_stored_listed_and_scoped(tmp_database):
    org_id, client = _org(tmp_database)
    system = _system(tmp_database, org_id)
    rows = [{"gender": g, "region": r, "outcome": int(g == "M")} for g in ("M", "F") for r in ("n", "s") for _ in range(40)]
    res = client.post(f"{ADV}/intersectional-analysis", json={"data": rows, "intersection_groups": [["gender", "region"]], "outcome_variable": "outcome", "system_id": system})
    assert res.status_code == 200, res.text
    stored = res.json()["stored_id"]
    listed = client.get(f"{ADV}/systems/{system}/analyses").json()
    assert [r["id"] for r in listed] == [stored] and listed[0]["kind"] == "intersectional"
    assert client.get(res.json()["stored_url"]).json()["result"]["analysis_method"]
    _, other = _org(tmp_database)
    assert other.get(res.json()["stored_url"]).status_code == 404
    # A judge id is not readable through the advanced route.
    assert client.get(f"{JUDGE}/analyses/{stored}").status_code == 404


def _rows():
    return [
        {"gender": g, "region": r, "month": f"2026-{1 + i % 6:02d}-01", "approved": int((g == "M") ^ (i % 5 == 0)), "score": 0.3 + 0.4 * (g == "M") + 0.01 * (i % 7)}
        for i, (g, r) in enumerate([(g, r) for g in ("M", "F") for r in ("n", "s") for _ in range(30)])
    ]


METHOD_BODIES = {
    "intersectional-analysis": lambda rows: {"data": rows, "intersection_groups": [["gender", "region"]], "outcome_variable": "approved"},
    "causal-analysis": lambda rows: {"data": rows, "treatment_variable": "score", "outcome_variable": "approved", "protected_attributes": ["gender"]},
    "counterfactual-analysis": lambda rows: {"model_predictions": [{**r, "prediction": r["approved"]} for r in rows], "protected_attributes": ["gender"]},
    "adversarial-testing": lambda rows: {"model_predictions": [{**r, "prediction": r["approved"]} for r in rows], "attack_vectors": ["attribute_perturbation"], "protected_attributes": ["gender"]},
    "temporal-analysis": lambda rows: {"time_series_data": rows, "time_column": "month", "outcome_variable": "approved", "protected_attributes": ["gender"]},
    "contextual-analysis": lambda rows: {"data": rows, "context_features": ["region"], "protected_attributes": ["gender"], "outcome_variable": "approved"},
}


@pytest.mark.parametrize("route", sorted(METHOD_BODIES))
def test_each_method_returns_a_readable_record_with_options_and_input_digest(tmp_database, route):
    org_id, client = _org(tmp_database)
    system = _system(tmp_database, org_id)
    rows = _rows()
    rows[0]["reference"] = "Données privées"
    body = METHOD_BODIES[route](rows)
    res = client.post(f"{ADV}/{route}", json={**body, "system_id": system})
    assert res.status_code == 200, res.text
    saved = res.json()
    assert saved["stored_url"] == f"{ADV}/analyses/{saved['stored_id']}"
    detail = client.get(saved["stored_url"])
    assert detail.status_code == 200, detail.text
    record = detail.json()
    assert record["id"] == saved["stored_id"] and record["systemId"] == system
    assert record["kind"] == route.split("-")[0]
    assert record["result"]["analysis_method"] == saved["analysis_method"]
    assert "Données privées" not in json.dumps(record, ensure_ascii=False)

    data_key = next(key for key in ("data", "model_predictions", "time_series_data") if key in body)
    submitted = body.pop(data_key)
    encoded = json.dumps(submitted, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    options = dict(body)
    if route == "causal-analysis":
        options["confounders"] = []
    if route == "counterfactual-analysis":
        options["intervention_strategy"] = "minimal"
    inputs = record["inputs"]
    assert inputs["rows_sha256"] == hashlib.sha256(encoded).hexdigest()
    assert inputs["options"] == options and inputs["rows"] == len(submitted)
    assert inputs["groups" if route == "intersectional-analysis" else "attributes"] == (
        [["gender", "region"]] if route == "intersectional-analysis" else ["gender"]
    )
    listed = client.get(f"{ADV}/systems/{system}/analyses").json()
    assert listed[0]["id"] == saved["stored_id"] and listed[0]["inputs"] == inputs


def test_advanced_input_digest_preserves_row_order_and_ignores_key_order_and_options(tmp_database):
    org_id, client = _org(tmp_database)
    system = _system(tmp_database, org_id)
    rows = [{**row, "age": i + 18} for i, row in enumerate(_rows())]

    def inputs(data, **options):
        body = METHOD_BODIES["causal-analysis"](data)
        res = client.post(f"{ADV}/causal-analysis", json={**body, **options, "system_id": system})
        assert res.status_code == 200, res.text
        return client.get(res.json()["stored_url"]).json()["inputs"]

    baseline = inputs(rows)
    reordered = inputs([dict(reversed(row.items())) for row in rows], confounders=["age"])
    assert reordered["options"]["confounders"] == ["age"]
    assert baseline["rows_sha256"] == reordered["rows_sha256"]
    assert baseline["rows_sha256"] != inputs(rows[::-1])["rows_sha256"]


def test_advanced_one_off_analysis_has_no_stored_link_or_record(tmp_database):
    _, client = _org(tmp_database)
    body = METHOD_BODIES["intersectional-analysis"](_rows())
    res = client.post(f"{ADV}/intersectional-analysis", json=body)
    assert res.status_code == 200, res.text
    assert res.json()["stored_id"] is None and res.json()["stored_url"] is None
    with tmp_database.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM governance_bias_analyses")).scalar_one() == 0
