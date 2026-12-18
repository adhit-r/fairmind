"""Internal evaluation worker listener (port 8100); never the public :8000 app.

Run: ``uvicorn api.worker_main:app --host 0.0.0.0 --port 8100``. It serves only
the worker job routes (including the lease-bound input broker) and, when enabled, the expired-lease recovery loop.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from api.composition.evaluation_worker_jobs import (
    build_evaluation_worker_queue,
    build_worker_session_factory_from_settings,
)
from config.migration_integrity import verify_assurance_migration_integrity
from config.settings import settings
from src.application.ports.evaluation_artifacts import ArtifactStoreError
from src.infrastructure.storage.s3_artifact_store import build_s3_artifact_store
from src.api.routers.evaluation_worker import (
    WorkerRetry,
    WorkerStop,
    evaluation_worker_router,
    retry_response,
    stop_response,
)

logger = logging.getLogger("fairmind.worker_api")


async def recovery_loop(queue, *, interval_seconds: int, limit: int) -> None:
    """Every interval, recover expired leases; the database lock admits one sweeper."""

    while True:
        await asyncio.sleep(interval_seconds)
        try:
            recovered = await run_in_threadpool(queue.recover_all_expired, limit=limit)
        except Exception as error:  # a failed sweep must not stop the next one
            logger.warning(
                "Worker lease recovery sweep failed: %s",
                getattr(error, "code", type(error).__name__),
            )
            continue
        if recovered:
            logger.info("Worker lease recovery sweep recovered %d attempts", recovered)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.last_worker_contact = None
    app.state.evaluation_worker_queue = None
    app.state.evaluation_artifact_store = None
    if not (settings.assurance_v2_enabled and settings.evaluation_worker_api_enabled):
        logger.info("Evaluation worker API is disabled")
        yield
        return
    factory = build_worker_session_factory_from_settings()
    engine = factory.kw["bind"]
    sweep = None
    try:
        verify_assurance_migration_integrity(
            engine,
            enabled=True,
            postgresql_schema=settings.assurance_migration_schema,
        )
        queue = build_evaluation_worker_queue(factory)
        app.state.evaluation_worker_queue = queue
        try:
            app.state.evaluation_artifact_store = build_s3_artifact_store(settings)
        except ArtifactStoreError:
            logger.info("Evaluation artifact store is not configured; input reads answer stop")
        if settings.evaluation_worker_recovery_enabled:
            sweep = asyncio.create_task(
                recovery_loop(
                    queue,
                    interval_seconds=settings.evaluation_worker_recovery_interval_seconds,
                    limit=settings.evaluation_worker_recovery_limit,
                )
            )
        yield
    finally:
        if sweep is not None:
            sweep.cancel()
        app.state.evaluation_worker_queue = None
        app.state.evaluation_artifact_store = None
        engine.dispose()


def create_worker_app() -> FastAPI:
    worker_app = FastAPI(
        title="FairMind evaluation worker API",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    worker_app.include_router(evaluation_worker_router)
    worker_app.add_exception_handler(WorkerStop, stop_response)
    worker_app.add_exception_handler(WorkerRetry, retry_response)

    @worker_app.get("/health/ready", include_in_schema=False)
    def ready():
        if not (settings.assurance_v2_enabled and settings.evaluation_worker_api_enabled):
            return {"status": "disabled"}
        # Polling an empty queue counts. A bound port, rejected token or failed
        # database transaction does not. Long attempts report via heartbeat.
        contact = getattr(worker_app.state, "last_worker_contact", None)
        if (getattr(worker_app.state, "evaluation_worker_queue", None) is None
                or contact is None or time.monotonic() - contact > 90):
            return JSONResponse(status_code=503, content={"status": "not_ready"})
        return {"status": "ready"}

    return worker_app


app = create_worker_app()

__all__ = ["app", "create_worker_app", "recovery_loop"]
