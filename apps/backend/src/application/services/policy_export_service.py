"""Published Policy Centre records for an auditor pack."""

from __future__ import annotations

import json
from collections import Counter
from itertools import groupby
from operator import itemgetter
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


class PolicyExportError(ValueError):
    """There is no trustworthy published snapshot for a policy."""


# Revisions replace the working copy, including its approval fields. Only the
# immutable snapshots belong in a pack. Leave the join open so we can detect
# missing versions instead of silently exporting an empty policy section.
_PUBLICATIONS = text("""
    SELECT p.id AS policy_id, p.published_version, p.status, p.created_at,
           CASE WHEN p.version = p.published_version THEN p.owner END AS owner,
           CASE WHEN p.version = p.published_version THEN p.approved_at END AS approved_at,
           v.id, v.version, v.name, v.summary, v.rules_json, v.approved_by, v.published_by, v.published_at,
           (SELECT count(*) FROM org_policy_acknowledgements a
            WHERE a.org_id = p.org_id AND a.policy_id = p.id AND a.version = v.version) AS acknowledged_count
    FROM org_policies p
    LEFT JOIN org_policy_versions v ON v.org_id = p.org_id AND v.policy_id = p.id
    WHERE p.org_id = :org AND (p.published_version IS NOT NULL OR p.status = 'published' OR v.id IS NOT NULL)
    ORDER BY p.created_at, p.id, v.version
""")

# One run can cover many rules. Keep the entire most recent run for each
# selected system and snapshot, never the detail text containing raw facts.
_RESULTS = text("""
    SELECT policy_id, system_id, run_id, rule_id, outcome, severity, enforcement, evaluated_at
    FROM (
        SELECT e.*, dense_rank() OVER (
            PARTITION BY e.policy_id, e.system_id ORDER BY e.evaluated_at DESC, e.run_id DESC
        ) AS recency
        FROM org_policy_evaluations e
        JOIN org_policy_versions v ON v.org_id = e.org_id AND v.policy_id = e.policy_id AND v.version = e.policy_version
        WHERE e.org_id = :org AND v.id = ANY(:snapshots) AND e.system_id = ANY(:systems)
    ) ranked
    WHERE recency = 1
    ORDER BY policy_id, system_id, rule_id
""")


def published_policies(db: Session, org_id: str, system_ids: list[str]) -> list[dict[str, Any]]:
    """Export published versions (including retired history) and scoped rule outcomes without re-running enforcement."""
    policies: dict[str, dict[str, Any]] = {}
    expected_rules: dict[str, Counter[tuple[str, str, str]]] = {}
    snapshots = []
    rows = db.execute(_PUBLICATIONS, {"org": org_id})
    for policy_id, publications in groupby(rows, key=lambda row: row.policy_id):
        history = list(publications)
        current = history[-1]
        # Revisions start at 1 and only a published version can be revised.
        # A gap would silently drop that version's acknowledgements.
        if current.id is None or current.version != current.published_version or any(
            row.version != number for number, row in enumerate(history, start=1)
        ):
            raise PolicyExportError("Cannot export policies. A published version is missing or inconsistent.")
        snapshots.append(current.id)
        rules = json.loads(current.rules_json)
        expected_rules[policy_id] = Counter((r["id"], r["severity"], r["enforcement"]) for r in rules)
        frameworks = sorted({ref.split(":", 1)[0] for rule in rules for ref in rule.get("controls", [])})
        policies[policy_id] = {
            "source": "policy_centre",
            "id": policy_id,
            "name": current.name,
            "framework": ", ".join(frameworks),
            "description": current.summary,
            "version": current.version,
            "status": "retired" if current.status == "retired" else "published",
            "owner": current.owner,
            "reviewer": None,
            "approver": current.approved_by,
            "approved_at": current.approved_at,
            "published_at": current.published_at,
            "created_at": current.created_at,
            "updated_at": current.published_at,
            "acknowledged_count": current.acknowledged_count,
            "versions": [
                {
                    "id": v.id, "version": v.version, "name": v.name, "description": v.summary, "status": "published",
                    "approver": v.approved_by, "changed_by": v.published_by, "change_summary": None,
                    "published_at": v.published_at, "created_at": v.published_at, "acknowledged_count": v.acknowledged_count,
                }
                for v in history
            ],
            "rule_results": [],
        }
    if snapshots and system_ids:
        params = {"org": org_id, "systems": system_ids, "snapshots": snapshots}
        rows = db.execute(_RESULTS, params).mappings()
        # A system may have no run yet. Each recorded run includes every
        # published rule exactly once, even when its outcome is not_applicable.
        for (policy_id, _), run in groupby(rows, key=itemgetter("policy_id", "system_id")):
            results = [dict(row) for row in run]
            actual = Counter((r["rule_id"], r["severity"], r["enforcement"]) for r in results)
            if actual != expected_rules[policy_id]:
                raise PolicyExportError("Cannot export policies. The latest enforcement run does not match its published rules.")
            for result in results:
                del result["policy_id"]
            policies[policy_id]["rule_results"].extend(results)
    return list(policies.values())
