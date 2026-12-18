"""Organization-scoped framework assignment operations."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.governance_models import (
    GovernanceAISystem,
    GovernanceControlAssessment,
    GovernanceControlDefinition,
    GovernanceControlEvidence,
    GovernanceEvidence,
    GovernanceEvidenceRun,
    GovernanceFrameworkAssignment,
    GovernanceFrameworkVersion,
    GovernanceWorkspace,
)
from database.models import OrganizationMember, OrganizationRole


MUTATION_PERMISSION = "model:write"
MAX_ORG_ROLE_PERMISSIONS = 64
MAX_ORG_ROLE_PERMISSION_LENGTH = 128
_ORG_ROLE_PERMISSION_PATTERN = re.compile(
    r"^[a-z][a-z0-9_-]*(?::[a-z][a-z0-9_-]*)*$"
)
LEGACY_ROLE_DELEGATION_BLOCKED_PERMISSIONS = frozenset(
    {
        "evaluation:trust:admin",
        "evaluation:worker",
        "evaluation:separation:override",
    }
)
_NON_HUMAN_ORG_ROLE_PERMISSIONS = frozenset(
    {
        "evaluation:worker",
        "evaluation:separation:override",
    }
)
_CONTROL_STATUSES = {"not_started", "partial", "ready_for_review", "accepted", "rejected"}
_APPLICABILITY = {"applicable", "not_applicable", "pending"}
_MAPPING_STATES = {"candidate", "accepted", "rejected"}
_ASSURANCE_SOURCES = {"fairmind_internal", "company_integration", "manual", "third_party"}
_SENSITIVE_OUTPUT_KEYS = {"rawoutput", "rawoutputs", "prompt", "prompts", "completion", "completions", "reasoning", "chainofthought"}
MAX_SUMMARY_BYTES = 64 * 1024
MAX_ARTIFACT_REFERENCES_BYTES = 64 * 1024
# Deliberately empty until a deployment declares stable evaluation tags.  This
# avoids inferring controls from free-form result text.
EVALUATION_TAG_CONTROL_IDS: dict[str, tuple[str, ...]] = {}


class EvidenceRunConflictError(ValueError):
    """Raised when an immutable source-run identity changes content."""


class EvidenceMappingConflictError(ValueError):
    """Raised when a reviewer submits a stale mapping version."""


@dataclass(frozen=True)
class OrgMembership:
    org_id: str
    user_id: str
    role: str
    permissions: tuple[str, ...]


CATALOGUE_RUN_SCHEMA = "fairmind-catalogue-1"  # schema_version of a catalogue evaluation run (evaluation_runs._store_run); no Passport


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def member_user_matches(column, user_uuid: uuid.UUID):
    """Match a varchar user id stored either dashed or as plain hex."""
    return column.in_([str(user_uuid), user_uuid.hex])


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _reject_raw_outputs(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized_key = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if normalized_key in _SENSITIVE_OUTPUT_KEYS:
                raise ValueError("Raw outputs and reasoning traces are not accepted")
            _reject_raw_outputs(child)
    elif isinstance(value, list):
        for child in value:
            _reject_raw_outputs(child)


def normalize_org_role_permissions(value: object) -> tuple[str, ...]:
    """Return only a bounded, literal permission list safe for authorization."""

    if not isinstance(value, list) or len(value) > MAX_ORG_ROLE_PERMISSIONS:
        return ()
    if any(
        not isinstance(permission, str)
        or not permission
        or len(permission) > MAX_ORG_ROLE_PERMISSION_LENGTH
        or _ORG_ROLE_PERMISSION_PATTERN.fullmatch(permission) is None
        for permission in value
    ):
        return ()
    if len(set(value)) != len(value):
        return ()
    return tuple(
        permission
        for permission in value
        if permission not in _NON_HUMAN_ORG_ROLE_PERMISSIONS
    )


def has_legacy_role_delegation_blocked_permission(value: object) -> bool:
    """Report whether a role payload carries a permission legacy APIs cannot delegate."""

    return isinstance(value, list) and any(
        isinstance(permission, str)
        and permission in LEGACY_ROLE_DELEGATION_BLOCKED_PERMISSIONS
        for permission in value
    )


class GovernanceAssuranceService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def membership(self, org_id: str, user_id: str) -> OrgMembership | None:
        org_uuid, user_uuid = _uuid(org_id), _uuid(user_id)
        if not org_uuid or not user_uuid:
            return None
        member = self.db.execute(
            select(OrganizationMember.__table__.c.role).where(
                OrganizationMember.__table__.c.org_id == org_uuid,
                member_user_matches(OrganizationMember.__table__.c.user_id, user_uuid),
                OrganizationMember.__table__.c.status == "active",
            )
        ).scalar_one_or_none()
        if not member:
            return None
        permissions = self.db.execute(
            select(OrganizationRole.__table__.c.permissions).where(
                OrganizationRole.__table__.c.org_id == org_uuid,
                OrganizationRole.__table__.c.name == member,
            )
        ).scalar_one_or_none()
        return OrgMembership(
            org_id,
            user_id,
            member,
            normalize_org_role_permissions(permissions),
        )

    @staticmethod
    def may_mutate(membership: OrgMembership) -> bool:
        return membership.role in {"owner", "admin", "editor"} or MUTATION_PERMISSION in membership.permissions

    @staticmethod
    def may_import(membership: OrgMembership) -> bool:
        return membership.role in {"owner", "admin"}

    def list_frameworks(self) -> list[dict]:
        versions = GovernanceFrameworkVersion.__table__
        rows = self.db.execute(
            select(versions.c.framework_key, versions.c.name)
            .distinct()
            .order_by(versions.c.framework_key)
        ).mappings()
        return [dict(row) for row in rows]

    def list_versions(self, framework_key: str) -> list[dict]:
        versions = GovernanceFrameworkVersion.__table__
        rows = self.db.execute(
            select(
                versions.c.id,
                versions.c.framework_key,
                versions.c.name,
                versions.c.version_label,
                versions.c.source_hash,
                versions.c.status,
            )
            .where(versions.c.framework_key == framework_key)
            .order_by(versions.c.imported_at.desc())
        ).mappings()
        return [dict(row) for row in rows]

    def list_controls(self, version_id: str) -> list[dict] | None:
        versions, controls = GovernanceFrameworkVersion.__table__, GovernanceControlDefinition.__table__
        if not self.db.execute(select(versions.c.id).where(versions.c.id == version_id)).scalar_one_or_none():
            return None
        rows = self.db.execute(
            select(
                controls.c.id,
                controls.c.external_id,
                controls.c.title,
                controls.c.statement,
                controls.c.parent_requirement_id,
                controls.c.active,
            )
            .where(controls.c.framework_version_id == version_id)
            .order_by(controls.c.external_id)
        ).mappings()
        return [dict(row) for row in rows]

    def create_workspace(self, org_id: str, name: str, owner: str | None = None) -> dict:
        workspace_id, now = str(uuid.uuid4()), _now()
        self.db.execute(
            insert(GovernanceWorkspace.__table__).values(
                id=workspace_id, org_id=org_id, name=name, owner=owner, created_at=now, updated_at=now
            )
        )
        self.db.commit()
        return {"id": workspace_id, "orgId": org_id, "name": name, "owner": owner}

    def create_system(self, org_id: str, workspace_id: str, name: str, owner: str | None = None) -> dict | None:
        workspace = self.db.execute(
            select(GovernanceWorkspace.__table__.c.id).where(
                GovernanceWorkspace.__table__.c.id == workspace_id,
                GovernanceWorkspace.__table__.c.org_id == org_id,
            )
        ).scalar_one_or_none()
        if not workspace:
            return None
        system_id, now = str(uuid.uuid4()), _now()
        self.db.execute(
            insert(GovernanceAISystem.__table__).values(
                id=system_id,
                workspace_id=workspace_id,
                org_id=org_id,
                name=name,
                owner=owner,
                created_at=now,
                updated_at=now,
            )
        )
        self.db.commit()
        return {"id": system_id, "workspaceId": workspace_id, "orgId": org_id, "name": name, "owner": owner}

    def assign_framework(self, org_id: str, system_id: str, version_id: str) -> tuple[dict | None, bool]:
        systems, versions, assignments, controls, assessments = (
            GovernanceAISystem.__table__,
            GovernanceFrameworkVersion.__table__,
            GovernanceFrameworkAssignment.__table__,
            GovernanceControlDefinition.__table__,
            GovernanceControlAssessment.__table__,
        )
        if not self.db.execute(
            select(systems.c.id).where(systems.c.id == system_id, systems.c.org_id == org_id)
        ).scalar_one_or_none():
            return None, False
        if not self.db.execute(select(versions.c.id).where(versions.c.id == version_id)).scalar_one_or_none():
            return None, False
        existing = self.db.execute(
            select(assignments.c.id).where(
                assignments.c.org_id == org_id,
                assignments.c.system_id == system_id,
                assignments.c.framework_version_id == version_id,
            )
        ).scalar_one_or_none()
        if existing:
            return self._assignment(existing), False
        assignment_id, now = str(uuid.uuid4()), _now()
        try:
            self.db.execute(
                insert(assignments).values(
                    id=assignment_id,
                    org_id=org_id,
                    system_id=system_id,
                    framework_version_id=version_id,
                    created_at=now,
                    updated_at=now,
                )
            )
            active_controls = self.db.execute(
                select(controls.c.id).where(
                    controls.c.framework_version_id == version_id, controls.c.active == 1
                )
            ).scalars()
            assessment_values = [
                {
                    "id": str(uuid.uuid4()),
                    "org_id": org_id,
                    "system_id": system_id,
                    "framework_assignment_id": assignment_id,
                    "control_definition_id": control_id,
                    "created_at": now,
                    "updated_at": now,
                }
                for control_id in active_controls
            ]
            if assessment_values:
                self.db.execute(insert(assessments), assessment_values)
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            existing = self.db.execute(
                select(assignments.c.id).where(
                    assignments.c.org_id == org_id,
                    assignments.c.system_id == system_id,
                    assignments.c.framework_version_id == version_id,
                )
            ).scalar_one_or_none()
            return (self._assignment(existing), False) if existing else (None, False)
        except Exception:
            self.db.rollback()
            raise
        return self._assignment(assignment_id), True

    def _assignment(self, assignment_id: str) -> dict:
        assignments = GovernanceFrameworkAssignment.__table__
        row = self.db.execute(select(assignments).where(assignments.c.id == assignment_id)).mappings().one()
        return {
            "id": row["id"],
            "orgId": row["org_id"],
            "systemId": row["system_id"],
            "frameworkVersionId": row["framework_version_id"],
        }

    def list_assignments(self, org_id: str, system_id: str) -> list[dict] | None:
        systems, assignments = GovernanceAISystem.__table__, GovernanceFrameworkAssignment.__table__
        if not self.db.execute(
            select(systems.c.id).where(systems.c.id == system_id, systems.c.org_id == org_id)
        ).scalar_one_or_none():
            return None
        ids = self.db.execute(
            select(assignments.c.id).where(assignments.c.org_id == org_id, assignments.c.system_id == system_id)
        ).scalars()
        return [self._assignment(item) for item in ids]

    def _policy_evidence(self, org_id: str, assignment_id: str) -> dict[str, list[dict]]:
        """Live outcomes of published policy rules on the assignment's system, by control external id."""
        from src.application.services.policy_service import PolicyService

        assignments, versions = GovernanceFrameworkAssignment.__table__, GovernanceFrameworkVersion.__table__
        row = self.db.execute(
            select(assignments.c.system_id, versions.c.framework_key)
            .join(versions, versions.c.id == assignments.c.framework_version_id)
            .where(assignments.c.id == assignment_id)
        ).one()
        prefix = f"{row.framework_key}:"
        by_control: dict[str, list[dict]] = {}
        for r in PolicyService(self.db).current_results(org_id, system_id=row.system_id):
            for ref in r["controls"]:
                if ref.startswith(prefix):
                    by_control.setdefault(ref[len(prefix):], []).append(
                        {
                            "id": f"policy:{r['policyId']}:{r['ruleId']}",
                            "label": f"{r['ruleTitle']} ({r['policyName']} v{r['policyVersion']})",
                            "kind": "Policy rule",
                            "source": r["policyName"],
                            "state": "passing" if r["outcome"] == "pass" else "failing",
                            "capturedAt": r["evaluatedAt"],
                        }
                    )
        return by_control

    def assignment_controls(self, org_id: str, assignment_id: str) -> list[dict] | None:
        assignments, assessments, controls, mappings, runs, evidence = (
            GovernanceFrameworkAssignment.__table__,
            GovernanceControlAssessment.__table__,
            GovernanceControlDefinition.__table__,
            GovernanceControlEvidence.__table__,
            GovernanceEvidenceRun.__table__,
            GovernanceEvidence.__table__,
        )
        system_id = self.db.execute(
            select(assignments.c.system_id).where(assignments.c.id == assignment_id, assignments.c.org_id == org_id)
        ).scalar_one_or_none()
        if not system_id:
            return None
        rows = self.db.execute(
            select(
                assessments.c.id,
                assessments.c.applicability,
                assessments.c.status,
                assessments.c.owner,
                assessments.c.justification,
                controls.c.external_id,
                controls.c.title,
                controls.c.statement,
                controls.c.obligation,
                controls.c.application,
                controls.c.parent_requirement_id,
                controls.c.parent_requirement_title,
                controls.c.frequency,
            )
            .join(controls, controls.c.id == assessments.c.control_definition_id)
            .where(assessments.c.framework_assignment_id == assignment_id, assessments.c.org_id == org_id)
            .order_by(controls.c.external_id)
        ).mappings().all()

        assessment_ids = [row["id"] for row in rows]
        evidence_by_assessment: dict[str, list[dict]] = {}
        if assessment_ids:
            evidence_rows = self.db.execute(
                select(
                    mappings.c.id,
                    mappings.c.control_assessment_id,
                    mappings.c.state,
                    mappings.c.mapping_rationale,
                    mappings.c.reviewed_at,
                    mappings.c.created_at.label("mapping_created_at"),
                    mappings.c.updated_at.label("mapping_updated_at"),
                    runs.c.id.label("run_pk"),
                    runs.c.source_type,
                    runs.c.source_identifier,
                    runs.c.captured_at.label("run_captured_at"),
                    runs.c.created_at.label("run_created_at"),
                    evidence.c.title.label("artifact_title"),
                    evidence.c.captured_at.label("artifact_captured_at"),
                )
                .select_from(
                    mappings.join(runs, runs.c.id == mappings.c.evidence_id).outerjoin(
                        evidence, evidence.c.id == mappings.c.artifact_evidence_id
                    )
                )
                .where(
                    mappings.c.org_id == org_id,
                    mappings.c.control_assessment_id.in_(assessment_ids),
                )
            ).mappings().all()
            for evidence_row in evidence_rows:
                evidence_by_assessment.setdefault(evidence_row["control_assessment_id"], []).append(
                    dict(evidence_row)
                )

        policy_evidence = self._policy_evidence(org_id, assignment_id)
        outdated = self._outdated_catalogue_runs(org_id, system_id)
        result = []
        for row in rows:
            policy_items = policy_evidence.get(row["external_id"], [])
            # A published rule counts as evidence while every rule mapped to the control passes.
            policy_ok = bool(policy_items) and all(item["state"] == "passing" for item in policy_items)
            linked_evidence = evidence_by_assessment.get(row["id"], [])
            linked_evidence.sort(
                key=lambda item: str(
                    item["artifact_captured_at"]
                    or item["run_captured_at"]
                    or item["run_created_at"]
                    or item["mapping_updated_at"]
                    or item["mapping_created_at"]
                    or ""
                ),
                reverse=True,
            )
            accepted = [item for item in linked_evidence if item["state"] == "accepted" and item["run_pk"] not in outdated]
            latest = linked_evidence[0] if linked_evidence else None
            latest_accepted = accepted[0] if accepted else None

            def captured_at(item: dict | None) -> str | None:
                if not item:
                    return None
                return item["artifact_captured_at"] or item["run_captured_at"] or item["run_created_at"]

            latest_accepted_at = captured_at(latest_accepted)
            freshness = "current" if policy_ok else "missing" if not accepted else (
                "stale" if _is_stale(latest_accepted_at or "", row["frequency"]) else "current"
            )
            rationale = next(
                (item["mapping_rationale"] for item in linked_evidence if item["mapping_rationale"]),
                None,
            )
            result.append(
                {
                    "id": row["id"],
                    "externalId": row["external_id"],
                    "title": row["title"],
                    "statement": row["statement"],
                    "obligation": row["obligation"].lower() if row["obligation"] else None,
                    "application": row["application"].lower() if row["application"] else None,
                    "parentRequirementId": row["parent_requirement_id"] or None,
                    "parentRequirementTitle": row["parent_requirement_title"] or None,
                    "applicability": row["applicability"],
                    "status": row["status"],
                    "owner": row["owner"],
                    "justification": row["justification"],
                    "acceptedEvidenceCount": len(accepted) + (len(policy_items) if policy_ok else 0),
                    "latestEvaluation": (
                        latest["artifact_title"] or latest["source_identifier"]
                    ) if latest else None,
                    "latestEvaluationSource": latest["source_identifier"] if latest else None,
                    "latestEvaluationAt": captured_at(latest),
                    "freshness": freshness,
                    # Findings are not linked to control assessments in the current schema.
                    "openFindings": None,
                    "mappingRationale": rationale,
                    "evidenceTrace": policy_items + [
                        {
                            "id": item["id"],
                            "label": item["artifact_title"] or item["source_identifier"],
                            "kind": item["source_type"],
                            "source": item["source_identifier"],
                            "state": item["state"],
                            "capturedAt": captured_at(item),
                        }
                        for item in linked_evidence
                    ],
                }
            )
        return result

    def update_assessment(self, org_id: str, assessment_id: str, values: dict[str, str | None]) -> dict | None:
        assessments = GovernanceControlAssessment.__table__
        row = self.db.execute(
            select(assessments).where(assessments.c.id == assessment_id, assessments.c.org_id == org_id)
        ).mappings().one_or_none()
        if not row:
            return None
        updates = {key: values[key] for key in ("status", "applicability") if values.get(key) is not None}
        if "owner" in values:
            updates["owner"] = values["owner"]
        if "justification" in values:
            updates["justification"] = (values["justification"] or "").strip() or None
        if not updates:
            return dict(row)
        if "status" in updates and updates["status"] not in _CONTROL_STATUSES:
            raise ValueError("Unsupported control assessment status")
        if "applicability" in updates and updates["applicability"] not in _APPLICABILITY:
            raise ValueError("Unsupported applicability")
        # The Statement of Applicability records why a control is excluded; an exclusion without a reason is refused.
        excluded = updates.get("applicability", row["applicability"]) == "not_applicable"
        if not excluded:  # the justification is the reason for an exclusion; an applicable control carries none
            updates["justification"] = None
        elif {"applicability", "justification"} & updates.keys() and not updates.get("justification", row["justification"]):
            raise ValueError("A justification is required to mark a control not applicable")
        updates["updated_at"] = _now()
        self.db.execute(update(assessments).where(assessments.c.id == assessment_id).values(**updates))
        self.db.commit()
        return dict(self.db.execute(select(assessments).where(assessments.c.id == assessment_id)).mappings().one())

    def ingest_evidence_run(self, org_id: str, system_id: str, envelope: dict, actor_id: str) -> tuple[dict | None, bool]:
        systems, runs, evidence = (
            GovernanceAISystem.__table__,
            GovernanceEvidenceRun.__table__,
            GovernanceEvidence.__table__,
        )
        if not self.db.execute(
            select(systems.c.id).where(systems.c.id == system_id, systems.c.org_id == org_id)
        ).scalar_one_or_none():
            return None, False
        _reject_raw_outputs(envelope)
        summary_json = _canonical_json(envelope.get("summary", {}))
        if len(summary_json.encode("utf-8")) > MAX_SUMMARY_BYTES:
            raise ValueError("Evidence summary exceeds the size limit")
        artifact_refs_json = _canonical_json(envelope.get("artifact_references", []))
        if len(artifact_refs_json.encode("utf-8")) > MAX_ARTIFACT_REFERENCES_BYTES:
            raise ValueError("Artifact references exceed the size limit")
        if envelope.get("assurance_source") not in _ASSURANCE_SOURCES:
            raise ValueError("Unsupported assurance source")
        if envelope.get("assurance_source") == "third_party":
            assessor = envelope.get("third_party_assessor") or {}
            if not assessor.get("identity") or assessor.get("independence_assertion") is not True:
                raise ValueError("Third-party evidence requires assessor identity and independence")
        canonical = _canonical_json(envelope)
        content_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        key = (
            org_id,
            envelope["source_type"],
            envelope["source_identifier"],
            envelope["run_id"],
            content_hash,
        )
        source_run = self.db.execute(
            select(runs.c.id, runs.c.content_hash).where(
                runs.c.org_id == key[0], runs.c.source_type == key[1],
                runs.c.system_id == system_id, runs.c.source_identifier == key[2], runs.c.run_id == key[3],
            )
        ).mappings().one_or_none()
        if source_run and source_run["content_hash"] != content_hash:
            raise EvidenceRunConflictError("Evidence run content is immutable")
        if source_run:
            return self._evidence_run(source_run["id"]), False
        now, run_id, evidence_id = _now(), str(uuid.uuid4()), str(uuid.uuid4())
        try:
            self.db.execute(
                insert(runs).values(
                    id=run_id, org_id=org_id, system_id=system_id,
                    source_type=envelope["source_type"], source_identifier=envelope["source_identifier"],
                    run_id=envelope["run_id"], content_hash=content_hash, result=envelope.get("result", "unknown"),
                    provenance_json=canonical, artifact_refs_json=artifact_refs_json,
                    limitations_json=_canonical_json(envelope.get("limitations", [])),
                    captured_at=envelope.get("captured_at"), expires_at=envelope.get("expires_at"),
                    evidence_id=evidence_id, created_at=now,
                )
            )
            self.db.execute(
                insert(evidence).values(
                    id=evidence_id, org_id=org_id, system_id=system_id, source_run_id=run_id,
                    evidence_type="evaluation_run", title=f"{envelope['source_identifier']} {envelope['run_id']}",
                    source=envelope["source_type"], content_json=summary_json,
                    status=envelope.get("result", "unknown"), uploaded_by=actor_id,
                    metadata_json=_canonical_json({"contentHash": content_hash, "artifactReferences": envelope.get("artifact_references", [])}),
                    captured_at=envelope.get("captured_at"), created_at=now,
                )
            )
            control_ids = set(envelope.get("control_external_ids", []))
            for tag in envelope.get("evaluation_tags", []):
                control_ids.update(EVALUATION_TAG_CONTROL_IDS.get(tag, ()))
            self.add_candidate_mappings(
                org_id, system_id, run_id, evidence_id, control_ids, "Explicit evaluation control identifier."
            )
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            source_run = self.db.execute(
                select(runs.c.id, runs.c.content_hash).where(
                    runs.c.org_id == key[0], runs.c.source_type == key[1],
                    runs.c.system_id == system_id, runs.c.source_identifier == key[2], runs.c.run_id == key[3],
                )
            ).mappings().one_or_none()
            if source_run:
                if source_run["content_hash"] == content_hash:
                    return self._evidence_run(source_run["id"]), False
                raise EvidenceRunConflictError("Evidence run content is immutable")
            raise
        return self._evidence_run(run_id), True

    def add_candidate_mappings(
        self, org_id: str, system_id: str, run_id: str, evidence_id: str, control_ids: set[str], rationale: str,
        framework_key: str | None = None,
    ) -> None:
        """Candidate mappings from a run to the system's assessed controls with these external ids. No commit: the caller's transaction."""
        if not control_ids:
            return
        assessments, controls, assignments, versions = (
            GovernanceControlAssessment.__table__, GovernanceControlDefinition.__table__,
            GovernanceFrameworkAssignment.__table__, GovernanceFrameworkVersion.__table__,
        )
        query = select(assessments.c.id).join(controls, controls.c.id == assessments.c.control_definition_id).where(
            assessments.c.org_id == org_id, assessments.c.system_id == system_id, controls.c.external_id.in_(control_ids),
        )
        if framework_key:
            query = query.join(assignments, assignments.c.id == assessments.c.framework_assignment_id).join(
                versions, versions.c.id == assignments.c.framework_version_id
            ).where(versions.c.framework_key == framework_key)
        now = _now()
        values = [
            {
                "id": str(uuid.uuid4()), "org_id": org_id, "system_id": system_id,
                "evidence_id": run_id, "artifact_evidence_id": evidence_id,
                "control_assessment_id": assessment_id, "state": "candidate",
                "mapping_rationale": rationale, "created_at": now, "updated_at": now,
            }
            for assessment_id in self.db.execute(query).scalars()
        ]
        if values:
            self.db.execute(insert(GovernanceControlEvidence.__table__), values)

    def map_catalogue_run(self, org_id: str, system_id: str, run_id: str, evidence_id: str, evaluation_id: str) -> None:
        """A passed catalogue run proposes only the ISO 42001 Annex A clauses its evaluation tests directly (the
        catalogue's per-evaluation list), never a management-system clause. Candidates only: a reviewer decides each."""
        from src.application.services.framework_catalog_service import evaluation_clauses

        self.add_candidate_mappings(
            org_id, system_id, run_id, evidence_id, evaluation_clauses(evaluation_id, "iso-42001"),
            f"Catalogue: {evaluation_id} tests this clause directly.", framework_key="iso-42001",
        )

    def list_evidence_runs(self, org_id: str, system_id: str) -> list[dict] | None:
        systems, runs = GovernanceAISystem.__table__, GovernanceEvidenceRun.__table__
        if not self.db.execute(select(systems.c.id).where(systems.c.id == system_id, systems.c.org_id == org_id)).scalar_one_or_none():
            return None
        return [self._evidence_run(run_id) for run_id in self.db.execute(
            select(runs.c.id).where(runs.c.org_id == org_id, runs.c.system_id == system_id).order_by(runs.c.created_at.desc())
        ).scalars()]

    def create_evidence_mapping(self, org_id: str, evidence_id: str, assessment_id: str, rationale: str | None) -> tuple[dict | None, bool]:
        evidence, runs, assessments, mappings = (
            GovernanceEvidence.__table__, GovernanceEvidenceRun.__table__, GovernanceControlAssessment.__table__, GovernanceControlEvidence.__table__)
        artifact = self.db.execute(select(evidence).where(evidence.c.id == evidence_id, evidence.c.org_id == org_id)).mappings().one_or_none()
        assessment = self.db.execute(select(assessments).where(assessments.c.id == assessment_id, assessments.c.org_id == org_id)).mappings().one_or_none()
        if not artifact or not assessment or artifact["system_id"] != assessment["system_id"] or not artifact["source_run_id"]:
            return None, False
        run_row = self.db.execute(select(runs.c.id, runs.c.result, runs.c.schema_version).where(runs.c.id == artifact["source_run_id"], runs.c.org_id == org_id)).one_or_none()
        if not run_row:
            return None, False
        run = run_row.id
        if run_row.schema_version == CATALOGUE_RUN_SCHEMA and run_row.result != "passed":
            raise ValueError("Only a passed run can support a control")
        if run_row.schema_version == CATALOGUE_RUN_SCHEMA and run in self._outdated_catalogue_runs(org_id, artifact["system_id"]):
            raise ValueError("This run no longer proves anything: it passed on loosened thresholds, is over a year old, or a newer run decides")
        existing = self.db.execute(select(mappings.c.id).where(mappings.c.evidence_id == run, mappings.c.control_assessment_id == assessment_id)).scalar_one_or_none()
        if existing:
            return self._mapping(existing), False
        mapping_id, now = str(uuid.uuid4()), _now()
        self.db.execute(insert(mappings).values(id=mapping_id, org_id=org_id, system_id=artifact["system_id"], evidence_id=run, artifact_evidence_id=evidence_id, control_assessment_id=assessment_id, state="candidate", mapping_rationale=rationale, created_at=now, updated_at=now))
        self.db.commit()
        return self._mapping(mapping_id), True

    def review_evidence_mapping(self, org_id: str, mapping_id: str, state: str, actor_id: str, rationale: str | None, review_version: int) -> dict | None:
        from src.application.ports.evidence_ingestion import EvidenceRevisionConflict
        from src.application.services.evidence_ingestion_service import review_evidence_mapping_revision

        try:
            return review_evidence_mapping_revision(
                self.db,
                org_id=org_id,
                mapping_id=mapping_id,
                state=state,
                actor_id=actor_id,
                rationale=rationale,
                review_version=review_version,
            )
        except EvidenceRevisionConflict as error:
            raise EvidenceMappingConflictError(str(error)) from error

    def _evidence_run(self, run_id: str) -> dict:
        runs, mappings = GovernanceEvidenceRun.__table__, GovernanceControlEvidence.__table__
        row = self.db.execute(select(runs).where(runs.c.id == run_id)).mappings().one()
        provenance = json.loads(row["provenance_json"] or "{}")
        limitations = json.loads(row["limitations_json"] or "[]")
        return {
            "id": row["id"], "runId": row["run_id"], "evidenceId": row["evidence_id"],
            "contentHash": row["content_hash"], "result": row["result"], "sourceType": row["source_type"],
            "sourceIdentifier": row["source_identifier"], "capturedAt": row["captured_at"],
            "suiteName": provenance.get("suite_name"), "suiteVersion": provenance.get("suite_version"),
            "subjectVersion": provenance.get("subject_version"), "runnerVersion": provenance.get("runner_version"),
            "assuranceSource": provenance.get("assurance_source"), "limitations": limitations,
            "candidateMappings": [self._mapping(mapping_id) for mapping_id in self.db.execute(select(mappings.c.id).where(mappings.c.evidence_id == run_id)).scalars()],
        }

    def _mapping(self, mapping_id: str) -> dict:
        row = self.db.execute(select(GovernanceControlEvidence.__table__).where(GovernanceControlEvidence.__table__.c.id == mapping_id)).mappings().one()
        return {
            "id": row["id"], "evidenceId": row["artifact_evidence_id"], "controlAssessmentId": row["control_assessment_id"],
            "state": row["state"], "relation": row["relation"], "rationale": row["mapping_rationale"],
            "reviewVersion": row["review_version"],
            "reviewHistory": json.loads(row["review_history_json"] or "[]"),
        }

    def _outdated_catalogue_runs(self, org_id: str, system_id: str) -> set[str]:
        """Catalogue runs that no longer support a control, by the rules the release gate reads: the run itself proves nothing
        (a loosened or year-old pass), its evaluation's deciding run on this system proves nothing (a newer failure or
        insufficient run), or a material change came after the run."""
        return self._outdated_runs_for_systems(org_id, [system_id])

    def _outdated_runs_for_systems(self, org_id: str, ids: list[str]) -> set[str]:
        from src.application.services.fairness_run_service import EVALUATION_RUN
        from src.application.services.system_lifecycle_service import reopened_by_system

        runs, evidence = GovernanceEvidenceRun.__table__, GovernanceEvidence.__table__
        rows = self.db.execute(
            select(runs.c.system_id, runs.c.id, runs.c.captured_at, evidence.c.content_json)
            .join(evidence, evidence.c.id == runs.c.evidence_id)
            .where(runs.c.org_id == org_id, runs.c.system_id.in_(ids), runs.c.schema_version == CATALOGUE_RUN_SCHEMA)
            .order_by(runs.c.captured_at, runs.c.created_at)  # same-time runs: the later write decides
        )
        grouped: dict[str, dict] = {}
        for row in rows:
            try:
                content = json.loads(row.content_json or "{}")
            except ValueError:
                content = None
            grouped.setdefault(row.system_id, {})[row.id] = {
                "evidenceType": EVALUATION_RUN, "content": content, "createdAt": row.captured_at,
            }
        if not grouped:
            return set()
        reopened = reopened_by_system(self.db, list(grouped))
        outdated = set()
        for sid, records in grouped.items():
            cut = max((at for at, _ in reopened[sid].values()), default=None)
            outdated.update(self._outdated_records(records, cut))
        return outdated

    @staticmethod
    def _outdated_records(records: dict, cut: datetime | None) -> set[str]:
        from src.application.services.fairness_run_service import _record_time, deciding_runs, proof_status

        deciding = {id(r) for r in deciding_runs(records.values()).values() if proof_status(r) == "passed"}
        proving = {r["content"].get("evaluationId") for r in records.values() if id(r) in deciding}

        def before_cut(raw: str | None) -> bool:  # undated goes with it, as in drop_superseded
            at = _record_time({"createdAt": raw})
            return at is None or at < cut

        return {
            run_id for run_id, r in records.items()
            if proof_status(r) != "passed" or not isinstance(r["content"], dict) or r["content"].get("evaluationId") not in proving
            or (cut is not None and before_cut(r["createdAt"]))
        }

    def readiness(self, org_id: str, assignment_id: str, include_policy: bool = True) -> dict | None:
        """Control counts for an assignment. Policy rules read it with include_policy=False, since
        counting their own outcomes as evidence would make a rule depend on itself."""
        assignments = GovernanceFrameworkAssignment.__table__
        system_id = self.db.execute(
            select(assignments.c.system_id).where(assignments.c.id == assignment_id, assignments.c.org_id == org_id)
        ).scalar_one_or_none()
        if not system_id:
            return None
        policy = self._policy_evidence(org_id, assignment_id) if include_policy else {}
        return self.assignment_counts(org_id, {assignment_id: system_id}, policy={assignment_id: policy})[assignment_id]

    def assignment_counts(
        self, org_id: str, assignments: dict[str, str], *, policy: dict[str, dict] | None = None,
    ) -> dict[str, dict]:
        """Count controls by assignment, using assignment-to-system IDs from the org's assignment query."""
        if not assignments:
            return {}
        assessments = GovernanceControlAssessment.__table__
        controls = GovernanceControlDefinition.__table__
        mappings, runs = GovernanceControlEvidence.__table__, GovernanceEvidenceRun.__table__
        scope = (
            assessments.c.framework_assignment_id.in_(list(assignments)),
            assessments.c.org_id == org_id,
        )
        grouped: dict[str, list] = {key: [] for key in assignments}
        for row in self.db.execute(
            select(
                assessments.c.framework_assignment_id, assessments.c.id, assessments.c.applicability,
                assessments.c.status, controls.c.frequency, controls.c.external_id,
            )
            .join(controls, controls.c.id == assessments.c.control_definition_id)
            .where(*scope)
        ).mappings():
            grouped[row["framework_assignment_id"]].append(row)
        evidence: dict[str, list[str]] = {}
        outdated = self._outdated_runs_for_systems(org_id, list(set(assignments.values())))
        for row in self.db.execute(
            select(mappings.c.control_assessment_id, runs.c.id, runs.c.captured_at, runs.c.created_at)
            .join(runs, runs.c.id == mappings.c.evidence_id)
            .join(assessments, assessments.c.id == mappings.c.control_assessment_id)
            .where(*scope, mappings.c.org_id == org_id, mappings.c.state == "accepted",
                   runs.c.org_id == org_id, runs.c.system_id == assessments.c.system_id, runs.c.result == "passed")
        ).mappings():
            if row["id"] not in outdated:
                evidence.setdefault(row["control_assessment_id"], []).append(row["captured_at"] or row["created_at"])
        return {
            key: self._readiness_counts(rows, evidence, (policy or {}).get(key, {}))
            for key, rows in grouped.items()
        }

    @staticmethod
    def _readiness_counts(rows: list, evidence_by_assessment: dict, policy_evidence: dict) -> dict:
        counts = {
            "applicable": 0,
            "accepted": 0,
            "readyForReview": 0,
            "partial": 0,
            "notStarted": 0,
            "notApplicable": 0,
            "blockingFindings": 0,
            "missingEvidence": 0,
            "staleEvidence": 0,
        }
        for row in rows:
            if row["applicability"] == "not_applicable":
                counts["notApplicable"] += 1
                continue
            if row["applicability"] != "applicable":
                continue
            counts["applicable"] += 1
            status = row["status"]
            if status == "accepted":
                counts["accepted"] += 1
            elif status == "ready_for_review":
                counts["readyForReview"] += 1
            elif status == "partial":
                counts["partial"] += 1
            elif status == "not_started":
                counts["notStarted"] += 1
            elif status == "rejected":
                counts["blockingFindings"] += 1
            policy_items = policy_evidence.get(row["external_id"], [])
            if policy_items and all(item["state"] == "passing" for item in policy_items):
                continue
            evidence_times = evidence_by_assessment.get(row["id"], [])
            if not evidence_times:
                counts["missingEvidence"] += 1
            elif all(_is_stale(timestamp, row["frequency"]) for timestamp in evidence_times):
                counts["staleEvidence"] += 1
        return counts


def _is_stale(created_at: str, frequency: str, *, as_of: datetime | None = None) -> bool:
    try:
        captured = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
    except ValueError:
        return True
    if captured.tzinfo is None:
        captured = captured.replace(tzinfo=timezone.utc)
    frequency_days = {
        "weekly": 8,
        "monthly": 31,
        "quarterly": 92,
        "annual": 366,
    }
    normalized = (frequency or "").lower()
    interval = re.search(r"every\s+(\d+)\s+months?", normalized)
    if interval:
        months = int(interval.group(1))
        threshold = {3: 92, 6: 183, 12: 366}.get(months, months * 31)
    else:
        threshold = next((days for label, days in frequency_days.items() if label in normalized), 366)
    return (as_of or datetime.now(timezone.utc)) - captured.astimezone(timezone.utc) > timedelta(days=threshold)
