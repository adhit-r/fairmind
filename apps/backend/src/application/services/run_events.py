"""A workflow run's hash-chained events (``workflow_run_events``): the canonical form, export and a pure check.

Each event's hash is SHA-256 over ``canonical(...)``, which covers the previous event's hash, so a reader holding the
exported fields can recompute the chain without the database. The packs router writes events with ``canonical``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

GENESIS = "0" * 64


def canonical(run_id: str, seq: int, kind: str, step_id: Optional[str], payload: dict, created_at: str, prev_hash: str) -> str:
    return json.dumps(
        {"run_id": run_id, "seq": seq, "kind": kind, "step_id": step_id, "payload": payload, "created_at": created_at, "prev_hash": prev_hash},
        sort_keys=True,
        separators=(",", ":"),
    )


def export(db: Session, run_id: str) -> List[Dict[str, Any]]:
    """Every event of the run, oldest first, with every field its hash covers."""
    rows = db.execute(text("SELECT * FROM workflow_run_events WHERE run_id = :id ORDER BY seq"), {"id": run_id}).mappings().all()
    return [
        {"run_id": r["run_id"], "seq": r["seq"], "kind": r["kind"], "step_id": r["step_id"], "payload": json.loads(r["payload_json"]),
         "created_at": r["created_at"], "prev_hash": r["prev_hash"], "hash": r["hash"]}
        for r in rows
    ]


def check(run_id: str, events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Walk the exported chain from the start. brokenAt is the first seq that no longer links or matches, else None."""
    prev, broken = GENESIS, None
    for index, e in enumerate(events, start=1):
        rebuilt = canonical(e["run_id"], e["seq"], e["kind"], e["step_id"], e["payload"], e["created_at"], e["prev_hash"])
        if e["run_id"] != run_id or e["seq"] != index or e["prev_hash"] != prev or not hmac.compare_digest(str(e["hash"]), hashlib.sha256(rebuilt.encode()).hexdigest()):
            broken = e["seq"]
            break
        prev = e["hash"]
    return {"id": run_id, "events": len(events), "head": prev, "valid": broken is None, "brokenAt": broken}


def check_against_ledger(runs: List[Dict[str, Any]], ledger: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each run checked by check(), and against the head its completion put on the ledger. onLedger is True when the
    ledger head matches, False when it differs (the run fails), None when the run finished before runs were anchored."""
    anchors = {e["subject_id"]: e["payload"] for e in ledger if e["kind"] == "workflow_run.completed"}
    out = []
    for run in runs:
        result = check(run["id"], run["events"])
        anchor = anchors.get(run["id"])
        on_ledger = None if anchor is None else (anchor.get("head"), anchor.get("events")) == (result["head"], result["events"])
        out.append({**result, "onLedger": on_ledger, "valid": result["valid"] and on_ledger is not False})
    return out
