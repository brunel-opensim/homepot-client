"""API endpoints for managing Health in the HOMEPOT system."""

import asyncio
from datetime import datetime, timezone
import logging
from multiprocessing import Process
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
import psutil
from pydantic import BaseModel

from homepot.agents import AgentState, get_agent_manager
from homepot.app.auth_utils import get_current_device, require_role, require_user
from homepot.app.schemas.schemas import HealthCheckRequest, SystemPulseResponse
from homepot.app.utils.limiter import limiter
from homepot.client import HomepotClient
from homepot.config import get_settings
from homepot.database import get_database_service
from homepot.models import Device
from homepot.orchestrator import get_job_orchestrator
from homepot.request_metrics import get_request_metrics

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

router = APIRouter()
device_metrics_router = APIRouter()  # Separate router for device metrics endpoints
client_instance: Optional[HomepotClient] = None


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


def get_client() -> HomepotClient:
    """Dependency to get the client instance."""
    if client_instance is None:
        raise HTTPException(status_code=503, detail="Client not available")
    return client_instance


# Global cache for Process objects to maintain CPU measurement state
_process_cache: Dict[int, psutil.Process] = {}

# Global cache for Ollama processes to avoid expensive system scans
_ollama_pids_cache: List[int] = []
_last_ollama_scan_time: float = 0.0


def _get_process_metrics(pid: int) -> tuple[float, float]:
    """Get CPU and Memory for a specific PID using cached Process object."""
    try:
        if pid not in _process_cache:
            proc = psutil.Process(pid)
            # First call to cpu_percent always returns 0.0, so we initialize it
            proc.cpu_percent(interval=None)
            _process_cache[pid] = proc
        else:
            proc = _process_cache[pid]
            # Verify process is still running and is the same process
            if not proc.is_running():
                del _process_cache[pid]
                return 0.0, 0.0

        # Get metrics
        cpu = proc.cpu_percent(interval=None)
        mem = proc.memory_percent()
        return cpu, mem
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        if pid in _process_cache:
            del _process_cache[pid]
        return 0.0, 0.0


def _get_homepot_resource_usage() -> tuple[float, float]:
    """Calculate CPU and Memory usage for Homepot processes (Backend + Frontend)."""
    total_cpu = 0.0
    total_mem_percent = 0.0

    # 1. Backend Process (Current Process)
    current_pid = os.getpid()
    cpu, mem = _get_process_metrics(current_pid)
    total_cpu += cpu
    total_mem_percent += mem

    # Include children (e.g. workers)
    try:
        parent = psutil.Process(current_pid)
        for child in parent.children(recursive=True):
            c_cpu, c_mem = _get_process_metrics(child.pid)
            total_cpu += c_cpu
            total_mem_percent += c_mem
    except Exception:
        pass

    # 2. Frontend Process
    # Try to find the PID file
    cwd = Path.cwd()
    pid_path = None

    # Check common locations for logs/frontend.pid
    if (cwd / "logs/frontend.pid").exists():
        pid_path = cwd / "logs/frontend.pid"
    elif (cwd.parent / "logs/frontend.pid").exists():
        pid_path = cwd.parent / "logs/frontend.pid"
    elif (cwd / "../logs/frontend.pid").exists():  # Relative from backend/
        pid_path = cwd / "../logs/frontend.pid"

    if pid_path:
        try:
            pid = int(pid_path.read_text().strip())
            cpu, mem = _get_process_metrics(pid)
            total_cpu += cpu
            total_mem_percent += mem

            # Include children (vite, etc)
            try:
                parent = psutil.Process(pid)
                for child in parent.children(recursive=True):
                    c_cpu, c_mem = _get_process_metrics(child.pid)
                    total_cpu += c_cpu
                    total_mem_percent += c_mem
            except Exception:
                pass
        except Exception:
            pass

    # 3. AI Service (Ollama)
    # Since Ollama runs as a separate service, we cache its PIDs to avoid scanning all processes every second.
    global _ollama_pids_cache, _last_ollama_scan_time
    try:
        still_running = []
        for pid in _ollama_pids_cache:
            try:
                proc = psutil.Process(pid)
                if (
                    proc.is_running()
                    and proc.name()
                    and "ollama" in proc.name().lower()
                ):
                    still_running.append(pid)
                    c_cpu, c_mem = _get_process_metrics(pid)
                    total_cpu += c_cpu
                    total_mem_percent += c_mem
            except Exception:
                pass

        _ollama_pids_cache = still_running

        # If cache is empty, throttle the heavy process scan to at most once every 10 seconds
        now = time.time()
        if not _ollama_pids_cache and (now - _last_ollama_scan_time > 10.0):
            _last_ollama_scan_time = now
            for proc in psutil.process_iter(["pid", "name"]):
                try:
                    if proc.info["name"] and "ollama" in proc.info["name"].lower():
                        pid = proc.info["pid"]
                        _ollama_pids_cache.append(pid)
                        c_cpu, c_mem = _get_process_metrics(pid)
                        total_cpu += c_cpu
                        total_mem_percent += c_mem
                except (
                    psutil.NoSuchProcess,
                    psutil.AccessDenied,
                    psutil.ZombieProcess,
                ):
                    pass
    except Exception:
        pass

    # Normalize CPU by core count to get 0-100% of system capacity
    cpu_count = psutil.cpu_count() or 1
    normalized_cpu = total_cpu / cpu_count

    return normalized_cpu, total_mem_percent


@router.get("/system-pulse", response_model=SystemPulseResponse, tags=["Health"])
async def get_system_pulse() -> SystemPulseResponse:
    """Get real-time system pulse metrics (load, active jobs, agent activity)."""
    try:
        # 1. Get Orchestrator Metrics
        orchestrator = await get_job_orchestrator()
        active_jobs = len(orchestrator._active_jobs)
        queue_depth = orchestrator._job_queue.qsize()

        # 2. Get Agent Metrics
        agent_manager = await get_agent_manager()
        total_agents = len(agent_manager.agents)

        # Count active agents (not IDLE)
        active_agents = 0
        for agent in agent_manager.agents.values():
            if agent.state != AgentState.IDLE:
                active_agents += 1

        # 3. Get Request Metrics (Data Ingestion Load)
        requests_per_minute = get_request_metrics()

        # 4. Get Homepot Specific Metrics (CPU/Mem)
        # This calculates the sum of Backend + Frontend usage
        cpu_percent, memory_percent = _get_homepot_resource_usage()

        # 5. Calculate Load Score (0-100)
        # Application Load Component:
        # - Each active job adds 10 points
        # - Each queued job adds 5 points
        # - Each active agent adds 2 points
        # - Each 10 RPM adds 1 point (e.g., 600 RPM = 60 points)
        rpm_score = int(requests_per_minute / 10)
        app_raw_score = (
            (active_jobs * 10) + (queue_depth * 5) + (active_agents * 2) + rpm_score
        )
        app_load_score = min(100, app_raw_score)

        # Combined Score:
        # We take the maximum of the components to ensure that if ANY resource
        # is bottlenecked (CPU, Memory, or Job Queue), the system is reported as busy.
        # This ensures the dashboard alerts the user even if only one metric is critical.
        load_score = int(max(app_load_score, cpu_percent, memory_percent))

        # 6. Determine Status
        device_settings = get_settings().devices
        if load_score > device_settings.pulse_busy_above:
            status_val = "busy"
        elif load_score > device_settings.pulse_working_above:
            status_val = "working"
        else:
            status_val = "idle"

        return SystemPulseResponse(
            status=status_val,
            load_score=load_score,
            active_jobs=active_jobs,
            queue_depth=queue_depth,
            active_agents=active_agents,
            total_agents=total_agents,
            requests_per_minute=requests_per_minute,
            cpu_percent=cpu_percent,
            memory_percent=memory_percent,
        )
    except Exception as e:
        logger.error(f"System pulse check failed: {e}", exc_info=True)
        # Return fallback "idle" state on error to prevent UI crash
        return SystemPulseResponse(
            status="idle",
            load_score=0,
            active_jobs=0,
            queue_depth=0,
            active_agents=0,
            total_agents=0,
            requests_per_minute=0,
            cpu_percent=0.0,
            memory_percent=0.0,
        )


def _cpu_stress_task(duration: int) -> None:
    """CPU intensive task."""
    end_time = time.time() + duration
    while time.time() < end_time:
        # Perform complex calculations to burn CPU
        _ = [x**2 for x in range(10000)]


@router.post("/stress-test", tags=["Health"])
@limiter.limit("2/minute")
async def trigger_stress_test(
    request: Request,
    background_tasks: BackgroundTasks,
    duration: int = Query(30, ge=1, le=60),
    memory_mb: int = Query(500, ge=0, le=1024),
    cpu_cores: int = Query(0, ge=0, le=64),
    _admin: Dict[str, Any] = Depends(require_role("Admin")),
) -> Dict[str, str]:
    """
    Trigger a temporary system load for testing dashboard metrics.

    Admin-only and disabled unless agent simulation is enabled. The CPU and
    memory inputs are bounded so a mistaken call cannot exhaust the host.

    - duration: How long to run the CPU stress (seconds). Default 30s, max 60s.
    - memory_mb: How much memory to allocate (MB). Default 500MB, max 1024MB.
    - cpu_cores: Number of CPU cores to stress. 0 = All available cores.
    """
    if not get_settings().enable_agent_simulation:
        raise HTTPException(status_code=404, detail="Stress test is disabled")

    # 1. CPU Stress
    # We spawn separate processes to bypass GIL and burn multiple cores
    available_cores = psutil.cpu_count() or 1
    if cpu_cores <= 0 or cpu_cores > available_cores:
        cpu_cores = available_cores

    logger.info(
        f"Starting stress test: {cpu_cores} cores, {memory_mb}MB RAM, {duration}s"
    )

    for _ in range(cpu_cores):
        # We use multiprocessing.Process to create real system load
        # These will be children of the backend process, so they will be counted
        p = Process(target=_cpu_stress_task, args=(duration,))
        p.start()
        # We don't join() here because we want to return immediately
        # The processes will exit on their own after 'duration' seconds

    # 2. Memory Stress (Allocate and hold)
    # We create a large list of integers. Python ints are ~28 bytes.
    # 1 MB = 1024 * 1024 bytes
    # We'll just allocate a big string
    _ = "x" * (memory_mb * 1024 * 1024)

    # Keep memory allocated for the duration
    # Note: We use asyncio.sleep to yield control back to the event loop
    # This allows the /system-pulse endpoint to continue responding while we hold the memory
    await asyncio.sleep(duration)

    return {
        "message": (
            f"Stress test completed: {duration}s CPU load "
            f"({cpu_cores} cores), {memory_mb}MB Memory"
        )
    }


@router.get("", tags=["Health"])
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
        logger.error(f"Health check failed: {e}", exc_info=True)
        return {
            "status": "unhealthy",
            "error": "Health check failed",
            "timestamp": asyncio.get_event_loop().time(),
        }


@router.get(
    "/sites/{site_id}/health", tags=["Health"], response_model=SiteHealthResponse
)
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


@router.get("/devices/{device_id}/health", tags=["Health"])
async def get_device_health(
    device_id: str,
    _user: Dict[str, Any] = Depends(require_user()),
) -> Dict[str, Any]:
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


@router.post("/devices/{device_id}/health")
async def trigger_health_check(
    device_id: str,
    _user: Dict[str, Any] = Depends(require_user()),
) -> Dict[str, Any]:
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
        logger.error(f"Failed to trigger health check: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to trigger health check. Please check server logs.",
        )


@device_metrics_router.post("/devices/{device_id}/health", tags=["Health"])
@limiter.limit("60/minute")
async def submit_device_health_check(
    device_id: str,
    request: Request,
    health_check: HealthCheckRequest,
    current_device: Device = Depends(get_current_device),
) -> Dict[str, Any]:
    """Submit device health check with enhanced metrics.

    Alias for /metrics endpoint.
    """
    if current_device.device_id != device_id:
        raise HTTPException(
            status_code=403,
            detail="Authenticated device can only report its own metrics",
        )
    return await _submit_device_metrics(device_id, health_check)


@device_metrics_router.post("/devices/{device_id}/metrics", tags=["Health"])
@limiter.limit("60/minute")
async def submit_device_metrics(
    device_id: str,
    request: Request,
    health_check: HealthCheckRequest,
    current_device: Device = Depends(get_current_device),
) -> Dict[str, Any]:
    """Submit device health check with enhanced metrics."""
    if current_device.device_id != device_id:
        raise HTTPException(
            status_code=403,
            detail="Authenticated device can only report its own metrics",
        )
    return await _submit_device_metrics(device_id, health_check)


async def _submit_device_metrics(
    device_id: str, health_check: HealthCheckRequest
) -> Dict[str, Any]:
    """Submit device health check with enhanced metrics.

    This endpoint allows devices to report their health status including:
    - System metrics (CPU, memory, disk usage)
    - Application metrics (transactions, errors, performance)
    - Network metrics (latency, bandwidth)
    - Environmental metrics (temperature, humidity)

    All metric fields are optional to support gradual adoption.

    Args:
        device_id: Device identifier (e.g., "pos-terminal-001")
        health_check: Health check data with optional enhanced metrics

    Returns:
        Confirmation with stored health check ID

    Example:
        POST /api/v1/devices/pos-terminal-001/metrics
        {
            "is_healthy": true,
            "response_time_ms": 150,
            "status_code": 200,
            "endpoint": "/health",
            "response_data": {
                "status": "healthy",
                "timestamp": "2025-11-19T10:00:00Z",
                "system": {
                    "cpu_percent": 65.5,
                    "memory_percent": 80.0,
                    "disk_percent": 60.0
                },
                "app_metrics": {
                    "transactions_count": 150,
                    "errors_count": 2
                }
            }
        }
    """
    try:
        db_service = await get_database_service()

        # Try to find device (optional - devices can report before being registered)
        device = None
        try:
            device = await db_service.get_device_by_device_id(device_id)
        except Exception as e:
            logger.warning(f"Could not find device {device_id}: {e}")

        if not device:
            raise HTTPException(status_code=404, detail=f"Device {device_id} not found")

        # Convert response_data to dict if present
        response_data_dict = (
            health_check.response_data if health_check.response_data else None
        )

        # Store health check in database (with or without device_id link)
        health_check_record = None
        health_check_id = None
        try:
            health_check_record = await db_service.create_health_check(
                device_id=int(device.id) if device and device.id is not None else None,
                device_name=device_id,
                is_healthy=health_check.is_healthy,
                response_time_ms=health_check.response_time_ms or 0,
                status_code=health_check.status_code or 200,
                endpoint=health_check.endpoint,
                response_data=response_data_dict,
            )
            health_check_id = health_check_record.id
            logger.info(
                f"Stored health check for device {device_id} "
                f"(ID: {health_check_id})"
            )
        except Exception as db_error:
            # Log metrics even if database storage fails
            # (e.g., device not registered yet)
            logger.warning(
                f"Could not store health check for {device_id} in database: "
                f"{db_error}. Metrics logged but not persisted."
            )

        # Log metrics if present for monitoring
        if response_data_dict:
            metrics_summary = []
            if "system" in response_data_dict:
                system = response_data_dict["system"]
                if "cpu_percent" in system:
                    metrics_summary.append(f"CPU: {system['cpu_percent']}%")
                if "memory_percent" in system:
                    metrics_summary.append(f"MEM: {system['memory_percent']}%")
                if "disk_percent" in system:
                    metrics_summary.append(f"DISK: {system['disk_percent']}%")

            if "app_metrics" in response_data_dict:
                app = response_data_dict["app_metrics"]
                if "errors_count" in app and app["errors_count"] > 0:
                    metrics_summary.append(f"ERRORS: {app['errors_count']}")

            if metrics_summary:
                logger.info(f"Device {device_id} metrics: {', '.join(metrics_summary)}")

        return {
            "message": "Health check recorded successfully",
            "device_id": device_id,
            "health_check_id": health_check_id,
            "is_healthy": health_check.is_healthy,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Failed to submit device metrics for {device_id}: {e}", exc_info=True
        )
        raise HTTPException(
            status_code=500,
            detail="Failed to submit device metrics. Please check server logs.",
        )


@device_metrics_router.post("/simulator/device-metrics", tags=["Health", "Simulator"])
@limiter.limit("10/minute")
async def simulate_device_metrics(
    request: Request,
    device_id: str = "simulated-pos-001",
    is_healthy: bool = True,
) -> Dict[str, Any]:
    """Generate and submit realistic simulated device metrics for testing.

    This endpoint generates realistic device metrics without requiring actual devices.
    Useful for testing, demonstrations, and development.

    Args:
        device_id: Device identifier to simulate (default: "simulated-pos-001")
        is_healthy: Whether to simulate a healthy (true) or unhealthy (false) device

    Returns:
        Confirmation with simulated metrics and health check ID

    Example:
        POST /api/v1/simulator/device-metrics?device_id=test-pos-001&is_healthy=false
    """
    import random

    from homepot.app.schemas.schemas import (
        ApplicationMetrics,
        NetworkMetrics,
        SystemMetrics,
    )

    if not get_settings().enable_agent_simulation:
        raise HTTPException(status_code=404, detail="Simulator is disabled")

    try:
        # Generate realistic metrics based on health status
        if is_healthy:
            cpu = round(random.uniform(20, 70), 1)
            memory = round(random.uniform(40, 75), 1)
            disk = round(random.uniform(30, 60), 1)
            errors = random.randint(0, 2)
            response_time = random.randint(50, 200)
        else:
            cpu = round(random.uniform(80, 98), 1)
            memory = round(random.uniform(85, 99), 1)
            disk = round(random.uniform(70, 95), 1)
            errors = random.randint(5, 20)
            response_time = random.randint(500, 2000)

        # Create metrics objects
        system_metrics = SystemMetrics(
            cpu_percent=cpu,
            memory_percent=memory,
            disk_percent=disk,
            memory_used_mb=int(memory * 20.48),  # Assuming 2GB total
            memory_total_mb=2048,
            disk_used_gb=round(disk * 2.0, 2),  # Assuming 200GB total
            disk_total_gb=200,
            uptime_seconds=random.randint(3600, 864000),  # 1 hour to 10 days
        )

        app_metrics = ApplicationMetrics(
            app_version="1.2.3",
            transactions_count=(
                random.randint(100, 500) if is_healthy else random.randint(0, 50)
            ),
            errors_count=errors,
            warnings_count=random.randint(0, 10),
            avg_response_time_ms=round(random.uniform(100, 500), 2),
            active_connections=random.randint(1, 10) if is_healthy else 0,
        )

        network_metrics = NetworkMetrics(
            latency_ms=round(
                random.uniform(10, 100) if is_healthy else random.uniform(200, 1000), 2
            ),
            rx_bytes=random.randint(100000, 10000000),
            tx_bytes=random.randint(50000, 5000000),
            connection_quality="good" if is_healthy else "poor",
        )

        # Create enhanced health check data as dict
        enhanced_data = {
            "status": "healthy" if is_healthy else "degraded",
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "system": system_metrics.model_dump(exclude_none=True),
            "app_metrics": app_metrics.model_dump(exclude_none=True),
            "network": network_metrics.model_dump(exclude_none=True),
        }

        # Create health check request
        health_check = HealthCheckRequest(
            is_healthy=is_healthy,
            response_time_ms=response_time,
            status_code=200 if is_healthy else 500,
            endpoint="/health",
            response_data=enhanced_data,
            error_message=None,
            system=system_metrics,
            app_metrics=app_metrics,
            network=network_metrics,
        )

        # Submit via the internal metrics helper
        result = await _submit_device_metrics(device_id, health_check)

        # Add simulated metrics to response
        result["simulated_metrics"] = {
            "system": system_metrics.model_dump(),
            "app_metrics": app_metrics.model_dump(),
            "network": network_metrics.model_dump(),
        }
        result["simulation_note"] = "This data was generated for testing purposes"

        logger.info(
            f"Generated simulated metrics for {device_id} (healthy={is_healthy})"
        )

        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to simulate device metrics: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to simulate device metrics. Please check server logs.",
        )
