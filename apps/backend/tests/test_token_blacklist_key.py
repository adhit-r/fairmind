"""Revoked tokens are keyed by hash, so the raw token never reaches Redis or the logs."""
from datetime import datetime, timedelta

import pytest

from config import auth


class _FakeCache:
    def __init__(self):
        self.store = {}

    async def set(self, key, value, ttl=None):
        self.store[key] = value
        return True

    async def exists(self, key):
        return key in self.store


@pytest.mark.asyncio
async def test_revoked_token_is_stored_and_checked_by_hash(monkeypatch):
    token = "header.payload.signature"
    cache = _FakeCache()
    monkeypatch.setattr(auth, "cache_manager", cache)
    manager = auth.AuthManager()
    monkeypatch.setattr(manager.jwt_manager, "get_token_expiry", lambda t: datetime.utcnow() + timedelta(hours=1))

    await manager.revoke_token(token)

    assert list(cache.store) == [auth._blacklist_key(token)]
    assert token not in next(iter(cache.store))
    with pytest.raises(Exception, match="revoked"):
        await manager.verify_token(token)
