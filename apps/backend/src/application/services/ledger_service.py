"""The organisation's hash-chained ledger: one writer any feature can call, and one verifier.

Each entry's hash is SHA-256 over its own fields and the previous entry's hash, so changing or removing an entry
breaks every hash after it. append() runs in the caller's transaction (the caller commits), so an entry exists only if
the change it records does. Keep payloads to ids, hashes, counts and text: the ledger is permanent, so no names or emails, and no floats (a pack saved by a browser rewrites 1.0 as 1, which would break the hash).

The chain alone cannot show that its end was cut off or that the whole of it was recomputed: anyone who can write the
table can do either. A checkpoint is the head (org, seq, hash, time) signed with an Ed25519 key the database does not
hold; an auditor keeps checkpoints outside the platform and hands them back to check(). See docs/ledger-trust-model.md.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from src.infrastructure.security.ed25519_evidence_verifier import Ed25519EvidenceVerifier, EvidenceVerificationError

CHECKPOINT_KEY_ENV = "FAIRMIND_LEDGER_CHECKPOINT_KEY"  # base64url of a 32-byte Ed25519 seed; never stored in the database
GENESIS = "0" * 64
_TRIES = 5


def _canonical(org_id: str, seq: int, kind: str, subject_type: str, subject_id: str, actor: Optional[str], payload: Dict[str, Any], created_at: str, prev_hash: str) -> str:
    return json.dumps(
        {"org_id": org_id, "seq": seq, "kind": kind, "subject_type": subject_type, "subject_id": subject_id, "actor": actor,
         "payload": payload, "created_at": created_at, "prev_hash": prev_hash},
        sort_keys=True, separators=(",", ":"),
    )


def append(db: Session, org_id: str, kind: str, subject_type: str, subject_id: str, actor: Optional[str], payload: Dict[str, Any]) -> Dict[str, Any]:
    """Add the next entry to the organisation's chain in the caller's transaction. Caller commits.

    Two writers can pick the same seq; the unique index stops the second, which then reads the new head and tries again."""
    for _ in range(_TRIES):
        last = db.execute(text("SELECT seq, hash FROM ledger_entries WHERE org_id = :o ORDER BY seq DESC LIMIT 1"), {"o": org_id}).fetchone()
        seq, prev = (last[0] + 1, last[1]) if last else (1, GENESIS)
        created_at = datetime.now(timezone.utc).isoformat()
        canonical = _canonical(org_id, seq, kind, subject_type, subject_id, actor, payload, created_at, prev)
        entry = {"id": str(uuid.uuid4()), "seq": seq, "kind": kind, "hash": hashlib.sha256(canonical.encode()).hexdigest(), "prevHash": prev, "createdAt": created_at}
        try:
            with db.begin_nested():  # a lost race rolls back this insert only, not the caller's work
                db.execute(
                    text(
                        "INSERT INTO ledger_entries (id, org_id, seq, kind, subject_type, subject_id, actor, payload_json, canonical_json, prev_hash, hash, created_at) "
                        "VALUES (:id, :o, :seq, :kind, :st, :sid, :actor, :payload, :canonical, :prev, :hash, :at)"
                    ),
                    {"id": entry["id"], "o": org_id, "seq": seq, "kind": kind, "st": subject_type, "sid": subject_id, "actor": actor,
                     "payload": json.dumps(payload, sort_keys=True), "canonical": canonical, "prev": prev, "hash": entry["hash"], "at": created_at},
                )
            return entry
        except IntegrityError:
            continue
    raise RuntimeError("The ledger is busy; try again")


def entries(db: Session, org_id: str, subject_type: Optional[str] = None, subject_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM ledger_entries WHERE org_id = :o"
    params: Dict[str, Any] = {"o": org_id, "n": limit}
    if subject_type and subject_id:
        sql += " AND subject_type = :st AND subject_id = :sid"
        params.update(st=subject_type, sid=subject_id)
    rows = db.execute(text(sql + " ORDER BY seq DESC LIMIT :n"), params).mappings().all()
    return [
        {"seq": r["seq"], "kind": r["kind"], "subjectType": r["subject_type"], "subjectId": r["subject_id"], "actor": r["actor"],
         "payload": json.loads(r["payload_json"]), "prevHash": r["prev_hash"], "hash": r["hash"], "createdAt": r["created_at"]}
        for r in reversed(rows)
    ]


def export(db: Session, org_id: str) -> List[Dict[str, Any]]:
    """The whole chain with every field its hashes cover, oldest first, so a reader can recompute it without the database."""
    rows = db.execute(text("SELECT * FROM ledger_entries WHERE org_id = :o ORDER BY seq"), {"o": org_id}).mappings().all()
    return [
        {"org_id": r["org_id"], "seq": r["seq"], "kind": r["kind"], "subject_type": r["subject_type"], "subject_id": r["subject_id"], "actor": r["actor"],
         "payload": json.loads(r["payload_json"]), "created_at": r["created_at"], "prev_hash": r["prev_hash"], "hash": r["hash"]}
        for r in rows
    ]


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _checkpoint_bytes(cp: Dict[str, Any]) -> bytes:
    return json.dumps({k: cp[k] for k in ("org_id", "seq", "head", "at")}, sort_keys=True, separators=(",", ":")).encode()


def load_checkpoint_key() -> Optional[Ed25519PrivateKey]:
    """The signing key from the environment, or None when this deployment has none."""
    seed = os.environ.get(CHECKPOINT_KEY_ENV, "").strip()
    return Ed25519PrivateKey.from_private_bytes(base64.urlsafe_b64decode(seed + "=" * (-len(seed) % 4))) if seed else None


def public_jwk(key: Ed25519PrivateKey) -> Dict[str, str]:
    """The public half, in the JWK form Ed25519EvidenceVerifier takes; the auditor pins it once."""
    return {"kty": "OKP", "crv": "Ed25519", "x": _b64url(key.public_key().public_bytes_raw())}


def sign_checkpoint(key: Ed25519PrivateKey, org_id: str, seq: int, head: str) -> Dict[str, Any]:
    cp: Dict[str, Any] = {"org_id": org_id, "seq": seq, "head": head, "at": datetime.now(timezone.utc).isoformat()}
    return {**cp, "signature": _b64url(key.sign(_checkpoint_bytes(cp)))}


def checkpoint(db: Session, org_id: str, key: Ed25519PrivateKey) -> Dict[str, Any]:
    """Sign the current head. Refuses a broken chain, since signing it would vouch for the break."""
    result = verify(db, org_id)
    if not result["valid"]:
        raise ValueError(f"The ledger is broken at seq {result['brokenAt']}; not signing it")
    return sign_checkpoint(key, org_id, result["count"], result["head"])


def _against_checkpoints(chain: List[Dict[str, Any]], checkpoints: List[Dict[str, Any]], jwk: Dict[str, Any]) -> Dict[str, List[int]]:
    """truncated: checkpoints past the chain's end. rewritten: checkpoints whose seq now has another hash.
    untrusted: checkpoints whose signature or org does not match (seq, or None if it has none)."""
    hashes = {0: GENESIS, **{e["seq"]: e["hash"] for e in chain}}  # seq 0 is the empty chain
    orgs = {e["org_id"] for e in chain}
    found: Dict[str, List[int]] = {"truncated": [], "rewritten": [], "untrusted": []}
    for cp in checkpoints:
        try:
            Ed25519EvidenceVerifier()(signing_input=_checkpoint_bytes(cp), signature_b64url=cp["signature"], public_jwk=jwk)
            if orgs - {cp["org_id"]}:
                raise EvidenceVerificationError("checkpoint is for another organisation")
            seq = int(cp["seq"])
        except (EvidenceVerificationError, KeyError, TypeError, ValueError):
            found["untrusted"].append(cp.get("seq") if isinstance(cp, dict) else None)
            continue
        if seq > len(chain):
            found["truncated"].append(seq)
        elif hashes.get(seq) != cp["head"]:
            found["rewritten"].append(seq)
    return found


def check(chain: List[Dict[str, Any]], checkpoints: Optional[List[Dict[str, Any]]] = None, jwk: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Pure walk of an exported chain from the start. brokenAt is the first seq that no longer matches, else None.

    Given signed checkpoints and the public key they were signed with, it also reports a cut-off end (truncated) and
    a recomputed chain (rewritten) at or before the last checkpoint; either makes the chain invalid."""
    prev, broken = GENESIS, None
    for index, e in enumerate(chain, start=1):
        rebuilt = _canonical(e["org_id"], e["seq"], e["kind"], e["subject_type"], e["subject_id"], e["actor"], e["payload"], e["created_at"], e["prev_hash"])
        if e["seq"] != index or e["prev_hash"] != prev or hashlib.sha256(rebuilt.encode()).hexdigest() != e["hash"]:
            broken = e["seq"]
            break
        prev = e["hash"]
    result: Dict[str, Any] = {"valid": broken is None, "count": len(chain), "head": prev, "brokenAt": broken}
    if checkpoints is None:
        return result
    if jwk is None:
        raise ValueError("Checking checkpoints needs the public key they were signed with")
    found = _against_checkpoints(chain, checkpoints, jwk)
    return {**result, **found, "valid": result["valid"] and not any(found.values())}


def verify(db: Session, org_id: str, checkpoints: Optional[List[Dict[str, Any]]] = None, jwk: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The stored chain, checked from the start, including that each stored canonical form is the one its fields give."""
    rows = db.execute(text("SELECT seq, canonical_json FROM ledger_entries WHERE org_id = :o ORDER BY seq"), {"o": org_id}).all()
    chain = export(db, org_id)
    result = check(chain, checkpoints, jwk)
    if result["valid"]:
        for e, (_, stored) in zip(chain, rows):
            if stored != _canonical(e["org_id"], e["seq"], e["kind"], e["subject_type"], e["subject_id"], e["actor"], e["payload"], e["created_at"], e["prev_hash"]):
                return {**result, "valid": False, "brokenAt": e["seq"]}
    return result
