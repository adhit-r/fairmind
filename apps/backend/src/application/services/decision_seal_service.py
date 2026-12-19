"""Seal a system's evidence when a release decision is recorded, and verify it later.

Each evidence row hashes to SHA-256 over its stable fields; the chain head folds those
hashes in creation order. A seal stores the head and every entry, so verification can
say exactly which record changed or disappeared after the decision. Records added
after the decision do not break the seal; they are counted.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from src.application.services import ledger_service

_EVIDENCE_SQL = (
    "SELECT id, evidence_type, title, source, content_json, confidence, status, metadata_json, created_at "
    "FROM governance_evidence WHERE system_id = :system_id ORDER BY created_at ASC, id ASC"
)


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def entry_hash(record: Dict[str, Any]) -> str:
    """SHA-256 over an evidence record's stable fields, as evidence_records returns them."""
    confidence = record.get("confidence")
    return _digest({
        "id": record.get("id"), "type": record.get("type"), "title": record.get("title"), "source": record.get("source"), "content": record.get("content"),
        "confidence": None if confidence is None else float(confidence), "status": record.get("status"), "metadata": record.get("metadata"),
        "created_at": record.get("createdAt"),
    })


def evidence_records(db: Session, system_id: str) -> List[Dict[str, Any]]:
    """Every evidence record with the fields its hash covers (content and metadata as stored text), so a reader can recompute it."""
    rows = db.execute(text(_EVIDENCE_SQL), {"system_id": system_id}).fetchall()
    records = [
        {"id": r[0], "type": r[1], "title": r[2], "source": r[3], "content": r[4], "confidence": None if r[5] is None else float(r[5]),
         "status": r[6], "metadata": r[7], "createdAt": str(r[8])}
        for r in rows
    ]
    return [{**rec, "hash": entry_hash(rec)} for rec in records]


def evidence_entries(db: Session, system_id: str) -> List[Dict[str, Any]]:
    return [{k: rec[k] for k in ("id", "type", "hash", "createdAt")} for rec in evidence_records(db, system_id)]


def chain_head(entries: List[Dict[str, Any]]) -> str:
    head = hashlib.sha256(b"fairmind-evidence-chain-v1").hexdigest()
    for entry in entries:
        head = hashlib.sha256(f"{head}:{entry['hash']}".encode()).hexdigest()
    return head


def _applicability_evidence_id(db: Session, system_id: str, entries: List[Dict[str, Any]]) -> Optional[str]:
    """The decision in force is the one the system record names, never the newest row of its type;
    it is sealed only when it is one of this system's applicability_decision rows."""
    raw = db.execute(text("SELECT metadata_json FROM governance_ai_systems WHERE id = :id"), {"id": system_id}).scalar()
    try:
        metadata = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return None
    record = metadata.get("applicability") if isinstance(metadata, dict) else None
    evidence_id = record.get("evidenceId") if isinstance(record, dict) else None
    return evidence_id if any(e["id"] == evidence_id and e["type"] == "applicability_decision" for e in entries) else None


def seal_decision(db: Session, *, system_id: str, request_id: str, decision_id: str, decision: str, sealed_by: Optional[str], gate: Dict[str, Any], actor_id: Optional[str] = None) -> Dict[str, Any]:
    entries = evidence_entries(db, system_id)
    # Never infer the version of an earlier decision from today's system.
    org_id, version = db.execute(
        text("SELECT org_id, version FROM governance_ai_systems WHERE id = :id"), {"id": system_id}
    ).one()
    gate_summary = {
        "systemVersion": version,
        "verdict": gate.get("verdict"), "confidence": gate.get("confidence"),
        "checks": [{"key": c.get("key"), "state": c.get("state"), "confidence": c.get("confidence")} for c in gate.get("checks", [])],
        "riskTier": gate.get("riskTier"),
        # The tier the verdict was computed on; the stored tier when the gate carries no explanation.
        "effectiveTier": (gate.get("explain") or {}).get("effectiveTier", gate.get("riskTier")),
        "reasons": gate.get("reasons", []),
        # The tier and frameworks decision in force, as metadata.applicability names it.
        "applicabilityEvidenceId": _applicability_evidence_id(db, system_id, entries),
    }
    row = {
        "id": str(uuid.uuid4()), "system_id": system_id, "request_id": request_id, "decision_id": decision_id, "decision": decision,
        "chain_head": chain_head(entries), "evidence_count": len(entries), "entries_json": json.dumps(entries), "gate_json": json.dumps(gate_summary),
        "sealed_by": sealed_by, "created_at": datetime.now(timezone.utc).isoformat(),
    }
    db.execute(
        text(
            "INSERT INTO governance_decision_seals (id, system_id, request_id, decision_id, decision, chain_head, evidence_count, entries_json, gate_json, sealed_by, created_at) "
            "VALUES (:id, :system_id, :request_id, :decision_id, :decision, :chain_head, :evidence_count, :entries_json, :gate_json, :sealed_by, :created_at)"
        ),
        row,
    )
    # The same transaction as the seal: a decision is on the organisation's ledger exactly when it is sealed.
    # sealed_by can be an email address, so the ledger takes the internal id instead.
    if org_id:
        ledger_service.append(
            db, org_id, f"release.{decision}", "ai_system", system_id, actor_id,
            {"sealId": row["id"], "chainHead": row["chain_head"], "evidenceCount": row["evidence_count"], "gateVerdict": gate_summary["verdict"]},
        )
    return _serialize(row, entries, evidence_entries(db, system_id))


def verify(sealed: List[Dict[str, Any]], current: List[Dict[str, Any]]) -> Dict[str, Any]:
    now = {e["id"]: e["hash"] for e in current}
    changed = [e["id"] for e in sealed if e["id"] in now and now[e["id"]] != e["hash"]]
    missing = [e["id"] for e in sealed if e["id"] not in now]
    sealed_ids = {e["id"] for e in sealed}
    added = [e["id"] for e in current if e["id"] not in sealed_ids]
    return {"status": "intact" if not changed and not missing else "broken", "changed": changed, "missing": missing, "addedSince": len(added)}


def _serialize(row: Dict[str, Any], sealed: List[Dict[str, Any]], current: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "id": row["id"], "systemId": row["system_id"], "requestId": row["request_id"], "decisionId": row["decision_id"], "decision": row["decision"],
        "evidenceIds": [entry["id"] for entry in sealed],
        "chainHead": row["chain_head"], "evidenceCount": row["evidence_count"], "gate": json.loads(row["gate_json"] or "{}"),
        "sealedBy": row["sealed_by"], "createdAt": row["created_at"], "verification": verify(sealed, current),
    }


def list_seals(db: Session, system_id: str) -> List[Dict[str, Any]]:
    rows = db.execute(
        text("SELECT id, system_id, request_id, decision_id, decision, chain_head, evidence_count, entries_json, gate_json, sealed_by, created_at FROM governance_decision_seals WHERE system_id = :system_id ORDER BY created_at DESC"),
        {"system_id": system_id},
    ).fetchall()
    current = evidence_entries(db, system_id)
    keys = ("id", "system_id", "request_id", "decision_id", "decision", "chain_head", "evidence_count", "entries_json", "gate_json", "sealed_by", "created_at")
    return [_serialize(dict(zip(keys, r)), json.loads(r[7] or "[]"), current) for r in rows]
