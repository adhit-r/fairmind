"""The CLI's offline verifier (apps/cli) and the backend's give the same verdicts on the same pack.

The CLI cannot depend on the backend, so it carries its own copy of the ledger, checkpoint and run-chain checks.
Each case below builds a real pack, tampers with it the way someone with database access could, and runs both.
"""

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy.orm import sessionmaker

from src.application.services import ledger_service
from src.application.services.evidence_pack_service import build_manifest, manifest_digest, verify_manifest
from tests.test_packs_routes import _decide, _installed_org, _submit, _to_gate, tmp_database  # noqa: F401  (fixture)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "cli"))
from fairmind_cli.main import verify_pack  # noqa: E402

VERDICTS = ("truncated", "rewritten", "untrusted", "brokenAt")


@pytest.fixture
def pack(tmp_database):
    org_id, client = _installed_org(tmp_database)
    run = _to_gate(client)
    run = _decide(client, run, "approve", "ok")
    while run["status"] != "done":
        run = _submit(client, run)
    with sessionmaker(bind=tmp_database)() as db:
        for i in range(4):
            ledger_service.append(db, str(org_id), "thing.changed", "thing", "t1", "u1", {"i": i})
        db.commit()
        manifest = build_manifest(db, org_id=str(org_id), title="Cross-check", frameworks=[], systems=[], created_by=None)
    assert manifest["organisation"]["workflows"][0]["events"] and any(e["kind"] == "workflow_run.completed" for e in manifest["ledger"])
    return manifest


def _rechain_from(chain, seq):
    prev = chain[seq - 2]["hash"] if seq > 1 else ledger_service.GENESIS
    for e in chain[seq - 1:]:
        e["prev_hash"] = prev
        e["hash"] = prev = hashlib.sha256(ledger_service._canonical(
            e["org_id"], e["seq"], e["kind"], e["subject_type"], e["subject_id"], e["actor"], e["payload"], e["created_at"], prev).encode()).hexdigest()


def _both(manifest, checkpoints, jwk):
    backend = verify_manifest(manifest, manifest_digest(manifest))
    backend_ledger = ledger_service.check(manifest["ledger"], checkpoints, jwk)
    cli = verify_pack(json.loads(json.dumps({"manifest": manifest, "manifestHash": manifest_digest(manifest)})), checkpoints, jwk)
    assert {k: backend_ledger[k] for k in VERDICTS} == {k: cli["ledger"][k] for k in VERDICTS}
    assert backend_ledger["valid"] == cli["ledger"]["intact"]
    assert [(r["id"], r["valid"], r["brokenAt"], r["head"], r["onLedger"]) for r in backend["runs"]] == [(r["id"], r["intact"], r["brokenAt"], r["head"], r["onLedger"]) for r in cli["runs"]]
    assert (backend["intact"] and backend_ledger["valid"]) == cli["intact"]
    return cli


def test_both_verifiers_agree_on_every_verdict(pack):
    key, other = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    jwk, org = ledger_service.public_jwk(key), pack["ledger"][0]["org_id"]
    chain = pack["ledger"]
    cps = [ledger_service.sign_checkpoint(key, org, 2, chain[1]["hash"]), ledger_service.sign_checkpoint(key, org, len(chain), chain[-1]["hash"])]

    assert _both(pack, cps, jwk)["intact"]  # valid

    cut = copy.deepcopy(pack)
    cut["ledger"] = cut["ledger"][:2]
    assert _both(cut, cps, jwk)["ledger"]["truncated"] == [len(chain)]

    rewritten = copy.deepcopy(pack)
    rewritten["ledger"][0]["payload"] = {"i": 99}
    _rechain_from(rewritten["ledger"], 1)
    assert _both(rewritten, cps, jwk)["ledger"]["rewritten"] == [2, len(chain)]

    untrusted = [ledger_service.sign_checkpoint(other, org, 2, chain[1]["hash"]), {**cps[1], "head": "0" * 64},
                 ledger_service.sign_checkpoint(key, "another-org", 1, chain[0]["hash"]), "not a checkpoint"]
    assert _both(pack, untrusted, jwk)["ledger"]["untrusted"] == [2, len(chain), 1, None]
    assert _both(pack, cps, {"kty": "OKP", "crv": "Ed25519", "x": "short"})["ledger"]["untrusted"] == [2, len(chain)]

    broken_link = copy.deepcopy(pack)
    broken_link["ledger"][1]["payload"] = {"i": 42}
    assert _both(broken_link, cps, jwk)["ledger"]["brokenAt"] == 2

    from src.application.services.run_events import canonical
    run_recomputed = copy.deepcopy(pack)
    prev = "0" * 64
    for e in run_recomputed["organisation"]["workflows"][0]["events"]:
        e["payload"]["mode"] = e["payload"].get("mode") and "rules"
        e["prev_hash"] = prev
        e["hash"] = prev = hashlib.sha256(canonical(e["run_id"], e["seq"], e["kind"], e["step_id"], e["payload"], e["created_at"], prev).encode()).hexdigest()
    assert _both(run_recomputed, cps, jwk)["runs"][0]["onLedger"] is False

    run_changed = copy.deepcopy(pack)
    run_changed["organisation"]["workflows"][0]["events"][1]["payload"]["submittedBy"] = "someone-else"
    assert _both(run_changed, cps, jwk)["runs"][0]["brokenAt"] == 2
