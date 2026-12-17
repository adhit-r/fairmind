"""Scoped version and plan bindings used by planning and evidence operations."""

from __future__ import annotations

from typing import Any, Mapping

from sqlalchemy import select

from database.governance_models import (
    GovernanceEvaluationPlan,
    GovernanceEvaluationPlanSuite,
    GovernanceEvaluationSuiteVersion,
    GovernanceEvaluationTargetVersion,
    GovernanceEvidenceTrustPolicyVersion,
)
from src.application.ports.evaluation_workbench import (
    PlanBindingRecord,
    PlanSuiteBindingRecord,
    SuiteBindingRecord,
    SystemScopeRecord,
    TargetBindingRecord,
    TrustPolicyBindingRecord,
)
from src.domain.assurance.evaluation_v2 import (
    CONTRACT_VERSION,
    MAX_BUDGETS_BYTES,
    MAX_CONFIGURATION_DEFAULTS_BYTES,
    MAX_CONFIGURATION_SCHEMA_BYTES,
    MAX_SUITE_CONFIGURATION_BYTES,
    MAX_SUITE_MANIFEST_BYTES,
    MAX_TARGET_MANIFEST_BYTES,
)

from ._shared import _MAX_BINDING_LIST_BYTES, _MAX_TRUST_POLICY_BYTES, _WorkbenchBase


class _BindingReads(_WorkbenchBase):
    def _suite_row(self, *, org_id: str, suite_version_id: str, lock: bool = False):
        suites = GovernanceEvaluationSuiteVersion.__table__
        statement = select(suites).where(
            suites.c.id == suite_version_id,
            suites.c.owner_scope.in_(["platform", org_id]),
        )
        if lock:
            statement = statement.with_for_update()
        return self.db.execute(statement).mappings().one_or_none()

    def _target_row(
        self, *, org_id: str, workspace_id: str, system_id: str, target_id: str, lock=False
    ):
        targets = GovernanceEvaluationTargetVersion.__table__
        statement = select(targets).where(
            targets.c.id == target_id,
            targets.c.org_id == org_id,
            targets.c.workspace_id == workspace_id,
            targets.c.system_id == system_id,
        )
        if lock:
            statement = statement.with_for_update()
        return self.db.execute(statement).mappings().one_or_none()

    def _trust_row(self, *, org_id: str, trust_id: str, lock=False):
        policies = GovernanceEvidenceTrustPolicyVersion.__table__
        statement = select(policies).where(policies.c.id == trust_id, policies.c.org_id == org_id)
        if lock:
            statement = statement.with_for_update()
        return self.db.execute(statement).mappings().one_or_none()

    def _plan_row(
        self, *, org_id: str, workspace_id: str, system_id: str, plan_id: str, lock=False
    ):
        plans = GovernanceEvaluationPlan.__table__
        statement = select(plans).where(
            plans.c.id == plan_id,
            plans.c.org_id == org_id,
            plans.c.workspace_id == workspace_id,
            plans.c.system_id == system_id,
            plans.c.contract_version == CONTRACT_VERSION,
        )
        if lock:
            statement = statement.with_for_update()
        return self.db.execute(statement).mappings().one_or_none()

    def _bound_suites(
        self,
        plan_id: str,
        org_id: str,
        workspace_id: str,
        system_id: str,
        *,
        lock=False,
    ):
        selections = GovernanceEvaluationPlanSuite.__table__
        suites = GovernanceEvaluationSuiteVersion.__table__
        statement = (
            select(
                selections.c.ordinal,
                selections.c.configuration_json,
                selections.c.configuration_hash,
                *[column for column in suites.c],
            )
            .select_from(
                selections.join(
                    suites,
                    (suites.c.id == selections.c.suite_version_id)
                    & (suites.c.owner_scope == selections.c.suite_owner_scope),
                )
            )
            .where(
                selections.c.plan_id == plan_id,
                selections.c.org_id == org_id,
                selections.c.workspace_id == workspace_id,
                selections.c.system_id == system_id,
                selections.c.suite_owner_scope.in_(["platform", org_id]),
            )
            .order_by(selections.c.ordinal)
        )
        if lock:
            statement = statement.with_for_update()
        return self.db.execute(statement).mappings().all()

    @staticmethod
    def _scope_record(row: Mapping[str, Any]) -> SystemScopeRecord:
        return SystemScopeRecord(
            organization_id=row["org_id"],
            workspace_id=row["workspace_id"],
            system_id=row["system_id"],
        )

    def _target_binding(self, row: Mapping[str, Any]) -> TargetBindingRecord:
        return TargetBindingRecord(
            id=row["id"],
            organization_id=row["org_id"],
            workspace_id=row["workspace_id"],
            system_id=row["system_id"],
            target_key=row["target_key"],
            target_kind=row["target_kind"],
            version=row["version"],
            system_version=row["system_version"],
            subject_kind=row["subject_kind"],
            subject_id=row["subject_id"],
            subject_version=row["subject_version"],
            subject_digest=row["subject_digest"],
            deployment_id=row["deployment_id"],
            connector_binding_id=row["connector_binding_id"],
            manifest=self._stored_json_object(
                row["manifest_json"],
                maximum_bytes=MAX_TARGET_MANIFEST_BYTES,
            ),
            manifest_digest=row["manifest_digest"],
            status=row["status"],
            supersedes_id=row["supersedes_id"],
            created_by=row["created_by"],
            created_at=row["created_at"],
        )

    def _trust_binding(self, row: Mapping[str, Any]) -> TrustPolicyBindingRecord:
        return TrustPolicyBindingRecord(
            id=row["id"],
            organization_id=row["org_id"],
            version=row["version"],
            policy=self._stored_json_object(
                row["policy_json"],
                maximum_bytes=_MAX_TRUST_POLICY_BYTES,
            ),
            policy_hash=row["policy_hash"],
            status=row["status"],
        )

    def _suite_binding(self, row: Mapping[str, Any]) -> SuiteBindingRecord:
        return SuiteBindingRecord(
            id=row["id"],
            owner_organization_id=row["owner_org_id"],
            owner_scope=row["owner_scope"],
            namespace=row["namespace"],
            name=row["name"],
            version=row["version"],
            suite_ref=row["suite_ref"],
            manifest=self._stored_json_object(
                row["manifest_json"],
                maximum_bytes=MAX_SUITE_MANIFEST_BYTES,
            ),
            manifest_digest=row["manifest_digest"],
            target_kinds=self._stored_string_array(
                row["target_kinds_json"], maximum_bytes=_MAX_BINDING_LIST_BYTES
            ),
            subject_kinds=self._stored_string_array(
                row["subject_kinds_json"], maximum_bytes=_MAX_BINDING_LIST_BYTES
            ),
            lifecycle_phases=self._stored_string_array(
                row["lifecycle_phases_json"], maximum_bytes=_MAX_BINDING_LIST_BYTES
            ),
            execution_depths=self._stored_string_array(
                row["execution_depths_json"], maximum_bytes=_MAX_BINDING_LIST_BYTES
            ),
            delivery_modes=self._stored_string_array(
                row["delivery_modes_json"], maximum_bytes=_MAX_BINDING_LIST_BYTES
            ),
            worker_type=row["worker_type"],
            runner_image_digest=row["runner_image_digest"],
            adapter_name=row["adapter_name"],
            adapter_version=row["adapter_version"],
            configuration_schema=self._stored_json_object(
                row["configuration_schema_json"],
                maximum_bytes=MAX_CONFIGURATION_SCHEMA_BYTES,
            ),
            configuration_defaults=self._stored_json_object(
                row["configuration_defaults_json"],
                maximum_bytes=MAX_CONFIGURATION_DEFAULTS_BYTES,
            ),
            required_input_roles=self._stored_string_array(
                row["required_input_roles_json"],
                maximum_bytes=_MAX_BINDING_LIST_BYTES,
                allow_empty=True,
            ),
            budgets=self._stored_json_object(
                row["default_budgets_json"],
                maximum_bytes=MAX_BUDGETS_BYTES,
            ),
            result_contract_version=row["result_contract_version"],
            status=row["status"],
            created_by=row["created_by"],
            created_at=row["created_at"],
        )

    def _plan_suite_binding(self, row: Mapping[str, Any]) -> PlanSuiteBindingRecord:
        return PlanSuiteBindingRecord(
            suite=self._suite_binding(row),
            ordinal=row["ordinal"],
            configuration=self._stored_json_object(
                row["configuration_json"],
                maximum_bytes=MAX_SUITE_CONFIGURATION_BYTES,
            ),
            configuration_hash=row["configuration_hash"],
        )

    def _plan_binding(self, row: Mapping[str, Any]) -> PlanBindingRecord:
        return PlanBindingRecord(
            id=row["id"],
            organization_id=row["org_id"],
            workspace_id=row["workspace_id"],
            system_id=row["system_id"],
            name=row["name"],
            contract_version=row["contract_version"],
            target_version_id=row["target_version_id"],
            target_kind=row["target_kind"],
            lifecycle_phases=self._stored_string_array(
                row["lifecycle_phases_json"],
                maximum_bytes=_MAX_BINDING_LIST_BYTES,
            ),
            execution_depth=row["execution_depth"],
            enforcement_mode=row["enforcement_mode"],
            delivery_mode=row["delivery_mode"],
            trust_policy_version_id=row["trust_policy_version_id"],
            plan_content_hash=row["plan_content_hash"],
            status=row["status"],
            created_by=row["created_by"],
            updated_by=row["updated_by"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
