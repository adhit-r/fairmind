"""Target and suite versions, and the tenant-bound evaluator catalog."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.governance_models import (
    GovernanceEvaluationSuiteVersion,
    GovernanceEvaluationTargetVersion,
    GovernanceEvaluatorRegistration,
    GovernanceEvidenceIssuer,
    GovernanceEvidenceSigningKey,
)
from src.application.evaluator_catalog_contracts import evaluator_binding_hash
from src.application.evaluator_registration import (
    EvaluatorIdentityBinding,
    EvaluatorRegistrationCeremonyError,
    EvaluatorRegistrationRecord,
)
from src.application.ports.evaluation_workbench import (
    EvaluationWorkbenchError,
    PersistSuiteCommand,
    PersistTargetCommand,
    SuiteBindingRecord,
    SystemScopeRecord,
    TargetBindingRecord,
)
from src.application.ports.evaluator_catalog import EvaluatorCatalogRecord
from src.domain.assurance.evaluation_v2 import canonical_json

from ._bindings import _BindingReads
from ._shared import _parse_timestamp


class _VersionCatalog(_BindingReads):
    # --------------------------------------------------------------
    # Target catalog.
    # --------------------------------------------------------------

    def load_system_scope(
        self,
        *,
        org_id: str,
        system_id: str,
        lock: bool,
    ) -> SystemScopeRecord | None:
        row = self._system_scope(org_id, system_id, lock=lock)
        return self._scope_record(row) if row is not None else None

    def target_identity_exists(
        self,
        *,
        scope: SystemScopeRecord,
        target_key: str,
        version: str,
    ) -> bool:
        targets = GovernanceEvaluationTargetVersion.__table__
        return (
            self.db.execute(
                select(targets.c.id).where(
                    targets.c.org_id == scope.organization_id,
                    targets.c.workspace_id == scope.workspace_id,
                    targets.c.system_id == scope.system_id,
                    targets.c.target_key == target_key,
                    targets.c.version == version,
                )
            ).scalar_one_or_none()
            is not None
        )

    def load_target_binding(
        self,
        *,
        scope: SystemScopeRecord,
        target_version_id: str,
        lock: bool,
    ) -> TargetBindingRecord | None:
        row = self._target_row(
            org_id=scope.organization_id,
            workspace_id=scope.workspace_id,
            system_id=scope.system_id,
            target_id=target_version_id,
            lock=lock,
        )
        return self._target_binding(row) if row is not None else None

    def cas_supersede_target(self, target: TargetBindingRecord) -> None:
        targets = GovernanceEvaluationTargetVersion.__table__
        result = self.db.execute(
            update(targets)
            .where(
                targets.c.id == target.id,
                targets.c.org_id == target.organization_id,
                targets.c.workspace_id == target.workspace_id,
                targets.c.system_id == target.system_id,
                targets.c.status == "active",
            )
            .values(status="superseded")
        )
        if result.rowcount != 1:
            raise self._error(
                "supersedes_state_conflict",
                "The prior target is no longer active and cannot be superseded.",
                409,
            )

    def persist_target(self, command: PersistTargetCommand) -> TargetBindingRecord:
        target = command.requested.to_dict()
        scope = command.scope
        targets = GovernanceEvaluationTargetVersion.__table__
        self.db.execute(
            insert(targets).values(
                id=command.target_id,
                org_id=scope.organization_id,
                workspace_id=scope.workspace_id,
                system_id=scope.system_id,
                target_key=target["targetKey"],
                target_kind=target["targetKind"],
                version=target["version"],
                system_version=target["systemVersion"],
                subject_kind=target["subjectKind"],
                subject_id=target["subjectId"],
                subject_version=target["subjectVersion"],
                subject_digest=target["subjectDigest"],
                deployment_id=target.get("deploymentId"),
                connector_binding_id=target.get("connectorBindingId"),
                manifest_json=target["manifestJson"],
                manifest_digest=target["manifestDigest"],
                status="active",
                supersedes_id=target.get("supersedesId"),
                created_by=command.actor_id,
                created_at=command.created_at,
            )
        )
        row = (
            self.db.execute(
                select(targets).where(
                    targets.c.id == command.target_id,
                    targets.c.org_id == scope.organization_id,
                    targets.c.workspace_id == scope.workspace_id,
                    targets.c.system_id == scope.system_id,
                )
            )
            .mappings()
            .one()
        )
        return self._target_binding(row)

    def list_target_bindings(
        self,
        *,
        org_id: str,
        system_id: str,
    ) -> list[TargetBindingRecord] | None:
        scope = self._system_scope(org_id, system_id)
        if scope is None:
            return None
        targets = GovernanceEvaluationTargetVersion.__table__
        rows = (
            self.db.execute(
                select(targets)
                .where(
                    targets.c.org_id == org_id,
                    targets.c.workspace_id == scope["workspace_id"],
                    targets.c.system_id == system_id,
                )
                .order_by(targets.c.created_at.desc(), targets.c.id.desc())
            )
            .mappings()
            .all()
        )
        return [self._target_binding(row) for row in rows]

    # --------------------------------------------------------------
    # Suite catalog.
    # --------------------------------------------------------------

    def suite_identity_exists(
        self,
        *,
        org_id: str,
        namespace: str,
        name: str,
        version: str,
    ) -> bool:
        suites = GovernanceEvaluationSuiteVersion.__table__
        return (
            self.db.execute(
                select(suites.c.id).where(
                    suites.c.owner_scope == org_id,
                    suites.c.namespace == namespace,
                    suites.c.name == name,
                    suites.c.version == version,
                )
            ).scalar_one_or_none()
            is not None
        )

    def persist_suite(self, command: PersistSuiteCommand) -> SuiteBindingRecord:
        suite = command.requested.to_dict()
        suites = GovernanceEvaluationSuiteVersion.__table__
        self.db.execute(
            insert(suites).values(
                id=command.suite_id,
                owner_org_id=command.organization_id,
                owner_scope=command.organization_id,
                namespace=suite["namespace"],
                name=suite["name"],
                version=suite["version"],
                suite_ref=suite["suiteRef"],
                manifest_json=suite["manifestJson"],
                manifest_digest=suite["manifestDigest"],
                target_kinds_json=canonical_json(suite["supportedTargetKinds"]),
                subject_kinds_json=canonical_json(suite["supportedSubjectKinds"]),
                lifecycle_phases_json=canonical_json(suite["lifecyclePhases"]),
                execution_depths_json=canonical_json(suite["executionDepths"]),
                delivery_modes_json=canonical_json(suite["deliveryModes"]),
                worker_type=suite["workerType"],
                runner_image_digest=suite.get("runnerImageDigest"),
                adapter_name=suite["adapterName"],
                adapter_version=suite["adapterVersion"],
                configuration_schema_json=canonical_json(suite["configurationSchema"]),
                configuration_defaults_json=canonical_json(suite["configurationDefaults"]),
                required_input_roles_json=canonical_json(suite["requiredInputRoles"]),
                default_budgets_json=canonical_json(suite["budgets"]),
                result_contract_version=suite["resultContractVersion"],
                status="draft",
                created_by=command.actor_id,
                created_at=command.created_at,
            )
        )
        row = (
            self.db.execute(
                select(suites).where(
                    suites.c.id == command.suite_id,
                    suites.c.owner_scope == command.organization_id,
                )
            )
            .mappings()
            .one()
        )
        return self._suite_binding(row)

    def list_suite_bindings(self, *, org_id: str) -> list[SuiteBindingRecord]:
        suites = GovernanceEvaluationSuiteVersion.__table__
        rows = (
            self.db.execute(
                select(suites)
                .where(suites.c.owner_scope.in_(["platform", org_id]))
                .order_by(suites.c.namespace, suites.c.name, suites.c.version)
            )
            .mappings()
            .all()
        )
        return [self._suite_binding(row) for row in rows]

    def load_suite_binding(
        self,
        *,
        org_id: str,
        suite_version_id: str,
        lock: bool,
    ) -> SuiteBindingRecord | None:
        row = self._suite_row(
            org_id=org_id,
            suite_version_id=suite_version_id,
            lock=lock,
        )
        return self._suite_binding(row) if row is not None else None

    def cas_activate_suite(
        self,
        *,
        suite: SuiteBindingRecord,
    ) -> SuiteBindingRecord:
        if suite.status == "draft":
            result = self.db.execute(
                update(GovernanceEvaluationSuiteVersion.__table__)
                .where(
                    GovernanceEvaluationSuiteVersion.id == suite.id,
                    GovernanceEvaluationSuiteVersion.owner_scope == suite.owner_scope,
                    GovernanceEvaluationSuiteVersion.status == "draft",
                )
                .values(status="active")
            )
            if result.rowcount != 1:
                raise self._error(
                    "suite_state_changed",
                    "Suite state changed concurrently.",
                    409,
                )
        updated = self._suite_row(
            org_id=suite.owner_scope,
            suite_version_id=suite.id,
            lock=True,
        )
        if updated is None:
            raise RuntimeError("activated suite could not be reloaded")
        return self._suite_binding(updated)


class EvaluatorCatalogRepositoryError(EvaluationWorkbenchError):
    """A durable catalog row cannot be trusted as an admission authority."""


class SqlAlchemyEvaluatorCatalogRepository:
    """Tenant-bound evaluator catalog adapter with CAS lifecycle updates.

    This adapter deliberately models identity authorization only.  It never
    infers evaluator quality, provider certification, worker readiness, or
    the truth of a submitted evidence result from a catalog row.
    """

    def __init__(self, session: Session) -> None:
        if not isinstance(session, Session):
            raise TypeError("SQLAlchemy Session required")
        self.db = session

    @staticmethod
    def _error(code: str, message: str, status_code: int = 409) -> EvaluatorCatalogRepositoryError:
        return EvaluatorCatalogRepositoryError(code, message, status_code=status_code)

    @staticmethod
    def _timestamp(value: datetime) -> str:
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise SqlAlchemyEvaluatorCatalogRepository._error(
                "evaluator_registration_invalid",
                "The evaluator registration persistence input is invalid.",
                422,
            )
        return value.astimezone(timezone.utc).isoformat()

    @classmethod
    def _record_from_row(cls, row: Mapping[str, Any]) -> EvaluatorCatalogRecord:
        try:
            binding = EvaluatorIdentityBinding(
                evaluator_id=row["evaluator_id"],
                source_type=row["source_type"],
                adapter_name=row["adapter_name"],
                adapter_version=row["adapter_version"],
                result_contract_version=row["result_contract_version"],
                issuer_id=row["issuer_id"],
                key_id=row["signing_key_id"],
            )
            binding_hash = row["binding_hash"]
            if not isinstance(binding_hash, str) or binding_hash != evaluator_binding_hash(binding):
                raise ValueError("binding hash does not match the exact tuple")
            record = EvaluatorRegistrationRecord(
                registration_id=row["id"],
                binding=binding,
                status=row["status"],
                submitted_by=row["submitted_by"],
                submitted_at=_parse_timestamp(row["submitted_at"]),
                reviewed_by=row["reviewed_by"],
                reviewed_at=(
                    None if row["reviewed_at"] is None else _parse_timestamp(row["reviewed_at"])
                ),
                review_rationale=row["review_rationale"],
                revoked_by=row["revoked_by"],
                revoked_at=(
                    None if row["revoked_at"] is None else _parse_timestamp(row["revoked_at"])
                ),
                revocation_rationale=row["revocation_rationale"],
            )
            organization_id = row["org_id"]
            if not isinstance(organization_id, str) or not organization_id:
                raise ValueError("organization is invalid")
            return EvaluatorCatalogRecord(
                organization_id=organization_id,
                registration=record,
                binding_hash=binding_hash,
            )
        except (
            EvaluatorRegistrationCeremonyError,
            KeyError,
            TypeError,
            ValueError,
        ) as error:
            raise cls._error(
                "evaluator_registration_integrity_conflict",
                "The stored evaluator registration failed integrity checks.",
            ) from error

    def _live_authority_row(
        self,
        *,
        organization_id: str,
        issuer_id: str,
        key_id: str,
        source_type: str,
        at: datetime,
        lock: bool,
    ) -> Mapping[str, Any] | None:
        issuers = GovernanceEvidenceIssuer.__table__
        signing_keys = GovernanceEvidenceSigningKey.__table__
        timestamp = self._timestamp(at)
        statement = (
            select(
                issuers.c.id.label("authority_issuer_id"),
                signing_keys.c.id.label("authority_signing_key_id"),
            )
            .select_from(
                issuers.join(
                    signing_keys,
                    (signing_keys.c.issuer_id == issuers.c.id)
                    & (signing_keys.c.org_id == issuers.c.org_id),
                )
            )
            .where(
                issuers.c.org_id == organization_id,
                issuers.c.issuer_key == issuer_id,
                issuers.c.issuer_type == source_type,
                issuers.c.status == "active",
                signing_keys.c.key_id == key_id,
                signing_keys.c.revoked_at.is_(None),
                signing_keys.c.valid_from <= timestamp,
                timestamp < signing_keys.c.valid_until,
            )
        )
        if lock:
            statement = statement.with_for_update()
        return self.db.execute(statement).mappings().one_or_none()

    def find_by_binding(
        self,
        *,
        organization_id: str,
        binding: EvaluatorIdentityBinding,
    ) -> EvaluatorCatalogRecord | None:
        table = GovernanceEvaluatorRegistration.__table__
        row = (
            self.db.execute(
                select(table).where(
                    table.c.org_id == organization_id,
                    table.c.evaluator_id == binding.evaluator_id,
                    table.c.source_type == binding.source_type,
                    table.c.adapter_name == binding.adapter_name,
                    table.c.adapter_version == binding.adapter_version,
                    table.c.result_contract_version == binding.result_contract_version,
                    table.c.issuer_id == binding.issuer_id,
                    table.c.signing_key_id == binding.key_id,
                )
            )
            .mappings()
            .one_or_none()
        )
        return None if row is None else self._record_from_row(row)

    def get_registration(
        self,
        *,
        organization_id: str,
        registration_id: str,
        lock: bool,
    ) -> EvaluatorCatalogRecord | None:
        table = GovernanceEvaluatorRegistration.__table__
        statement = select(table).where(
            table.c.id == registration_id,
            table.c.org_id == organization_id,
        )
        if lock:
            statement = statement.with_for_update()
        row = self.db.execute(statement).mappings().one_or_none()
        return None if row is None else self._record_from_row(row)

    def list_registrations(
        self,
        *,
        organization_id: str,
        limit: int,
        offset: int,
    ) -> list[EvaluatorCatalogRecord]:
        table = GovernanceEvaluatorRegistration.__table__
        rows = (
            self.db.execute(
                select(table)
                .where(table.c.org_id == organization_id)
                .order_by(table.c.submitted_at, table.c.id)
                .limit(limit)
                .offset(offset)
            )
            .mappings()
            .all()
        )
        return [self._record_from_row(row) for row in rows]

    def signing_authority_is_live(
        self,
        *,
        organization_id: str,
        issuer_id: str,
        key_id: str,
        source_type: str,
        at: datetime,
        lock: bool,
    ) -> bool:
        return self._live_authority_row(
            organization_id=organization_id,
            issuer_id=issuer_id,
            key_id=key_id,
            source_type=source_type,
            at=at,
            lock=lock,
        ) is not None

    def insert_registration(self, record: EvaluatorCatalogRecord) -> EvaluatorCatalogRecord:
        if not isinstance(record, EvaluatorCatalogRecord):
            raise self._error(
                "evaluator_registration_invalid",
                "The evaluator registration persistence input is invalid.",
                422,
            )
        binding = record.binding
        if record.binding_hash != evaluator_binding_hash(binding):
            raise self._error(
                "evaluator_registration_integrity_conflict",
                "The evaluator registration binding hash is invalid.",
            )
        authority = self._live_authority_row(
            organization_id=record.organization_id,
            issuer_id=binding.issuer_id,
            key_id=binding.key_id,
            source_type=binding.source_type,
            at=record.registration.submitted_at,
            lock=True,
        )
        if authority is None:
            raise self._error(
                "evaluator_registration_signing_authority_untrusted",
                "The evaluator issuer and signing key are not live in this organization.",
            )
        registration = record.registration
        table = GovernanceEvaluatorRegistration.__table__
        try:
            self.db.execute(
                insert(table).values(
                    id=registration.registration_id,
                    org_id=record.organization_id,
                    evaluator_id=binding.evaluator_id,
                    source_type=binding.source_type,
                    adapter_name=binding.adapter_name,
                    adapter_version=binding.adapter_version,
                    result_contract_version=binding.result_contract_version,
                    issuer_id=binding.issuer_id,
                    signing_key_id=binding.key_id,
                    authority_issuer_id=authority["authority_issuer_id"],
                    authority_signing_key_id=authority["authority_signing_key_id"],
                    binding_hash=record.binding_hash,
                    status=registration.status,
                    submitted_by=registration.submitted_by,
                    submitted_at=self._timestamp(registration.submitted_at),
                    reviewed_by=registration.reviewed_by,
                    reviewed_at=(
                        None
                        if registration.reviewed_at is None
                        else self._timestamp(registration.reviewed_at)
                    ),
                    review_rationale=registration.review_rationale,
                    revoked_by=registration.revoked_by,
                    revoked_at=(
                        None
                        if registration.revoked_at is None
                        else self._timestamp(registration.revoked_at)
                    ),
                    revocation_rationale=registration.revocation_rationale,
                )
            )
        except IntegrityError as error:
            raise self._error(
                "evaluator_registration_exists",
                "An evaluator registration already exists for this exact binding.",
            ) from error
        persisted = self.get_registration(
            organization_id=record.organization_id,
            registration_id=registration.registration_id,
            lock=False,
        )
        if persisted is None:
            raise self._error(
                "evaluator_registration_integrity_conflict",
                "The evaluator registration could not be read after persistence.",
            )
        return persisted

    def replace_registration(
        self,
        record: EvaluatorCatalogRecord,
        *,
        expected_status: str,
    ) -> EvaluatorCatalogRecord | None:
        if not isinstance(record, EvaluatorCatalogRecord):
            raise self._error(
                "evaluator_registration_invalid",
                "The evaluator registration persistence input is invalid.",
                422,
            )
        if record.binding_hash != evaluator_binding_hash(record.binding):
            raise self._error(
                "evaluator_registration_integrity_conflict",
                "The evaluator registration binding hash is invalid.",
            )
        registration = record.registration
        table = GovernanceEvaluatorRegistration.__table__
        result = self.db.execute(
            update(table)
            .where(
                table.c.id == registration.registration_id,
                table.c.org_id == record.organization_id,
                table.c.status == expected_status,
            )
            .values(
                status=registration.status,
                reviewed_by=registration.reviewed_by,
                reviewed_at=(
                    None
                    if registration.reviewed_at is None
                    else self._timestamp(registration.reviewed_at)
                ),
                review_rationale=registration.review_rationale,
                revoked_by=registration.revoked_by,
                revoked_at=(
                    None
                    if registration.revoked_at is None
                    else self._timestamp(registration.revoked_at)
                ),
                revocation_rationale=registration.revocation_rationale,
            )
        )
        if result.rowcount != 1:
            return None
        return self.get_registration(
            organization_id=record.organization_id,
            registration_id=registration.registration_id,
            lock=False,
        )
