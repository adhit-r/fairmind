"""Verified passport admission and evaluator authority."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import insert, select
from sqlalchemy.exc import DBAPIError

from database.governance_models import (
    GovernanceEvaluationRun,
    GovernanceEvaluationRunSuiteExecution,
    GovernanceEvaluationSuiteEvidenceLink,
    GovernanceEvaluationSuiteVersion,
    GovernanceEvaluationTargetVersion,
    GovernanceEvaluatorRegistration,
    GovernanceEvidenceAdmission,
    GovernanceEvidenceIssuer,
    GovernanceEvidenceNonceClaim,
    GovernanceEvidencePassportRevision,
    GovernanceEvidenceRun,
    GovernanceEvidenceSigningKey,
    GovernanceEvidenceVerificationReceipt,
)
from src.application.ports.evaluation_workbench import PlanGraphRecord
from src.application.ports.evidence_admission import (
    ApprovedEvaluatorRegistration,
    EvidenceAdmissionAuthorityRecord,
    EvidenceAdmissionScope,
    PersistVerifiedPassportV2SubmissionCommand,
    VerifiedPassportV2SubmissionRecord,
)
from src.domain.assurance.evaluation_v2 import CONTRACT_VERSION, canonical_json

from ._catalog import EvaluatorCatalogRepositoryError, SqlAlchemyEvaluatorCatalogRepository
from ._evidence import _EVIDENCE_INTEGRITY_MESSAGE, _EVIDENCE_OCCUPIED_MESSAGE, _EvidenceOperations
from ._shared import (
    _BINDING_INTEGRITY_MESSAGE,
    _MAX_BINDING_LIST_BYTES,
    _MAX_PUBLIC_JWK_BYTES,
    _parse_timestamp,
    _thaw_json_array,
)


class _Admission(_EvidenceOperations):
    def load_admission_authority_for_update(
        self,
        *,
        scope: EvidenceAdmissionScope,
        issuer_key: str,
        signer_key_id: str,
    ) -> EvidenceAdmissionAuthorityRecord | None:
        """Lock and reconstruct the complete authority graph in deterministic order."""

        scope_row = self._system_scope(
            scope.organization_id,
            scope.system_id,
            lock=True,
        )
        if scope_row is None:
            return None
        workspace_id = scope_row["workspace_id"]
        runs = GovernanceEvaluationRun.__table__
        run_row = (
            self.db.execute(
                select(runs)
                .where(
                    runs.c.id == scope.run_id,
                    runs.c.org_id == scope.organization_id,
                    runs.c.workspace_id == workspace_id,
                    runs.c.system_id == scope.system_id,
                    runs.c.contract_version == CONTRACT_VERSION,
                )
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if run_row is None:
            return None

        executions = GovernanceEvaluationRunSuiteExecution.__table__
        execution_rows = (
            self.db.execute(
                select(executions)
                .where(
                    executions.c.run_id == scope.run_id,
                    executions.c.org_id == scope.organization_id,
                    executions.c.workspace_id == workspace_id,
                    executions.c.system_id == scope.system_id,
                )
                .order_by(executions.c.ordinal, executions.c.id)
                .with_for_update()
            )
            .mappings()
            .all()
        )
        if sum(row["id"] == scope.suite_execution_id for row in execution_rows) != 1:
            return None

        plan_row = self._plan_row(
            org_id=scope.organization_id,
            workspace_id=workspace_id,
            system_id=scope.system_id,
            plan_id=run_row["plan_id"],
            lock=True,
        )
        if plan_row is None:
            return None
        target_row = self._target_row(
            org_id=scope.organization_id,
            workspace_id=workspace_id,
            system_id=scope.system_id,
            target_id=plan_row["target_version_id"],
            lock=True,
        )
        trust_row = self._trust_row(
            org_id=scope.organization_id,
            trust_id=plan_row["trust_policy_version_id"],
            lock=True,
        )
        suite_rows = self._bound_suites(
            plan_row["id"],
            scope.organization_id,
            workspace_id,
            scope.system_id,
            lock=True,
        )
        if target_row is None or trust_row is None:
            return None

        issuers = GovernanceEvidenceIssuer.__table__
        issuer_row = (
            self.db.execute(
                select(issuers)
                .where(
                    issuers.c.org_id == scope.organization_id,
                    issuers.c.issuer_key == issuer_key,
                )
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if issuer_row is None:
            return None
        signing_keys = GovernanceEvidenceSigningKey.__table__
        signing_key_row = (
            self.db.execute(
                select(signing_keys)
                .where(
                    signing_keys.c.org_id == scope.organization_id,
                    signing_keys.c.issuer_id == issuer_row["id"],
                    signing_keys.c.key_id == signer_key_id,
                )
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if signing_key_row is None:
            return None

        graph = PlanGraphRecord(
            scope=self._scope_record(scope_row),
            plan=self._plan_binding(plan_row),
            target=self._target_binding(target_row),
            trust_policy=self._trust_binding(trust_row),
            suites=tuple(self._plan_suite_binding(row) for row in suite_rows),
        )
        run = self._run_record_from_rows(run_row, execution_rows)
        try:
            key_valid_from = _parse_timestamp(signing_key_row["valid_from"]).astimezone(
                timezone.utc
            )
            key_valid_until = _parse_timestamp(signing_key_row["valid_until"]).astimezone(
                timezone.utc
            )
            key_revoked_at = (
                None
                if signing_key_row["revoked_at"] is None
                else _parse_timestamp(signing_key_row["revoked_at"]).astimezone(timezone.utc)
            )
        except (AttributeError, TypeError, ValueError) as error:
            raise self._error(
                "binding_integrity_error",
                _BINDING_INTEGRITY_MESSAGE,
                409,
            ) from error
        return EvidenceAdmissionAuthorityRecord(
            scope=scope,
            plan_graph=graph,
            run=run,
            maximum_evidence_age_seconds=trust_row["maximum_evidence_age_seconds"],
            unsigned_import_policy=trust_row["unsigned_import_policy"],
            issuer_internal_id=issuer_row["id"],
            issuer_key=issuer_row["issuer_key"],
            issuer_type=issuer_row["issuer_type"],
            issuer_status=issuer_row["status"],
            source_restrictions=self._stored_string_array(
                issuer_row["source_restrictions_json"],
                maximum_bytes=_MAX_BINDING_LIST_BYTES,
                allow_empty=True,
            ),
            suite_restrictions=self._stored_string_array(
                issuer_row["suite_restrictions_json"],
                maximum_bytes=_MAX_BINDING_LIST_BYTES,
                allow_empty=True,
            ),
            target_restrictions=self._stored_string_array(
                issuer_row["target_restrictions_json"],
                maximum_bytes=_MAX_BINDING_LIST_BYTES,
                allow_empty=True,
            ),
            signing_key_internal_id=signing_key_row["id"],
            signer_key_id=signing_key_row["key_id"],
            signer_algorithm=signing_key_row["algorithm"],
            public_jwk=self._stored_json_object(
                signing_key_row["public_jwk_json"],
                maximum_bytes=_MAX_PUBLIC_JWK_BYTES,
            ),
            key_valid_from=key_valid_from,
            key_valid_until=key_valid_until,
            key_revoked_at=key_revoked_at,
        )

    def restriction_references_exist(
        self,
        *,
        scope: EvidenceAdmissionScope,
        suite_version_ids: tuple[str, ...],
        target_version_ids: tuple[str, ...],
    ) -> bool:
        """Confirm every issuer restriction references a catalog identity in scope."""

        if len(set(suite_version_ids)) != len(suite_version_ids) or len(
            set(target_version_ids)
        ) != len(target_version_ids):
            return False
        scope_row = self._system_scope(scope.organization_id, scope.system_id)
        if scope_row is None:
            return False
        runs = GovernanceEvaluationRun.__table__
        executions = GovernanceEvaluationRunSuiteExecution.__table__
        scoped_execution = self.db.execute(
            select(executions.c.id)
            .select_from(
                executions.join(
                    runs,
                    (runs.c.id == executions.c.run_id)
                    & (runs.c.org_id == executions.c.org_id)
                    & (runs.c.workspace_id == executions.c.workspace_id)
                    & (runs.c.system_id == executions.c.system_id),
                )
            )
            .where(
                runs.c.id == scope.run_id,
                runs.c.contract_version == CONTRACT_VERSION,
                runs.c.org_id == scope.organization_id,
                runs.c.workspace_id == scope_row["workspace_id"],
                runs.c.system_id == scope.system_id,
                executions.c.id == scope.suite_execution_id,
            )
        ).scalar_one_or_none()
        if scoped_execution is None:
            return False

        if suite_version_ids:
            suites = GovernanceEvaluationSuiteVersion.__table__
            observed_suites = set(
                self.db.execute(
                    select(suites.c.id).where(
                        suites.c.id.in_(suite_version_ids),
                        suites.c.owner_scope.in_(["platform", scope.organization_id]),
                    )
                ).scalars()
            )
            if observed_suites != set(suite_version_ids):
                return False
        if target_version_ids:
            targets = GovernanceEvaluationTargetVersion.__table__
            observed_targets = set(
                self.db.execute(
                    select(targets.c.id).where(
                        targets.c.id.in_(target_version_ids),
                        targets.c.org_id == scope.organization_id,
                        targets.c.workspace_id == scope_row["workspace_id"],
                        targets.c.system_id == scope.system_id,
                    )
                ).scalars()
            )
            if observed_targets != set(target_version_ids):
                return False
        return True

    def load_approved_evaluator_registration_for_update(
        self,
        *,
        scope: EvidenceAdmissionScope,
        authority: EvidenceAdmissionAuthorityRecord,
        evaluator_id: str,
        source_type: str,
        adapter_name: str,
        adapter_version: str,
        result_contract_version: str,
        issuer_id: str,
        signing_key_id: str,
        verified_at: datetime,
    ) -> ApprovedEvaluatorRegistration | None:
        """Lock one live, approved catalog tuple for the new receipt.

        The selection is intentionally performed through the same Session as
        the enclosing admission mutation.  PostgreSQL therefore holds the
        registration, issuer, and signing-key locks until the receipt and
        admission graph commit; a concurrent revocation either commits first
        and is rejected here, or waits until the receipt is durably issued.
        """

        if authority.scope != scope or authority.scope.organization_id != scope.organization_id:
            raise self._error(
                "evidence_admission_integrity_conflict",
                _EVIDENCE_INTEGRITY_MESSAGE,
                409,
            )
        values = (
            evaluator_id,
            source_type,
            adapter_name,
            adapter_version,
            result_contract_version,
            issuer_id,
            signing_key_id,
        )
        if any(not isinstance(value, str) or not value for value in values):
            raise self._error(
                "evidence_admission_integrity_conflict",
                _EVIDENCE_INTEGRITY_MESSAGE,
                409,
            )
        verified_at_text = self._timestamp_value(verified_at)
        if verified_at_text is None:
            raise self._error(
                "evidence_admission_integrity_conflict",
                _EVIDENCE_INTEGRITY_MESSAGE,
                409,
            )

        registrations = GovernanceEvaluatorRegistration.__table__
        issuers = GovernanceEvidenceIssuer.__table__
        signing_keys = GovernanceEvidenceSigningKey.__table__
        statement = (
            select(registrations)
            .select_from(
                registrations.join(
                    issuers,
                    (issuers.c.id == registrations.c.authority_issuer_id)
                    & (issuers.c.org_id == registrations.c.org_id),
                ).join(
                    signing_keys,
                    (signing_keys.c.id == registrations.c.authority_signing_key_id)
                    & (signing_keys.c.issuer_id == issuers.c.id)
                    & (signing_keys.c.org_id == issuers.c.org_id),
                )
            )
            .where(
                registrations.c.org_id == scope.organization_id,
                registrations.c.evaluator_id == evaluator_id,
                registrations.c.source_type == source_type,
                registrations.c.adapter_name == adapter_name,
                registrations.c.adapter_version == adapter_version,
                registrations.c.result_contract_version == result_contract_version,
                registrations.c.issuer_id == issuer_id,
                registrations.c.signing_key_id == signing_key_id,
                registrations.c.authority_issuer_id == authority.issuer_internal_id,
                registrations.c.authority_signing_key_id == authority.signing_key_internal_id,
                registrations.c.status == "approved",
                issuers.c.issuer_key == authority.issuer_key,
                issuers.c.issuer_key == issuer_id,
                issuers.c.issuer_type == source_type,
                issuers.c.status == "active",
                signing_keys.c.key_id == authority.signer_key_id,
                signing_keys.c.key_id == signing_key_id,
                signing_keys.c.revoked_at.is_(None),
                signing_keys.c.valid_from <= verified_at_text,
                verified_at_text < signing_keys.c.valid_until,
            )
            .with_for_update()
        )
        row = self.db.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        try:
            catalog_record = SqlAlchemyEvaluatorCatalogRepository._record_from_row(row)
        except EvaluatorCatalogRepositoryError as error:
            raise self._error(
                "evidence_admission_integrity_conflict",
                _EVIDENCE_INTEGRITY_MESSAGE,
                409,
            ) from error
        registration = catalog_record.registration
        if (
            catalog_record.organization_id != scope.organization_id
            or registration.status != "approved"
            or registration.binding.evaluator_id != evaluator_id
            or registration.binding.source_type != source_type
            or registration.binding.adapter_name != adapter_name
            or registration.binding.adapter_version != adapter_version
            or registration.binding.result_contract_version != result_contract_version
            or registration.binding.issuer_id != issuer_id
            or registration.binding.key_id != signing_key_id
        ):
            raise self._error(
                "evidence_admission_integrity_conflict",
                _EVIDENCE_INTEGRITY_MESSAGE,
                409,
            )
        return ApprovedEvaluatorRegistration(
            registration_id=registration.registration_id,
            binding_hash=catalog_record.binding_hash,
            evaluator_id=registration.binding.evaluator_id,
            source_type=registration.binding.source_type,
            adapter_name=registration.binding.adapter_name,
            adapter_version=registration.binding.adapter_version,
            result_contract_version=registration.binding.result_contract_version,
            issuer_id=registration.binding.issuer_id,
            signing_key_id=registration.binding.key_id,
        )

    def _verified_graph_is_occupied(
        self,
        command: PersistVerifiedPassportV2SubmissionCommand,
    ) -> bool:
        scope = command.scope
        authority = command.authority
        selected = next(
            (
                execution
                for execution in authority.run.suite_executions
                if execution.id == scope.suite_execution_id
            ),
            None,
        )
        if selected is None:
            return True
        if (
            selected.evidence_run_id is not None
            or selected.passport_revision_id is not None
            or selected.linked_by is not None
            or selected.linked_at is not None
            or selected.admission_status != "pending"
        ):
            return True

        admissions = GovernanceEvidenceAdmission.__table__
        claims = GovernanceEvidenceNonceClaim.__table__
        links = GovernanceEvaluationSuiteEvidenceLink.__table__
        receipts = GovernanceEvidenceVerificationReceipt.__table__
        revisions = GovernanceEvidencePassportRevision.__table__
        evidence_runs = GovernanceEvidenceRun.__table__
        passport = command.passport.to_dict()
        evaluator = passport.get("evaluator")
        if not isinstance(evaluator, dict):
            return True
        checks = (
            select(admissions.c.id).where(
                admissions.c.org_id == scope.organization_id,
                admissions.c.run_id == scope.run_id,
                admissions.c.suite_execution_id == scope.suite_execution_id,
            ),
            select(claims.c.id).where(
                claims.c.org_id == scope.organization_id,
                claims.c.suite_execution_id == scope.suite_execution_id,
                claims.c.envelope_id == authority.run.envelope_id,
                claims.c.envelope_nonce == authority.run.envelope_nonce,
            ),
            select(links.c.id).where(
                links.c.org_id == scope.organization_id,
                links.c.suite_execution_id == scope.suite_execution_id,
            ),
            select(receipts.c.id).where(
                receipts.c.org_id == scope.organization_id,
                receipts.c.run_id == scope.run_id,
                receipts.c.suite_execution_id == scope.suite_execution_id,
            ),
            select(revisions.c.id).where(
                revisions.c.org_id == scope.organization_id,
                revisions.c.passport_id == command.passport_id,
                revisions.c.passport_revision == command.passport_revision,
            ),
            select(evidence_runs.c.id).where(
                evidence_runs.c.org_id == scope.organization_id,
                evidence_runs.c.system_id == scope.system_id,
                evidence_runs.c.source_type == evaluator.get("sourceType"),
                evidence_runs.c.source_identifier == evaluator.get("evaluatorId"),
                evidence_runs.c.run_id == scope.suite_execution_id,
            ),
        )
        return any(self.db.execute(statement).first() is not None for statement in checks)

    def persist_verified_passport_v2_submission(
        self,
        command: PersistVerifiedPassportV2SubmissionCommand,
    ) -> VerifiedPassportV2SubmissionRecord:
        """Persist a verified, nonce-claimed graph without linking projections."""

        scope = command.scope
        authority = command.authority
        if (
            authority.scope != scope
            or authority.run.id != scope.run_id
            or authority.run.organization_id != scope.organization_id
            or authority.run.system_id != scope.system_id
            or command.initial_authority_hash != command.verified_authority_hash
            or command.passport_revision != 1
            or command.evidence_id is not None
            or command.previous_revision_hash is not None
            or command.evidence_created_at != command.verified_at
            or command.revision_created_at != command.verified_at
        ):
            raise self._error(
                "evidence_admission_integrity_conflict",
                _EVIDENCE_INTEGRITY_MESSAGE,
                409,
            )
        if self._verified_graph_is_occupied(command):
            raise self._error(
                "evidence_admission_occupied",
                _EVIDENCE_OCCUPIED_MESSAGE,
                409,
            )

        passport = command.passport.to_dict()
        evaluator = passport["evaluator"]
        assert isinstance(evaluator, dict)
        catalog_registration = self.load_approved_evaluator_registration_for_update(
            scope=scope,
            authority=authority,
            evaluator_id=evaluator.get("evaluatorId"),
            source_type=evaluator.get("sourceType"),
            adapter_name=evaluator.get("adapterName"),
            adapter_version=evaluator.get("adapterVersion"),
            result_contract_version=evaluator.get("resultContractVersion"),
            issuer_id=evaluator.get("issuerId"),
            signing_key_id=authority.signer_key_id,
            verified_at=command.verified_at,
        )
        if (
            catalog_registration is None
            or catalog_registration.registration_id != command.evaluator_registration_id
            or catalog_registration.binding_hash
            != command.evaluator_registration_binding_hash
        ):
            raise self._error(
                "evidence_admission_integrity_conflict",
                _EVIDENCE_INTEGRITY_MESSAGE,
                409,
            )

        verified_at = self._timestamp_value(command.verified_at)
        captured_at = self._timestamp_value(command.captured_at)
        signed_at = self._timestamp_value(command.signed_at)
        effective_expires_at = self._timestamp_value(command.effective_expires_at)
        evidence_created_at = self._timestamp_value(command.evidence_created_at)
        revision_created_at = self._timestamp_value(command.revision_created_at)
        assert verified_at is not None
        assert captured_at is not None
        assert signed_at is not None
        assert effective_expires_at is not None
        assert evidence_created_at is not None
        assert revision_created_at is not None

        try:
            self.db.execute(
                insert(GovernanceEvidenceRun.__table__).values(
                    id=command.evidence_run_id,
                    org_id=scope.organization_id,
                    workspace_id=authority.run.workspace_id,
                    system_id=scope.system_id,
                    source_type=evaluator["sourceType"],
                    source_identifier=evaluator["evaluatorId"],
                    run_id=scope.suite_execution_id,
                    content_hash=command.passport_content_hash,
                    passport_id=command.passport_id,
                    schema_version=CONTRACT_VERSION,
                    capability_state="available",
                    assurance_source="evaluation",
                    result=command.evidence_result_status,
                    provenance_json=canonical_json({}),
                    artifact_refs_json=canonical_json(
                        _thaw_json_array(command.artifact_refs)
                    ),
                    limitations_json=canonical_json(
                        _thaw_json_array(command.limitations)
                    ),
                    captured_at=captured_at,
                    expires_at=effective_expires_at,
                    evidence_id=command.evidence_id,
                    created_at=evidence_created_at,
                )
            )
            self.db.execute(
                insert(GovernanceEvidencePassportRevision.__table__).values(
                    id=command.passport_revision_id,
                    org_id=scope.organization_id,
                    system_id=scope.system_id,
                    evidence_run_id=command.evidence_run_id,
                    passport_id=command.passport_id,
                    passport_revision=command.passport_revision,
                    previous_revision_hash=command.previous_revision_hash,
                    canonical_content_hash=command.passport_content_hash,
                    snapshot_json=canonical_json(passport),
                    created_by=command.actor_id,
                    created_at=revision_created_at,
                )
            )
            self.db.execute(
                insert(GovernanceEvidenceVerificationReceipt.__table__).values(
                    id=command.verification_receipt_id,
                    org_id=scope.organization_id,
                    workspace_id=authority.run.workspace_id,
                    system_id=scope.system_id,
                    run_id=scope.run_id,
                    suite_execution_id=scope.suite_execution_id,
                    evidence_run_id=command.evidence_run_id,
                    passport_revision_id=command.passport_revision_id,
                    admission_id=command.admission_id,
                    admission_contract_version=CONTRACT_VERSION,
                    passport_content_hash=command.passport_content_hash,
                    passport_snapshot_hash=command.passport_snapshot_hash,
                    signature_input_hash=command.signature_input_hash,
                    execution_binding_hash=command.execution_binding_hash,
                    execution_binding_json=canonical_json(
                        command.execution_binding.to_dict()
                    ),
                    trust_policy_version_id=authority.plan_graph.trust_policy.id,
                    trust_policy_hash=authority.plan_graph.trust_policy.policy_hash,
                    issuer_id=authority.issuer_internal_id,
                    issuer_key=authority.issuer_key,
                    signing_key_id=authority.signing_key_internal_id,
                    signer_key_id=authority.signer_key_id,
                    signer_algorithm=authority.signer_algorithm,
                    public_jwk_json=canonical_json(authority.public_jwk.to_dict()),
                    public_key_fingerprint=command.public_key_fingerprint,
                    evaluator_issuer_id=evaluator["issuerId"],
                    evaluator_id=evaluator["evaluatorId"],
                    source_type=evaluator["sourceType"],
                    adapter_name=evaluator["adapterName"],
                    adapter_version=evaluator["adapterVersion"],
                    result_contract_version=evaluator["resultContractVersion"],
                    evaluator_projection_json=canonical_json(
                        command.evaluator_projection.to_dict()
                    ),
                    evaluator_projection_hash=command.evaluator_projection_hash,
                    evaluator_registration_id=command.evaluator_registration_id,
                    evaluator_registration_binding_hash=(
                        command.evaluator_registration_binding_hash
                    ),
                    verifier_contract=command.verifier_contract,
                    verifier_version=command.verifier_version,
                    verified_at=verified_at,
                )
            )
            self.db.execute(
                insert(GovernanceEvidenceAdmission.__table__).values(
                    id=command.admission_id,
                    org_id=scope.organization_id,
                    workspace_id=authority.run.workspace_id,
                    system_id=scope.system_id,
                    evidence_run_id=command.evidence_run_id,
                    passport_revision_id=command.passport_revision_id,
                    trust_policy_version_id=authority.plan_graph.trust_policy.id,
                    suite_execution_id=scope.suite_execution_id,
                    envelope_hash=authority.run.envelope_hash,
                    admission_status="verified",
                    freshness_status="current",
                    issuer_id=authority.issuer_internal_id,
                    signing_key_id=authority.signing_key_internal_id,
                    signer_key_id=authority.signer_key_id,
                    signer_algorithm=authority.signer_algorithm,
                    reasons_json=canonical_json([]),
                    checked_by="fairmind/evidence-admission-service",
                    checked_at=verified_at,
                    created_at=verified_at,
                    contract_version=CONTRACT_VERSION,
                    run_id=scope.run_id,
                    envelope_id=authority.run.envelope_id,
                    envelope_nonce=authority.run.envelope_nonce,
                    submitted_by=command.actor_id,
                    captured_at=captured_at,
                    signed_at=signed_at,
                    effective_expires_at=effective_expires_at,
                )
            )
            self.db.execute(
                insert(GovernanceEvidenceNonceClaim.__table__).values(
                    id=command.nonce_claim_id,
                    org_id=scope.organization_id,
                    workspace_id=authority.run.workspace_id,
                    system_id=scope.system_id,
                    run_id=scope.run_id,
                    run_contract_version=CONTRACT_VERSION,
                    suite_execution_id=scope.suite_execution_id,
                    admission_id=command.admission_id,
                    admission_contract_version=CONTRACT_VERSION,
                    evidence_run_id=command.evidence_run_id,
                    passport_revision_id=command.passport_revision_id,
                    envelope_id=authority.run.envelope_id,
                    envelope_hash=authority.run.envelope_hash,
                    envelope_nonce=authority.run.envelope_nonce,
                    claimed_by=command.actor_id,
                    claimed_at=verified_at,
                )
            )
        except DBAPIError as error:
            self._raise_evidence_database_error(error)

        return VerifiedPassportV2SubmissionRecord(
            organization_id=scope.organization_id,
            workspace_id=authority.run.workspace_id,
            system_id=scope.system_id,
            run_id=scope.run_id,
            suite_execution_id=scope.suite_execution_id,
            evidence_run_id=command.evidence_run_id,
            passport_revision_id=command.passport_revision_id,
            verification_receipt_id=command.verification_receipt_id,
            admission_id=command.admission_id,
            nonce_claim_id=command.nonce_claim_id,
            envelope_hash=authority.run.envelope_hash,
            passport_content_hash=command.passport_content_hash,
            technical_status=command.technical_status,
            evidence_result_status=command.evidence_result_status,
            admission_status="verified",
            freshness_status="current",
            effective_expires_at=command.effective_expires_at,
            verified_at=command.verified_at,
        )
