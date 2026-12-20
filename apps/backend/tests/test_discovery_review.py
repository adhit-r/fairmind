"""Discovery review and Shadow AI: merging sightings, the owner's link, the decision, and the
Shadow AI checks. Router and database are real; email is captured, never sent."""

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from api.routes import agent, browser_reports, discovery_review, integrations, laptop_reports, org_scope, shadow_ai, shadow_reading
from database.connection import get_db
from src.application.services import reviewer_notify
from src.application.services.governance_assurance_service import OrgMembership
from tests import pg

ORG = "org-review-test"


@pytest.fixture
def env(monkeypatch):
    engine = pg.fresh_engine()
    factory = sessionmaker(bind=engine)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app = FastAPI()
    for r in (integrations.router, discovery_review.router, shadow_ai.router, shadow_reading.router, laptop_reports.router, agent.router, browser_reports.router):
        app.include_router(r, prefix="/api/v1")
    app.include_router(discovery_review.public_router, prefix="/api/v1/public")
    app.include_router(laptop_reports.public_router, prefix="/api/v1/public")
    app.include_router(browser_reports.public_router, prefix="/api/v1/public")
    app.include_router(agent.public_router, prefix="/api/v1/public")
    app.include_router(agent.notifier_router, prefix="/api/v1/public")
    app.dependency_overrides[get_db] = override_db
    owner = OrgMembership(ORG, "review-test-owner", "owner", ())
    app.dependency_overrides[org_scope.org_member] = lambda: owner
    app.dependency_overrides[org_scope.org_mutator] = lambda: owner

    @app.middleware("http")
    async def org(request, call_next):
        if not request.url.path.startswith("/api/v1/public/"):
            request.state.org_id = ORG
        return await call_next(request)

    sent = []
    monkeypatch.setattr(reviewer_notify, "send_in_background", lambda to, subject, html: sent.append((to, subject, html)))
    return TestClient(app), factory, sent


def _integration(c, kind, **config):
    r = c.post("/api/v1/integrations", json={"kind": kind, "name": kind, "config": config})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _asset(factory, iid, source, ext, name, kind, meta, tier="medium", minutes_ago=0):
    when = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    aid = str(uuid.uuid4())
    with factory() as db:
        db.execute(
            text(
                "INSERT INTO governance_discovered_assets (id, org_id, integration_id, source, external_id, name, kind, metadata_json, "
                "suggested_tier, suggested_stage, status, discovered_at, updated_at) VALUES (:id, :org, :iid, :src, :ext, :name, :kind, :meta, :tier, 'onboard', 'new', :w, :w)"
            ),
            {"id": aid, "org": ORG, "iid": iid, "src": source, "ext": ext, "name": name, "kind": kind, "meta": json.dumps(meta), "tier": tier, "w": when},
        )
        db.commit()
    return aid


def _a(id, source, name, kind="llm_app", ext=None, **meta):
    return {"id": id, "source": source, "externalId": ext or f"{source}:{name}", "name": name, "kind": kind, "metadata": meta, "suggestedTier": "medium", "discoveredAt": id, "updatedAt": id}


# ---------------------------------------------------------------- pure rules


def test_merge_by_name_repo_and_service_and_split():
    assets = [
        _a("1", "github", "reply-drafter", repo="acme/reply-drafter", signals={"mcp_servers": ["zendesk"]}),
        _a("2", "github", "zendesk", kind="mcp_server", ext="acme/reply-drafter#mcp:zendesk", repo="acme/reply-drafter"),
        _a("3", "openai", "prod key", project="reply-drafter", owner="meera@acme.com", vendor="OpenAI"),
        _a("4", "litellm", "reply-drafter", owner="meera@acme.com"),
        _a("5", "okta", "ChatGPT Enterprise", kind="ai_service", service="ChatGPT"),
        _a("6", "proxy_logs", "ChatGPT", kind="ai_service", ext="service:chatgpt"),
        _a("7", "openai", "default", project="Default project"),
    ]
    groups = {tuple(sorted(a["id"] for a in g["members"])): g for g in discovery_review.group_assets(assets, set())}
    assert set(groups) == {("1", "2", "3", "4"), ("5", "6"), ("7",)}
    agent = groups[("1", "2", "3", "4")]
    assert agent["strength"] == "strong" and {c["type"] for c in agent["checks"]} == {"name", "repo", "person"}
    assert discovery_review._kind(agent["members"]) == "agent" and discovery_review._name(agent["members"]) == "reply-drafter"
    assert discovery_review._name(groups[("5", "6")]["members"]) == "ChatGPT"
    assert groups[("7",)]["strength"] == "single"  # "default" is too common to merge on
    split = {tuple(sorted(a["id"] for a in g["members"])) for g in discovery_review.group_assets(assets, {"4"})}
    assert ("1", "2", "3") in split and ("4",) in split


def test_cloud_resources_match_by_resource_id_not_provider_or_display_name():
    assets = [
        _a("1", "azure", "production", ext="/subscriptions/a/deployments/loan", cloud="azure", service="Azure OpenAI"),
        _a("2", "azure", "production", ext="/subscriptions/b/deployments/chat", cloud="azure", service="Azure OpenAI"),
        _a("3", "gcp", "production", ext="projects/a/locations/us/endpoints/1", cloud="gcp", service="Vertex AI endpoint"),
        _a("4", "azure", "different label", ext="/subscriptions/a/deployments/loan", cloud="azure", service="Azure OpenAI"),
        _a("5", "proxy_logs", "Azure OpenAI", kind="ai_service", ext="service:azure_openai"),
    ]
    groups = {frozenset(a["id"] for a in g["members"]): g for g in discovery_review.group_assets(assets, set())}
    assert set(groups) == {frozenset({"1", "4"}), frozenset({"2"}), frozenset({"3"}), frozenset({"5"})}
    assert discovery_review._name(groups[frozenset({"1", "4"})]["members"]) == "production"
    assert groups[frozenset({"1", "4"})]["checks"][0]["type"] == "resource"


def test_tier_follows_reach_once_the_owner_answers():
    members = [_a("1", "openai", "drafter", vendor="OpenAI"), _a("2", "github", "zendesk", kind="mcp_server", ext="x#mcp:zendesk")]
    before = discovery_review.reach(members, {})
    assert {f["key"]: f["value"] for f in before}["leaves_india"] == "unknown"
    assert discovery_review.tier_from(before, "high")[0] == "high"  # sources' suggestion holds until answers
    answered = {"personal_data": False, "acts_without_person": False, "moves_money": False, "decides_about_people": False}
    assert discovery_review.tier_from(discovery_review.reach(members, answered), "high")[0] == "medium"  # tools
    risky = {**answered, "personal_data": True}
    tier, reasons = discovery_review.tier_from(discovery_review.reach(members, risky), "low")
    assert tier == "medium" and "it uses personal data" in reasons
    members[0]["metadata"]["region"] = "us-east-1"
    tier, reasons = discovery_review.tier_from(discovery_review.reach(members, risky), "low")
    assert tier == "high" and "it sends personal data out of India" in reasons
    india = [_a("1", "aws", "claims", region="ap-south-1")]
    assert {f["key"]: f["value"] for f in discovery_review.reach(india, {})}["leaves_india"] == "no"


# ---------------------------------------------------------------- routes


def test_merge_owner_link_and_decision(env):
    c, factory, sent = env
    gh = _integration(c, "github", owner="acme")
    oa = _integration(c, "openai")
    repo = _asset(factory, gh, "github", "acme/reply-drafter", "reply-drafter", "llm_app", {"repo": "acme/reply-drafter", "description": "Drafts replies", "signals": {"mcp_servers": ["zendesk", "jira"]}}, minutes_ago=30)
    _asset(factory, gh, "github", "acme/reply-drafter#mcp:zendesk", "zendesk", "mcp_server", {"repo": "acme/reply-drafter"}, minutes_ago=20)
    key = _asset(factory, oa, "openai", "openai:k1", "prod", "llm_app", {"project": "reply-drafter", "owner": "meera@acme.com", "vendor": "OpenAI", "region": "us-east-1"}, tier="high", minutes_ago=10)

    listed = c.get("/api/v1/discovery/candidates").json()
    assert len(listed) == 1 and listed[0]["id"] == repo and listed[0]["sightings"] == 3 and listed[0]["kind"] == "agent"
    assert listed[0]["owners"][0]["email"] == "meera@acme.com"

    assert c.post(f"/api/v1/discovery/candidates/{repo}/ask", json={"email": "not-an-email"}).status_code == 422
    asked = c.post(f"/api/v1/discovery/candidates/{key}/ask", json={"email": "Meera@acme.com"}).json()  # any member id finds it
    token = asked["link"].rsplit("/", 1)[1]
    assert sent and sent[0][0] == ["meera@acme.com"] and token in sent[0][2]
    with factory() as db:
        stored = db.execute(text("SELECT token_hash FROM governance_owner_checks")).scalar()
    assert stored != token and len(stored) == 64  # only the hash is kept

    view = c.get(f"/api/v1/public/owner-check/{token}").json()
    assert view["name"] == "reply-drafter" and view["tools"] == ["jira", "zendesk"] and view["prefill"]["purpose"] == "Drafts replies"
    assert view["reasons"] == ["Owns the OpenAI key prod"]
    assert c.get("/api/v1/public/owner-check/wrong-token").status_code == 404
    answers = {"own": "yes", "purpose": "Drafts replies", "personal_data": True, "acts_without_person": False, "moves_money": False, "decides_about_people": False, "tools_allowed": ["zendesk", "made-up"]}
    assert c.post(f"/api/v1/public/owner-check/{token}", json=answers).status_code == 200

    detail = c.get(f"/api/v1/discovery/candidates/{repo}").json()
    assert detail["answers"]["tools_allowed"] == ["zendesk"]  # unknown tools dropped
    assert detail["mismatches"] == ["jira is in its MCP config, but the owner says it should not use it."]
    assert detail["suggestedTier"] == "high" and "DPDP Act: transfer outside India" in detail["frameworks"]

    assert c.post(f"/api/v1/discovery/candidates/{repo}/decide", json={"decision": "conditions"}).status_code == 422
    out = c.post(f"/api/v1/discovery/candidates/{repo}/decide", json={"decision": "conditions", "conditions": ["Remove jira"], "review_days": 30}).json()
    with factory() as db:
        statuses = db.execute(text("SELECT status, system_id FROM governance_discovered_assets")).fetchall()
        system = db.execute(text("SELECT name, owner, risk_tier, metadata_json FROM governance_ai_systems WHERE id = :id"), {"id": out["systemId"]}).fetchone()
        decision = db.execute(text("SELECT decision, conditions_json, decided_by FROM governance_discovery_decisions")).fetchone()
    assert {s for s, _ in statuses} == {"promoted"} and {sid for _, sid in statuses} == {out["systemId"]}
    assert system[0] == "reply-drafter" and system[1] == "meera@acme.com" and system[2] == "high"
    assert json.loads(system[3])["conditions"] == ["Remove jira"] and len(json.loads(system[3])["merged_sightings"]) == 3
    assert decision[0] == "conditions" and json.loads(decision[1]) == ["Remove jira"] and decision[2] == "review-test-owner"
    assert c.get("/api/v1/discovery/candidates").json() == []
    assert c.get(f"/api/v1/public/owner-check/{token}").json() == {"closed": True}
    assert c.post(f"/api/v1/public/owner-check/{token}", json=answers).status_code == 409


def test_reviewer_links_a_separate_cloud_resource_to_an_existing_system(env):
    c, factory, _ = env
    source = _integration(c, "azure")
    loan = _asset(factory, source, "azure", "/subscriptions/a/deployments/loan", "loan", "llm_app",
                  {"cloud": "azure", "service": "Azure OpenAI"}, minutes_ago=2)
    chat = _asset(factory, source, "azure", "/subscriptions/a/deployments/chat", "chat", "llm_app",
                  {"cloud": "azure", "service": "Azure OpenAI"}, minutes_ago=1)
    assert {x["id"] for x in c.get("/api/v1/discovery/candidates").json()} == {loan, chat}
    system_id = c.post(f"/api/v1/discovery/candidates/{loan}/decide", json={"decision": "approve"}).json()["systemId"]
    assert c.post(f"/api/v1/discovery/candidates/{chat}/link", json={"system_id": "another-org-system"}).status_code == 404
    linked = c.post(f"/api/v1/discovery/candidates/{chat}/link", json={"system_id": system_id})
    assert linked.status_code == 200 and linked.json() == {"decision": "link", "systemId": system_id}
    assert c.get("/api/v1/discovery/candidates").json() == []
    with factory() as db:
        system = db.execute(text("SELECT metadata_json FROM governance_ai_systems WHERE id = :id"), {"id": system_id}).scalar()
        assets = db.execute(text("SELECT status, system_id FROM governance_discovered_assets")).fetchall()
        decisions = db.execute(text("SELECT decision, system_id FROM governance_discovery_decisions ORDER BY decided_at")).fetchall()
    assert {a["assetId"] for a in json.loads(system)["merged_sightings"]} == {loan, chat}
    assert {tuple(a) for a in assets} == {("promoted", system_id)}
    assert {tuple(d) for d in decisions} == {("approve", system_id), ("link", system_id)}


def test_simultaneous_links_preserve_both_sightings(env):
    c, factory, _ = env
    source = _integration(c, "azure")
    original, chat, search = [
        _asset(factory, source, "azure", f"/subscriptions/a/deployments/{name}", name, "llm_app", {"cloud": "azure"})
        for name in ("original", "chat", "search")
    ]
    approved = c.post(f"/api/v1/discovery/candidates/{original}/decide", json={"decision": "approve"})
    assert approved.status_code == 200, approved.text
    system_id = approved.json()["systemId"]

    def link(asset_id):
        return c.post(f"/api/v1/discovery/candidates/{asset_id}/link", json={"system_id": system_id})

    with ThreadPoolExecutor(max_workers=2) as pool:
        with factory() as blocker, factory() as observer:
            blocker.execute(text("SELECT id FROM governance_ai_systems WHERE id = :id FOR UPDATE"), {"id": system_id})
            requests = [pool.submit(link, asset_id) for asset_id in (chat, search)]
            # Both requests must be waiting on the same row before either can update it.
            deadline = time.monotonic() + 10
            while True:
                waiting = observer.execute(text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock' AND query LIKE '%governance_ai_systems%'"
                )).scalar_one()
                observer.rollback()
                if waiting == 2:
                    break
                assert time.monotonic() < deadline, "Both link requests did not reach the locked system"
                time.sleep(0.02)

        for request in requests:
            response = request.result(timeout=10)
            assert response.status_code == 200, response.text
            assert response.json() == {"decision": "link", "systemId": system_id}

    with factory() as db:
        metadata = json.loads(db.execute(text("SELECT metadata_json FROM governance_ai_systems WHERE id = :id"), {"id": system_id}).scalar_one())
        assets = db.execute(text("SELECT id, status, system_id FROM governance_discovered_assets")).fetchall()
        decisions = db.execute(text("SELECT anchor_asset_id, system_id FROM governance_discovery_decisions WHERE decision = 'link'")).fetchall()

    assert sorted(a["assetId"] for a in metadata["merged_sightings"]) == sorted([original, chat, search])
    assert {tuple(a) for a in assets} == {(asset_id, "promoted", system_id) for asset_id in (original, chat, search)}
    assert sorted(tuple(d) for d in decisions) == sorted([(chat, system_id), (search, system_id)])


def test_expired_link_and_split(env):
    c, factory, _ = env
    gh = _integration(c, "github", owner="acme")
    a = _asset(factory, gh, "github", "acme/x", "scorer", "ml_model", {"repo": "acme/x"})
    b = _asset(factory, gh, "github", "acme/x#mcp:pg", "pg", "mcp_server", {"repo": "acme/x"})
    token = c.post(f"/api/v1/discovery/candidates/{a}/ask", json={"email": "o@acme.com"}).json()["link"].rsplit("/", 1)[1]
    with factory() as db:
        db.execute(text("UPDATE governance_owner_checks SET expires_at = :e"), {"e": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()})
        db.commit()
    assert c.get(f"/api/v1/public/owner-check/{token}").status_code == 410
    assert len(c.get("/api/v1/discovery/candidates").json()) == 1
    assert c.post(f"/api/v1/discovery/assets/{b}/split").status_code == 200
    assert len(c.get("/api/v1/discovery/candidates").json()) == 2
    assert c.post(f"/api/v1/discovery/candidates/{b}/ignore").json()["sightings"] == 1


# ---------------------------------------------------------------- Shadow AI


def _facts(factory, iid, source, people, left):
    with factory() as db:
        db.execute(
            text("INSERT INTO governance_source_facts (integration_id, org_id, source, facts_json, read_at) VALUES (:i, :o, :s, :f, :n)"),
            {"i": iid, "o": ORG, "s": source, "f": json.dumps({"people": people, "left_statuses": left}), "n": datetime.now(timezone.utc).isoformat()},
        )
        db.commit()


def test_shadow_dates_follow_source_observations_and_ignore_reads(env):
    c, factory, _ = env
    shadow = "/api/v1/shadow-ai"
    logs = _integration(c, "proxy_logs")
    assert c.get(shadow).json()["coverage"]["observedKinds"] == []
    aid = _asset(factory, logs, "proxy_logs", "service:deepseek", "DeepSeek", "ai_service", {"hosts": ["deepseek.com"], "requests": 3}, minutes_ago=200)
    _raw_facts(factory, logs, "proxy_logs", {"unknown_hosts": [{"host": "api.fal.ai", "requests": 2, "users": []}]})
    assert c.put(f"{shadow}/tools/deepseek", json={"status": "not_allowed"}).status_code == 200

    def read_dates():
        response = c.get(shadow).json()
        assert response["coverage"]["observedKinds"] == ["proxy_logs"]
        finding = response["findings"][0]
        unknown = c.get(f"{shadow}/unknown-apps").json()["open"][0]
        return finding["firstSeen"], finding["lastSeen"], unknown["firstSeen"], unknown["lastSeen"]

    with factory() as db:
        seen = db.execute(text("SELECT updated_at FROM governance_discovered_assets WHERE id=:id"), {"id": aid}).scalar()
        read = db.execute(text("SELECT read_at FROM governance_source_facts WHERE integration_id=:id"), {"id": logs}).scalar()
    assert read_dates() == (seen, seen, read, read)
    # Another discovery in the same source must not refresh a different finding.
    _asset(factory, logs, "proxy_logs", "service:chatgpt", "ChatGPT", "ai_service", {"hosts": ["chatgpt.com"]})
    assert read_dates() == (seen, seen, read, read)
    refreshed = datetime.now(timezone.utc).isoformat()
    with factory() as db:
        db.execute(text("UPDATE governance_discovered_assets SET updated_at=:at WHERE id=:id"), {"id": aid, "at": refreshed})
        db.execute(text("UPDATE governance_source_facts SET read_at=:at WHERE integration_id=:id"), {"id": logs, "at": refreshed})
        db.commit()
    assert read_dates() == (seen, refreshed, read, refreshed)
    assert read_dates() == (seen, refreshed, read, refreshed)


@pytest.fixture
def coverage_clock(monkeypatch):
    class Clock(datetime):
        instant = datetime.now(timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz)

    for module in (shadow_ai, integrations, laptop_reports, browser_reports, agent):
        monkeypatch.setattr(module, "datetime", Clock)
    return Clock


def test_shadow_scheduled_coverage_keeps_findings_through_failure_and_recovery(env, coverage_clock, monkeypatch):
    c, factory, _ = env
    shadow = "/api/v1/shadow-ai"
    iid = _integration(c, "litellm", schedule_minutes=60, base_url="https://private.example.com")
    sync = f"/api/v1/integrations/{iid}/sync"
    failing = False

    async def read(config, token):
        if failing:
            raise HTTPException(502, "private vendor details")
        return []

    monkeypatch.setitem(integrations._CONNECTORS, "litellm", read)

    def check(status):
        body = c.get(shadow).json()
        coverage = body["coverage"]
        [source] = coverage["sources"]
        assert source["status"] == status and source["id"] == iid
        assert coverage["current"]["gateway"] is (status == "current")
        assert "private" not in json.dumps(coverage)
        return source, body["findings"]

    assert check("never")[0]["lastSyncedAt"] is None
    first = coverage_clock.instant
    assert c.post(sync).json()["found"] == 0
    source, _ = check("current")
    assert source["lastObservedAt"] is None
    assert source["nextSyncAt"] == (first + timedelta(hours=1)).isoformat()
    _asset(factory, iid, "litellm", "service:deepseek", "DeepSeek", "ai_service", {}, minutes_ago=200)
    assert c.put(f"{shadow}/tools/deepseek", json={"status": "not_allowed"}).status_code == 200
    coverage_clock.instant += timedelta(minutes=75)
    source, [finding] = check("current")
    seen = source["lastObservedAt"]
    assert finding["key"] == "not_allowed:deepseek" and finding["lastSeen"] == seen < first.isoformat()
    coverage_clock.instant += timedelta(seconds=1)
    check("stale")
    failing = True
    assert c.post(sync).status_code == 502
    source, [finding] = check("failed")
    assert source["lastSyncedAt"] == first.isoformat()
    assert source["lastAttemptAt"] == coverage_clock.instant.isoformat()
    assert finding["lastSeen"] == seen
    failing = False
    coverage_clock.instant += timedelta(minutes=1)
    assert c.post(sync).status_code == 200
    source, [finding] = check("current")
    assert source["lastSyncedAt"] == coverage_clock.instant.isoformat()
    assert source["lastObservedAt"] == finding["lastSeen"] == seen


def test_shadow_coverage_filters_directory_facts_per_connection_and_org(env, coverage_clock, monkeypatch):
    c, factory, _ = env
    scheduled = _integration(c, "okta", domain="scheduled.example.com", schedule_minutes=60)
    manual = _integration(c, "okta", domain="manual.example.com")
    foreign = _integration(c, "github")
    with factory() as db:
        db.execute(text("UPDATE governance_integrations SET org_id='other' WHERE id=:id"), {"id": foreign})
        db.commit()

    async def no_apps(config, token):
        return []

    async def people(config, token):
        if config["domain"] == "scheduled.example.com" and unavailable:
            raise TimeoutError()
        return {"people": {"user@" + config["domain"]: {"team": "Ops"}}}

    monkeypatch.setitem(integrations._CONNECTORS, "okta", no_apps)
    monkeypatch.setitem(integrations._FACTS, "okta", people)
    unavailable = False
    sync = f"/api/v1/integrations/{scheduled}/sync"
    assert c.post(sync).status_code == 200
    coverage_clock.instant += timedelta(hours=2)
    unavailable = True  # The apps read succeeds, but the previous directory is retained.
    assert c.post(sync).status_code == 200
    assert c.post(f"/api/v1/integrations/{manual}/sync").status_code == 200
    coverage = c.get("/api/v1/shadow-ai").json()["coverage"]
    assert {s["id"]: s["status"] for s in coverage["sources"]} == {scheduled: "current", manual: "snapshot"}
    assert coverage["sourceKinds"] == coverage["current"]["observedKinds"] == ["okta"]
    assert coverage["people"] == 2 and coverage["current"]["people"] == 0
    assert next(s for s in coverage["sources"] if s["id"] == scheduled)["factsStale"] is True
    unavailable = False
    assert c.post(sync).status_code == 200
    recovered = c.get("/api/v1/shadow-ai").json()["coverage"]
    assert recovered["current"]["people"] == 1
    assert next(s for s in recovered["sources"] if s["id"] == scheduled)["lastObservedAt"] == coverage_clock.instant.isoformat()
    # A partial failure inside the grace period must not reuse the last directory.
    coverage_clock.instant += timedelta(minutes=1)
    unavailable = True
    assert c.post(sync).status_code == 200
    partial = c.get("/api/v1/shadow-ai").json()["coverage"]
    assert partial["current"]["okta"] and not partial["current"]["people"]
    assert next(s for s in partial["sources"] if s["id"] == scheduled)["directoryFailed"]


def test_shadow_newest_directory_wins_over_an_older_sibling_inserted_last(env):
    c, factory, _ = env
    first = _integration(c, "okta")
    other = _integration(c, "okta")
    seats = _integration(c, "cursor")
    email = "leaver@example.com"
    _facts(factory, first, "okta", {email: {"status": "deleted"}}, ["deleted"])
    _facts(factory, other, "okta", {email: {"status": "active"}}, ["deleted"])
    _raw_facts(factory, seats, "cursor", {"seats": {"cursor": {email: {}}}, "complete": {"cursor": True}})
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.execute(text("UPDATE governance_source_facts SET read_at = :at WHERE integration_id = :id"),
                   {"id": other, "at": (now - timedelta(days=2)).isoformat()})
        db.commit()
    result = c.get("/api/v1/shadow-ai").json()
    assert any(f["type"] == "leaver_seat" and f["person"] == email for f in result["findings"])


def test_shadow_coverage_separates_report_contacts_from_observations(env, coverage_clock):
    c, _, _ = env
    shadow = "/api/v1/shadow-ai"

    def reports():
        coverage = c.get(shadow).json()["coverage"]
        assert coverage["current"]["observedKinds"] == []
        assert all(s["lastSyncedAt"] is None and s["nextSyncAt"] is None for s in coverage["sources"])
        return {s["kind"]: s for s in coverage["sources"]}

    assert c.put(f"{shadow}/laptop-script", json={"domains": "example.com"}).status_code == 200
    script = c.post(f"{shadow}/laptop-script/token").json()["token"]
    browser = c.post(f"{shadow}/browser-extension/token").json()["token"]
    assert reports()["browser_extension"]["status"] == "never"
    report = {"serial": "LT1", "apps": [{"name": "Cursor", "bundle_id": "com.todesktop.230313mzl4w4u92"}]}
    assert c.post("/api/v1/public/laptop-report", json=report, headers={"Authorization": f"Bearer {script}"}).status_code == 200
    uploaded = coverage_clock.instant.isoformat()
    coverage_clock.instant += timedelta(days=1)
    visit = {"token": browser, "person": "a@example.com", "browser": "chrome", "sites": [{"site": "chatgpt", "class": "unknown"}]}
    assert c.post("/api/v1/public/browser-report", json=visit).status_code == 200
    assert c.put(f"{shadow}/agent").status_code == 200
    secret = c.post(f"{shadow}/agent/secret").json()["secret"]
    node = c.post("/api/v1/public/osquery/enroll", json={"enroll_secret": secret}).json()["node_key"]
    sources = reports()
    assert {s["status"] for s in sources.values()} == {"report"}
    assert sources["laptop_script"]["lastObservedAt"] == uploaded
    visited = coverage_clock.instant.isoformat()
    assert sources["browser_extension"]["lastObservedAt"] == visited
    coverage_clock.instant += timedelta(days=4)
    assert reports()["osquery_agent"]["status"] == "stale"
    assert c.post("/api/v1/public/osquery/config", json={"node_key": node}).json()["node_invalid"] is False
    heartbeat = reports()["osquery_agent"]
    assert heartbeat["status"] == "report" and heartbeat["lastContactAt"] == coverage_clock.instant.isoformat()
    assert heartbeat["lastObservedAt"] is None
    launch = {"name": "fm_mcp_started", "columns": {"server": "tickets"}}
    assert c.post("/api/v1/public/osquery/log", json={"node_key": node, "data": [launch]}).json()["node_invalid"] is False
    started = coverage_clock.instant.isoformat()
    assert reports()["osquery_agent"]["lastObservedAt"] == started

    # Expiry removes evidence from checks while the stored reports still date the last sighting.
    coverage_clock.instant += timedelta(days=31)
    sources = reports()
    assert sources["laptop_script"]["status"] == sources["browser_extension"]["status"] == "stale"
    assert sources["laptop_script"]["lastContactAt"] == uploaded
    assert sources["laptop_script"]["lastObservedAt"] == uploaded
    assert sources["browser_extension"]["lastObservedAt"] == visited
    assert sources["osquery_agent"]["lastObservedAt"] == started
    coverage = c.get(shadow).json()["coverage"]
    assert coverage["laptops"] == coverage["browsers"] == 0

    # Neither an empty second laptop nor a browser update for an unknown site is a new observation.
    assert c.post("/api/v1/public/laptop-report", json={"serial": "LT2"}, headers={"Authorization": f"Bearer {script}"}).status_code == 200
    update = {**visit, "sites": [{"site": "unsupported", "class": "unknown"}]}
    assert c.post("/api/v1/public/browser-report", json=update).status_code == 200
    assert c.post("/api/v1/public/osquery/config", json={"node_key": node}).json()["node_invalid"] is False
    sources = reports()
    assert {s["lastContactAt"] for s in sources.values()} == {coverage_clock.instant.isoformat()}
    assert sources["laptop_script"]["lastObservedAt"] == uploaded
    assert sources["browser_extension"]["lastObservedAt"] == visited
    assert sources["osquery_agent"]["lastObservedAt"] == started


def test_shadow_coverage_excludes_disabled_steps_and_empty_registry(env, coverage_clock):
    c, factory, _ = env
    entra = _integration(c, "entra", disabled_steps=["apps"], schedule_minutes=60)
    _integration(c, "github", disabled_steps=["mcp"], schedule_minutes=60)
    _integration(c, "mcp_registry", schedule_minutes=60)
    _facts(factory, entra, "entra", {"user@example.com": {"team": "Ops"}}, [])
    with factory() as db:
        db.execute(text("UPDATE governance_integrations SET last_synced_at=:now"), {"now": coverage_clock.instant.isoformat()})
        db.commit()
    inputs = c.get("/api/v1/shadow-ai").json()["coverage"]["current"]
    assert inputs["people"] == 1 and not inputs["entra"] and not inputs["mcpRegistry"]
    assert "github" not in inputs["observedKinds"]
    assert c.patch(f"/api/v1/integrations/{entra}", json={"disabled_steps": ["people"]}).status_code == 200
    assert c.get("/api/v1/shadow-ai").json()["coverage"]["current"]["people"] == 0


@pytest.mark.parametrize("kind,step", [("entra", "apps"), ("okta", "sso"), ("github", "mcp")])
def test_shadow_enabled_step_needs_a_real_read(env, monkeypatch, coverage_clock, kind, step):
    c, _, _ = env
    iid = _integration(c, kind, disabled_steps=[step], schedule_minutes=60)
    source = f"/api/v1/integrations/{iid}"

    async def empty(config, token):
        return []

    async def directory(config, token):
        return {"people": {}}

    monkeypatch.setitem(integrations._CONNECTORS, kind, empty)
    if kind != "github":
        monkeypatch.setitem(integrations._FACTS, kind, directory)
    assert c.post(source + "/sync").status_code == 200
    assert c.patch(source, json={"disabled_steps": []}).status_code == 200
    waiting = c.get("/api/v1/shadow-ai").json()["coverage"]
    assert kind not in waiting["current"]["observedKinds"]
    assert waiting["sources"][0]["pendingStep"] == step
    coverage_clock.instant += timedelta(minutes=1)
    assert c.post(source + "/sync").status_code == 200
    current = c.get("/api/v1/shadow-ai").json()["coverage"]
    assert kind in current["current"]["observedKinds"]
    assert "pendingStep" not in current["sources"][0]
    assert current["sources"][0]["lastObservedAt"] is None


def test_shadow_mcp_uses_the_latest_registry_and_keeps_the_github_observation(env, monkeypatch, coverage_clock):
    from api.routes.discovery_sources import asset

    c, factory, _ = env
    reg = _integration(c, "mcp_registry", schedule_minutes=60)
    gh = _integration(c, "github")
    _asset(factory, gh, "github", "repo:db", "db", "mcp_server", {"repo": "sample"})
    names = ["db", "other"]

    async def registry(config, token):
        return [asset(f"mcp:{name}", name, "mcp_server", {"server_name": name}) for name in names]

    monkeypatch.setitem(integrations._CONNECTORS, "mcp_registry", registry)

    def refresh():
        coverage_clock.instant += timedelta(minutes=1)
        assert c.post(f"/api/v1/integrations/{reg}/sync").status_code == 200
        result = c.get("/api/v1/shadow-ai").json()
        source = next(s for s in result["coverage"]["sources"] if s["id"] == reg)
        assert source["lastObservedAt"] == coverage_clock.instant.isoformat()
        assert result["coverage"]["current"]["mcpRegistry"]
        return result["findings"]

    assert refresh() == []
    names.remove("db")
    [finding] = refresh()
    assert finding["key"] == "mcp:repo:db"
    assert refresh()[0]["lastSeen"] == finding["lastSeen"]
    names.append("db")
    assert refresh() == []


def test_shadow_asset_review_and_an_unrelated_sync_never_advance_a_sighting(env, coverage_clock):
    c, _, _ = env
    iid = _integration(c, "proxy_logs")
    assert c.put("/api/v1/shadow-ai/tools/deepseek", json={"status": "not_allowed"}).status_code == 200

    def upload(host):
        coverage_clock.instant += timedelta(hours=1)
        response = c.post(f"/api/v1/integrations/{iid}/upload", json={"text": f"user,url\nuser,https://{host}/\n"})
        assert response.status_code == 200
        return response.json()["at"]

    def finding():
        return c.get("/api/v1/shadow-ai").json()["findings"][0]

    first = upload("deepseek.com")
    assert finding()["firstSeen"] == first
    second = upload("deepseek.com")
    assert finding()["lastSeen"] == second
    asset = c.get("/api/v1/integrations/discovered").json()[0]
    coverage_clock.instant += timedelta(minutes=10)
    assert c.post(f"/api/v1/integrations/discovered/{asset['id']}/ignore").status_code == 200
    assert finding()["lastSeen"] == second
    upload("chatgpt.com")
    assert finding()["lastSeen"] == second
    third = upload("deepseek.com")
    assert finding()["lastSeen"] == third
    assert finding()["firstSeen"] == first


def test_shadow_ai_checks(env, monkeypatch):
    c, factory, sent = env
    okta = _integration(c, "okta", domain="acme.okta.com")
    logs = _integration(c, "proxy_logs")
    oa = _integration(c, "openai")
    gw = _integration(c, "litellm", base_url="https://gw.example.com")
    _asset(factory, okta, "okta", "okta:1", "ChatGPT Enterprise", "ai_service", {"service": "ChatGPT", "sso_users": ["alice@acme.com"], "distinct_users_30_days": 1})
    _asset(factory, logs, "proxy_logs", "service:chatgpt", "ChatGPT", "ai_service", {"hosts": ["chatgpt.com"], "users": ["10.0.0.9", "alice", "bob"], "requests_by_user": {"alice": 4, "bob": 7, "10.0.0.9": 2}})
    _asset(factory, logs, "proxy_logs", "service:openai_api", "OpenAI API", "llm_app", {"hosts": ["api.openai.com"], "users": ["billing-svc"], "requests": 90})
    _asset(factory, logs, "proxy_logs", "service:deepseek", "DeepSeek", "ai_service", {"hosts": ["deepseek.com"], "users": ["bob"], "requests": 3})
    left_at = datetime.now(timezone.utc) - timedelta(days=10)
    _asset(factory, oa, "openai", "openai:k9", "etl-summaries", "llm_app", {"owner": "carol@acme.com", "last_used_at": int(time.time()) - 86400})
    _asset(factory, gw, "litellm", "litellm:t1", "support", "llm_app", {"owner": ""})
    _facts(
        factory, okta, "okta",
        {"alice@acme.com": {"team": "Engineering", "status": "active"}, "bob@acme.com": {"team": "Finance", "status": "active"}, "carol@acme.com": {"team": "Data", "status": "deprovisioned", "status_changed": left_at.isoformat()}},
        ["deprovisioned", "suspended"],
    )
    assert c.put("/api/v1/shadow-ai/tools/chatgpt", json={"status": "limited"}).status_code == 422
    assert c.put("/api/v1/shadow-ai/tools/nope", json={"status": "approved"}).status_code == 404
    assert c.put("/api/v1/shadow-ai/tools/chatgpt", json={"status": "approved", "sso_required": True}).status_code == 200
    assert c.put("/api/v1/shadow-ai/tools/deepseek", json={"status": "not_allowed", "sso_required": True}).json()["stance"]["sso_required"] is False

    body = c.get("/api/v1/shadow-ai").json()
    by_type = {}
    for f in body["findings"]:
        by_type.setdefault(f["type"], []).append(f)
    assert [f["subject"] for f in by_type["personal_account"]] == ["bob"]  # alice signs in through Okta; an IP is not a person
    bob = by_type["personal_account"][0]
    assert bob["person"] == "bob@acme.com" and bob["team"] == "Finance" and bob["confidence"] == "likely"
    leaver = by_type["leaver_key"][0]
    assert leaver["severity"] == "critical" and leaver["confidence"] == "confirmed" and body["findings"][0]["type"] == "leaver_key"
    assert by_type["gateway_bypass"][0]["service"] == "openai_api"
    assert by_type["not_allowed"][0]["service"] == "deepseek"
    cols = {t["key"]: t for t in body["map"]["tools"]}
    assert cols["chatgpt"]["status"] == "approved" and cols["deepseek"]["status"] == "not_allowed"
    assert body["map"]["cells"]["Engineering"]["chatgpt"]["company"] == 1 and body["map"]["cells"]["Finance"]["chatgpt"]["personal"] == 1
    assert body["map"]["cells"]["Finance"]["deepseek"]["unapproved"] == 1
    assert body["coverage"]["people"] == 3 and body["coverage"]["gateway"] is True

    key = bob["key"]
    assert c.post("/api/v1/shadow-ai/findings/expected", json={"key": key}).status_code == 422
    assert c.post("/api/v1/shadow-ai/findings/expected", json={"key": key, "reason": "Contractor on own laptop"}).status_code == 200
    again = {f["key"]: f for f in c.get("/api/v1/shadow-ai").json()["findings"]}
    assert again[key]["status"] == "expected" and again[key]["reason"] == "Contractor on own laptop"
    assert c.post("/api/v1/shadow-ai/findings/reopen", json={"key": key}).status_code == 200

    from config.settings import settings

    monkeypatch.setattr(settings, "resend_api_key", None, raising=False)
    assert c.post("/api/v1/shadow-ai/findings/nudge", json={"key": key, "message": "Hi"}).status_code == 503
    monkeypatch.setattr(settings, "resend_api_key", "test-key", raising=False)
    assert c.post("/api/v1/shadow-ai/findings/nudge", json={"key": by_type["gateway_bypass"][0]["key"], "message": "Hi"}).status_code == 400
    out = c.post("/api/v1/shadow-ai/findings/nudge", json={"key": key, "message": "Hi Bob\n<b>Use the company account</b>"}).json()
    assert out["sentTo"] == "bob@acme.com" and sent[-1][0] == ["bob@acme.com"] and "&lt;b&gt;" in sent[-1][2]

    # A finding that stops being true moves to resolved.
    with factory() as db:
        db.execute(text("DELETE FROM governance_discovered_assets WHERE external_id = 'service:deepseek'"))
        db.commit()
    resolved = c.get("/api/v1/shadow-ai").json()["resolved"]
    assert [r["key"] for r in resolved] == ["not_allowed:deepseek"]


def test_people_step_kept_and_deleted_when_turned_off(env, monkeypatch):
    c, factory, _ = env

    async def no_apps(config, token):
        return []

    async def people(config, token):
        return {"people": {"a@acme.com": {"team": "Ops", "status": "active"}}, "left_statuses": ["deprovisioned"]}

    monkeypatch.setitem(integrations._CONNECTORS, "okta", no_apps)
    monkeypatch.setitem(integrations._FACTS, "okta", people)
    iid = _integration(c, "okta", domain="acme.okta.com")
    assert c.post(f"/api/v1/integrations/{iid}/sync").status_code == 200
    steps = {s["key"]: s for s in c.get("/api/v1/integrations").json()[0]["recentRuns"][0]["steps"]}
    assert steps["people"]["found"] == 1
    with factory() as db:
        assert db.execute(text("SELECT count(*) FROM governance_source_facts")).scalar() == 1
    assert c.patch(f"/api/v1/integrations/{iid}", json={"disabled_steps": ["people"]}).status_code == 200
    c.post(f"/api/v1/integrations/{iid}/sync")
    with factory() as db:
        assert db.execute(text("SELECT count(*) FROM governance_source_facts")).scalar() == 0


def _raw_facts(factory, iid, source, facts):
    with factory() as db:
        db.execute(
            text("INSERT INTO governance_source_facts (integration_id, org_id, source, facts_json, read_at) VALUES (:i, :o, :s, :f, :n)"),
            {"i": iid, "o": ORG, "s": source, "f": json.dumps(facts), "n": datetime.now(timezone.utc).isoformat()},
        )
        db.commit()


def test_laptops_merge_on_serial_not_name():
    from api.routes.shadow_ai import merge_laptops

    raw = [
        {"source": "jamf", "serial": "c02x ", "name": "Arjuns-MacBook-Pro", "user": "arjun@acme.com", "apps": [{"service": "cursor", "version": "0.44"}]},
        {"source": "intune", "serial": "C02X", "device_id": "AAD-1", "name": "LT-ENG-0231", "user": "arjun@acme.com", "apps": [{"service": "cursor", "version": "0.45"}]},
        {"source": "defender", "device_id": "aad-1", "name": "lt-eng-0231", "apps": []},
        {"source": "jamf", "name": "Reception", "apps": []},
        {"source": "intune", "name": "Reception", "apps": []},
    ]
    laptops = merge_laptops(raw)
    arjun = next(lt for lt in laptops if lt["serial"] == "C02X")
    assert len(laptops) == 3 and arjun["sources"] == ["defender", "intune", "jamf"] and arjun["names"] == ["Arjuns-MacBook-Pro", "LT-ENG-0231", "lt-eng-0231"]
    assert arjun["apps"]["cursor"] == {"versions": ["0.44", "0.45"], "sources": ["intune", "jamf"], "kinds": ["installed"]}
    assert arjun["id"] == "d:aad-1" and "s:C02X" in arjun["keys"]


def test_shadow_ai_seats_and_laptops(env):
    c, factory, sent = env
    okta = _integration(c, "okta", domain="acme.okta.com")
    logs = _integration(c, "proxy_logs")
    cur = _integration(c, "cursor")
    jamf = _integration(c, "jamf", url="https://acme.jamfcloud.com", client_id="c")
    _asset(factory, logs, "proxy_logs", "service:cursor", "Cursor", "ai_assisted_dev", {"hosts": ["cursor.sh"], "users": ["arjun", "priya"], "requests_by_user": {"arjun": 214, "priya": 30}})
    _facts(factory, okta, "okta", {
        "arjun@acme.com": {"team": "Engineering", "status": "active"}, "priya@acme.com": {"team": "Engineering", "status": "active"},
        "dev@acme.com": {"team": "Engineering", "status": "active"}, "carol@acme.com": {"team": "Data", "status": "deprovisioned", "status_changed": "2026-11-01T00:00:00+00:00"},
    }, ["deprovisioned"])
    _raw_facts(factory, cur, "cursor", {"seats": {"cursor": {"priya@acme.com": {"last_active": None}, "carol@acme.com": {"last_active": "2026-11-12T00:00:00+00:00"}}}, "complete": {"cursor": True}})
    _raw_facts(factory, jamf, "jamf", {"devices": [
        {"serial": "C02X", "name": "LT-ENG-0231", "user": "arjun@acme.com", "apps": [{"service": "cursor", "version": "0.45"}]},
        {"serial": "C09Z", "name": "LT-ENG-0400", "user": "dev@acme.com", "apps": [{"service": "cursor"}, {"service": "deepseek"}]},
    ]})
    assert c.put("/api/v1/shadow-ai/tools/cursor", json={"status": "approved"}).status_code == 200
    assert c.put("/api/v1/shadow-ai/tools/deepseek", json={"status": "not_allowed"}).status_code == 200

    body = c.get("/api/v1/shadow-ai").json()
    by_key = {f["key"]: f for f in body["findings"]}
    arjun = by_key["personal:cursor:arjun@acme.com"]
    assert arjun["confidence"] == "confirmed" and arjun["confirm"] is None  # traffic, and no seat
    assert [e["title"] for e in arjun["evidence"]] == ["Proxy logs", "Cursor Business", "Laptops"]
    assert by_key["personal:cursor:dev@acme.com"]["confidence"] == "likely"  # installed only
    assert "personal:cursor:priya@acme.com" not in by_key  # holds a seat
    leaver = by_key["leaver_seat:cursor:carol@acme.com"]
    assert leaver["severity"] == "critical" and "after its owner left" in leaver["verdict"]
    assert "LT-ENG-0400" in by_key["not_allowed:deepseek"]["evidence"][-1]["detail"]
    assert body["coverage"]["seatLists"] == ["cursor"] and body["coverage"]["laptops"] == 2
    assert body["map"]["cells"]["Engineering"]["cursor"]["company"] == 1  # priya: a seat and traffic


def test_seat_source_sync_keeps_facts(env, monkeypatch):
    from api.routes import integrations

    c, factory, sent = env

    async def fake(config, token):
        return [{"external_id": "service:cursor", "name": "Cursor", "kind": "ai_assisted_dev", "metadata": {"service": "Cursor", "seats": 2}, "suggested_tier": "medium", "suggested_stage": "onboard"}], {
            "seats": {"cursor": {"a@acme.com": {"last_active": None}, "b@acme.com": {"last_active": None}}}, "complete": {"cursor": True}}

    monkeypatch.setitem(integrations._READERS, "cursor", fake)
    cur = _integration(c, "cursor")
    r = c.post(f"/api/v1/integrations/{cur}/sync")
    assert r.status_code == 200, r.text
    with factory() as db:
        kept = json.loads(db.execute(text("SELECT facts_json FROM governance_source_facts WHERE integration_id = :i"), {"i": cur}).scalar())
    assert set(kept["seats"]["cursor"]) == {"a@acme.com", "b@acme.com"}
    steps = c.get("/api/v1/integrations").json()
    step = next(i for i in (steps if isinstance(steps, list) else steps.get("integrations", [])) if i["id"] == cur)["recentRuns"][0]["steps"][0]
    assert step["key"] == "seats" and step["found"] == 2


def test_laptop_traffic_confirms_and_evidence_grid(env):
    c, factory, sent = env
    okta = _integration(c, "okta", domain="acme.okta.com")
    cur = _integration(c, "cursor")
    mde = _integration(c, "defender", tenant_id="t", client_id="c")
    _facts(factory, okta, "okta", {"arjun@acme.com": {"team": "Engineering", "status": "active"}, "priya@acme.com": {"team": "Engineering", "status": "active"}}, [])
    _raw_facts(factory, cur, "cursor", {"seats": {"cursor": {"priya@acme.com": {"last_active": None}}}, "complete": {"cursor": True}})
    _raw_facts(factory, mde, "defender", {
        "devices": [{"serial": None, "device_id": "AAD-1", "name": "LT-ENG-0231", "user": "arjun@acme.com", "apps": [{"service": "cursor", "kind": "used"}, {"service": "deepseek", "kind": "extension"}]}],
        "traffic": [
            {"device_id": "AAD-1", "name": "LT-ENG-0231", "user": "arjun@acme.com", "service": "cursor", "requests": 214},
            {"device_id": "AAD-1", "name": "LT-ENG-0231", "user": "arjun@acme.com", "service": "claude", "requests": 9},
        ],
    })
    assert c.put("/api/v1/shadow-ai/tools/cursor", json={"status": "approved"}).status_code == 200
    body = c.get("/api/v1/shadow-ai").json()
    arjun = next(f for f in body["findings"] if f["key"] == "personal:cursor:arjun@acme.com")
    assert arjun["confidence"] == "confirmed" and arjun["evidence"][0]["title"] == "Laptop traffic" and "214 connections" in arjun["evidence"][0]["detail"]
    assert "defender" in body["coverage"]["sourceKinds"]

    grid = c.get("/api/v1/shadow-ai/evidence", params={"person": "arjun@acme.com"}).json()
    rows = {r["service"]: r for r in grid["rows"]}
    assert grid["team"] == "Engineering" and grid["laptops"][0]["name"] == "LT-ENG-0231"
    assert rows["cursor"]["onLaptop"]["kinds"] == ["used"] and rows["cursor"]["traffic"]["requests"] == 214 and rows["cursor"]["seat"]["status"] == "none"
    assert rows["claude"]["onLaptop"] is None and rows["claude"]["traffic"]["sources"] == ["Defender for Endpoint"]
    assert rows["deepseek"]["onLaptop"]["kinds"] == ["extension"] and rows["deepseek"]["stance"] == "not_reviewed"
    by_laptop = c.get("/api/v1/shadow-ai/evidence", params={"laptop": grid["laptops"][0]["id"]}).json()
    assert {r["service"] for r in by_laptop["rows"]} == set(rows)
    assert c.get("/api/v1/shadow-ai/evidence").status_code == 422

    listed = c.get("/api/v1/shadow-ai/laptops", params={"q": "eng-0231"}).json()
    assert listed["total"] == 1 and listed["laptops"][0]["flagged"] == 1 and listed["laptops"][0]["people"] == ["arjun@acme.com"]
    assert c.get("/api/v1/shadow-ai/laptops", params={"q": "nothing"}).json()["total"] == 0


def test_cloud_discovery_alone_stays_likely(env):
    c, factory, sent = env
    okta = _integration(c, "okta", domain="acme.okta.com")
    cur = _integration(c, "cursor")
    mdca = _integration(c, "defender_cloud_apps", tenant_id="t", client_id="c")
    _facts(factory, okta, "okta", {"arjun@acme.com": {"team": "Engineering", "status": "active"}}, [])
    _raw_facts(factory, cur, "cursor", {"seats": {"cursor": {"priya@acme.com": {"last_active": None}}}, "complete": {"cursor": True}})
    _raw_facts(factory, mdca, "defender_cloud_apps", {"traffic": [
        {"device_id": None, "name": None, "user": "arjun@acme.com", "service": "cursor", "requests": 0},
        {"device_id": None, "name": None, "user": "arjun@acme.com", "service": "deepseek", "requests": 0},
    ]})
    _asset(factory, mdca, "defender_cloud_apps", "service:deepseek", "DeepSeek", "ai_service", {"service": "DeepSeek", "people": 1, "apps": ["DeepSeek"]})
    assert c.put("/api/v1/shadow-ai/tools/cursor", json={"status": "approved"}).status_code == 200
    assert c.put("/api/v1/shadow-ai/tools/deepseek", json={"status": "not_allowed"}).status_code == 200
    body = c.get("/api/v1/shadow-ai").json()
    found = {f["key"]: f for f in body["findings"]}
    arjun = found["personal:cursor:arjun@acme.com"]
    assert arjun["confidence"] == "likely" and arjun["evidence"][0]["title"] == "Cloud Discovery"
    assert "Reached Cursor" in arjun["evidence"][0]["detail"] and "Cloud Discovery does not say which account" in arjun["confirm"]
    assert found["not_allowed:deepseek"]["confidence"] == "likely"
    assert "defender_cloud_apps" in body["coverage"]["sourceKinds"]
    rows = {r["service"]: r for r in c.get("/api/v1/shadow-ai/evidence", params={"person": "arjun@acme.com"}).json()["rows"]}
    assert rows["cursor"]["traffic"] == {"requests": 0, "sources": ["Defender for Cloud Apps"]}

    # A laptop source seeing the same traffic confirms it.
    mde = _integration(c, "defender", tenant_id="t", client_id="c")
    _raw_facts(factory, mde, "defender", {"devices": [], "traffic": [{"device_id": "AAD-1", "name": "LT-ENG-0231", "user": "arjun@acme.com", "service": "cursor", "requests": 5}]})
    found = {f["key"]: f for f in c.get("/api/v1/shadow-ai").json()["findings"]}
    assert found["personal:cursor:arjun@acme.com"]["confidence"] == "confirmed"


def test_reading_masks_names_and_keeps_only_cited_text():
    m = shadow_reading.Masks()
    m.add("arjun.k@acme.com", "Person")
    m.add("Arjuns-MacBook-Pro", "Laptop")
    m.add("C02FK3ZXMD6R", "Serial")
    sent = m.mask("arjun.k@acme.com and ARJUN.K on Arjuns-MacBook-Pro (C02FK3ZXMD6R); cc boss@acme.com")
    assert sent == "Person A and Person A on Laptop 1 (Serial 1); cc an address"
    kept = shadow_reading.keep(
        {"paragraphs": [{"text": "Person A uses Cursor on Laptop 1.", "cites": [1, 9]}, {"text": "A guess with no evidence.", "cites": []}, {"text": "Mail x@y.com", "cites": [2]}],
         "next_step": {"text": "Give Person A a seat.", "cites": [2]}, "nudge": "Hi Person A"},
        {1, 2}, m, nudge_wanted=False,
    )
    assert kept["paragraphs"] == [{"text": "arjun.k@acme.com uses Cursor on Arjuns-MacBook-Pro.", "cites": [1]}, {"text": "Mail an address", "cites": [2]}]
    assert kept["next_step"]["cites"] == [2] and kept["nudge"] == "" and kept["dropped"] == 1


def test_stories_group_one_tool_in_one_team():
    base = {"type": "personal_account", "service": "perplexity", "team": "Finance", "confidence": "likely", "status": "open"}
    fs = [{**base, "key": f"k{i}", "subject": f"p{i}", "person": f"p{i}@acme.com", "title": "t", "evidence": [], "verdict": ""} for i in range(3)]
    fs.append({**fs[0], "key": "k9", "status": "expected"})
    fs.append({**fs[0], "key": "k8", "team": "Sales"})
    out = shadow_ai.stories(fs)
    assert [s["key"] for s in out] == ["story:perplexity:Finance"] and out[0]["findingKeys"] == ["k0", "k1", "k2"]
    assert shadow_ai.stories(fs[:2]) == []


def test_reading_route_with_the_org_model(env, monkeypatch):
    from api.routes import llm

    c, factory, sent = env
    okta = _integration(c, "okta", domain="acme.okta.com")
    cur = _integration(c, "cursor")
    jamf = _integration(c, "jamf", url="https://acme.jamfcloud.com", client_id="c")
    _facts(factory, okta, "okta", {"arjun@acme.com": {"team": "Engineering", "status": "active"}}, [])
    _raw_facts(factory, cur, "cursor", {"seats": {"cursor": {"priya@acme.com": {"last_active": None}}}, "complete": {"cursor": True}})
    _raw_facts(factory, jamf, "jamf", {"devices": [{"serial": "C02X", "name": "Arjuns-MacBook-Pro", "user": "arjun@acme.com", "apps": [{"service": "cursor"}]}]})
    assert c.put("/api/v1/shadow-ai/tools/cursor", json={"status": "approved"}).status_code == 200
    key = "personal:cursor:arjun@acme.com"

    assert c.get("/api/v1/shadow-ai/reading", params={"key": key}).json() == {"reading": None, "modelConnected": False}
    assert c.post("/api/v1/shadow-ai/reading", json={"key": key}).status_code == 409

    seen = {}

    async def fake_complete(conn, system, user, schema):
        seen["user"] = user
        return {"paragraphs": [{"text": "Person A runs Cursor on Laptop 1 with no company seat.", "cites": [1, 2]}], "next_step": {"text": "Give Person A a seat.", "cites": [2]}, "nudge": "Hi Person A, please use the company Cursor."}, {"model": "test-model"}

    monkeypatch.setattr(shadow_reading, "_org_model", lambda db, org: object())
    monkeypatch.setattr(llm, "complete", fake_complete)
    r = c.post("/api/v1/shadow-ai/reading", json={"key": key})
    assert r.status_code == 200, r.text
    reading = r.json()["reading"]
    assert "arjun" not in seen["user"].lower() and "macbook" not in seen["user"].lower() and "C02X" not in seen["user"]
    assert reading["paragraphs"][0]["text"].startswith("arjun@acme.com runs Cursor on") and reading["nudge"].startswith("Hi arjun@acme.com")
    assert reading["model"] == "test-model" and reading["stale"] is False and reading["evidence"][0]["id"] == 1
    assert c.get("/api/v1/shadow-ai/reading", params={"key": key}).json()["reading"]["stale"] is False
    _raw_facts(factory, _integration(c, "intune", tenant_id="t", client_id="c"), "intune", {"devices": [{"serial": "C02X", "name": "LT-ENG-0231", "user": "arjun@acme.com", "apps": [{"service": "claude"}]}]})
    assert c.get("/api/v1/shadow-ai/reading", params={"key": key}).json()["reading"]["stale"] is True
    assert c.get("/api/v1/shadow-ai/reading", params={"key": "story:nope:x"}).status_code == 404


def test_laptop_script_end_to_end(env):
    c, factory, sent = env
    okta = _integration(c, "okta", domain="acme.okta.com")
    reg = _integration(c, "mcp_registry", base_url="https://registry.example.com")
    _facts(factory, okta, "okta", {"arjun@acme.com": {"team": "Engineering", "status": "active"}}, [])
    _asset(factory, reg, "mcp_registry", "mcp:github", "github", "mcp_server", {"server_name": "io.github/github"})
    assert c.put("/api/v1/shadow-ai/tools/cursor", json={"status": "approved"}).status_code == 200

    assert c.get("/api/v1/shadow-ai/laptop-script").json()["connected"] is False
    assert c.post("/api/v1/shadow-ai/laptop-script/token").status_code == 409
    assert c.put("/api/v1/shadow-ai/laptop-script", json={"domains": "not a domain"}).status_code == 422
    st = c.put("/api/v1/shadow-ai/laptop-script", json={"domains": "Acme.com, @acme.in"}).json()
    assert st["domains"] == ["acme.com", "acme.in"] and st["hasToken"] is False
    token = c.post("/api/v1/shadow-ai/laptop-script/token").json()["token"]

    got = c.get("/api/v1/shadow-ai/laptop-script/download", params={"os": "macos"}).json()
    script = got["script"]
    assert got["filename"] == "fairmind-laptop-check.sh" and "Invoke-RestMethod" in c.get("/api/v1/shadow-ai/laptop-script/download", params={"os": "windows"}).json()["script"]
    assert '"domains":["acme.com","acme.in"]' in script and token not in script and "/api/v1/public/laptop-report" in script

    report = {
        "serial": "C02X", "name": "Arjuns-MacBook-Pro", "user": "arjun", "os": "macOS 15.1",
        "apps": [{"name": "Cursor", "bundle_id": "com.todesktop.230313mzl4w4u92", "version": "0.45"}, {"name": "Slack", "bundle_id": "com.tinyspeck.slackmacgap"}],
        "extensions": [{"id": "github.copilot-1.250.0", "editor": "VS Code"}, {"id": "ms-python.python"}],
        "mcp_servers": [{"name": "postgres", "client": "Claude Desktop", "command": "/usr/local/bin/npx"}, {"name": "github", "client": "Cursor", "command": "docker"}],
        "accounts": [{"app": "cursor", "domain": "personal"}, {"app": "nope", "domain": "work"}],
        "models": [{"runtime": "ollama", "name": "llama3:latest"}],
    }
    assert c.post("/api/v1/public/laptop-report", json=report).status_code == 401
    assert c.post("/api/v1/public/laptop-report", json=report, headers={"Authorization": "Bearer fmls_wrong_token_value_123"}).status_code == 401
    r = c.post("/api/v1/public/laptop-report", json=report, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json() == {"received": True, "apps": 2, "accounts": 1, "mcpServers": 2}
    assert c.post("/api/v1/public/laptop-report", json=report, headers={"Authorization": f"Bearer {token}"}).status_code == 200  # replaces, not adds
    assert c.get("/api/v1/shadow-ai/laptop-script").json()["laptops"] == 1

    body = c.get("/api/v1/shadow-ai").json()
    by_key = {f["key"]: f for f in body["findings"]}
    cursor = by_key["personal:cursor:arjun@acme.com"]
    assert cursor["confidence"] == "confirmed" and cursor["evidence"][0]["title"] == "Signed in"
    mcp = by_key["mcp_laptop:postgres"]
    assert "npx" in mcp["evidence"][0]["detail"] and "/usr/local" not in mcp["evidence"][0]["detail"] and "mcp_laptop:github" not in by_key
    assert body["coverage"]["laptopScript"] is True
    grid = c.get("/api/v1/shadow-ai/evidence", params={"person": "arjun@acme.com"}).json()
    rows = {x["service"]: x for x in grid["rows"]}
    assert rows["cursor"]["signedIn"]["class"] == "personal" and rows["github_copilot"]["onLaptop"]["kinds"] == ["extension"]
    assert grid["models"] == [{"runtime": "ollama", "name": "llama3:latest", "size": 0, "laptop": "Arjuns-MacBook-Pro", "source": "Laptop script"}]

    old = token
    token = c.post("/api/v1/shadow-ai/laptop-script/token").json()["token"]
    assert c.post("/api/v1/public/laptop-report", json=report, headers={"Authorization": f"Bearer {old}"}).status_code == 401


def test_tenant_rules_for_proxies(env):
    c, factory, sent = env
    assert c.put("/api/v1/shadow-ai/tools/chatgpt", json={"status": "approved", "tenant_ids": ["ws-1234567"]}).status_code == 200
    assert c.put("/api/v1/shadow-ai/tools/claude", json={"status": "approved"}).status_code == 200
    assert c.put("/api/v1/shadow-ai/tools/cursor", json={"status": "approved", "tenant_ids": ["abcdefgh"]}).status_code == 422
    assert c.put("/api/v1/shadow-ai/tools/claude", json={"status": "approved", "tenant_ids": ["bad id!"]}).status_code == 422
    rules = c.get("/api/v1/shadow-ai/tenant-rules").json()
    assert rules["rules"] == [{"service": "chatgpt", "label": "ChatGPT", "header": "ChatGPT-Allowed-Workspace-Id", "value": "ws-1234567", "hosts": ["chatgpt.com", "chat.openai.com"]}]
    assert [m["service"] for m in rules["missing"]] == ["claude"]
    assert c.get("/api/v1/shadow-ai/tools").json()[1]["stance"]["tenantIds"] == ["ws-1234567"]


def test_edge_models_from_paths():
    rows = [
        {"path": "/Users/arjun/.ollama/models/manifests/registry.ollama.ai/library/llama3/latest", "size": "512"},
        {"path": "C:\\Users\\meera\\.ollama\\models\\manifests\\registry.ollama.ai\\acme\\coder\\7b", "size": "300"},
        {"path": "/Users/arjun/.lmstudio/models/lmstudio-community/Qwen2.5-7B-GGUF/qwen2.5-7b-q4.gguf", "size": "4600000000"},
        {"path": "/Users/arjun/.lmstudio/models/lmstudio-community/Qwen2.5-7B-GGUF/link.gguf", "size": "104"},
        {"path": "/Users/arjun/.cache/huggingface/hub/models--meta-llama--Llama-3.2-1B", "size": "96"},
        {"path": "/Users/arjun/Documents/notes.txt", "size": "1"},
    ]
    out = {(m["runtime"], m["name"]): m for m in agent.models_from_rows(rows)}
    assert set(out) == {("ollama", "llama3:latest"), ("ollama", "acme/coder:7b"), ("lm_studio", "lmstudio-community/Qwen2.5-7B-GGUF"), ("huggingface", "meta-llama/Llama-3.2-1B")}
    assert out[("lm_studio", "lmstudio-community/Qwen2.5-7B-GGUF")]["size"] == 4600000000 and out[("ollama", "llama3:latest")]["owner"] == "arjun"


def test_flags_file_points_osquery_at_fairmind():
    mac = agent.flags_file("https://app.fairmind.example", "macos")
    assert "--tls_hostname=app.fairmind.example" in mac and "--enroll_tls_endpoint=/api/proxy/api/v1/public/osquery/enroll" in mac
    assert "--disable_endpointsecurity=false" in mac and "--disable_endpointsecurity" not in agent.flags_file("https://app.fairmind.example", "windows")


def test_agent_enrols_configures_and_logs(env):
    c, factory, sent = env
    okta = _integration(c, "okta", domain="acme.okta.com")
    _facts(factory, okta, "okta", {"arjun@acme.com": {"team": "Engineering", "status": "active"}}, [])
    assert c.post("/api/v1/shadow-ai/agent/secret").status_code == 409
    assert c.put("/api/v1/shadow-ai/agent").json()["connected"] is True
    secret = c.post("/api/v1/shadow-ai/agent/secret").json()["secret"]
    assert c.get("/api/v1/shadow-ai/agent/settings", params={"os": "macos"}).json()["filename"] == "osquery.flags"

    assert c.post("/api/v1/public/osquery/enroll", json={"enroll_secret": "fmes_wrong_secret_value_1234"}).json() == {"node_invalid": True}
    details = {"system_info": {"hardware_serial": "C02X", "computer_name": "LT-ENG-0231"}, "os_version": {"platform": "darwin"}, "osquery_info": {"version": "5.21.0"}}
    node_key = c.post("/api/v1/public/osquery/enroll", json={"enroll_secret": secret, "host_identifier": "uuid-1", "host_details": details}).json()["node_key"]
    assert c.post("/api/v1/public/osquery/config", json={"node_key": "fmnk_not_a_real_node_key_123"}).json() == {"node_invalid": True}
    cfg = c.post("/api/v1/public/osquery/config", json={"node_key": node_key}).json()
    assert set(cfg["schedule"]) == {"fm_ai_started", "fm_models", "fm_mcp_started"} and not cfg["auto_table_construction"] and "es_process_events" in cfg["schedule"]["fm_ai_started"]["query"] and cfg["decorators"]["load"]

    deco = {"serial": "C02X", "computer": "LT-ENG-0231", "console_user": "arjun"}
    lines = [
        {"name": "fm_ai_started", "action": "added", "unixTime": 1794800000, "decorations": deco,
         "columns": {"path": "/Applications/Cursor.app/Contents/MacOS/Cursor", "signing_id": "com.todesktop.230313mzl4w4u92", "username": "arjun"}},
        {"name": "fm_ai_started", "action": "added", "unixTime": 1794800001, "decorations": deco, "columns": {"path": "/Applications/Slack.app/Contents/MacOS/Slack", "signing_id": "com.tinyspeck.slackmacgap"}},
        {"name": "fm_models", "action": "snapshot", "decorations": deco, "snapshot": [{"path": "/Users/arjun/.ollama/models/manifests/registry.ollama.ai/library/llama3/latest", "size": "512"}]},
    ]
    assert c.post("/api/v1/public/osquery/log", json={"node_key": node_key, "log_type": "result", "data": lines}).json() == {"node_invalid": False}
    c.post("/api/v1/public/osquery/log", json={"node_key": node_key, "log_type": "status", "data": [{"severity": "2", "message": "EndpointSecurity client could not start: not permitted"}]})

    st = c.get("/api/v1/shadow-ai/agent").json()
    assert st["laptops"] == 1 and [e["service"] for e in st["events"]] == ["cursor"] and st["events"][0]["laptop"] == "LT-ENG-0231"
    assert "EndpointSecurity" in st["problems"][0]["problem"]
    listed = c.get("/api/v1/shadow-ai/laptops").json()["laptops"][0]
    assert listed["models"] == 1 and [t["service"] for t in listed["tools"]] == ["cursor"]
    grid = c.get("/api/v1/shadow-ai/evidence", params={"laptop": listed["id"]}).json()
    assert grid["models"][0]["name"] == "llama3:latest" and grid["models"][0]["source"] == "FairMind agent"
    rows = {r["service"]: r for r in grid["rows"]}
    assert rows["cursor"]["onLaptop"]["kinds"] == ["used"]


def test_agent_rules_accounts_mcp_and_models(env):
    c, factory, sent = env
    okta = _integration(c, "okta", domain="acme.okta.com")
    reg = _integration(c, "mcp_registry", base_url="https://registry.example.com")
    _facts(factory, okta, "okta", {"arjun@acme.com": {"team": "Engineering", "status": "active"}}, [])
    _asset(factory, reg, "mcp_registry", "mcp:github", "github-mcp-server", "mcp_server", {"server_name": "io.github/github-mcp-server"})
    assert c.put("/api/v1/shadow-ai/tools/cursor", json={"status": "approved"}).status_code == 200
    assert c.put("/api/v1/shadow-ai/tools/deepseek", json={"status": "not_allowed"}).status_code == 200
    c.put("/api/v1/shadow-ai/laptop-script", json={"domains": "acme.com"})
    c.put("/api/v1/shadow-ai/agent")
    secret = c.post("/api/v1/shadow-ai/agent/secret").json()["secret"]
    details = {"system_info": {"hardware_serial": "C02X", "computer_name": "LT-ENG-0231"}, "os_version": {"platform": "darwin"}}
    node_key = c.post("/api/v1/public/osquery/enroll", json={"enroll_secret": secret, "host_details": details}).json()["node_key"]

    cfg = c.post("/api/v1/public/osquery/config", json={"node_key": node_key}).json()
    atc = cfg["auto_table_construction"]["fm_cursor_account"]
    assert "'acme.com'" in atc["query"] and "cursorAuth/cachedEmail" in atc["query"] and "accessToken" not in atc["query"]
    assert {"fm_accounts", "fm_mcp_started"} <= set(cfg["schedule"]) and "regex_match(lower(cmdline)" in cfg["schedule"]["fm_mcp_started"]["query"]

    deco = {"serial": "C02X", "computer": "LT-ENG-0231", "console_user": "arjun"}

    def send(*lines):
        assert c.post("/api/v1/public/osquery/log", json={"node_key": node_key, "log_type": "result", "data": [{"decorations": deco, **x} for x in lines]}).json() == {"node_invalid": False}

    model = lambda name: {"path": f"/Users/arjun/.ollama/models/manifests/registry.ollama.ai/library/{name}/latest"}  # noqa: E731
    send({"name": "fm_models", "action": "snapshot", "snapshot": [model("llama3")]})  # baseline: no event
    send(
        {"name": "fm_accounts", "action": "snapshot", "snapshot": [{"path": "/Users/arjun/Library/Application Support/Cursor/User/globalStorage/state.vscdb", "class": "personal"}]},
        {"name": "fm_ai_started", "action": "added", "columns": {"path": "/Applications/DeepSeek.app/Contents/MacOS/DeepSeek", "username": "arjun"}},
        {"name": "fm_mcp_started", "action": "added", "columns": {"path": "/opt/homebrew/bin/npx", "server": "@modelcontextprotocol/server-postgres", "username": "arjun"}},
        {"name": "fm_mcp_started", "action": "added", "columns": {"path": "/usr/local/bin/docker", "server": "github-mcp-server"}},
        {"name": "fm_models", "action": "snapshot", "snapshot": [model("llama3"), model("qwen2.5")]},
    )
    send({"name": "fm_ai_started", "action": "added", "columns": {"path": "/Applications/DeepSeek.app/Contents/MacOS/DeepSeek", "username": "arjun"}})

    st = c.get("/api/v1/shadow-ai/agent").json()
    by = {}
    for e in st["events"]:
        by.setdefault(e["kind"], []).append(e)
    account = by["account"][0]
    assert account["rule"] == "personal_account" and account["action"] == "tell_person" and "work account" in account["forPerson"]
    deepseek = by["app_started"]
    assert all(e["rule"] == "not_allowed_app" and e["action"] == "tell_both" for e in deepseek) and sum(1 for e in deepseek if e.get("toldKey")) == 1  # told once a day
    mcp = {e["server"]: e for e in by["mcp_started"]}
    assert mcp["@modelcontextprotocol/server-postgres"]["rule"] == "unregistered_mcp" and mcp["github-mcp-server"]["rule"] is None
    assert [e["name"] for e in by["model_added"]] == ["qwen2.5:latest"] and by["model_added"][0]["action"] == "log"
    assert st["domains"] == ["acme.com"] and st["rules"]["model_added"] == "log"

    assert c.put("/api/v1/shadow-ai/agent/rules", json={"rules": {"nope": "log"}}).status_code == 422
    assert c.put("/api/v1/shadow-ai/agent/rules", json={"rules": {"model_added": "tell_you"}}).json()["rules"]["model_added"] == "tell_you"

    findings = {f["key"]: f for f in c.get("/api/v1/shadow-ai").json()["findings"]}
    assert findings["personal:cursor:arjun@acme.com"]["confidence"] == "confirmed"
    assert "mcp_laptop:modelcontextprotocolserverpostgres" in findings and "mcp_laptop:githubmcpserver" not in findings


def test_notifier_shows_messages_for_its_laptop_once(env):
    c, factory, sent = env
    assert c.put("/api/v1/shadow-ai/tools/deepseek", json={"status": "not_allowed"}).status_code == 200
    c.put("/api/v1/shadow-ai/agent")
    assert c.post("/api/v1/shadow-ai/agent/notifier-secret").status_code == 200  # rotated below
    secret = c.post("/api/v1/shadow-ai/agent/secret").json()["secret"]
    made = c.post("/api/v1/shadow-ai/agent/notifier-secret").json()
    assert json.loads(made["config"])["secret"] == made["secret"] and json.loads(made["config"])["url"].endswith("/api/v1/public/notifier")
    nk = c.post("/api/v1/public/osquery/enroll", json={"enroll_secret": secret, "host_details": {"system_info": {"hardware_serial": "C02X"}, "os_version": {"platform": "darwin"}}}).json()["node_key"]
    started = {"name": "fm_ai_started", "action": "added", "decorations": {"serial": "C02X", "computer": "LT-ENG-0231", "console_user": "arjun"},
               "columns": {"path": "/Applications/DeepSeek.app/Contents/MacOS/DeepSeek", "username": "arjun"}}
    c.post("/api/v1/public/osquery/log", json={"node_key": nk, "log_type": "result", "data": [started]})

    assert c.post("/api/v1/public/notifier/enroll", json={"secret": "fmns_wrong_secret_value_1234", "serial": "C02X"}).status_code == 401
    assert c.post("/api/v1/public/notifier/enroll", json={"secret": made["secret"], "serial": ""}).status_code == 401
    key = c.post("/api/v1/public/notifier/enroll", json={"secret": made["secret"], "serial": "C02X", "user": "arjun"}).json()["key"]
    other = c.post("/api/v1/public/notifier/enroll", json={"secret": made["secret"], "serial": "C09Z", "user": "meera"}).json()["key"]
    assert c.get("/api/v1/public/notifier/messages").status_code == 401

    got = c.get("/api/v1/public/notifier/messages", headers={"Authorization": f"Bearer {key}"}).json()
    assert len(got["messages"]) == 1 and "not allowed" in got["messages"][0]["text"] and got["history"] == [] and got["never"]
    assert c.get("/api/v1/public/notifier/messages", headers={"Authorization": f"Bearer {other}"}).json()["messages"] == []
    assert c.post("/api/v1/public/notifier/ack", json={"ids": [got["messages"][0]["id"]]}, headers={"Authorization": f"Bearer {other}"}).status_code == 200
    assert len(c.get("/api/v1/public/notifier/messages", headers={"Authorization": f"Bearer {key}"}).json()["messages"]) == 1  # another laptop cannot acknowledge it
    c.post("/api/v1/public/notifier/ack", json={"ids": [got["messages"][0]["id"]]}, headers={"Authorization": f"Bearer {key}"})
    again = c.get("/api/v1/public/notifier/messages", headers={"Authorization": f"Bearer {key}"}).json()
    assert again["messages"] == [] and again["history"][0]["shownAt"]
    st = c.get("/api/v1/shadow-ai/agent").json()
    assert st["notifiers"] == 2 and st["hasNotifierSecret"] and st["events"][0]["shownAt"]


def test_agent_status_problems_are_real_failures_only():
    p = agent.status_problem
    assert p({"severity": "1", "message": "Extensions disabled: cannot start extension manager (/private/tmp/x/osquery.em)"}) is None
    assert p({"severity": "0", "message": "Event publisher not enabled: endpointsecurity_fim: EndpointSecurity is disabled via configuration"}) is None
    assert p({"severity": "0", "message": "Event publisher not enabled: endpointsecurity: EndpointSecurity is disabled via configuration"}) is None
    assert p({"severity": "1", "message": "EndpointSecurity client could not start: not permitted"}) == "EndpointSecurity client could not start: not permitted"
    assert p({"severity": "2", "message": "TLS request failed for /var/osquery/x"}) == "TLS request failed for"


def test_browser_extension_reports_accounts(env):
    c, factory, sent = env
    assert c.get("/api/v1/shadow-ai/browser-extension").json()["ready"] is False
    assert c.post("/api/v1/shadow-ai/browser-extension/token").status_code == 409
    assert c.put("/api/v1/shadow-ai/laptop-script", json={"domains": "acme.com"}).status_code == 200
    assert c.put("/api/v1/shadow-ai/tools/chatgpt", json={"status": "approved", "tenant_ids": ["ws-acme01"]}).status_code == 200
    assert c.put("/api/v1/shadow-ai/tools/claude", json={"status": "approved"}).status_code == 200
    assert c.put("/api/v1/shadow-ai/tools/deepseek", json={"status": "not_allowed"}).status_code == 200

    got = c.post("/api/v1/shadow-ai/browser-extension/token").json()
    token, policy = got["token"], got["policy"]
    assert policy["url"].endswith("/api/v1/public/browser-report") and policy["token"] == token
    assert "organisation" in policy and policy["domains"] == ["acme.com"] and policy["workspaces"] == {"chatgpt": ["ws-acme01"], "claude": []} and policy["banner"] is False
    assert got["googleAdmin"]["domains"] == {"Value": ["acme.com"]}

    def post(body, **extra):
        return c.post("/api/v1/public/browser-report", content=json.dumps(body), headers={"Content-Type": "text/plain", **extra})

    report = {"token": token, "person": "Arjun@acme.com", "browser": "chrome", "version": "1",
              "sites": [{"site": "chatgpt", "class": "personal", "reason": "other_workspace"}, {"site": "claude", "class": "work"}, {"site": "deepseek", "class": "unknown"}, {"site": "nope", "class": "work"}]}
    assert post({**report, "token": "fmbx_wrong_token_value_1234"}).status_code == 401
    assert post({"token": token}).status_code == 422
    assert post(report).json() == {"received": True}
    assert post({**report, "sites": [{"site": "claude", "class": "work"}]}).status_code == 200  # merges per site, keeps chatgpt
    assert post({**report, "browser": "edge", "sites": [{"site": "chatgpt", "class": "work"}]}).status_code == 200

    body = c.get("/api/v1/shadow-ai").json()
    by_key = {f["key"]: f for f in body["findings"]}
    gpt = next(f for k, f in by_key.items() if k.startswith("personal:chatgpt:arjun"))
    detail = gpt["evidence"][0]["detail"]
    assert gpt["confidence"] == "confirmed" and "in Chrome, Edge" in detail and "workspace that is not your company's" in detail and "Browser extension" in detail
    assert not any(k.startswith("personal:claude:") for k in by_key)
    assert any(e["title"] == "Browsers" for e in by_key["not_allowed:deepseek"]["evidence"])
    assert body["coverage"]["browsers"] == 2

    rows = {x["service"]: x for x in c.get("/api/v1/shadow-ai/evidence", params={"person": "arjun@acme.com"}).json()["rows"]}
    assert rows["chatgpt"]["signedIn"] == {"class": "personal", "laptops": [], "browsers": ["Chrome", "Edge"]}
    assert rows["claude"]["signedIn"]["class"] == "work"

    st = c.put("/api/v1/shadow-ai/browser-extension", json={"banner": True}).json()
    assert st["banner"] is True and st["browsers"] == 2 and st["hasToken"] is True
    assert c.post("/api/v1/shadow-ai/browser-extension/token").json()["token"] != token
    assert post(report).status_code == 401  # the old token stops working


def test_shadow_review_date_tracks_only_expected_and_reopen(env, monkeypatch):
    from config.settings import settings

    c, factory, _ = env
    shadow = "/api/v1/shadow-ai"
    okta = _integration(c, "okta", domain="acme.okta.com")
    logs = _integration(c, "proxy_logs")
    _asset(factory, okta, "okta", "okta:1", "ChatGPT Enterprise", "ai_service",
           {"service": "ChatGPT", "sso_users": ["alice@acme.com"], "distinct_users_30_days": 1})
    aid = _asset(factory, logs, "proxy_logs", "service:chatgpt", "ChatGPT", "ai_service",
                 {"hosts": ["chatgpt.com"], "requests_by_user": {"bob@acme.com": 7}}, minutes_ago=200)
    with factory() as db:
        seen = db.execute(text("SELECT updated_at FROM governance_discovered_assets WHERE id=:id"), {"id": aid}).scalar()
    assert c.put(f"{shadow}/tools/chatgpt", json={"status": "approved", "sso_required": True}).status_code == 200
    key = "personal:chatgpt:bob@acme.com"
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(shadow_ai, "_now", lambda: now.isoformat())
    monkeypatch.setattr(settings, "resend_api_key", "test-key", raising=False)

    def read_finding():
        finding = next(f for f in c.get(shadow).json()["findings"] if f["key"] == key)
        assert finding["firstSeen"] == finding["lastSeen"] == seen
        return finding

    assert read_finding()["reviewedAt"] is None
    now += timedelta(minutes=1)
    assert c.post(f"{shadow}/findings/expected", json={"key": key, "reason": "Approved exception"}).status_code == 200
    marked = now.isoformat()
    now += timedelta(minutes=1)
    assert read_finding()["reviewedAt"] == marked
    assert c.post(f"{shadow}/findings/reopen", json={"key": key}).status_code == 200
    reopened = now.isoformat()
    now += timedelta(minutes=1)
    assert read_finding()["reviewedAt"] == reopened
    assert c.post(f"{shadow}/findings/nudge", json={"key": key, "message": "Use SSO"}).status_code == 200
    nudged = read_finding()
    assert nudged["nudgedAt"] == now.isoformat()
    assert nudged["reviewedAt"] == reopened
