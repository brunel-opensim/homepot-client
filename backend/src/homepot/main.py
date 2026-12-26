"""
HOMEPOT Client FastAPI Application.

This module provides the main FastAPI application for the HOMEPOT client,
exposing REST API endpoints for device management and monitoring.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict

from homepot import __version__
from homepot.agents import get_agent_manager, stop_agent_manager
from homepot.app.ai_ops.reconcile import run_ai_execution_reconcile_loop
from homepot.app.api.API_v1.Api import api_v1_router
from homepot.app.api.API_v1.Endpoints.SitesEndpoint import generate_site_id
from homepot.app.middleware.request_limits import RequestSizeLimitMiddleware
from homepot.audit import AuditEventType, get_audit_logger
from homepot.client import HomepotClient
from homepot.config import get_settings, resolve_page_limit
from homepot.database import close_database_service, get_database_service
from homepot.models import JobPriority
from homepot.orchestrator import get_job_orchestrator, stop_job_orchestrator
from homepot.request_metrics import increment_request_count

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Global client instance
client_instance: Optional[HomepotClient] = None

# Background task for command expiry
_command_expiry_task: Optional[asyncio.Task[None]] = None
_intent_expiry_task: Optional[asyncio.Task[None]] = None
_stale_device_task: Optional[asyncio.Task[None]] = None
_ai_execution_task: Optional[asyncio.Task[None]] = None
_offline_escalation_task: Optional[asyncio.Task[None]] = None


async def _run_command_expiry_loop() -> None:
    """Periodically expire stale PENDING/SENT commands."""
    jobs = get_settings().background_jobs
    while True:
        try:
            db = await get_database_service()
            expired = await db.expire_stale_commands(
                ttl_seconds=jobs.command_expiry_ttl_seconds
            )
            if expired:
                logger.info(f"Expired {expired} stale command(s)")
        except Exception as e:
            logger.error(f"Command expiry error: {e}", exc_info=True)
        await asyncio.sleep(jobs.command_expiry_poll_interval_seconds)


async def _run_intent_expiry_loop() -> None:
    """Periodically expire PENDING/APPROVED enrolment intents past expires_at."""
    jobs = get_settings().background_jobs
    while True:
        try:
            db = await get_database_service()
            expired = await db.expire_stale_enrolment_intents()
            if expired:
                logger.info(f"Expired {expired} stale enrolment intent(s)")
        except Exception as e:
            logger.error(f"Intent expiry error: {e}", exc_info=True)
        await asyncio.sleep(jobs.intent_expiry_poll_interval_seconds)


async def _run_stale_device_detection_loop() -> None:
    """Periodically mark active devices with stale heartbeats as OFFLINE."""
    jobs = get_settings().background_jobs
    while True:
        try:
            threshold = get_settings().devices.device_offline_threshold
            db = await get_database_service()
            flipped = await db.mark_stale_devices_offline(threshold_seconds=threshold)
            if flipped:
                logger.info(f"Marked {flipped} stale device(s) OFFLINE")
        except Exception as e:
            logger.error(f"Stale device detection error: {e}", exc_info=True)
        await asyncio.sleep(jobs.stale_device_poll_interval_seconds)


def _offline_duration_label(minutes: int) -> str:
    """Format an offline duration as the escalation-alert title suffix."""
    if minutes < 60:
        return f"{minutes}+ minutes"
    hours = minutes // 60
    return f"{hours}+ hour" if hours == 1 else f"{hours}+ hours"


async def _run_offline_escalation_loop() -> None:
    """Periodically create escalation alerts for devices offline too long.

    Tiers:
    - warning  → warning alert (default 5+ minutes)
    - high     → high alert (default 1+ hour)
    - critical → critical alert (default 24+ hours)

    Deduplicates by checking for existing active alerts at the same tier.
    """
    jobs = get_settings().background_jobs
    tiers = [
        (
            jobs.offline_escalation_warning_minutes,
            "warning",
            f"Device offline for {_offline_duration_label(jobs.offline_escalation_warning_minutes)}",
        ),
        (
            jobs.offline_escalation_high_minutes,
            "high",
            f"Device offline for {_offline_duration_label(jobs.offline_escalation_high_minutes)}",
        ),
        (
            jobs.offline_escalation_critical_minutes,
            "critical",
            f"Device offline for {_offline_duration_label(jobs.offline_escalation_critical_minutes)}",
        ),
    ]
    while True:
        try:
            db = await get_database_service()
            candidates = await db.get_offline_escalation_candidates(tiers=tiers)
            for c in candidates:
                await db.create_alert(
                    device_id=c["device_id"],
                    title=c["title"],
                    severity=c["severity"],
                    category="connectivity",
                    description=c["description"],
                    site_id=c.get("site_id"),
                    incident_id=f"{c['device_id']}:connectivity:{c['severity']}",
                )
                logger.info(
                    "Created %s offline escalation alert for device %s (%.1f min offline)",
                    c["severity"],
                    c["device_id"],
                    c["offline_minutes"],
                )
        except Exception as e:
            logger.error(f"Offline escalation error: {e}", exc_info=True)
        await asyncio.sleep(jobs.offline_escalation_poll_interval_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application lifespan events."""
    global client_instance, _command_expiry_task, _intent_expiry_task, _stale_device_task
    global _ai_execution_task, _offline_escalation_task

    # Startup
    logger.info("Starting HOMEPOT Client application...")

    # Initialize database
    try:
        await get_database_service()
        logger.info("Database service initialized")
    except Exception as e:
        logger.error(f"Failed to initialize database: {e}")
        raise

    # Start background command expiry task
    _command_expiry_task = asyncio.create_task(_run_command_expiry_loop())
    logger.info("Command expiry background task started")

    # Start background enrolment intent expiry task
    _intent_expiry_task = asyncio.create_task(_run_intent_expiry_loop())
    logger.info("Enrolment intent expiry background task started")

    # Start background stale-device detection task
    _stale_device_task = asyncio.create_task(_run_stale_device_detection_loop())
    logger.info("Stale device detection background task started")

    # Start background offline escalation task
    _offline_escalation_task = asyncio.create_task(_run_offline_escalation_loop())
    logger.info("Offline escalation background task started")

    # Start background AI action-execution reconcile task (Phase 3)
    _ai_execution_task = asyncio.create_task(run_ai_execution_reconcile_loop())
    logger.info("AI execution reconcile background task started")

    # Initialize job orchestrator
    try:
        await get_job_orchestrator()
        logger.info("Job orchestrator initialized")
    except Exception as e:
        logger.error(f"Failed to initialize orchestrator: {e}")
        raise

    # Initialize agent manager (Phase 3)
    if get_settings().enable_agent_simulation:
        try:
            await get_agent_manager()
            logger.info("Agent manager initialized")
        except Exception as e:
            logger.error(f"Failed to initialize agent manager: {e}")
            raise
    else:
        logger.info("Agent simulation disabled — skipping agent manager")

    # Initialize audit logging (Phase 4)
    try:
        audit_logger = get_audit_logger()
        await audit_logger.log_system_event(
            AuditEventType.SYSTEM_STARTUP,
            "HOMEPOT Client application started successfully",
            metadata={
                "version": "1.0.0",
                "components": [
                    "database",
                    "orchestrator",
                    "agent_manager",
                    "client",
                ],
            },
        )
        logger.info("Audit logging initialized")
    except Exception as e:
        logger.error(f"Failed to initialize audit logging: {e}")
        # Don't raise - audit logging shouldn't prevent startup

    # Initialize client
    client_instance = HomepotClient()
    try:
        await client_instance.connect()
        logger.info("HOMEPOT Client connected successfully")

        # Inject client instance into endpoints
        from homepot.app.api.API_v1.Endpoints import AgentsEndpoints, HealthEndpoint

        HealthEndpoint.client_instance = client_instance
        AgentsEndpoints.client_instance = client_instance

    except Exception as e:
        logger.warning(f"Failed to connect client on startup: {e}")

    yield

    # Shutdown
    logger.info("Shutting down HOMEPOT Client application...")

    # Log shutdown event
    try:
        audit_logger = get_audit_logger()
        await audit_logger.log_system_event(
            AuditEventType.SYSTEM_SHUTDOWN,
            "HOMEPOT Client application shutting down",
            metadata={"shutdown_reason": "normal"},
        )
    except Exception as e:
        logger.error(f"Error logging shutdown event: {e}")

    # Shutdown agent manager
    try:
        await stop_agent_manager()
        if get_settings().enable_agent_simulation:
            logger.info("Agent manager stopped")
    except Exception as e:
        logger.error(f"Error stopping agent manager: {e}")

    # Shutdown orchestrator
    try:
        await stop_job_orchestrator()
        logger.info("Job orchestrator stopped")
    except Exception as e:
        logger.error(f"Error stopping orchestrator: {e}")

    # Cancel background command expiry task
    if _command_expiry_task is not None:
        _command_expiry_task.cancel()
        try:
            await _command_expiry_task
        except asyncio.CancelledError:
            pass
        _command_expiry_task = None
        logger.info("Command expiry background task stopped")

    # Cancel background enrolment intent expiry task
    if _intent_expiry_task is not None:
        _intent_expiry_task.cancel()
        try:
            await _intent_expiry_task
        except asyncio.CancelledError:
            pass
        _intent_expiry_task = None
        logger.info("Enrolment intent expiry background task stopped")

    # Cancel background stale-device detection task
    if _stale_device_task is not None:
        _stale_device_task.cancel()
        try:
            await _stale_device_task
        except asyncio.CancelledError:
            pass
        _stale_device_task = None
        logger.info("Stale device detection background task stopped")

    # Cancel background offline escalation task
    if _offline_escalation_task is not None:
        _offline_escalation_task.cancel()
        try:
            await _offline_escalation_task
        except asyncio.CancelledError:
            pass
        _offline_escalation_task = None
        logger.info("Offline escalation background task stopped")

    # Cancel background AI execution reconcile task
    if _ai_execution_task is not None:
        _ai_execution_task.cancel()
        try:
            await _ai_execution_task
        except asyncio.CancelledError:
            pass
        _ai_execution_task = None
        logger.info("AI execution reconcile background task stopped")

    # Shutdown database
    try:
        await close_database_service()
        logger.info("Database service closed")
    except Exception as e:
        logger.error(f"Error closing database: {e}")

    # Disconnect client
    if client_instance and client_instance.is_connected():
        await client_instance.disconnect()
        logger.info("HOMEPOT Client disconnected")


# Pydantic models for API requests/responses
class CreateJobRequest(BaseModel):
    """Request model for creating a new job."""

    action: str = "Update POS payment config"
    description: Optional[str] = None
    config_url: Optional[str] = None
    config_version: Optional[str] = None
    priority: str = JobPriority.HIGH

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "action": "Update POS payment config",
                "description": "Fix payment gateway configuration for site-123",
                "priority": "high",
            }
        }
    )


class JobStatusResponse(BaseModel):
    """Response model for job status."""

    job_id: str
    action: str
    status: str
    priority: str
    site_id: Optional[str] = None
    segment: Optional[str] = None
    config_url: Optional[str] = None
    config_version: Optional[str] = None
    created_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    result: Optional[Dict] = None
    error_message: Optional[str] = None


class SiteHealthResponse(BaseModel):
    """Response model for site health status."""

    site_id: str
    total_devices: int
    healthy_devices: int
    offline_devices: int
    error_devices: int
    health_percentage: float
    status_summary: str
    devices: List[Dict]
    last_updated: str


class CreateSiteRequest(BaseModel):
    """Request model for creating a new site.

    ``site_id`` is auto-generated server-side (``SITE-XXXX-XXXX``), so a
    caller-supplied ``site_id`` is not required. It is still accepted for
    backwards compatibility but ignored in favour of the generated value.
    """

    site_id: Optional[str] = None
    name: str
    description: Optional[str] = None
    location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "Main Retail Store",
                "description": "Primary retail location with 5 POS terminals",
                "location": "London, UK",
                "latitude": 51.5074,
                "longitude": -0.1278,
            }
        }
    )


# Create FastAPI application
app = FastAPI(
    title="HOMEPOT Client API",
    description="REST API for HOMEPOT device management and monitoring",
    version=__version__,
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)


# Middleware to count requests
@app.middleware("http")
async def count_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Middleware to increment the global request counter."""
    increment_request_count()
    response = await call_next(request)
    return response


# Add CORS middleware — origins from CORS_ORIGINS env var, fall back to localhost defaults
_cors_origins = get_settings().cors.cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_api_limits = get_settings().api
app.add_middleware(
    RequestSizeLimitMiddleware,
    default_max_bytes=_api_limits.max_request_body_bytes,
    suffix_limits={"/support-bundle": _api_limits.max_support_bundle_bytes},
)


# Add API request logging middleware
@app.middleware("http")
async def log_api_requests(
    request: Request,
    call_next: "Callable[[Request], Awaitable[Response]]",
) -> Response:
    """Log all API requests for analytics and performance monitoring."""
    # Skip logging for health checks and static files
    if request.url.path in ["/", "/docs", "/redoc", "/openapi.json"]:
        return await call_next(request)

    start_time = time.time()

    # Get request size
    request_size = 0
    if request.headers.get("content-length"):
        try:
            request_size = int(request.headers["content-length"])
        except ValueError:
            pass

    # Process request
    response = await call_next(request)

    # Calculate response time
    response_time_ms = int((time.time() - start_time) * 1000)

    # Get response size from content-length header if available
    response_size = 0
    if response.headers.get("content-length"):
        try:
            response_size = int(response.headers["content-length"])
        except ValueError:
            pass

    # Log to database asynchronously (don't block response)
    asyncio.create_task(
        _log_request_to_db(
            endpoint=request.url.path,
            method=request.method,
            status_code=response.status_code,
            response_time_ms=response_time_ms,
            user_id=None,  # TODO: Extract from auth token if present
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            request_size=request_size,
            response_size=response_size,
            error_message=(
                None if response.status_code < 400 else f"HTTP {response.status_code}"
            ),
        )
    )

    return response


async def _log_request_to_db(
    endpoint: str,
    method: str,
    status_code: int,
    response_time_ms: int,
    user_id: Optional[str],
    ip_address: Optional[str],
    user_agent: Optional[str],
    request_size: int,
    response_size: int,
    error_message: Optional[str],
) -> None:
    """Log API request to database."""
    try:
        from homepot.app.models.AnalyticsModel import APIRequestLog
        from homepot.database import get_database_service

        db_service = await get_database_service()
        async with db_service.get_session() as db:
            log_entry = APIRequestLog(
                endpoint=endpoint,
                method=method,
                status_code=status_code,
                response_time_ms=response_time_ms,
                user_id=user_id,
                ip_address=ip_address,
                user_agent=user_agent,
                request_size_bytes=request_size,
                response_size_bytes=response_size,
                error_message=error_message,
            )
            db.add(log_entry)
            await db.commit()
    except Exception as e:
        logger.error(f"Failed to log API request: {e}")
        # Don't raise - logging shouldn't break requests


# Include API v1 router
app.include_router(api_v1_router, prefix="/api/v1")


def get_client() -> HomepotClient:
    """Dependency to get the client instance."""
    if client_instance is None:
        raise HTTPException(status_code=503, detail="Client not available")
    return client_instance


@app.get("/", tags=["Root"])
async def root() -> Dict[str, str]:
    """Root endpoint providing basic information."""
    return {
        "message": "HOMEPOT Client API",
        "version": __version__,
        "docs": "/docs",
        "status": "operational",
    }


@app.get("/health", tags=["Health"])
async def health_check(client: HomepotClient = Depends(get_client)) -> Dict[str, Any]:
    """Health check endpoint for monitoring and load balancers."""
    try:
        is_connected = client.is_connected()
        version = client.get_version()

        return {
            "status": "healthy" if is_connected else "degraded",
            "client_connected": is_connected,
            "version": version,
            "timestamp": asyncio.get_event_loop().time(),
        }
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return {
            "status": "unhealthy",
            "error": "Health check failed",
            "timestamp": asyncio.get_event_loop().time(),
        }


@app.get("/status", tags=["Client"])
async def get_status(client: HomepotClient = Depends(get_client)) -> Dict[str, Any]:
    """Get detailed client status information."""
    try:
        is_connected = client.is_connected()
        version = client.get_version()

        return {
            "connected": is_connected,
            "version": version,
            "uptime": asyncio.get_event_loop().time(),
            "client_type": "HOMEPOT Client",
        }
    except Exception as e:
        logger.error(f"Status check failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to get status. Please check server logs."
        )


@app.post("/connect", tags=["Client"])
async def connect_client(client: HomepotClient = Depends(get_client)) -> Dict[str, str]:
    """Connect the HOMEPOT client."""
    try:
        if client.is_connected():
            return {"message": "Client already connected", "status": "connected"}

        await client.connect()
        return {"message": "Client connected successfully", "status": "connected"}
    except Exception as e:
        logger.error(f"Connect failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to connect. Please check server logs."
        )


@app.post("/disconnect", tags=["Client"])
async def disconnect_client(
    client: HomepotClient = Depends(get_client),
) -> Dict[str, str]:
    """Disconnect the HOMEPOT client."""
    try:
        if not client.is_connected():
            return {"message": "Client already disconnected", "status": "disconnected"}

        await client.disconnect()
        return {"message": "Client disconnected successfully", "status": "disconnected"}
    except Exception as e:
        logger.error(f"Disconnect failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to disconnect. Please check server logs."
        )


@app.get("/version", tags=["Client"])
async def get_version(client: HomepotClient = Depends(get_client)) -> Dict[str, str]:
    """Get the client version information."""
    try:
        version = client.get_version()
        return {"version": version}
    except Exception as e:
        logger.error(f"Version check failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to get version. Please check server logs."
        )


# POS Scenario API Endpoints


@app.post("/sites", tags=["Sites"], response_model=Dict[str, str])
async def create_site(site_request: CreateSiteRequest) -> Dict[str, str]:
    """Create a new site for device management."""
    try:
        db_service = await get_database_service()

        site_id = generate_site_id()
        while await db_service.get_site_by_site_id(site_id):
            site_id = generate_site_id()

        # Create new site
        site = await db_service.create_site(
            site_id=site_id,
            name=site_request.name,
            description=site_request.description,
            location=site_request.location,
            latitude=site_request.latitude,
            longitude=site_request.longitude,
        )

        # Log audit event
        audit_logger = get_audit_logger()
        await audit_logger.log_event(
            AuditEventType.SITE_CREATED,
            f"Site '{site.name}' created with ID {site.site_id}",
            site_id=int(site.id),
            new_values={
                "site_id": str(site.site_id),
                "name": str(site.name),
                "description": str(site.description),
                "location": site.location,
            },
        )

        logger.info(f"Created site {site.site_id}")
        return {
            "message": f"Site {site.site_id} created successfully",
            "site_id": str(site.site_id),
            "name": str(site.name),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create site: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to create site. Please check server logs."
        )


@app.post("/sites/{site_id}/jobs", tags=["Jobs"], response_model=Dict[str, str])
async def create_pos_config_job(
    site_id: str, job_request: CreateJobRequest
) -> Dict[str, str]:
    """Create a POS configuration update job (Step 1-2 from scenario).

    This endpoint implements:
    1. Tech logs in and selects site → Action: "Update POS payment config"
    2. Core API enqueues a job to segment: site-123/pos-terminals
    """
    try:
        orchestrator = await get_job_orchestrator()

        # Create the job using orchestrator
        job_id = await orchestrator.create_pos_config_update_job(
            site_id=site_id,
            action=job_request.action,
            description=job_request.description,
            config_url=job_request.config_url,
            config_version=job_request.config_version,
            priority=job_request.priority,
        )

        # Log audit event
        audit_logger = get_audit_logger()
        await audit_logger.log_event(
            AuditEventType.JOB_CREATED,
            f"Job {job_id} created for site {site_id}: {job_request.action}",
            # job_id would need to be resolved to database ID - simplified for demo
            event_metadata={
                "job_id": job_id,
                "site_id": site_id,
                "action": job_request.action,
                "description": job_request.description,
                "config_url": job_request.config_url,
                "config_version": job_request.config_version,
                "priority": job_request.priority,
            },
        )

        logger.info(f"Created job {job_id} for site {site_id}")
        return {
            "message": f"Job created successfully for site {site_id}",
            "job_id": job_id,
            "site_id": site_id,
            "action": job_request.action,
            "status": "queued",
        }

    except ValueError:
        raise HTTPException(
            status_code=404, detail="Resource not found. Please check server logs."
        )
    except Exception as e:
        logger.error(f"Failed to create job: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to create job. Please check server logs."
        )


@app.get("/jobs/{job_id}", tags=["Jobs"], response_model=JobStatusResponse)
async def get_job_status(job_id: str) -> JobStatusResponse:
    """Get job status and details (real-time tracking)."""
    try:
        orchestrator = await get_job_orchestrator()

        job_status = await orchestrator.get_job_status(job_id)
        if not job_status:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        return JobStatusResponse(**job_status)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get job status: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to get job status. Please check server logs.",
        )


@app.get("/sites/{site_id}/health", tags=["Health"], response_model=SiteHealthResponse)
async def get_site_health(site_id: str) -> SiteHealthResponse:
    """Get site health status (Step 5: '5/5 terminals healthy')."""
    try:
        db_service = await get_database_service()

        # Get site
        site = await db_service.get_site_by_site_id(site_id)
        if not site:
            raise HTTPException(status_code=404, detail=f"Site {site_id} not found")

        # Get all devices for the site
        devices = await db_service.get_devices_by_site_and_segment(str(site.site_id))

        if not devices:
            return SiteHealthResponse(
                site_id=site_id,
                total_devices=0,
                healthy_devices=0,
                offline_devices=0,
                error_devices=0,
                health_percentage=0.0,
                status_summary="No devices found",
                devices=[],
                last_updated=datetime.now(timezone.utc)
                .replace(tzinfo=None)
                .isoformat(),
            )

        # Count device statuses
        from homepot.models import DeviceStatus

        healthy_count = sum(1 for d in devices if d.status == DeviceStatus.ONLINE)
        offline_count = sum(1 for d in devices if d.status == DeviceStatus.OFFLINE)
        error_count = sum(1 for d in devices if d.status == DeviceStatus.ERROR)

        total_count = len(devices)
        health_percentage = (
            (healthy_count / total_count * 100) if total_count > 0 else 0
        )

        # Create status summary
        if healthy_count == total_count:
            status_summary = f"{healthy_count}/{total_count} terminals healthy"
        elif healthy_count == 0:
            status_summary = f"All {total_count} terminals offline/error"
        else:
            status_summary = f"{healthy_count}/{total_count} terminals healthy"

        # Device details
        device_list = []
        for device in devices:
            device_list.append(
                {
                    "device_id": device.device_id,
                    "name": device.name,
                    "type": device.device_type,
                    "status": device.status,
                    "ip_address": device.ip_address,
                    "last_seen": (
                        device.last_seen.isoformat() if device.last_seen else None
                    ),
                }
            )

        return SiteHealthResponse(
            site_id=site_id,
            total_devices=total_count,
            healthy_devices=healthy_count,
            offline_devices=offline_count,
            error_devices=error_count,
            health_percentage=health_percentage,
            status_summary=status_summary,
            devices=device_list,
            last_updated=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get site health: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to get site health. Please check server logs.",
        )


@app.get("/sites", tags=["Sites"])
async def list_sites() -> Dict[str, List[Dict]]:
    """List all sites."""
    try:
        db_service = await get_database_service()

        # For demo, we'll create a simple query (in real app, add pagination)
        from sqlalchemy import select

        from homepot.models import Site

        async with db_service.get_session() as session:
            result = await session.execute(
                select(Site)
                .where(Site.is_active.is_(True))
                .order_by(Site.created_at.desc())
            )
            sites = result.scalars().all()

            site_list = []
            for site in sites:
                site_list.append(
                    {
                        "site_id": site.site_id,
                        "name": site.name,
                        "description": site.description,
                        "location": site.location,
                        "created_at": (
                            site.created_at.isoformat() if site.created_at else None
                        ),
                    }
                )

            return {"sites": site_list}

    except Exception as e:
        logger.error(f"Failed to list sites: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to list sites. Please check server logs."
        )


@app.get("/sites/{site_id}", tags=["Sites"])
async def get_site(site_id: str) -> Dict[str, Any]:
    """Get a specific site by site_id."""
    try:
        db_service = await get_database_service()

        # Look up site by site_id
        site = await db_service.get_site_by_site_id(site_id)

        if not site:
            raise HTTPException(status_code=404, detail=f"Site '{site_id}' not found")

        return {
            "site_id": site.site_id,
            "name": site.name,
            "description": site.description,
            "location": site.location,
            "is_active": site.is_active,
            "created_at": site.created_at.isoformat() if site.created_at else None,
            "updated_at": site.updated_at.isoformat() if site.updated_at else None,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get site {site_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to get site. Please check server logs."
        )


# Phase 3: Agent Management API Endpoints


@app.get("/agents", tags=["Agents"])
async def list_agents() -> Dict[str, List[Dict]]:
    """List all active POS agents and their status."""
    try:
        from homepot.agents import get_agent_manager

        agent_manager = await get_agent_manager()
        agents_status = await agent_manager.get_all_agents_status()

        return {"agents": agents_status}

    except Exception as e:
        logger.error(f"Failed to list agents: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to list agents. Please check server logs."
        )


@app.get("/agents/{device_id}", tags=["Agents"])
async def get_agent_status(device_id: str) -> Dict[str, Any]:
    """Get detailed status of a specific POS agent."""
    try:
        from homepot.agents import get_agent_manager

        agent_manager = await get_agent_manager()
        agent_status = await agent_manager.get_agent_status(device_id)

        if not agent_status:
            raise HTTPException(
                status_code=404, detail=f"Agent for device {device_id} not found"
            )

        return agent_status

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get agent status: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to get agent status. Please check server logs.",
        )


@app.post("/agents/{device_id}/push", tags=["Agents"])
async def send_push_notification(
    device_id: str, notification_data: Dict[str, Any]
) -> Dict[str, Any]:
    """Send a direct push notification to a POS agent for testing."""
    try:
        from homepot.agents import get_agent_manager

        agent_manager = await get_agent_manager()
        response = await agent_manager.send_push_notification(
            device_id, notification_data
        )

        if not response:
            raise HTTPException(
                status_code=404, detail=f"Agent for device {device_id} not found"
            )

        return {
            "message": f"Push notification sent to {device_id}",
            "device_id": device_id,
            "response": response,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to send push notification: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to send push notification. Please check server logs.",
        )


# Phase 3: Device Health Check Endpoints


@app.get("/devices/{device_id}/health", tags=["Health"])
async def get_device_health(device_id: str) -> Dict[str, Any]:
    """Get detailed health status of a specific device."""
    try:
        from homepot.agents import get_agent_manager

        agent_manager = await get_agent_manager()
        agent_status = await agent_manager.get_agent_status(device_id)

        if not agent_status:
            raise HTTPException(status_code=404, detail=f"Device {device_id} not found")

        # Get the last health check data
        health_data = agent_status.get("last_health_check")
        if not health_data:
            # Trigger a health check
            response = await agent_manager.send_push_notification(
                device_id, {"action": "health_check", "data": {}}
            )

            if response and response.get("health_check"):
                health_data = response["health_check"]
            else:
                raise HTTPException(status_code=503, detail="Health check failed")

        return {
            "device_id": device_id,
            "health": health_data,
            "agent_state": agent_status.get("state"),
            "last_updated": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get device health: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to get device health. Please check server logs.",
        )


@app.post("/devices/{device_id}/health", tags=["Health"])
async def trigger_health_check(device_id: str) -> Dict[str, Any]:
    """Trigger an immediate health check for a device."""
    try:
        from homepot.agents import get_agent_manager

        agent_manager = await get_agent_manager()

        # Send health check request to agent
        response = await agent_manager.send_push_notification(
            device_id, {"action": "health_check", "data": {}}
        )

        if not response:
            raise HTTPException(status_code=404, detail=f"Device {device_id} not found")

        if response.get("status") != "success":
            raise HTTPException(
                status_code=503,
                detail=(
                    f"Health check failed: {response.get('message', 'Unknown error')}"
                ),
            )

        return {
            "message": f"Health check completed for {device_id}",
            "device_id": device_id,
            "health": response.get("health_check"),
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to trigger health check: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to trigger health check. Please check server logs.",
        )


@app.post("/devices/{device_id}/restart", tags=["Actions"])
@app.post("/api/v1/devices/{device_id}/restart", tags=["Actions"])
async def restart_device(device_id: str) -> Dict[str, Any]:
    """Restart the host system on a device."""
    try:
        from homepot.agents import get_agent_manager

        agent_manager = await get_agent_manager()

        # Send restart request to agent
        response = await agent_manager.send_push_notification(
            device_id, {"action": "restart", "data": {}}
        )

        if not response:
            raise HTTPException(status_code=404, detail=f"Device {device_id} not found")

        return {
            "message": f"Restart request sent to {device_id}",
            "device_id": device_id,
            "response": response,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to restart device: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to restart device. Please check server logs.",
        )


# Phase 4: Audit Logging API Endpoints


@app.get("/audit/events", tags=["Audit"])
@app.get("/api/v1/audit/events", tags=["Audit"])
async def get_audit_events(
    limit: Optional[int] = None,
    event_type: Optional[str] = None,
    hours: Optional[int] = None,
) -> Dict[str, Any]:
    """Get recent audit events with optional filtering."""
    try:
        audit_logger = get_audit_logger()

        # Convert string event_type to enum if provided
        event_types = None
        if event_type:
            try:
                event_types = [AuditEventType(event_type)]
            except ValueError:
                raise HTTPException(
                    status_code=400, detail=f"Invalid event type: {event_type}"
                )

        events = await audit_logger.get_recent_events(
            limit=resolve_page_limit(limit),  # API paging settings (50 / 200)
            event_types=event_types,
        )

        return {
            "events": events,
            "total_returned": len(events),
            "limit": limit,
            "filters": {
                "event_type": event_type,
                "hours": hours,
            },
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get audit events: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to get audit events. Please check server logs.",
        )


@app.get("/audit/statistics", tags=["Audit"])
@app.get("/api/v1/audit/statistics", tags=["Audit"])
async def get_audit_statistics(hours: int = 24) -> Dict[str, Any]:
    """Get audit event statistics for monitoring dashboard."""
    try:
        audit_logger = get_audit_logger()
        stats = await audit_logger.get_event_statistics(hours=hours)

        return {
            "statistics": stats,
            "generated_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    except Exception as e:
        logger.error(f"Failed to get audit statistics: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to get audit statistics. Please check server logs.",
        )


@app.get("/audit/event-types", tags=["Audit"])
@app.get("/api/v1/audit/event-types", tags=["Audit"])
async def get_audit_event_types() -> Dict[str, Any]:
    """Get all available audit event types."""
    return {
        "event_types": [event_type.value for event_type in AuditEventType],
        "categories": {
            "user": [e.value for e in AuditEventType if e.value.startswith("user_")],
            "site": [e.value for e in AuditEventType if e.value.startswith("site_")],
            "device": [
                e.value for e in AuditEventType if e.value.startswith("device_")
            ],
            "job": [e.value for e in AuditEventType if e.value.startswith("job_")],
            "agent": [
                e.value
                for e in AuditEventType
                if e.value.startswith("agent_")
                or e.value.startswith("push_")
                or e.value.startswith("health_")
                or e.value.startswith("config_")
            ],
            "system": [
                e.value
                for e in AuditEventType
                if e.value.startswith("system_") or e.value.startswith("error_")
            ],
            "security": [
                e.value
                for e in AuditEventType
                if e.value.startswith("api_")
                or e.value.startswith("unauthorized_")
                or e.value.startswith("rate_")
            ],
        },
    }


@app.get("/version", tags=["Client"])
# WebSocket endpoint for real-time status updates
@app.websocket("/ws/status")
async def websocket_status_endpoint(websocket: WebSocket) -> None:
    """Websocket endpoint for real-time status updates.

    Provides live updates of job status and site health for dashboard UI.
    """
    await websocket.accept()
    logger.info("WebSocket client connected")

    try:
        while True:
            # Get orchestrator and database services
            orchestrator = await get_job_orchestrator()
            db_service = await get_database_service()

            # Get recent jobs status
            recent_jobs = await orchestrator.get_recent_jobs_status()

            # Get all sites health summary
            from sqlalchemy import select

            from homepot.models import Device, DeviceStatus, Site

            sites_health = []
            async with db_service.get_session() as session:
                result = await session.execute(
                    select(Site)
                    .where(Site.is_active.is_(True))
                    .order_by(Site.created_at.desc())
                )
                sites = result.scalars().all()

                for site in sites:
                    # Get paired devices for this site (is_active=True)
                    device_result = await session.execute(
                        select(Device).where(
                            Device.site_id == site.id, Device.is_active.is_(True)
                        )
                    )
                    devices = device_result.scalars().all()

                    if devices:
                        healthy_count = sum(
                            1 for d in devices if d.status == DeviceStatus.ONLINE
                        )
                        total_count = len(devices)
                        sites_health.append(
                            {
                                "site_id": site.site_id,
                                "name": site.name,
                                "health_status": (
                                    f"{healthy_count}/{total_count} terminals healthy"
                                ),
                                "health_percentage": (
                                    (healthy_count / total_count * 100)
                                    if total_count > 0
                                    else 0
                                ),
                                "total_devices": total_count,
                                "healthy_devices": healthy_count,
                            }
                        )

            # Send status update
            status_update = {
                "timestamp": datetime.now(timezone.utc)
                .replace(tzinfo=None)
                .isoformat(),
                "type": "status_update",
                "data": {
                    "recent_jobs": recent_jobs,
                    "sites_health": sites_health,
                },
            }

            await websocket.send_json(status_update)

            # Wait before next update (configurable in real app)
            await asyncio.sleep(5)  # Update every 5 seconds

    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        try:
            await websocket.close()
        except Exception:
            pass  # nosec - Ignore errors when closing websocket


@app.get("/", response_class=HTMLResponse, tags=["UI"])
async def get_dashboard() -> HTMLResponse:
    """Get simple dashboard HTML for testing WebSocket and API endpoints."""
    html_content = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>HOMEPOT Client Dashboard - Phase 3</title>
        <style>
            body {
                font-family: Arial, sans-serif;
                margin: 20px;
                background-color: #f5f5f5;
            }
            .container {
                max-width: 1200px;
                margin: 0 auto;
            }
            .header {
                text-align: center;
                margin-bottom: 30px;
                background: white;
                padding: 20px;
                border-radius: 10px;
                box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            }
            .dashboard-grid {
                display: grid;
                grid-template-columns: 1fr 1fr;
                gap: 20px;
                margin-bottom: 30px;
            }
            .panel {
                background: white;
                padding: 20px;
                border-radius: 10px;
                box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            }
            .status-card {
                border: 1px solid #ddd;
                padding: 15px;
                margin: 10px 0;
                border-radius: 5px;
            }
            .healthy {
                background-color: #d4edda;
                border-color: #c3e6cb;
            }
            .warning {
                background-color: #fff3cd;
                border-color: #ffeaa7;
            }
            .error {
                background-color: #f8d7da;
                border-color: #f5c6cb;
            }
            .job-status {
                padding: 5px 10px;
                border-radius: 3px;
                color: white;
                margin-left: 10px;
            }
            .status-queued {
                background-color: #6c757d;
            }
            .status-running {
                background-color: #007bff;
            }
            .status-sent {
                background-color: #17a2b8;
            }
            .status-acknowledged {
                background-color: #28a745;
            }
            .status-completed {
                background-color: #28a745;
            }
            .status-failed {
                background-color: #dc3545;
            }
            .agent-state {
                padding: 3px 8px;
                border-radius: 3px;
                font-size: 0.8em;
                color: white;
            }
            .state-idle {
                background-color: #28a745;
            }
            .state-downloading {
                background-color: #17a2b8;
            }
            .state-updating {
                background-color: #ffc107;
                color: black;
            }
            .state-restarting {
                background-color: #fd7e14;
            }
            .state-health_check {
                background-color: #6f42c1;
            }
            .state-error {
                background-color: #dc3545;
            }
            .metrics {
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
                gap: 10px;
                margin-top: 15px;
            }
            .metric {
                background: #f8f9fa;
                padding: 10px;
                border-radius: 5px;
                text-align: center;
            }
            .metric-value {
                font-size: 1.5em;
                font-weight: bold;
                color: #007bff;
            }
            .api-section {
                background: white;
                padding: 20px;
                border-radius: 10px;
                box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            }
            .endpoint {
                background: #f8f9fa;
                padding: 10px;
                margin: 5px 0;
                border-radius: 5px;
                font-family: monospace;
            }
            .badge {
                background: #007bff;
                color: white;
                padding: 2px 6px;
                border-radius: 3px;
                font-size: 0.8em;
            }
            .phase-badge {
                background: #28a745;
                color: white;
                padding: 4px 8px;
                border-radius: 5px;
                font-size: 0.9em;
                margin-left: 10px;
            }
            .no-data {
                color: #666;
                font-style: italic;
                padding: 20px;
                text-align: center;
                background: #f8f9fa;
                border-radius: 5px;
                margin-top: 10px;
            }
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h1>
                    HOMEPOT Client Dashboard
                    <span class="phase-badge">Phase 4: Complete System</span>
                </h1>
                <p>
                    <strong>Consortium Project:</strong>
                    Homogenous Cyber Management of End-Points and OT
                </p>
                <p>
                    <strong>Enterprise Features:</strong>
                    Real-time monitoring • Agent simulation • Comprehensive audit
                </p>
            </div>
            <div class="dashboard-grid">
                <div class="panel">
                    <h2>Real-time Status</h2>
                    <div id="sites-health"></div>
                    <div id="recent-jobs"></div>
                </div>
                <div class="panel">
                    <h2>Agent Simulation</h2>
                    <div id="agents-status"></div>
                    <div class="metrics" id="simulation-metrics">
                        <div class="metric">
                            <div class="metric-value" id="total-agents">0</div>
                            <div>Active Agents</div>
                        </div>
                        <div class="metric">
                            <div class="metric-value" id="health-checks">0</div>
                            <div>Health Checks/min</div>
                        </div>
                    </div>
                </div>
            </div>
            <div class="dashboard-grid">
                <div class="panel">
                    <h2>Audit Trail (Phase 4)</h2>
                    <div id="audit-events"></div>
                    <div class="metrics" id="audit-metrics">
                        <div class="metric">
                            <div class="metric-value" id="total-events">0</div>
                            <div>Events (24h)</div>
                        </div>
                        <div class="metric">
                            <div class="metric-value" id="api-calls">0</div>
                            <div>API Calls</div>
                        </div>
                    </div>
                </div>
                <div class="panel">
                    <h2>System Metrics</h2>
                    <div id="system-status"></div>
                    <div class="metrics" id="system-metrics">
                        <div class="metric">
                            <div class="metric-value" id="uptime">0h</div>
                            <div>Uptime</div>
                        </div>
                        <div class="metric">
                            <div class="metric-value" id="total-sites">0</div>
                            <div>Total Sites</div>
                        </div>
                    </div>
                </div>
            </div>
            <div class="api-section">
                <h2>Phase 3 API Endpoints</h2>
                <p>Test the enhanced POS scenario with realistic agent simulation:</p>
                <h3>Core Workflow (Phases 1-2)</h3>
                <div class="endpoint">
                    <span class="badge">POST</span> /sites - Create restaurant site
                </div>
                <div class="endpoint">
                    <span class="badge">POST</span>
                    /sites/{site_id}/devices - Add POS terminals
                </div>
                <div class="endpoint">
                    <span class="badge">POST</span>
                    /sites/{site_id}/jobs - Trigger payment config update
                </div>
                <div class="endpoint">
                    <span class="badge">GET</span>
                    /jobs/{job_id} - Monitor job progress
                </div>
                <div class="endpoint">
                    <span class="badge">GET</span>
                    /sites/{site_id}/health - Check site health status
                </div>
                <h3>Agent Management (Phase 3)</h3>
                <div class="endpoint">
                    <span class="badge">GET</span>
                    /agents - List all POS agents
                </div>
                <div class="endpoint">
                    <span class="badge">GET</span>
                    /agents/{device_id} - Get agent status
                </div>
                <div class="endpoint">
                    <span class="badge">POST</span>
                    /agents/{device_id}/push - Send test notification
                </div>
                <h3>Device Health & Actions (Phase 3)</h3>
                <div class="endpoint">
                    <span class="badge">GET</span>
                    /devices/{device_id}/health - Device health details
                </div>
                <div class="endpoint">
                    <span class="badge">POST</span>
                    /devices/{device_id}/health - Trigger health check
                </div>
                <div class="endpoint">
                    <span class="badge">POST</span>
                    /devices/{device_id}/restart - Restart POS app
                </div>
            </div>
        </div>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)


# Error handlers
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Handle HTTP exceptions."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "status_code": exc.status_code},
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle general exceptions."""
    logger.error(f"Unhandled exception: {exc}")
    return JSONResponse(
        status_code=500, content={"detail": "Internal server error", "status_code": 500}
    )


if __name__ == "__main__":
    import uvicorn

    from homepot.config import get_settings

    _settings = get_settings()
    uvicorn.run(app, host=_settings.host, port=_settings.port, log_level="info")
