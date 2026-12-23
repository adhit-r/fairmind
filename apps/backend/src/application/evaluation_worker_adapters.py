"""The suite adapters the worker supervisor runs, with each engine's verdict for the host to recompute.

Built here, not in src/infrastructure, because the verdict is engine code; scripts/run_worker_supervisor.py
passes ADAPTERS to the Supervisor.
"""

from collections.abc import Mapping

from src.application.ports.evaluation_worker import RunnerAdapter
from src.application.services.eval_engines.model import accuracy_verdict

ADAPTERS: Mapping[tuple[str, str], RunnerAdapter] = {
    (adapter.name, adapter.version): adapter
    for adapter in (
        RunnerAdapter(
            "ev-tst-01", "1.0.0", "1.0.0", "EV-TST-01", {"predictions": "predictions"},
            frozenset({"rows", "errors", "value", "accuracy", "macroF1", "mae", "rmse", "r2",
                       "baseline", "lastRelease", "dropVsLastRelease"}),  # apps/eval-runner METRICS
            accuracy_verdict,
        ),
    )
}
