"""Identifiers shared by finding decisions, review links and the review queue."""

import json


def proposal_id(pending: object) -> str | None:
    if not isinstance(pending, dict):
        return None
    # Older records predate proposal IDs. A timestamp is their original review key.
    value = pending.get("proposalId") or pending.get("proposedAt")
    return value if isinstance(value, str) and value and value == value.strip() else None


def pending_review(metadata: str | None) -> dict[str, str] | None:
    """Expose only review identifiers in registers, never the full decision notes."""
    try:
        data = json.loads(metadata or "{}")
    except (TypeError, ValueError):
        return None
    pending = data.get("pendingAcceptance") if isinstance(data, dict) else None
    key = proposal_id(pending)
    if not key:
        return None
    actor = pending.get("proposedById")
    return {"proposalId": key, "proposedById": actor if isinstance(actor, str) else ""}
