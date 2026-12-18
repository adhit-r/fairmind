"""Exercise a disposable release through the same Next.js proxy the browser uses."""

import os
import sys
import uuid

import httpx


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
        assert seals[0]["evidenceCount"] >= 1
    print("Proxy login, evidence, change, gate refusal, rejection and seal verified")


if __name__ == "__main__":
    {"seed": seed_owner, "check": exercise}[sys.argv[1]]()
