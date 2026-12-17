"""Agent enrollment, notifier authentication, and message delivery."""

from hashlib import sha256
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from api.main import app
from tests.test_discovery_review import ORG, env  # noqa: F401

AGENT = "/api/v1/shadow-ai/agent"
OSQUERY = "/api/v1/public/osquery"
NOTIFIER = "/api/v1/public/notifier"


def test_agent_rejects_a_notifier_secret_for_node_enrollment(env):
    client, _, _ = env
    assert client.put(AGENT).status_code == 200
    secret = client.post(f"{AGENT}/notifier-secret").json()["secret"]
    response = client.post(f"{OSQUERY}/enroll", json={"enroll_secret": secret})
    # osquery expects a protocol-level refusal, not an HTTP error.
    assert response.json() == {"node_invalid": True}
    assert client.get(AGENT).json()["laptops"] == 0


def test_notifier_requires_authentication_for_enrollment_messages_and_ack(env):
    client, _, _ = env
    assert client.post(f"{NOTIFIER}/enroll", json={"serial": uuid4().hex}).status_code == 401
    assert client.get(f"{NOTIFIER}/messages").status_code == 401
    assert client.post(f"{NOTIFIER}/ack", json={"ids": []}).status_code == 401


def test_notifier_rejects_oversized_ack_batch():
    ids = [str(uuid4()) for _ in range(201)]
    response = TestClient(app).post(f"{NOTIFIER}/ack", json={"ids": ids})
    assert response.status_code == 422


def test_notifier_ack_preserves_the_first_delivery_time(env):
    client, factory, _ = env
    serial, user = uuid4().hex, uuid4().hex
    assert client.put("/api/v1/shadow-ai/tools/cursor", json={"status": "approved"}).status_code == 200
    assert client.put(AGENT).status_code == 200
    secret = client.post(f"{AGENT}/secret").json()["secret"]
    host = {"system_info": {"hardware_serial": serial}, "os_version": {"platform": "darwin"}}
    enrolled = client.post(f"{OSQUERY}/enroll", json={"enroll_secret": secret, "host_details": host})
    assert enrolled.status_code == 200 and enrolled.json()["node_invalid"] is False
    node_key = enrolled.json()["node_key"]
    path = f"/Users/{user}/Library/Application Support/Cursor/User/globalStorage/state.vscdb"
    account = {"name": "fm_accounts", "action": "snapshot", "snapshot": [{"path": path, "class": "personal"}]}
    log = client.post(f"{OSQUERY}/log", json={"node_key": node_key, "data": [account]})
    assert log.json() == {"node_invalid": False}

    secret = client.post(f"{AGENT}/notifier-secret").json()["secret"]
    result = client.post(f"{NOTIFIER}/enroll", json={"secret": secret, "serial": serial, "user": user.upper()})
    assert result.status_code == 200, result.text
    key = result.json()["key"]
    with factory() as db:
        row = db.execute(text("SELECT org_id, serial, person, key_hash FROM governance_notifier_clients")).one()
    assert tuple(row) == (ORG, serial, user, sha256(key.encode()).hexdigest())
    headers = {"Authorization": f"Bearer {key}"}

    def inbox():
        response = client.get(f"{NOTIFIER}/messages", headers=headers)
        assert response.status_code == 200
        return response.json()

    [pending] = inbox()["messages"]
    assert "work account" in pending["text"] and pending["shownAt"] is None
    ack = {"ids": [pending["id"]]}
    result = client.post(f"{NOTIFIER}/ack", headers=headers, json=ack)
    assert result.status_code == 200 and result.json() == {"acknowledged": 1}
    delivered = inbox()
    assert delivered["messages"] == []
    [history] = delivered["history"]
    assert history["shownAt"] and history == {**pending, "shownAt": history["shownAt"]}
    assert client.post(f"{NOTIFIER}/ack", headers=headers, json=ack).status_code == 200
    assert inbox()["history"] == [history]
