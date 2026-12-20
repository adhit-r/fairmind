"""P1 contract boundary for isolated evaluation workers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from src.application.ports.evaluation_workbench import FrozenJsonObject
from src.domain.assurance.evaluation_v2 import ExecutionEnvelopeV2


@dataclass(frozen=True, slots=True)
class WorkerCapabilities:
    """Static capabilities exposed before exact-envelope execution."""

    worker_type: str
    supported_execution_depths: tuple[str, ...]
    supported_lifecycle_phases: tuple[str, ...]


class EvaluationWorkerPort(Protocol):
    """Execution boundary; concrete sandbox adapters and routes remain unavailable."""

    @property
    def capabilities(self) -> WorkerCapabilities: ...

    def execute(self, envelope: ExecutionEnvelopeV2) -> FrozenJsonObject: ...


@dataclass(frozen=True)
class RunnerAdapter:
    """How one suite adapter (name, version) drives an apps/eval-runner engine."""

    name: str
    version: str
    result_contract: str
    engine: str
    slots: Mapping[str, str]  # envelope input role -> runner input slot
    metrics: frozenset[str]  # the only metric names that may reach a signed Passport
    # (metrics, suite configuration) -> (status, why): the engine's own verdict, run again on the host so the
    # container cannot choose its status; raises ValueError when the metrics are out of range or inconsistent.
    verdict: Callable[[dict[str, Any], dict[str, Any]], tuple[str, str]]


__all__ = ["EvaluationWorkerPort", "RunnerAdapter", "WorkerCapabilities"]
