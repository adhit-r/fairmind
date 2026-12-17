"""Plan preflight, activation, and graph persistence."""

from __future__ import annotations

import uuid

from sqlalchemy import insert, select, update

from database.governance_models import GovernanceEvaluationPlan, GovernanceEvaluationPlanSuite
from src.application.ports.evaluation_workbench import (
    PersistPlanCommand,
    PlanCreationBindings,
    PlanGraphRecord,
    SuiteBindingRecord,
)
from src.domain.assurance.evaluation_v2 import CONTRACT_VERSION, canonical_json

from ._bindings import _BindingReads


class _Planning(_BindingReads):
    def load_plan_creation_bindings(
        self,
        *,
        org_id: str,
        system_id: str,
        target_version_id: str,
        trust_policy_version_id: str,
        suite_version_ids: tuple[str, ...],
        lock: bool,
    ) -> PlanCreationBindings | None:
        scope = self._system_scope(org_id, system_id, lock=lock)
        if scope is None:
            return None
        target = self._target_row(
            org_id=org_id,
            workspace_id=scope["workspace_id"],
            system_id=system_id,
            target_id=target_version_id,
            lock=lock,
        )
        trust = self._trust_row(
            org_id=org_id,
            trust_id=trust_policy_version_id,
            lock=lock,
        )
        if target is None or trust is None:
            return None
        suites: list[SuiteBindingRecord] = []
        for suite_version_id in suite_version_ids:
            suite = self._suite_row(
                org_id=org_id,
                suite_version_id=suite_version_id,
                lock=lock,
            )
            if suite is None:
                return None
            suites.append(self._suite_binding(suite))
        return PlanCreationBindings(
            scope=self._scope_record(scope),
            target=self._target_binding(target),
            trust_policy=self._trust_binding(trust),
            suites=tuple(suites),
        )

    def load_plan_graph(
        self,
        *,
        org_id: str,
        system_id: str,
        plan_id: str,
        lock: bool,
    ) -> PlanGraphRecord | None:
        scope = self._system_scope(org_id, system_id, lock=lock)
        if scope is None:
            return None
        plan = self._plan_row(
            org_id=org_id,
            workspace_id=scope["workspace_id"],
            system_id=system_id,
            plan_id=plan_id,
            lock=lock,
        )
        if plan is None:
            return None
        target = self._target_row(
            org_id=org_id,
            workspace_id=scope["workspace_id"],
            system_id=system_id,
            target_id=plan["target_version_id"],
            lock=lock,
        )
        trust = self._trust_row(
            org_id=org_id,
            trust_id=plan["trust_policy_version_id"],
            lock=lock,
        )
        if target is None or trust is None:
            return None
        suites = self._bound_suites(
            plan_id,
            org_id,
            scope["workspace_id"],
            system_id,
            lock=lock,
        )
        return PlanGraphRecord(
            scope=self._scope_record(scope),
            plan=self._plan_binding(plan),
            target=self._target_binding(target),
            trust_policy=self._trust_binding(trust),
            suites=tuple(self._plan_suite_binding(suite) for suite in suites),
        )

    def persist_plan(self, command: PersistPlanCommand) -> PlanGraphRecord:
        requested = command.requested.to_dict()
        scope = command.bindings.scope
        target = command.bindings.target
        trust = command.bindings.trust_policy
        self.db.execute(
            insert(GovernanceEvaluationPlan.__table__).values(
                id=command.plan_id,
                org_id=scope.organization_id,
                workspace_id=scope.workspace_id,
                system_id=scope.system_id,
                name=requested["name"],
                target_kind=target.target_kind,
                lifecycle_phases_json=canonical_json(requested["lifecyclePhases"]),
                execution_depth=requested["executionDepth"],
                enforcement_mode=requested["enforcementMode"],
                delivery_mode=requested["deliveryMode"],
                suite_refs_json=canonical_json(
                    [selection.suite.suite_ref for selection in command.suites]
                ),
                status="draft",
                created_by=command.actor_id,
                updated_by=command.actor_id,
                created_at=command.created_at,
                updated_at=command.created_at,
                contract_version=CONTRACT_VERSION,
                target_version_id=target.id,
                plan_content_hash=command.plan_content_hash,
                trust_policy_version_id=trust.id,
            )
        )
        for selection in command.suites:
            self.db.execute(
                insert(GovernanceEvaluationPlanSuite.__table__).values(
                    id=str(uuid.uuid4()),
                    org_id=scope.organization_id,
                    workspace_id=scope.workspace_id,
                    system_id=scope.system_id,
                    plan_id=command.plan_id,
                    suite_version_id=selection.suite.id,
                    suite_owner_scope=selection.suite.owner_scope,
                    ordinal=selection.ordinal,
                    configuration_json=canonical_json(selection.configuration.to_dict()),
                    configuration_hash=selection.configuration_hash,
                    created_at=command.created_at,
                )
            )
        graph = self.load_plan_graph(
            org_id=scope.organization_id,
            system_id=scope.system_id,
            plan_id=command.plan_id,
            lock=True,
        )
        if graph is None:
            raise RuntimeError("persisted plan graph could not be reloaded")
        return graph

    def cas_activate_plan(
        self,
        *,
        graph: PlanGraphRecord,
        actor_id: str,
        updated_at: str,
    ) -> PlanGraphRecord:
        if graph.plan.status == "draft":
            result = self.db.execute(
                update(GovernanceEvaluationPlan.__table__)
                .where(
                    GovernanceEvaluationPlan.id == graph.plan.id,
                    GovernanceEvaluationPlan.org_id == graph.scope.organization_id,
                    GovernanceEvaluationPlan.workspace_id == graph.scope.workspace_id,
                    GovernanceEvaluationPlan.system_id == graph.scope.system_id,
                    GovernanceEvaluationPlan.contract_version == CONTRACT_VERSION,
                    GovernanceEvaluationPlan.status == "draft",
                )
                .values(status="active", updated_by=actor_id, updated_at=updated_at)
            )
            if result.rowcount != 1:
                raise self._error(
                    "plan_state_changed",
                    "Plan state changed concurrently.",
                    409,
                )
        updated = self.load_plan_graph(
            org_id=graph.scope.organization_id,
            system_id=graph.scope.system_id,
            plan_id=graph.plan.id,
            lock=True,
        )
        if updated is None:
            raise RuntimeError("activated plan graph could not be reloaded")
        return updated

    def list_plan_graphs(
        self,
        *,
        org_id: str,
        system_id: str,
    ) -> list[PlanGraphRecord] | None:
        scope = self._system_scope(org_id, system_id)
        if scope is None:
            return None
        plans = GovernanceEvaluationPlan.__table__
        plan_ids = (
            self.db.execute(
                select(plans.c.id)
                .where(
                    plans.c.org_id == org_id,
                    plans.c.workspace_id == scope["workspace_id"],
                    plans.c.system_id == system_id,
                    plans.c.contract_version == CONTRACT_VERSION,
                )
                .order_by(plans.c.created_at.desc())
            )
            .scalars()
            .all()
        )
        result: list[PlanGraphRecord] = []
        for plan_id in plan_ids:
            graph = self.load_plan_graph(
                org_id=org_id,
                system_id=system_id,
                plan_id=plan_id,
                lock=False,
            )
            if graph is not None:
                result.append(graph)
        return result

    def get_plan_graph(
        self,
        *,
        org_id: str,
        system_id: str,
        plan_id: str,
    ) -> PlanGraphRecord | None:
        return self.load_plan_graph(
            org_id=org_id,
            system_id=system_id,
            plan_id=plan_id,
            lock=False,
        )
