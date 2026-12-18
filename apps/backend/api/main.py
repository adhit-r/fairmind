"""
FairMind AI Governance Platform - Production-Ready Backend API

This service provides comprehensive AI governance capabilities including:
- Advanced bias detection and fairness analysis
- Model explainability and interpretability
- Compliance scoring and regulatory reporting
- Real-time monitoring and alerting
- Versioned assurance planning and evidence review
"""

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.routing import iter_route_contexts
from contextlib import asynccontextmanager
import asyncio
import logging
import os
from pathlib import Path
from datetime import datetime, timezone

# Import production-ready configuration
from config.settings import settings
from config.logging import get_logger
from config.database import init_database, close_database
from config.cache import init_cache, close_cache
from config.authentik_config import init_authentik_config
from core.middleware.auth import NeonAuthMiddleware
from core.middleware.audit import AuditLoggingMiddleware
from core.middleware.org_isolation import OrgIsolationMiddleware
from core.middleware import ErrorHandlingMiddleware, RequestLoggingMiddleware
from core.middleware.error_handling import public_validation_errors
from middleware.security import (
    SecurityHeadersMiddleware,
    DemoReadOnlyMiddleware,
    RateLimitMiddleware,
    JWTAuthenticationMiddleware,
)
from services.health import health_service
from api.routes.org_scope import org_member
from src.application.services.governance_assurance_service import OrgMembership

# Get logger
logger = get_logger("main")


# Postgres advisory lock keys for the timed sweeps below (any distinct bigints).
_AUTOPILOT_LOCK = 7_310_001
_POLICY_ALERT_LOCK = 7_310_002
_DISCOVERY_LOCK = 7_310_003
_TASK_REMINDER_LOCK = 7_310_004
_LIFECYCLE_LOCK = 7_310_005


async def _session_call(operation):
    """A cancelled await must not close a pooled connection still in use by the driver."""
    task = asyncio.create_task(asyncio.to_thread(operation))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


async def _exclusively(key: int, work, *, interval: int = 0) -> bool:
    """Check the persisted schedule under the same session lock as the work."""
    from sqlalchemy import text
    from database.connection import db_manager as orm_db_manager

    conn = None
    locked = False
    succeeded = False

    def claim():
        nonlocal conn, locked
        conn = orm_db_manager.engine.connect()
        try:
            locked = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar()
            remaining = None
            if locked and interval:
                remaining = conn.execute(text(
                    "SELECT EXTRACT(epoch FROM last_success_at - now()) + :interval "
                    "FROM periodic_sweeps WHERE lock_key = :k"
                ), {"k": key, "interval": interval}).scalar()
            # The session lock survives COMMIT. Avoid an idle transaction during I/O.
            conn.commit()
        except BaseException:
            # A driver error can leave it unclear whether Postgres granted the lock.
            locked = False
            conn.invalidate()
            raise
        if remaining is not None and remaining < -60:
            logger.warning("Periodic sweep %s overdue by %d seconds", key, -remaining)
        return locked and (remaining is None or remaining <= 0)

    def finish():
        try:
            if succeeded and interval:
                # Commit the timestamp before another worker can acquire the lock.
                with conn.begin():
                    conn.execute(text(
                        "INSERT INTO periodic_sweeps (lock_key, last_success_at) VALUES (:k, now()) "
                        "ON CONFLICT (lock_key) DO UPDATE SET last_success_at = EXCLUDED.last_success_at"
                    ), {"k": key})
            if locked:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
        except BaseException:
            conn.invalidate()  # never return a locked session to the pool
            raise
        finally:
            conn.close()

    try:
        if not await _session_call(claim):
            return False
        await work()
        succeeded = True
        return True
    finally:
        if conn is not None:
            await _session_call(finish)


async def _pause_until_next_sweep(stop: asyncio.Event, interval: int) -> None:
    try:
        async with asyncio.timeout(interval):
            await stop.wait()
    except TimeoutError:
        pass


async def _periodic_loop(key: int, interval: int, stop: asyncio.Event, work) -> None:
    while not stop.is_set():
        try:
            await _exclusively(key, work, interval=interval)
        except Exception:
            logger.exception("Periodic sweep %s failed", key)
        # Check immediately on startup. Bound restart lag even for hourly tasks.
        await _pause_until_next_sweep(stop, min(60, interval))


async def _autopilot_loop(interval: int, stop: asyncio.Event) -> None:
    from database.connection import db_manager as orm_db_manager
    from api.routes.autopilot import sweep

    await _periodic_loop(_AUTOPILOT_LOCK, interval, stop, lambda: sweep(orm_db_manager.SessionLocal))


async def _discovery_loop(interval: int, stop: asyncio.Event) -> None:
    from database.connection import db_manager as orm_db_manager
    from api.routes.integrations import sweep

    await _periodic_loop(_DISCOVERY_LOCK, interval, stop, lambda: sweep(orm_db_manager.SessionLocal))


async def _policy_alert_loop(interval: int, stop: asyncio.Event) -> None:
    from database.connection import db_manager as orm_db_manager
    from src.application.services.policy_service import sweep_policy_alerts
    from src.infrastructure.email.resend_service import email_service

    await _periodic_loop(
        _POLICY_ALERT_LOCK, interval, stop,
        lambda: sweep_policy_alerts(orm_db_manager.SessionLocal, email_service.send_policy_alert, settings.frontend_url),
    )


async def _task_reminder_loop(interval: int, stop: asyncio.Event) -> None:
    from database.connection import db_manager as orm_db_manager
    from api.routes.tasks import sweep_task_reminders
    from src.infrastructure.email.resend_service import email_service

    await _periodic_loop(
        _TASK_REMINDER_LOCK, interval, stop,
        lambda: sweep_task_reminders(orm_db_manager.SessionLocal, email_service.send_task_reminder, settings.frontend_url),
    )


async def _lifecycle_loop(interval: int, stop: asyncio.Event) -> None:
    from database.connection import db_manager as orm_db_manager
    from api.routes.ai_governance import sweep_lifecycle_stages

    await _periodic_loop(_LIFECYCLE_LOCK, interval, stop, lambda: sweep_lifecycle_stages(orm_db_manager.SessionLocal))


async def _job_recovery_loop(stop: asyncio.Event) -> None:
    from api.routes.evaluation_runs import recover_abandoned_jobs
    from database.connection import db_manager

    while not stop.is_set():
        try:
            recovered = await asyncio.to_thread(recover_abandoned_jobs, db_manager.engine)
            if recovered:
                logger.warning("Reconciled %s evaluation jobs with expired leases", recovered)
        except Exception:
            logger.exception("Evaluation job recovery failed")
        await _pause_until_next_sweep(stop, 60)


async def _system_assurance_schedule_loop(interval: int, stop: asyncio.Event) -> None:
    from database.connection import db_manager as orm_db_manager
    from src.application.services.system_assurance_schedule import run_due_schedules

    while not stop.is_set():
        try:
            await asyncio.to_thread(run_due_schedules, orm_db_manager.SessionLocal)
        except Exception:
            logger.exception("System assurance schedule sweep failed")
        await _pause_until_next_sweep(stop, interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan events."""
    # Startup
    logger.info(f"Starting FairMind API in {settings.environment} mode")

    # Initialize Authentik config if enabled
    try:
        if settings.authentik_enabled:
            if settings.authentik_jwks_url and settings.authentik_issuer and settings.authentik_audience:
                init_authentik_config(
                    jwks_url=settings.authentik_jwks_url,
                    issuer=settings.authentik_issuer,
                    audience=settings.authentik_audience,
                    algorithm=settings.authentik_jwt_algorithm,
                    jwks_cache_ttl=settings.authentik_jwks_cache_ttl,
                )
                logger.info("Authentik configuration initialized")
            else:
                logger.warning("Authentik enabled but missing required config: jwks_url, issuer, or audience")
        else:
            logger.debug("Authentik is disabled")
    except Exception as e:
        logger.warning(f"Failed to initialize Authentik config: {e}")
        # Authentik is optional, continue without it

    # Initialize database connections
    try:
        await init_database()
        logger.info("Database connections initialized")
    except Exception as e:
        logger.error(f"Failed to initialize database: {e}")
        raise

    # Development only. Elsewhere the schema is scripts/setup_db.py's job, run before
    # the app starts (deploy/lightsail runs it as the migrate service), so production
    # never applies DDL from a request-serving process.
    if settings.is_development:
        # ORM-managed tables (users, organisations, governance). Table by table,
        # so one failing definition does not block the rest.
        try:
            from database.connection import db_manager as orm_db_manager

            orm_db_manager.create_tables()
        except Exception as e:
            logger.warning(f"ORM table creation incomplete: {e}")

        # Sign-in reads users.token_version; create_tables never alters an existing table.
        try:
            from sqlalchemy import text as _sql
            from database.connection import db_manager as orm_db_manager

            with orm_db_manager.engine.begin() as conn:
                conn.execute(_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 0"))
        except Exception as e:
            logger.error(f"users.token_version is missing and sign-in will fail; run scripts/setup_db.py: {e}")

    # Initialize cache connections
    try:
        await init_cache()
        logger.info("Cache connections initialized")
    except Exception as e:
        logger.warning(f"Failed to initialize cache: {e}")
        # Cache is optional, continue without it
    
    stop = asyncio.Event()
    tasks = []
    scheduler = None
    try:
        Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
        Path(settings.database_dir).mkdir(parents=True, exist_ok=True)
        Path(settings.model_cache_dir).mkdir(parents=True, exist_ok=True)

        try:
            from src.domain.compliance.services.compliance_automation_service import compliance_automation_service
            from api.routes.fairness_runs import _gate_payload

            # A nested TestClient lifespan must not stop the outer scheduler.
            if not (compliance_automation_service.scheduler and compliance_automation_service.scheduler.running):
                await compliance_automation_service.start_scheduler(_gate_payload)
                scheduler = compliance_automation_service
        except Exception as e:
            logger.warning(f"Compliance automation scheduler not started: {e}")

        tasks.append(asyncio.create_task(_job_recovery_loop(stop)))
        for loop, interval in (
            (_policy_alert_loop, settings.policy_alert_interval_seconds),
            (_discovery_loop, settings.discovery_check_interval_seconds),
            (_task_reminder_loop, settings.task_reminder_interval_seconds),
            (_autopilot_loop, settings.autopilot_interval_seconds),
            (_lifecycle_loop, settings.lifecycle_stage_interval_seconds),
            (_system_assurance_schedule_loop, settings.system_assurance_schedule_interval_seconds),
        ):
            if interval > 0:
                tasks.append(asyncio.create_task(loop(interval, stop)))

        logger.info("Application startup complete")
        for route in iter_route_contexts(app.routes):
            if route.methods:
                logger.info(f"Route: {route.path} Methods: {route.methods}")
        yield
    finally:
        logger.info("Starting application shutdown")
        stop.set()
        if scheduler:
            try:
                await scheduler.stop_scheduler()
            except Exception:
                logger.exception("Compliance automation scheduler shutdown failed")
        if tasks:
            # Wake sleepers immediately and allow active sweeps a short grace period.
            _, pending = await asyncio.wait(tasks, timeout=2)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        for close in (close_database, close_cache):
            try:
                await close()
            except Exception:
                logger.exception("Error during application shutdown")
        logger.info("Application shutdown complete")


# Enhanced OpenAPI schema configuration
openapi_tags = [
    {
        "name": "authentication",
        "description": "JWT-based authentication and authorization endpoints",
    },
    {
        "name": "core",
        "description": "Core API endpoints for dashboard, models, and datasets",
    },
    {
        "name": "database",
        "description": "Database operations and queries",
    },
    {
        "name": "bias-detection",
        "description": "Comprehensive bias detection for text and image models",
    },
    {
        "name": "security",
        "description": "OWASP AI security testing and vulnerability scanning",
    },
    {
        "name": "monitoring",
        "description": "Real-time monitoring and alerting",
    },
    {
        "name": "fairness-governance",
        "description": "Fairness governance and policy management",
    },
    {
        "name": "advanced-fairness",
        "description": "Advanced fairness analysis and evaluation",
    },
    {
        "name": "model-performance-benchmarking",
        "description": "Model performance benchmarking and comparison across multiple models",
    },
    {
        "name": "benchmark-suite",
        "description": "Bias detection benchmark suite and evaluation frameworks",
    },
    {
        "name": "mlops",
        "description": "MLOps integration with Weights & Biases and MLflow for experiment tracking",
    },
    {
        "name": "Compliance & Reporting",
        "description": "Regulatory compliance checks, audit reports, and fairness documentation",
    },
    {
        "name": "reports",
        "description": "Report generation in PDF and DOCX formats with audit-ready documentation",
    },
]

# Create FastAPI application with production configuration
# Error reporting: on only when SENTRY_DSN is set. No request bodies or user
# details leave the process (send_default_pii stays off).
if settings.sentry_dsn:
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.environment,
        release=settings.api_version,
        send_default_pii=False,
        traces_sample_rate=0.0,
    )

app = FastAPI(
    title=settings.api_title,
    description=f"""
{settings.api_description}

## Features

- **Advanced Bias Detection**: Comprehensive bias detection for text and image models
- **Assurance Planning**: Versioned targets, suites, execution envelopes, and evidence review
- **Security Testing**: OWASP AI security testing
- **Real-time Monitoring**: Live monitoring and alerting
- **Fairness Governance**: Policy management and compliance

## Authentication

Most endpoints require JWT authentication. Use the `/api/v1/auth/login` endpoint to obtain an access token.

## Rate Limiting

API requests are rate-limited to 100 requests per minute per IP address. Rate limit headers are included in all responses.

## Code Examples

See the request/response examples in each endpoint for code samples in Python, JavaScript, and cURL.
    """,
    version=settings.api_version,
    debug=settings.debug,
    lifespan=lifespan,
    docs_url="/docs" if not settings.is_production else None,
    redoc_url="/redoc" if not settings.is_production else None,
    openapi_tags=openapi_tags,
    openapi_url="/openapi.json" if not settings.is_production else None,
    servers=[
        {"url": "http://localhost:8000", "description": "Development server"},
        {"url": "https://api.fairmind.ai", "description": "Production server"},
    ] if not settings.is_production else [
        {"url": "https://api.fairmind.ai", "description": "Production server"},
    ],
)

# Add CORS middleware FIRST (order matters!)
# Add production-ready middleware (order matters!)
app.add_middleware(AuditLoggingMiddleware)  # Audit logging for compliance
app.add_middleware(ErrorHandlingMiddleware)
app.add_middleware(OrgIsolationMiddleware)  # Org isolation and context injection
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(DemoReadOnlyMiddleware)  # inside auth: request.state.user is set
if settings.neon_auth_enabled and settings.is_production:
    app.add_middleware(NeonAuthMiddleware)  # Neon JWT verification middleware
else:
    app.add_middleware(JWTAuthenticationMiddleware)  # Internal JWT auth middleware

# Add response compression middleware
app.add_middleware(
    GZipMiddleware,
    minimum_size=1000,  # Only compress responses larger than 1KB
    compresslevel=6     # Balance between compression ratio and speed
)

# Add rate limiting middleware with custom configuration
app.add_middleware(
    RateLimitMiddleware,
    requests_per_minute=settings.rate_limit_requests
)

# API Versioning Middleware
try:
    from api.versioning import get_version_registry, add_version_headers
    
    @app.middleware("http")
    async def version_header_middleware(request: Request, call_next):
        """Add API version headers to all responses."""
        response = await call_next(request)
        
        try:
            registry = get_version_registry()
            # For now, we default to the latest stable version for all responses
            # In the future, this could be determined by the URL path (e.g., /api/v1/...)
            latest_version = registry.get_latest_stable()
            if latest_version:
                add_version_headers(response, latest_version)
        except Exception as e:
            # Don't fail the request if versioning fails
            logger.warning(f"Failed to add version headers: {e}")
            
        return response
except Exception as e:
    logger.warning(f"Could not load versioning middleware: {e}")

# CORS is added last so it is the outermost middleware: preflights are answered
# here, and every response, including a 401 from the auth middleware or a 429
# from the rate limiter, carries the CORS headers the browser needs to read it.
cors_origins = settings.get_allowed_origins()
# Development: any loopback origin, whatever port the dev server picked.
cors_origin_regex = r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$" if settings.is_development else None

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=cors_origin_regex,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# Custom exception handlers
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Handle validation errors."""
    errors = public_validation_errors(exc.errors())
    logger.warning(f"Validation error: {errors}")
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": "Validation error",
            "message": "Invalid request data",
            "details": errors,
        }
    )


# JWT exception handlers
try:
    from config.jwt_exceptions import (
        TokenExpiredException,
        InvalidTokenException,
        TokenMissingException,
        TokenCreationException,
        InsufficientPermissionsException,
        JWT_EXCEPTION_HANDLERS
    )
    
    # Register JWT exception handlers
    for exception_class, handler in JWT_EXCEPTION_HANDLERS.items():
        app.add_exception_handler(exception_class, handler)
    
    logger.info("JWT exception handlers registered successfully")
    
except Exception as e:
    logger.warning(f"Could not register JWT exception handlers: {e}")

# Deterministic, explicit router registration.
import importlib

# Optional routers that failed to import; /health lists them so a dropped feature is visible.
SKIPPED_ROUTERS: list[str] = []


def _include_router(module_path: str, prefix: str = "", tags=None, attr: str = "router", required: bool = True):
    try:
        module = importlib.import_module(module_path)
        router = getattr(module, attr)
        app.include_router(router, prefix=prefix, tags=tags or [])
        logger.info(f"Loaded router: {module_path}.{attr}")
    except Exception as e:
        if required:
            raise
        SKIPPED_ROUTERS.append(f"{module_path}.{attr}")
        logger.error(f"Skipped optional router {module_path}.{attr}: {e}", exc_info=True)


# Required core routers.
_include_router("api.routes.auth", prefix="/api/v1", tags=["authentication"], required=True)
_include_router("api.routes.core", prefix="/api/v1", tags=["core"], required=True)
_include_router("api.routes.database", prefix="/api/v1", tags=["database"], attr="router", required=True)
_include_router("api.routes.database", prefix="/api/v1", tags=["main-api"], attr="main_router", required=True)
_include_router("api.routes.ai_governance", prefix="/api/v1/ai-governance", tags=["ai-governance"], required=True)
_include_router("api.routes.fairness_runs", prefix="/api/v1/ai-governance", tags=["fairness"], required=False)
_include_router("api.routes.system_lifecycle", prefix="/api/v1/ai-governance", tags=["lifecycle"], required=True)
_include_router("api.routes.autopilot", prefix="/api/v1/ai-governance", tags=["autopilot"], required=False)
_include_router("api.routes.governance_plan", prefix="/api/v1/plan", tags=["plan"], required=False)
_include_router("api.routes.applicability", prefix="/api/v1/ai-governance", tags=["applicability"], required=False)
_include_router("api.routes.framework_scope", prefix="/api/v1/ai-governance", tags=["framework-scope"], required=False)
_include_router("api.routes.internal_audits", prefix="/api/v1/ai-governance", tags=["internal-audits"], required=True)
_include_router("api.routes.evidence_packs", prefix="/api/v1/ai-governance", tags=["evidence-packs"], required=True)
_include_router("api.routes.evidence_packs", prefix="/api/v1/public", tags=["evidence-packs-public"], attr="public_router", required=True)
_include_router("api.routes.report_versions", prefix="/api/v1/ai-governance", tags=["report-versions"], required=True)
_include_router("api.routes.governance_assurance", prefix="/api/v1/ai-governance", tags=["governance-assurance"], required=True)
_include_router("api.routes.policy_center", prefix="/api/v1/ai-governance", tags=["policies"], required=True)
if settings.assurance_v2_enabled:
    for enabled, router_attr, tag, disabled_message in (
        (
            settings.assurance_v2_target_versions_enabled,
            "target_versions_router",
            "evaluation-workbench-v2-target-versions",
            "Target-version routes are disabled",
        ),
        (
            settings.assurance_v2_suite_versions_enabled,
            "suite_versions_router",
            "evaluation-workbench-v2-suite-versions",
            "Suite-version routes are disabled",
        ),
        (
            settings.assurance_v2_plans_enabled,
            "plans_router",
            "evaluation-workbench-v2-plans",
            "Evaluation-plan routes are disabled",
        ),
        (
            settings.assurance_v2_runs_enabled,
            "runs_router",
            "evaluation-workbench-v2-runs",
            "Evaluation-run routes are disabled",
        ),
    ):
        if enabled:
            _include_router(
                "api.routes.evaluation_workbench",
                prefix="/api/v1/ai-governance",
                tags=[tag],
                attr=router_attr,
                required=True,
            )
        else:
            logger.info(disabled_message)
    if settings.assurance_v2_evidence_submit_enabled:
        _include_router(
            "api.routes.evaluation_workbench",
            prefix="/api/v1/ai-governance",
            tags=["evaluation-workbench-v2-evidence"],
            attr="verified_evidence_router",
            required=True,
        )
    else:
        logger.info("Verified Evidence Passport submission route is disabled")
    if settings.assurance_v2_evidence_link_enabled:
        _include_router(
            "api.routes.evaluation_workbench",
            prefix="/api/v1/ai-governance",
            tags=["evaluation-workbench-v2-evidence-link"],
            attr="verified_evidence_link_router",
            required=True,
        )
    else:
        logger.info("Verified Evidence Passport link route is disabled")
    if settings.assurance_v2_evidence_import_enabled:
        _include_router(
            "api.routes.imported_evidence",
            prefix="/api/v1/ai-governance",
            tags=["evaluation-workbench-v2-imported-evidence"],
            attr="imported_evidence_router",
            required=True,
        )
    else:
        logger.info("Unverified imported-evidence route is disabled")
    if settings.assurance_v2_evidence_review_enabled:
        _include_router(
            "api.routes.evaluation_workbench",
            prefix="/api/v1/ai-governance",
            tags=["evaluation-workbench-v2-evidence-review"],
            attr="verified_evidence_review_router",
            required=True,
        )
    else:
        logger.info("Verified Evidence Passport review route is disabled")
    if settings.assurance_v2_governance_decision_enabled:
        _include_router(
            "api.routes.evaluation_workbench",
            prefix="/api/v1/ai-governance",
            tags=["evaluation-workbench-v2-governance-decision"],
            attr="governance_decision_router",
            required=True,
        )
    else:
        logger.info("Governance decision route is disabled")
    if (
        settings.assurance_v2_governance_decision_enabled
        and settings.assurance_v2_separation_override_enabled
    ):
        _include_router(
            "api.routes.evaluation_workbench",
            prefix="/api/v1/ai-governance",
            tags=["evaluation-workbench-v2-governance-decision-owner-override"],
            attr="governance_decision_override_router",
            required=True,
        )
    else:
        logger.info("Owner governance-decision override route is disabled")
    if settings.assurance_v2_evaluator_catalog_enabled:
        _include_router(
            "api.routes.evaluator_catalog",
            prefix="/api/v1/ai-governance",
            tags=["evaluation-workbench-v2-evaluator-catalog"],
            attr="evaluator_catalog_router",
            required=True,
        )
    else:
        logger.info("Evaluator catalog administration route is disabled")
    if settings.assurance_v2_trust_administration_enabled:
        _include_router(
            "api.routes.trust_administration",
            prefix="/api/v1/ai-governance",
            tags=["evaluation-workbench-v2-trust-administration"],
            attr="trust_administration_router",
            required=True,
        )
    else:
        logger.info("Trust administration route is disabled")
    if settings.assurance_v2_artifact_upload_enabled:
        _include_router(
            "api.routes.evaluation_artifacts",
            prefix="/api/v1/ai-governance",
            tags=["evaluation-workbench-v2-artifacts"],
            attr="evaluation_artifacts_router",
            required=True,
        )
    else:
        logger.info("Evaluation artifact upload route is disabled")
else:
    logger.info("Assurance-contract v2 routes are disabled")
_include_router("api.routes.packs", prefix="/api/v1/packs", tags=["packs"], required=True)
_include_router("api.routes.shared_views", prefix="/api/v1/packs", tags=["shared-views"], required=True)
_include_router("api.routes.shared_views", prefix="/api/v1/public", tags=["shared-views-public"], attr="public_router", required=True)
_include_router("api.routes.search", prefix="/api/v1", tags=["search"], required=True)
_include_router("api.routes.evaluation_runs", prefix="/api/v1/packs", tags=["packs"], required=True)
_include_router("api.routes.system_targets", prefix="/api/v1/packs", tags=["packs"], required=True)
_include_router("api.routes.agent_traces", prefix="/api/v1/packs", tags=["packs"], required=True)
_include_router("api.routes.tasks", prefix="/api/v1", tags=["tasks"], required=True)
_include_router("api.routes.tasks", prefix="/api/v1/public", tags=["tasks"], attr="public_router", required=True)
_include_router("api.routes.whats_new", prefix="/api/v1", tags=["whats-new"], required=True)
_include_router("api.routes.whats_new", prefix="/api/v1/public", tags=["whats-new"], attr="public_router", required=True)
_include_router("api.routes.platform_connections", prefix="/api/v1/packs", tags=["packs"], required=True)
_include_router("api.routes.environmental", tags=["environmental"], required=False)
_include_router("api.routes.settings", prefix="/api/v1", tags=["settings"], required=False)

# Optional feature routers.
_include_router("api.routes.advanced_bias_detection", prefix="/api/v1", tags=["advanced-bias-detection"], required=False)
_include_router("api.routes.bias_detection", prefix="/api/v1", tags=["bias-detection"], required=False)
_include_router("api.routes.compliance_check", tags=["compliance"], required=False)
_include_router("api.routes.compliance_reporting", tags=["compliance-reporting"], required=False)
_include_router("api.routes.datasets", tags=["datasets"], required=False)
_include_router("api.routes.india_compliance", prefix="/api/v1", tags=["india-compliance"], required=False)
_include_router("api.routes.llm_judge", prefix="/api/v1", tags=["llm-judge"], required=False)
_include_router("api.routes.mlops", prefix="/api/v1", tags=["mlops"], required=False)
_include_router("api.routes.integrations", prefix="/api/v1", tags=["integrations"], required=False)
_include_router("api.routes.discovery_review", prefix="/api/v1", tags=["discovery-review"], required=False)
_include_router("api.routes.discovery_review", prefix="/api/v1/public", tags=["owner-check-public"], attr="public_router", required=False)
_include_router("api.routes.shadow_ai", prefix="/api/v1", tags=["shadow-ai"], required=False)
_include_router("api.routes.shadow_reading", prefix="/api/v1", tags=["shadow-ai"], required=False)
_include_router("api.routes.laptop_reports", prefix="/api/v1", tags=["shadow-ai"], required=False)
_include_router("api.routes.laptop_reports", prefix="/api/v1/public", tags=["shadow-ai"], required=False, attr="public_router")
_include_router("api.routes.browser_reports", prefix="/api/v1", tags=["shadow-ai"], required=False)
_include_router("api.routes.browser_reports", prefix="/api/v1/public", tags=["shadow-ai"], required=False, attr="public_router")
_include_router("api.routes.agent", prefix="/api/v1", tags=["shadow-ai"], required=False)
_include_router("api.routes.agent", prefix="/api/v1/public", tags=["shadow-ai"], required=False, attr="public_router")
_include_router("api.routes.agent", prefix="/api/v1/public", tags=["shadow-ai"], required=False, attr="notifier_router")
_include_router("api.routes.consent", prefix="/api/v1", tags=["consent"], required=False)
_include_router("api.routes.monitoring", prefix="/api/v1", tags=["monitoring"], required=False)
_include_router("api.routes.reports", tags=["reports"], required=False)
_include_router("api.routes.compliance_automation", prefix="/api/v1", tags=["Compliance & Reporting"], required=False)
_include_router("api.routes.registration", prefix="/api/v1", tags=["registration"], required=False)
_include_router("api.routes.org_management", tags=["organization-management"], required=False)
_include_router("api.routes.compliance", tags=["compliance"], required=False)
_include_router("api.routes.compliance_audit", tags=["compliance-audit"], required=False)
# The legacy /api/approvals router writes the same approval tables without the
# tenant and actor guarantees enforced by the primary governance API. Keep it
# unmounted; clients must use /api/v1/ai-governance approval endpoints.
# The legacy modern-bias and multimodal-bias routers expose uncalibrated
# evaluator implementations without the Assurance V2 execution, isolation, or
# signed-evidence contract. Keep them unmounted until their modality packs pass
# the independent P2/P3 release gates (WEAT/SEAT now runs as engine EV-FAI-05).

logger.info("Explicit API router map registered")


# Audit logs endpoint
@app.get("/api/v1/audit-logs", tags=["audit"])
async def list_audit_logs(
    limit: int = 25,
    offset: int = 0,
    action: str = None,
    resource_type: str = None,
    system_id: str = None,
    actor: str = None,
    since: datetime = None,
    m: OrgMembership = Depends(org_member),
):
    """Retrieve this organisation's audit logs for compliance reporting.

    system_id matches rows whose resource_id is that system; the request-level
    writer records the route's system_id there (rows written before it did never
    match). actor is the user id; since is a lower bound on
    created_at. Every filter narrows the organisation's own rows.

    audit_logs is migrations/001_initial_schema.sql's shape (created_at, no
    status) plus 019's org_id, the organisation each request acted in.
    """
    try:
        from config.database import get_db_connection

        filters = ["org_id = :org_id"]
        params = {"org_id": m.org_id, "limit": limit, "offset": offset}

        if action:
            filters.append("action = :action")
            params["action"] = action
        if resource_type:
            filters.append("resource_type = :resource_type")
            params["resource_type"] = resource_type
        if system_id:
            filters.append("resource_id = :system_id")
            params["system_id"] = system_id
        if actor:
            filters.append("CAST(user_id AS TEXT) = :actor")
            params["actor"] = actor
        if since:
            filters.append("created_at >= :since")
            params["since"] = since

        where = " AND ".join(filters)
        count_params = {k: v for k, v in params.items() if k not in ("limit", "offset")}
        query = (
            "SELECT id, user_id, action, resource_type, resource_id, "
            "ip_address, user_agent, details, created_at "
            f"FROM audit_logs WHERE {where} "
            "ORDER BY created_at DESC LIMIT :limit OFFSET :offset"
        )

        async with get_db_connection() as conn:
            rows = await conn.fetch_all(query, params)
            counted = await conn.fetch_one(f"SELECT COUNT(*) AS n FROM audit_logs WHERE {where}", count_params)
            logs = [
                {
                    "id": str(row["id"]),
                    "user_id": str(row["user_id"]) if row["user_id"] else None,
                    "action": row["action"],
                    "resource_type": row["resource_type"],
                    "resource_id": str(row["resource_id"]) if row["resource_id"] else None,
                    "ip_address": str(row["ip_address"]) if row["ip_address"] else None,
                    "user_agent": row["user_agent"],
                    "details": row["details"] or {},
                    "timestamp": (
                        row["created_at"].isoformat()
                        if hasattr(row["created_at"], "isoformat")
                        else row["created_at"]
                    ),
                }
                for row in rows
            ]
            return {"logs": logs, "total": counted["n"] if counted else len(logs)}

    except Exception as e:
        # Never an empty list on failure: an audit trail that looks empty when it
        # could not be read is a compliance defect.
        logger.error(f"Audit logs query failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="The audit log could not be read; see the server log")


# Production-ready health check endpoints
@app.get("/health")
def health_check():
    """Simple health check endpoint."""
    try:
        return {
            "status": "healthy",
            "service": settings.api_title,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "version": settings.api_version,
            "environment": settings.environment,
            "message": "API is running",
            "skipped_routers": SKIPPED_ROUTERS,
        }
    except Exception as e:
        logger.error(f"Health check failed: {e}", exc_info=True)
        # A monitor reads the status code, not the body: unhealthy is a 503.
        return JSONResponse(status_code=503, content={
            "status": "unhealthy",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "error": "Health check failed; see the server log",
        })


@app.get("/health/ready")
async def readiness_check():
    """Readiness probe: 200 when the database answers, else 503 so traffic moves away."""
    status = await health_service.get_readiness_status()
    return status if status["status"] == "ready" else JSONResponse(status_code=503, content=status)


@app.get("/health/live")
async def liveness_check():
    """Kubernetes liveness probe endpoint."""
    return await health_service.get_liveness_status()


@app.get("/")
def root():
    """Root endpoint with API information."""
    return {
        "message": "Fairmind AI Governance API",
        "name": settings.api_title,
        "version": settings.api_version,
        "environment": settings.environment,
        "status": "running",
        "description": settings.api_description,
        "endpoints": {
            "health": "/health",
            "readiness": "/health/ready",
            "liveness": "/health/live",
            "api_info": "/api",
            "documentation": "/docs" if settings.debug else "disabled_in_production"
        }
    }

@app.get("/api")
def api_info():
    """API information endpoint"""
    return {
        "name": settings.api_title,
        "version": settings.api_version,
        "description": "Comprehensive AI governance and bias detection API with database support",
        "endpoints": {
            "health": "/health",
            "core": "/api/v1/core",
            "database": "/api/v1/database"
        }
    }

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
