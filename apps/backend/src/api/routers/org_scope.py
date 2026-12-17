"""Tenant guards for routers that sit outside ai_governance.

Two levels, both built on the helpers ai_governance already defines:

* ``get_current_active_user`` alone: stateless compute that stores and reads
  nothing tenant-specific (the caller only has to be signed in).
* ``org_member`` / ``org_mutator``: anything that stores, lists or reads tenant
  data. The caller must be an active member of the organisation their token
  names, and any system or workspace id in the request must belong to it.
"""

from __future__ import annotations

from typing import Optional

from fastapi import Depends, HTTPException, Query, Request, WebSocket, WebSocketException
from starlette.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.orm import Session

# org_member and org_mutator live in ai_governance, next to the helpers they use,
# so that router can depend on them without importing this module back.
from api.routes.ai_governance import (
    _caller_org,
    _enforce_org_scope,
    _ensure_tables,
    _membership,
    _resolve_caller_org,
    org_member,
    org_mutator,
)
from config.auth import TokenData, TokenType, auth_manager, get_current_active_user
from database.connection import get_db
from src.application.services.governance_assurance_service import OrgMembership


async def org_claim(
    request: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> OrgMembership:
    """The organisation named by the caller's token, without re-reading membership.

    For routes that already trusted the token's org claim (core models); it is
    still a verified, signed claim, so the answer stays this caller's own tenant.
    """
    if getattr(request.state, "user", None) is None:
        request.state.user = current_user
    if not getattr(request.state, "org_id", None) and current_user.org_id:
        request.state.org_id = str(current_user.org_id)
    await _enforce_org_scope(request, db)
    user_id = getattr(current_user, "user_id", None) or getattr(request.state, "user_id", None)
    return OrgMembership(
        _caller_org(request), str(user_id), current_user.role.value, tuple(current_user.permissions)
    )


async def ws_member(
    websocket: WebSocket,
    token: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> OrgMembership:
    """``org_member`` for WebSockets: the bearer token comes from ``?token=`` or the Authorization header."""
    header = websocket.headers.get("authorization", "")
    raw = token or (header.split(" ", 1)[1] if header.lower().startswith("bearer ") else None)
    if not raw:
        raise WebSocketException(code=1008)
    try:
        user = await auth_manager.verify_token(raw)
    except Exception:
        raise WebSocketException(code=1008)
    if user.token_type == TokenType.REFRESH:
        raise WebSocketException(code=1008)
    websocket.state.user = user
    if user.org_id:
        websocket.state.org_id = str(user.org_id)
    try:
        # Queries off the event loop (see _enforce_org_scope).
        return await run_in_threadpool(_ws_membership, websocket, user, db)
    except HTTPException:
        raise WebSocketException(code=1008)


def _ws_membership(websocket: WebSocket, user: TokenData, db: Session) -> OrgMembership:
    _resolve_caller_org(websocket, db)
    return _membership(websocket, user, db)


def plain_id(column: str) -> str:
    """SQL text of a uuid or varchar id with dashes stripped, so ids compare the same on Postgres and SQLite."""
    if column not in ("id", "m.user_id", "m.org_id"):
        raise ValueError("Unsupported membership column")
    return f"REPLACE(CAST({column} AS TEXT), '-', '')"


# Ids of the active members of the organisation bound as :org_id, for tables that
# record a user (profiles, users) but no organisation.
ORG_MEMBER_USER_IDS = (
    f"SELECT {plain_id('m.user_id')} FROM org_members m "
    f"WHERE {plain_id('m.org_id')} = REPLACE(:org_id, '-', '') AND m.status = 'active'"
)


def tenant_key(org_id: str, ident: str) -> str:
    """Namespace an id held in a process-wide store so two tenants cannot collide or read each other."""
    return f"{org_id}/{ident}"


def untenant(org_id: str, key: Optional[str]) -> Optional[str]:
    """Inverse of ``tenant_key``; None when the key belongs to another tenant."""
    prefix = f"{org_id}/"
    if key is not None and key.startswith(prefix):
        return key[len(prefix):]
    return None


def refuse_foreign_system(db: Session, ident: str, org_id: str) -> None:
    """404 when ``ident`` is a registered AI system of another organisation.

    Ids that are not registered systems pass, like ``_enforce_org_scope``: callers
    may name models or runs the governance tables never saw.
    """
    _ensure_tables(db)
    row = db.execute(
        text("SELECT org_id FROM governance_ai_systems WHERE id = :id"), {"id": str(ident)}
    ).fetchone()
    if row is not None and str(row[0] or "") != str(org_id):
        raise HTTPException(status_code=404, detail="Not found")
