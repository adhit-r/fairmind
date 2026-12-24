"""Search across one organisation's records for the app's "Search or ask" palette.

GET /search?org_id=&q=&limit=   systems, checks, findings, evidence and approved reports whose name or title
                                matches q, or whose id equals q; each row names its system. Members only.
"""

from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.routes.packs import _member
from database.connection import get_db
from src.application.services.governance_assurance_service import OrgMembership
from src.application.services.risk_review import pending_review
from src.application.services.system_assurance_report import REPORT_TYPE

router = APIRouter()

MIN_QUERY = 2

# Per group: (select, id column). Rows whose id equals q come first, then newest. :org is always bound.
# governance_risks has no org_id, so findings are scoped through their system.
_GROUPS = {
    "systems": (
        "SELECT s.id, s.name AS label, s.id AS system_id, s.name AS system_name, s.lifecycle_stage AS status, s.created_at AS at "
        "FROM governance_ai_systems s WHERE s.org_id = :org AND (s.id = :q OR s.name ILIKE :like)",
        "s.id",
    ),
    "checks": (
        "SELECT r.id, p.name AS label, r.system_id, s.name AS system_name, "
        "CASE WHEN r.overall_verdict = 'insufficient' THEN r.technical_status ELSE r.overall_verdict END AS status, r.created_at AS at "
        "FROM governance_evaluation_runs r JOIN governance_ai_systems s ON s.id = r.system_id AND s.org_id = r.org_id "
        "JOIN governance_evaluation_plans p ON p.id = r.plan_id AND p.org_id = r.org_id "
        "WHERE r.org_id = :org AND (r.id = :q OR p.name ILIKE :like)",
        "r.id",
    ),
    "findings": (
        "SELECT f.id, f.title AS label, f.system_id, s.name AS system_name, f.status, f.created_at AS at, "
        "f.updated_at, CASE WHEN f.status = 'acceptance_pending' THEN f.metadata_json END AS proposal "
        "FROM governance_risks f JOIN governance_ai_systems s ON s.id = f.system_id "
        "WHERE s.org_id = :org AND (f.id = :q OR f.title ILIKE :like)",
        "f.id",
    ),
    "evidence": (
        "SELECT e.id, COALESCE(e.title, e.evidence_type) AS label, e.system_id, s.name AS system_name, e.status, e.created_at AS at "
        "FROM governance_evidence e JOIN governance_ai_systems s ON s.id = e.system_id AND s.org_id = e.org_id "
        "WHERE e.org_id = :org AND (e.id = :q OR e.title ILIKE :like)",
        "e.id",
    ),
    "reports": (
        "SELECT a.id, a.title AS label, a.system_id, s.name AS system_name, 'approved' AS status, a.created_at AS at "
        "FROM governance_audit_reports a JOIN governance_ai_systems s ON s.id = a.system_id AND s.org_id = a.org_id "
        "WHERE a.org_id = :org AND a.report_type = :report_type AND a.approved_at IS NOT NULL AND (a.id = :q OR a.title ILIKE :like)",
        "a.id",
    ),
}


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.get("/search")
def search(
    q: str = Query(default=""),
    limit: int = Query(default=5, ge=1, le=10),
    m: OrgMembership = Depends(_member),
    db: Session = Depends(get_db),
) -> Dict[str, List[Dict[str, Any]]]:
    q = q.strip()
    if len(q) < MIN_QUERY:
        return {name: [] for name in _GROUPS}
    params = {"org": m.org_id, "q": q, "like": _like(q), "report_type": REPORT_TYPE, "limit": limit}
    out: Dict[str, List[Dict[str, Any]]] = {}
    for name, (select, id_col) in _GROUPS.items():
        rows = db.execute(text(f"{select} ORDER BY (CASE WHEN {id_col} = :q THEN 0 ELSE 1 END), at DESC LIMIT :limit"), params).mappings()
        out[name] = []
        for r in rows:
            hit = {"id": r["id"], "label": r["label"], "systemId": r["system_id"], "systemName": r["system_name"], "status": r["status"]}
            if name == "findings" and r["proposal"] and (review := pending_review(r["proposal"])):
                hit.update(proposalId=review["proposalId"], updatedAt=r["updated_at"])
            out[name].append(hit)
    return out
