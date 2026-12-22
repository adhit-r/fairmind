"""Exercise a disposable release through the same Next.js proxy the browser uses."""

import hashlib
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

import httpx

DRIFT_VIOLATION = "release-drift"


def seed_owner() -> None:
    import psycopg2
    from config.auth import auth_manager

    user, org = str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg2.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cursor:
        cursor.execute("SELECT current_database(), EXISTS (SELECT 1 FROM users)")
        if cursor.fetchone() != ("fairmind_e2e", False):
            raise RuntimeError("This fixture needs an empty fairmind_e2e database")
        cursor.execute(
            "INSERT INTO users (id, email, username, password_hash, role, is_active) "
            "VALUES (%s, %s, 'release-test', %s, 'analyst', TRUE)",
            (user, os.environ["CHECK_EMAIL"], auth_manager.get_password_hash(os.environ["CHECK_PASSWORD"])),
        )
        cursor.execute(
            "INSERT INTO organizations (id, name, slug, owner_id) VALUES (%s, 'Test', 'release-test', %s)",
            (org, user),
        )
        cursor.execute(
            "INSERT INTO org_members (id, org_id, user_id, role, status, joined_at) "
            "VALUES (%s, %s, %s, 'owner', 'active', now())",
            (str(uuid.uuid4()), org, user),
        )
        # This legacy alert has no registered model. The owner selects its system in Chromium.
        cursor.execute(
            "INSERT INTO compliance_violations "
            "(id, org_id, framework, violation_type, severity, description, detected_at, resolved) "
            "VALUES (%s, %s, 'ISO_IEC_42001', 'data_drift', 'high', 'Input distribution shifted.', now(), FALSE)",
            (DRIFT_VIOLATION, org),
        )


def exercise_exports(client: httpx.Client, workspace_id: str, owner_id: str) -> None:
    """Freeze an approved report per catalogue and verify policy evidence as an outside reader."""
    org = client.get("organizations").raise_for_status().json()["organizations"][0]["id"]
    organisation = f"organizations/{org}"
    reports = "reports/system-assurance"
    today = datetime.now(timezone.utc).date()

    def api(method, path, body=None, **params):
        return client.request(
            method, "ai-governance/" + path, params={"org_id": org, **params}, json=body,
        ).raise_for_status()

    def post(path, body):
        return api("POST", path, body).json()

    def public(link, expected=200):
        # A separate client has no owner session. Keep the share URL out of failures.
        response = httpx.get(
            client.base_url.join(f"public/packs/{link['packId']}"),
            params={"t": link["token"]}, trust_env=False, timeout=30,
        )
        assert response.status_code == expected, response.status_code
        if expected == 200:
            document = response.json()
            manifest = document["manifest"]
            canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            assert hashlib.sha256(canonical.encode()).hexdigest() == document["manifestHash"]
            return manifest

    system = post("systems", {
        "workspace_id": workspace_id, "owner": "Test", "name": "Auditor pack rehearsal",
        "risk_tier": "low", "lifecycle_stage": "govern",
    })
    sid = system["id"]
    for key, exported in (("iso-42001", "ISO42001"), ("aiuc-1", "AIUC1"), ("oecd-ai", "OECDAI")):
        versions = api("GET", f"{organisation}/frameworks/{key}/versions").json()
        assignment = post(f"{organisation}/systems/{sid}/framework-assignments", {
            "framework_version_id": versions[0]["id"],
        })
        scope = {"system_id": sid, "assignment_id": assignment["id"]}
        definition = post(f"{reports}/definitions", {"title": f"Review {exported}", **scope})
        draft = post(f"{reports}/preview", {
            **scope, "definition_id": definition["id"],
            "date_from": (today - timedelta(days=7)).isoformat(), "date_to": today.isoformat(),
        })
        approved = post(f"{reports}/{draft['id']}/approve", {"revision": draft["revision"]})
        path = f"{reports}/versions/{approved['id']}"
        link = post(f"{path}/auditor-pack", {})
        manifest = public(link)
        assert approved["data"]["controls"] and manifest["approvedReport"] == approved
        assert manifest["frameworks"] == [exported] and manifest["systems"] == []
        assert "organisation" not in manifest
        duplicate = client.post(f"ai-governance/{path}/auditor-pack", params={"org_id": org}, json={})
        assert duplicate.status_code == 409
        api("DELETE", f"packs/{link['packId']}/share")
        public(link, 404)
        assert api("GET", f"{path}/deliveries").json()[0]["status"] == "revoked"

    policies = f"{organisation}/policies"
    policy = post(policies, {
        "name": f"Named owner {sid}", "body": "Every system must have a named owner.",
        "rules": [{"id": "named-owner", "title": "Owner", "check": {"fact": "system.owner", "op": "exists"}}],
    })
    path = f"{policies}/{policy['id']}"
    for action in ("submit", "approve", "publish"):
        post(f"{path}/actions", {"action": action})
    post(f"{path}/acknowledge", {})
    pack = post("packs", {"title": "Owner record", "frameworks": ["ISO42001"], "system_ids": [sid]})
    path = f"packs/{pack['id']}"
    link = post(f"{path}/share", {})
    exported_policies = public(link)["organisation"]["policies"]
    record = next(item for item in exported_policies if item["id"] == policy["id"])
    assert record["version"] == 1 and record["acknowledged_count"] == 1
    result, = record["rule_results"]
    assert (result["system_id"], result["rule_id"], result["outcome"]) == (sid, "named-owner", "pass")
    assert "named-owner" in api("GET", f"{path}/download", format="csv").text
    api("DELETE", f"{path}/share")
    public(link, 404)
    print("Approved ISO, AIUC-1 and OECD snapshots, policy evidence, public hashes and revocation verified")
    # Only ordinary record IDs cross the process boundary. The browser issues new links.
    print("BROWSER_FIXTURE=" + json.dumps({
        "orgId": org, "workspaceId": workspace_id, "ownerId": owner_id, "violationId": DRIFT_VIOLATION,
        "report": f"/reports/{definition['id']}/versions/{approved['id']}",
        "reportId": approved["id"], "packId": pack["id"], "systemId": sid, "policyId": policy["id"],
    }))


def exercise() -> None:
    origin = os.environ["E2E_BASE_URL"]
    if httpx.URL(origin).host not in {"localhost", "127.0.0.1"}:
        raise RuntimeError("Use a disposable local release only")
    with httpx.Client(base_url=origin + "/api/proxy/api/v1/", timeout=30, trust_env=False) as client:
        session = client.post("auth/login", json={
            "email": os.environ["CHECK_EMAIL"], "password": os.environ["CHECK_PASSWORD"],
        }).raise_for_status().json()
        client.headers["Authorization"] = "Bearer " + session["access_token"]

        def post(path, body):
            return client.post("ai-governance/" + path, json=body).raise_for_status().json()

        workspace = post("workspaces", {"name": "Release rehearsal", "owner": "Test"})
        system = post("systems", {
            "workspace_id": workspace["id"], "owner": "Test", "name": "Review candidate",
            "risk_tier": "high", "lifecycle_stage": "govern",
        })
        sid = system["id"]
        post(f"systems/{sid}/attestations", {
            "check": "human_oversight", "statement": "A reviewer examines each flagged case.",
        })
        changed = post(f"systems/{sid}/changes", {"parts": ["tools"], "toVersion": "v2"})
        oversight = next(c for c in changed["gate"]["checks"] if c["key"] == "human_oversight")
        assert oversight["state"] == "open" and oversight["reopenedBy"] == changed["change"]["number"]
        request = post(f"approval/system/{sid}/request", {})["request"]
        decision = f"approval-requests/{request['id']}/decision"
        blocked = client.post("ai-governance/" + decision, json={"decision": "approved", "notes": "Ship"})
        assert blocked.status_code == 409, blocked.status_code
        sealed = post(decision, {"decision": "rejected", "notes": "Repeat oversight review after tool change."})
        seals = client.get(f"ai-governance/systems/{sid}/seals").raise_for_status().json()
        assert seals[0]["id"] == sealed["seal"]["id"]
        assert seals[0]["verification"]["status"] == "intact"
        assert seals[0]["evidenceCount"] == len(seals[0]["evidenceIds"]) >= 1
        assert seals[0]["gate"]["systemVersion"] == "v2"
        exercise_exports(client, workspace["id"], session["user"]["id"])
    print("Proxy login, evidence, change, gate refusal, rejection and seal verified")


if __name__ == "__main__":
    {"seed": seed_owner, "check": exercise}[sys.argv[1]]()
