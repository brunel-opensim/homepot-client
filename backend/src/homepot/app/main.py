"""Imports for the app."""

import asyncio
import logging
from logging.handlers import RotatingFileHandler
import os
import time

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from homepot import __version__
from homepot.app.api.API_v1.Api import api_v1_router
from homepot.app.middleware.analytics import AnalyticsMiddleware
from homepot.app.middleware.request_limits import RequestSizeLimitMiddleware
from homepot.app.utils.limiter import limiter
from homepot.client import HomepotClient
from homepot.config import get_settings
from homepot.database import get_database_service


# Configure Log Rotation
# This ensures backend.log doesn't grow infinitely
# The log dir is resolved relative to this package so it is independent of the
# process CWD: <repo-root>/logs
def _log_level_name() -> str:
    """Return the configured log level name (``LOGGING__LEVEL``), default INFO."""
    level = str(get_settings().logging.level or "INFO").upper()
    return level if level in logging.getLevelNamesMapping() else "INFO"


try:
    log_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "logs")
    )
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, "backend.log")

    # Rotate at 10MB, keep 5 backups
    handler = RotatingFileHandler(
        log_file, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    )

    # Configure root logger to capture all logs (including uvicorn)
    root_logger = logging.getLogger()
    # LOGGING__LEVEL in backend/.env (config.py LoggingSettings).
    root_logger.setLevel(_log_level_name())
    root_logger.addHandler(handler)

    # Remove default handlers to avoid duplication if needed,
    # but keeping them ensures console output still works for development.

except Exception as e:
    print(f"Failed to setup log rotation: {e}")

cors_origins = get_settings().cors.cors_origins

# App declaration
app = FastAPI(
    title="HOMEPOT Client API",
    description="REST API for HOMEPOT device management and monitoring",
    version=__version__,
    docs_url="/docs",
    redoc_url="/redoc",
    # lifespan=lifespan,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore


# Create tables
# database.CreateTables()

# CORS settings — origins from CORS_ORIGINS env var, fall back to localhost defaults
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Analytics middleware for automatic API request logging
app.add_middleware(AnalyticsMiddleware, enable_logging=True)

# Request-body size limits (general requests and support-bundle uploads).
_api_limits = get_settings().api
app.add_middleware(
    RequestSizeLimitMiddleware,
    default_max_bytes=_api_limits.max_request_body_bytes,
    suffix_limits={"/support-bundle": _api_limits.max_support_bundle_bytes},
)


# Add to openAPI documentation
# config.idp.add_swagger_config(app)


# TEST BASE URL API (insecure/test)
@app.get("/")
def root() -> dict:
    """Root endpoint to test if the API is alive."""
    return {"message": "I Am Alive"}


@app.get("/health", tags=["Health"])
def health() -> dict:
    """Return the API process liveness status."""
    return {"status": "ok"}


@app.on_event("startup")
async def initialize_database() -> None:
    """Initialize database schema when the API process starts."""
    await get_database_service()


@app.on_event("startup")
async def validate_llm_provider_secrets() -> None:
    """Validate LLM provider secrets at startup (non-blocking)."""
    try:
        from ai.provider import validate_provider_secrets

        result = validate_provider_secrets()
        if not result.get("ok"):
            # Avoid logging any value derived from the secret-checking result.
            logging.getLogger(__name__).warning(
                "LLM provider secret validation failed; see startup logs."
            )
    except Exception as e:
        logging.getLogger(__name__).warning(
            "LLM provider secret validation failed: %s", e
        )


@app.on_event("startup")
async def start_agent_manager() -> None:
    """Auto-start the device agent simulator when the API starts.

    Previously the agent manager only started lazily when an endpoint (e.g.
    ``/health/system-pulse``) first called ``get_agent_manager()``, so after a
    backend restart no simulated data collection ran until something pinged it.
    Starting it here makes simulated/emulated device data collection resume
    automatically on startup (respecting ``enable_agent_simulation``).
    """
    if not get_settings().enable_agent_simulation:
        logging.getLogger(__name__).info(
            "Agent simulation disabled — skipping agent manager startup"
        )
        return
    try:
        from homepot.agents import get_agent_manager

        await get_agent_manager()
        logging.getLogger(__name__).info("Agent manager started on API startup")
    except Exception as e:
        logging.getLogger(__name__).warning(
            f"Failed to start agent manager on startup: {e}"
        )


@app.on_event("startup")
async def initialize_client() -> None:
    """Connect the HOMEPOT client and wire it into the endpoints that need it.

    Without this, ``/api/v1/health`` and the ``/api/v1/client/*``
    endpoints (``Depends(get_client)``) always return 503 "Client not
    available" because their module-level ``client_instance`` is never set.
    """
    from homepot.app.api.API_v1.Endpoints import ClientEndpoint, HealthEndpoint

    client_instance = HomepotClient()
    try:
        await client_instance.connect()
        HealthEndpoint.client_instance = client_instance
        ClientEndpoint.client_instance = client_instance
        logging.getLogger(__name__).info("HOMEPOT Client connected successfully")
    except Exception as e:
        logging.getLogger(__name__).warning(f"Failed to connect client on startup: {e}")


@app.on_event("startup")
async def start_ai_execution_reconcile() -> None:
    """Start the Phase 3 AI action-execution reconcile loop.

    Execution is asynchronous: the executor queues device commands and the
    device reports back later, so a background loop must advance
    ``executing``/``rolling_back`` plans to a terminal state. Starting it on the
    app that actually serves the API is essential — without it the verifier
    never runs and plans stay stuck in ``executing``.
    """
    from homepot.app.ai_ops.reconcile import run_ai_execution_reconcile_loop

    app.state.ai_execution_task = asyncio.create_task(run_ai_execution_reconcile_loop())
    logging.getLogger(__name__).info("AI execution reconcile task started")


@app.on_event("startup")
async def start_ai_auto_execution() -> None:
    """Start the Phase 3 AI auto-execution runner (disabled by default)."""
    from homepot.app.ai_ops.auto_executor import run_auto_execution_loop

    app.state.ai_auto_execution_task = asyncio.create_task(run_auto_execution_loop())
    logging.getLogger(__name__).info("AI auto-execution runner task started")


@app.on_event("startup")
async def start_api_request_log_retention() -> None:
    """Start the periodic ``api_request_logs`` retention trim.

    The analytics middleware writes one row per request, so the table grows
    unbounded (and every insert gets slower as its indexes grow). This loop
    trims rows older than the configured retention window in the background.
    """
    from homepot.app.maintenance import run_api_request_log_retention_loop

    app.state.api_request_log_retention_task = asyncio.create_task(
        run_api_request_log_retention_loop()
    )
    logging.getLogger(__name__).info("API request log retention task started")


@app.on_event("startup")
async def start_error_log_retention() -> None:
    """Start the periodic ``error_logs`` retention trim."""
    from homepot.app.maintenance import run_error_log_retention_loop

    app.state.error_log_retention_task = asyncio.create_task(
        run_error_log_retention_loop()
    )
    logging.getLogger(__name__).info("Error log retention task started")


@app.on_event("startup")
async def start_device_metrics_retention() -> None:
    """Start the periodic ``device_metrics`` retention trim.

    Telemetry is written every 30 s per device, so the table grows unbounded.
    This loop trims rows older than the configured retention window in the
    background, in bounded batches.
    """
    from homepot.app.maintenance import run_device_metrics_retention_loop

    app.state.device_metrics_retention_task = asyncio.create_task(
        run_device_metrics_retention_loop()
    )
    logging.getLogger(__name__).info("Device metrics retention task started")


@app.on_event("startup")
async def start_anomaly_scan_retention() -> None:
    """Start the periodic anomaly_scans retention trim."""
    from homepot.app.maintenance import run_anomaly_scan_retention_loop

    app.state.anomaly_scan_retention_task = asyncio.create_task(
        run_anomaly_scan_retention_loop()
    )
    logging.getLogger(__name__).info("Anomaly scan retention task started")


@app.on_event("startup")
async def start_ai_plan_retention() -> None:
    """Start the periodic AI action plan retention (soft-archive)."""
    from homepot.app.maintenance import run_ai_plan_retention_loop

    app.state.ai_plan_retention_task = asyncio.create_task(run_ai_plan_retention_loop())
    logging.getLogger(__name__).info("AI plan retention task started")


@app.on_event("startup")
async def start_anomaly_scan() -> None:
    """Start the scheduled multi-level anomaly scan.

    Appends an ``anomaly_scans`` row per active device each pass and classifies
    each device into a 0-3 level; the Dashboard reads these persisted results
    instead of recomputing on every poll.
    """
    from homepot.app.ai_ops.anomaly_scan import run_anomaly_scan_loop

    app.state.anomaly_scan_task = asyncio.create_task(run_anomaly_scan_loop())
    logging.getLogger(__name__).info("Anomaly scan task started")


@app.on_event("shutdown")
async def stop_ai_execution_reconcile() -> None:
    """Cancel the AI action-execution reconcile loop on shutdown."""
    task = getattr(app.state, "ai_execution_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        app.state.ai_execution_task = None


@app.on_event("shutdown")
async def stop_ai_auto_execution() -> None:
    """Cancel the AI auto-execution runner on shutdown."""
    task = getattr(app.state, "ai_auto_execution_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        app.state.ai_auto_execution_task = None


@app.on_event("shutdown")
async def stop_api_request_log_retention() -> None:
    """Cancel the ``api_request_logs`` retention loop on shutdown."""
    task = getattr(app.state, "api_request_log_retention_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        app.state.api_request_log_retention_task = None
        logging.getLogger(__name__).info("AI execution reconcile task stopped")


@app.on_event("shutdown")
async def stop_error_log_retention() -> None:
    """Cancel the ``error_logs`` retention loop on shutdown."""
    task = getattr(app.state, "error_log_retention_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        app.state.error_log_retention_task = None


@app.on_event("shutdown")
async def stop_device_metrics_retention() -> None:
    """Cancel the ``device_metrics`` retention loop on shutdown."""
    task = getattr(app.state, "device_metrics_retention_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        app.state.device_metrics_retention_task = None


@app.on_event("shutdown")
async def stop_ai_plan_retention() -> None:
    """Cancel the AI plan retention loop on shutdown."""
    task = getattr(app.state, "ai_plan_retention_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        app.state.ai_plan_retention_task = None


@app.on_event("shutdown")
async def stop_anomaly_scan() -> None:
    """Cancel the anomaly scan loop on shutdown."""
    task = getattr(app.state, "anomaly_scan_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        app.state.anomaly_scan_task = None


@app.on_event("startup")
async def warm_up_llm() -> None:
    """Preload the local LLM in the background so the first query isn't a cold start.

    Also rebuilds the docs vector index if the documentation corpus changed
    (see ``docs/ai-doc-retrieval.md``), so a doc edit is billed to the deploy
    rather than to the next technician's question.

    Best-effort: never blocks startup and silently skips when Ollama is not
    reachable (e.g. the local AI stack is not deployed).
    """

    async def _warm() -> None:
        logger = logging.getLogger(__name__)
        try:
            # Use the real classes directly (not the app's cached services) so
            # this background warm-up never aliases request-scoped mocks in tests.
            from ai.llm import LLMService
            from ai.system_knowledge import SystemKnowledge
            from homepot.app.api.API_v1.Endpoints.AIEndpoint import (
                get_doc_retriever,
                project_root,
            )

            llm = LLMService()
            if not await asyncio.to_thread(llm.check_health):
                logger.info("LLM warm-up skipped: Ollama not reachable")
                return
            # Send the *real* system prompt so Ollama caches its KV prefix; the
            # first real query then skips the (tens of seconds) prompt-eval cost.
            system_prompt = SystemKnowledge(project_root).get_system_prompt()
            await asyncio.to_thread(
                llm.generate_response,
                "Reply with the single word: ready",
                None,
                system_prompt,
            )
            logger.info("LLM warm-up complete (model resident, prompt cached)")

            # Rebuild the docs index here when the corpus moved, instead of
            # letting retrieve() do it inline. Every knowledge query checks the
            # corpus version (~2.5 ms when unchanged) but re-embeds the *whole*
            # corpus when it changed: 100.4 s for 3,221 chunks on the demo
            # host, spent inside whoever asked the first question after the
            # change. Same Ollama gate as above: the index is only consumed by the
            # knowledge path, which cannot answer without the model, and this
            # keeps CI (no Ollama) from embedding 1.4 MB of docs as a side
            # effect of starting the app.
            started = time.perf_counter()
            rebuilt = await asyncio.to_thread(get_doc_retriever().ensure_indexed)
            logger.info(
                "Docs index warm-up: %s (%.1fs)",
                "rebuilt" if rebuilt else "already current",
                time.perf_counter() - started,
            )
        except Exception as e:
            logger.warning("AI warm-up skipped (non-fatal): %s", e)

    # Keep a reference so the fire-and-forget task isn't garbage-collected.
    app.state.llm_warmup_task = asyncio.create_task(_warm())


# Incluse all routes from API v1
app.include_router(api_v1_router, prefix="/api/v1")

if __name__ == "__main__":
    import uvicorn

    from homepot.config import get_settings

    _settings = get_settings()
    uvicorn.run(
        app,
        host=_settings.host,
        port=_settings.port,
        log_level=_log_level_name().lower(),
    )
