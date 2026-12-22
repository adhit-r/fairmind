"""Signed checkpoints of the ledger head: what someone who can write the database can and cannot hide.

Each test tampers with the stored chain the way a person with database access could, then checks it against
checkpoints an auditor kept outside the platform. The key is made fresh per test; it stands for the operator's key.
"""

import hashlib
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from src.application.services import ledger_service
from tests.test_packs_routes import PACKS, _org, tmp_database  # noqa: F401  (fixtures)

ORG = "org-a"


@pytest.fixture
def key():
    return Ed25519PrivateKey.generate()


def _chain(engine, n=5):
    db = sessionmaker(bind=engine)()
    for i in range(n):
        ledger_service.append(db, ORG, "thing.changed", "thing", "t1", "u1", {"i": i})
    db.commit()
    return db


def _rewrite_from(db, seq, payload):
    """Change one entry and recompute every hash after it, as someone with write access to the table could."""
    rows = ledger_service.export(db, ORG)
    prev = rows[seq - 2]["hash"] if seq > 1 else ledger_service.GENESIS
    for e in rows[seq - 1:]:
        if e["seq"] == seq:
            e["payload"] = payload
        canonical = ledger_service._canonical(ORG, e["seq"], e["kind"], e["subject_type"], e["subject_id"], e["actor"], e["payload"], e["created_at"], prev)
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        db.execute(
            text("UPDATE ledger_entries SET payload_json = :p, canonical_json = :c, prev_hash = :prev, hash = :h WHERE org_id = :o AND seq = :s"),
            {"p": json.dumps(e["payload"], sort_keys=True), "c": canonical, "prev": prev, "h": digest, "o": ORG, "s": e["seq"]},
        )
        prev = digest
    db.commit()


def test_an_untouched_chain_passes_its_checkpoints(tmp_database, key):
    with _chain(tmp_database) as db:
        cps = [ledger_service.checkpoint(db, ORG, key)]
        ledger_service.append(db, ORG, "thing.changed", "thing", "t1", "u1", {"i": 5})  # growth after a checkpoint is normal
        db.commit()
        result = ledger_service.verify(db, ORG, cps, ledger_service.public_jwk(key))
        assert result["valid"] and result["count"] == 6 and result["truncated"] == result["rewritten"] == result["untrusted"] == []


def test_a_cut_off_end_is_caught_only_with_a_checkpoint(tmp_database, key):
    with _chain(tmp_database) as db:
        cps = [ledger_service.checkpoint(db, ORG, key)]
        db.execute(text("DELETE FROM ledger_entries WHERE org_id = :o AND seq > 3"), {"o": ORG})
        db.commit()
        assert ledger_service.verify(db, ORG)["valid"]  # the chain alone still checks out
        result = ledger_service.verify(db, ORG, cps, ledger_service.public_jwk(key))
        assert not result["valid"] and result["truncated"] == [5] and result["brokenAt"] is None


def test_a_recomputed_chain_is_caught_only_with_a_checkpoint(tmp_database, key):
    with _chain(tmp_database) as db:
        early = ledger_service.sign_checkpoint(key, ORG, 3, ledger_service.export(db, ORG)[2]["hash"])
        cps = [early, ledger_service.checkpoint(db, ORG, key)]
        _rewrite_from(db, 2, {"i": 99})
        assert ledger_service.verify(db, ORG)["valid"]  # every link was recomputed
        result = ledger_service.verify(db, ORG, cps, ledger_service.public_jwk(key))
        assert not result["valid"] and result["rewritten"] == [3, 5] and result["truncated"] == []


def test_a_broken_link_is_still_caught(tmp_database, key):
    with _chain(tmp_database) as db:
        cps = [ledger_service.checkpoint(db, ORG, key)]
        db.execute(text("UPDATE ledger_entries SET payload_json = :p WHERE org_id = :o AND seq = 2"), {"p": '{"i":99}', "o": ORG})
        db.commit()
        result = ledger_service.verify(db, ORG, cps, ledger_service.public_jwk(key))
        assert not result["valid"] and result["brokenAt"] == 2 and result["rewritten"] == []
        with pytest.raises(ValueError):  # a broken chain is never signed
            ledger_service.checkpoint(db, ORG, key)


def test_a_checkpoint_not_signed_by_the_pinned_key_is_not_trusted(tmp_database, key):
    with _chain(tmp_database) as db:
        forged = ledger_service.checkpoint(db, ORG, Ed25519PrivateKey.generate())
        other_org = ledger_service.sign_checkpoint(key, "org-b", 1, ledger_service.GENESIS)
        edited = {**ledger_service.checkpoint(db, ORG, key), "seq": 2}
        result = ledger_service.verify(db, ORG, [forged, other_org, edited], ledger_service.public_jwk(key))
        assert not result["valid"] and result["untrusted"] == [5, 1, 2]


def test_out_of_scope_whoever_holds_the_key_can_rewrite_chain_and_checkpoints(tmp_database, key):
    """Out of scope, and documented in docs/ledger-trust-model.md: with the signing key, a rewritten chain and
    re-signed checkpoints pass. Detection rests on the key staying out of the attacker's hands and on the auditor
    keeping the checkpoints they were first given."""
    with _chain(tmp_database) as db:
        _rewrite_from(db, 2, {"i": 99})
        resigned = [ledger_service.checkpoint(db, ORG, key)]
        assert ledger_service.verify(db, ORG, resigned, ledger_service.public_jwk(key))["valid"]


def test_the_routes_sign_and_check_a_checkpoint(tmp_database, key, monkeypatch):
    _, client = _org(tmp_database)
    monkeypatch.delenv(ledger_service.CHECKPOINT_KEY_ENV, raising=False)
    assert client.post(f"{PACKS}/ledger/checkpoint").status_code == 503
    monkeypatch.setenv(ledger_service.CHECKPOINT_KEY_ENV, ledger_service._b64url(key.private_bytes_raw()))
    signed = client.post(f"{PACKS}/ledger/checkpoint")
    assert signed.status_code == 200, signed.text
    body = signed.json()
    assert body["publicKey"] == ledger_service.public_jwk(key) and "signature" in body["checkpoint"]
    checked = client.post(f"{PACKS}/ledger/verify", json={"checkpoints": [body["checkpoint"]], "publicKey": body["publicKey"]})
    assert checked.status_code == 200 and checked.json()["valid"], checked.text
