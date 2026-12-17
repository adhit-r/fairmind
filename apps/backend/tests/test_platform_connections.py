"""Platform connection access, key rotation, and validation in the mounted app."""

import secrets

from sqlalchemy import text

from api.routes import llm
from tests.test_packs_routes import PACKS, _client, _new_org, _org, tmp_database  # noqa: F401

CONNECTIONS = f"{PACKS}/platform-connections"
PLATFORM = f"{CONNECTIONS}/claude_managed_agents"


def test_platform_rejects_member_of_another_org(tmp_database):
    org_id, owner = _org(tmp_database)
    other = _client(tmp_database, _new_org(tmp_database))
    other.params = {"org_id": str(org_id)}
    assert other.get(CONNECTIONS).status_code == 404
    assert other.put(PLATFORM, json={"apiKey": secrets.token_urlsafe()}).status_code == 404
    assert owner.get(CONNECTIONS).json()[0]["connected"] is False


def test_platform_rotation_replaces_encrypted_key_and_disconnects(tmp_database):
    org_id, client = _org(tmp_database)
    for _ in range(2):
        key = secrets.token_urlsafe()
        response = client.put(PLATFORM, json={"apiKey": key})
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved["connected"] and saved["keyReadable"] and saved["keyHint"] == f"...{key[-4:]}"
        assert key not in response.text
        assert saved in client.get(CONNECTIONS).json()
        with tmp_database.connect() as db:
            row = db.execute(text("SELECT org_id, platform, api_key_enc FROM org_platform_connections")).one()
        assert row.org_id == str(org_id) and row.platform == saved["platform"]
        assert key not in row.api_key_enc and llm.decrypt(row.api_key_enc) == key
    assert client.delete(PLATFORM).json()["connected"] is False
    with tmp_database.connect() as db:
        assert db.execute(text("SELECT count(*) FROM org_platform_connections")).scalar_one() == 0


def test_platform_invalid_key_cannot_replace_saved_connection(tmp_database):
    _, client = _org(tmp_database)
    key = secrets.token_urlsafe()
    saved = client.put(PLATFORM, json={"apiKey": key})
    assert saved.status_code == 200
    assert client.put(PLATFORM, json={"apiKey": key[:7]}).status_code == 422
    assert saved.json() in client.get(CONNECTIONS).json()
