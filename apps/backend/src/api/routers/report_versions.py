"""Versions of a saved System Assurance Report, and who each approved version was delivered to.

GET  /reports/system-assurance/definitions/{definition_id}/versions   approved versions, newest first
GET  /reports/system-assurance/versions/{report_id}/deliveries         deliveries of one version
POST /reports/system-assurance/versions/{report_id}/deliveries         add an email recipient and send the PDF
POST /reports/system-assurance/deliveries/{delivery_id}/retry          send the same version again
POST /reports/system-assurance/versions/{report_id}/auditor-pack       create and share an auditor pack from it

A delivery never changes the approved report row.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from html import escape
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.routes.ai_governance import (
    SYSTEM_ASSURANCE_REPORT,
    _authenticated_actor,
    _caller_org,
    _enforce_org_scope,
    _find_system_assurance_definition,
    _require_report_access,
    _require_system_access,
    _serialize_audit_report_row,
)
from api.routes.evidence_packs import _require_org_mutator, ensure_report_link_available, insert_pack
from api.routes.reports import _export
from config.auth import TokenData, get_current_active_user
from database.connection import get_db
from src.application.services.evidence_pack_service import clause_frameworks, is_expired, new_share_token
from src.application.services.framework_catalog_service import CATALOGUE_STORE_KEYS
from src.application.services.system_assurance_report import report_revision

router = APIRouter(tags=["report-versions"], dependencies=[Depends(_enforce_org_scope)])

_BASE = "/reports/system-assurance"
_COLUMNS = "id, org_id, report_id, recipient, channel, status, reason, pack_id, attempted_at, delivered_at, created_by, created_at"
_NOT_IN_EMAIL = set(" \t\r\n,;<>")


def _is_email(value: str) -> bool:
    """One @, a dotted domain, no spaces or list separators. No regex: user input must not drive backtracking."""
    local, at, domain = value.partition("@")
    return (bool(at) and bool(local) and len(value) <= 254 and "@" not in domain and not _NOT_IN_EMAIL & set(value)
            and "." in domain and not domain.startswith(".") and not domain.endswith("."))


class RecipientRequest(BaseModel):
    email: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _delivery(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id, "reportId": row.report_id, "recipient": row.recipient, "channel": row.channel, "status": row.status,
        "reason": row.reason, "packId": row.pack_id, "attemptedAt": row.attempted_at, "deliveredAt": row.delivered_at,
        "createdBy": row.created_by, "createdAt": row.created_at,
    }


def _approved_version(db: Session, http: Request, report_id: str, current_user: TokenData) -> Any:
    row = _require_report_access(db, report_id, current_user)
    if row.report_type != SYSTEM_ASSURANCE_REPORT or row.org_id != _caller_org(http) or not row.approved_at:
        raise HTTPException(status_code=404, detail="Report not found")
    return row


def _counts(data_json: Optional[str]) -> Dict[str, int]:
    data = json.loads(data_json or "{}")
    return {key: len(data.get(key) or []) for key in ("controls", "evidence", "findings")}


@router.get(f"{_BASE}/definitions/{{definition_id}}/versions")
def list_report_versions(
    definition_id: str,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    org_id = _caller_org(http)
    definition = _find_system_assurance_definition(db, org_id, definition_id)
    if definition is None:
        raise HTTPException(status_code=404, detail="Report definition not found")
    _require_system_access(db, definition.system_id, current_user)
    rows = db.execute(
        text(
            "SELECT id, title, config_json, data_json, approved_by, approved_at FROM governance_audit_reports "
            "WHERE org_id = :org AND definition_id = :definition AND report_type = :type AND approved_at IS NOT NULL "
            "ORDER BY approved_at, id"
        ),
        {"org": org_id, "definition": definition_id, "type": SYSTEM_ASSURANCE_REPORT},
    ).fetchall()
    versions = []
    for number, row in enumerate(rows, start=1):
        config, data = json.loads(row.config_json or "{}"), json.loads(row.data_json or "{}")
        versions.append({
            "id": row.id, "number": number, "title": row.title, "dateFrom": config.get("dateFrom"), "dateTo": config.get("dateTo"),
            "evidenceAsOf": data.get("generatedAt"), "approvedBy": row.approved_by, "approvedAt": row.approved_at,
            "current": number == len(rows), "counts": _counts(row.data_json),
        })
    return list(reversed(versions))


@router.get(f"{_BASE}/versions/{{report_id}}/deliveries")
def list_deliveries(
    report_id: str,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    row = _approved_version(db, http, report_id, current_user)
    rows = db.execute(text(
        "SELECT d.*, p.share_token_hash IS NOT NULL AS has_link, p.share_expires_at "
        "FROM report_deliveries d LEFT JOIN governance_evidence_packs p ON p.id = d.pack_id AND p.org_id = d.org_id "
        "WHERE d.org_id = :org AND d.report_id = :id ORDER BY d.created_at, d.id"
    ), {"org": row.org_id, "id": report_id})
    deliveries = []
    for record in rows:
        delivery = _delivery(record)
        if record.channel == "auditor_pack":
            if not record.has_link:
                delivery["status"] = "revoked"
            elif is_expired(record.share_expires_at):
                delivery["status"] = "expired"
        deliveries.append(delivery)
    return deliveries


def _send_pdf(db: Session, row: Any, recipient: str, current_user: TokenData) -> Optional[str]:
    """Email the approved PDF of this exact version. Returns None when sent, else why not."""
    from src.application.services.api_boundary_dependencies import email_service

    if not email_service.api_key:
        return "Email is not configured"
    pdf = _export(row.id, "pdf", current_user, db).body
    report = _serialize_audit_report_row(row)
    title = escape(row.title)
    html = (
        "<div style=\"font-family:Inter,Arial,sans-serif;max-width:560px;margin:0 auto;padding:28px;color:#15171a\">"
        f"<h1 style=\"font-size:20px;font-weight:600;margin:0 0 16px\">{title}</h1>"
        f"<p>The approved System Assurance Report for {escape(report['data']['system']['name'])} is attached as a PDF.</p>"
        f"<p>Approved {escape(row.approved_at[:10])} by {escape(row.approved_by or 'a reviewer')}.</p></div>"
    )
    return asyncio.run(email_service.send_report_pdf(recipient, f"{row.title}: approved report", html, f"system-assurance-{row.id}.pdf", pdf))


def _attempt(db: Session, delivery_id: str, row: Any, recipient: str, current_user: TokenData) -> Any:
    try:
        reason = _send_pdf(db, row, recipient, current_user)
    except HTTPException as error:
        reason = str(error.detail)
    except Exception:
        reason = "The report could not be sent"
    now = _now()
    db.execute(
        text("UPDATE report_deliveries SET status = :status, reason = :reason, attempted_at = :now, delivered_at = :delivered WHERE id = :id"),
        {"status": "failed" if reason else "delivered", "reason": reason, "now": now, "delivered": None if reason else now, "id": delivery_id},
    )
    db.commit()
    return db.execute(text(f"SELECT {_COLUMNS} FROM report_deliveries WHERE id = :id"), {"id": delivery_id}).one()


@router.post(f"{_BASE}/versions/{{report_id}}/deliveries")
def add_recipient(
    report_id: str,
    body: RecipientRequest,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    row = _approved_version(db, http, report_id, current_user)
    _require_org_mutator(db, row.org_id, current_user)
    email = body.email.strip()
    if not _is_email(email):
        raise HTTPException(status_code=422, detail="Enter a valid email address")
    delivery_id = str(uuid.uuid4())
    created = db.execute(
        text(
            "INSERT INTO report_deliveries (id, org_id, report_id, recipient, channel, status, created_by, created_at) "
            "VALUES (:id, :org, :report, :recipient, 'email', 'waiting', :actor, :now) "
            "ON CONFLICT (org_id, report_id, lower(recipient)) WHERE channel = 'email' DO NOTHING"
        ),
        {"id": delivery_id, "org": row.org_id, "report": report_id, "recipient": email, "actor": _authenticated_actor(current_user), "now": _now()},
    )
    if created.rowcount == 0:
        db.rollback()
        raise HTTPException(status_code=409, detail="This address is already a recipient of this version")
    db.commit()
    return _delivery(_attempt(db, delivery_id, row, email, current_user))


@router.post(f"{_BASE}/deliveries/{{delivery_id}}/retry")
def retry_delivery(
    delivery_id: str,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    delivery = db.execute(
        text(f"SELECT {_COLUMNS} FROM report_deliveries WHERE id = :id AND org_id = :org"), {"id": delivery_id, "org": _caller_org(http)}
    ).one_or_none()
    if delivery is None:
        raise HTTPException(status_code=404, detail="Delivery not found")
    row = _approved_version(db, http, delivery.report_id, current_user)
    _require_org_mutator(db, row.org_id, current_user)
    if delivery.channel != "email" or delivery.status != "failed":
        raise HTTPException(status_code=409, detail="Only a failed email delivery can be retried")
    return _delivery(_attempt(db, delivery_id, row, delivery.recipient, current_user))


@router.post(f"{_BASE}/versions/{{report_id}}/auditor-pack")
def send_as_auditor_pack(
    report_id: str,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    row = _approved_version(db, http, report_id, current_user)
    _require_org_mutator(db, row.org_id, current_user)
    report = _serialize_audit_report_row(row)
    if not row.sha256 or report_revision(row.title, report["config"], report["data"], row.narrative) != row.sha256:
        raise HTTPException(status_code=409, detail="The approved report no longer matches its hash. Review a new version before sharing.")
    key = report["data"].get("framework", {}).get("key")
    framework = next((code for code, stored in CATALOGUE_STORE_KEYS.items() if stored == key), key)
    if framework not in {f["key"] for f in clause_frameworks()}:
        raise HTTPException(status_code=422, detail="This framework has no auditor pack mapping. Download the approved report instead.")

    ensure_report_link_available(db, row.org_id, row.id)

    # Standalone inspection packs use live records and a full organisation ledger.
    # An approved report is a bounded snapshot. Use v2 canonical hashing without a ledger.
    actor, now = _authenticated_actor(current_user), _now()
    manifest = {
        "version": 2, "title": f"{row.title}: approved report", "createdBy": actor, "createdAt": now,
        "frameworks": [framework], "systems": [], "approvedReport": report,
    }
    share = new_share_token()
    pack_id = insert_pack(db, row.org_id, [row.system_id], manifest, share=share)
    delivery_id = str(uuid.uuid4())
    db.execute(
        text(
            "INSERT INTO report_deliveries (id, org_id, report_id, recipient, channel, status, pack_id, attempted_at, created_by, created_at) "
            "VALUES (:id, :org, :report, 'Auditor pack link', 'auditor_pack', 'shared', :pack, :now, :actor, :now)"
        ),
        {"id": delivery_id, "org": row.org_id, "report": report_id, "pack": pack_id, "now": now, "actor": actor},
    )
    db.commit()
    created = db.execute(text(f"SELECT {_COLUMNS} FROM report_deliveries WHERE id = :id"), {"id": delivery_id}).one()
    return {"delivery": _delivery(created), "packId": pack_id, "token": share["token"], "expiresAt": share["expiresAt"]}
