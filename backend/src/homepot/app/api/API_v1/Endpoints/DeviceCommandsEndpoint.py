"""API endpoints for managing device commands."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from typing import Any, AsyncGenerator, Dict, List, Optional, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session as SASession

from homepot.agent.utils.command_poller import COMMAND_TYPES, preview_command
from homepot.agent.utils.command_support import (
    command_os_support_error,
    required_permissions_for_command,
    supported_os_for_command,
)
from homepot.app.auth_utils import (
    UserDict,
    get_current_device,
    require_user,
    verify_device_belongs_to_user,
)
from homepot.app.schemas.os_capabilities import os_family
from homepot.app.utils.limiter import limiter
from homepot.app.utils.sse_limits import guarded_sse_stream, try_acquire_sse_slot
from homepot.audit import AuditEventType, get_audit_logger
from homepot.config import resolve_page_limit
from homepot.database import get_database_service, get_db
from homepot.models import CommandStatus, Device, LifecycleState, User
from homepot.push_notifications.wakeup import send_command_wakeup

logger = logging.getLogger(__name__)

router = APIRouter()


class CreateCommandRequest(BaseModel):
    """Request model for creating a new command."""

    command_type: str
    payload: Optional[Dict[str, Any]] = None
    # Optional: the frontend can pass the authenticated user's email so the
    # command is attributed to the correct sender even if the session cookie
    # is stale.  The backend verifies it matches the authenticated user.
    issued_by: Optional[str] = None


class CommandHistoryResponse(BaseModel):
    """Response model for command history listing."""

    command_id: str
    command_type: str
    payload: Optional[Dict[str, Any]] = None
    status: CommandStatus
    result: Optional[Dict[str, Any]] = None
    created_at: str
    sent_at: Optional[str] = None
    executed_at: Optional[str] = None
    issued_by: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


# The history list is polled every few seconds, so it must not ship full
# stdout/stderr for every row. Only the fields the list renders are kept; the
# single-command endpoint returns the complete result on demand.
_RESULT_SUMMARY_KEYS = (
    "message",
    "error",
    "exit_code",
    "truncated",
    "command_executed",
)
_RESULT_SUMMARY_MAX_CHARS = 500


def _compact_result(result: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return the compact result summary used by the history list.

    Keeps only headline fields (error/message/exit code/truncation and the
    executed command) so a paginated poll stays small. Long strings are capped;
    the full dict is available from ``GET .../commands/{command_id}``.
    """
    if not isinstance(result, dict):
        return result
    compact: Dict[str, Any] = {}
    for key in _RESULT_SUMMARY_KEYS:
        if key not in result:
            continue
        value = result[key]
        if isinstance(value, str) and len(value) > _RESULT_SUMMARY_MAX_CHARS:
            value = value[: _RESULT_SUMMARY_MAX_CHARS - 3] + "..."
        compact[key] = value
    return compact


class UpdateCommandStatusRequest(BaseModel):
    """Request model for updating command status."""

    status: CommandStatus
    result: Optional[Dict[str, Any]] = None
    executed_at: Optional[datetime] = None


class CommandResponse(BaseModel):
    """Response model for command details."""

    command_id: str
    command_type: str
    payload: Optional[Dict[str, Any]] = None
    status: CommandStatus
    created_at: str

    model_config = ConfigDict(from_attributes=True)


class CommandPreviewResponse(BaseModel):
    """Non-destructive preview of the OS command a queued command would run."""

    command_type: str
    os_family: Optional[str] = None
    command_preview: Optional[str] = None


@dataclass
class _CommandTarget:
    """Validated device/command context shared by the queue and preview routes."""

    device: Device
    db_user: User
    command_type: str
    os_family: Optional[str]
    required_permissions: List[str]
    missing_permissions: List[str]


async def _resolve_command_target(
    device_id: str,
    command_request: CreateCommandRequest,
    sync_db: SASession,
    current_user: UserDict,
    *,
    require_permissions: bool = True,
) -> _CommandTarget:
    """Validate device access, lifecycle, command type, OS and permissions.

    Shared by ``queue_command`` (which requires all permissions) and the
    non-destructive preview endpoint (which still reports the would-be
    command when a grant is missing). Raises the same HTTP errors as queueing
    so an invalid preview cannot look queueable.
    """
    db_user = cast(
        User, sync_db.query(User).filter(User.email == current_user["email"]).first()
    )
    db = await get_database_service()
    # include_unpaired: suspended/unpaired devices are inactive (is_active False),
    # so find them anyway and let the lifecycle gate below reject with a clear
    # message instead of a misleading 404.
    device = await db.get_device_by_device_id(device_id, include_unpaired=True)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    verify_device_belongs_to_user(
        db_user, device, sync_db, minimum_role="manager", unified_fleet_access=True
    )

    # Commands must only be queued for active devices. A suspended device is
    # server-side isolated (its polls get 403), so queued commands would sit
    # unseen during the suspension and then be delivered the moment the device
    # is resumed, without any re-authorisation at execution time.
    if device.lifecycle_state != LifecycleState.ACTIVE.value:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Device lifecycle state is '{device.lifecycle_state}'; "
                "commands can only be queued for 'active' devices"
            ),
        )

    command_type = command_request.command_type.strip().lower()
    if command_type not in COMMAND_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported command type: {command_request.command_type}",
        )

    raw_os_details = cast(Optional[str], device.os_details)
    device_family = os_family(raw_os_details)
    if device_family is None and raw_os_details and raw_os_details.strip():
        raise HTTPException(
            status_code=422,
            detail={
                "code": "command_not_supported_on_os",
                "message": (
                    f"Command '{command_type}' cannot be queued: device OS "
                    f"'{raw_os_details.strip()}' is not recognised"
                ),
                "command_type": command_type,
                "os_family": None,
                "supported_os": sorted(supported_os_for_command(command_type)),
            },
        )
    if device_family is not None:
        os_error = command_os_support_error(command_type, device_family)
        if os_error is not None:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "command_not_supported_on_os",
                    "message": os_error,
                    "command_type": command_type,
                    "os_family": device_family,
                    "supported_os": sorted(supported_os_for_command(command_type)),
                },
            )

    permissions: Dict[str, bool] = (
        device.device_permissions if isinstance(device.device_permissions, dict) else {}
    )
    required_permissions = required_permissions_for_command(
        command_type,
        command_request.payload,
        os_family=device_family,
        is_android_device=device_family == "android",
    )
    missing_permissions = [
        key for key in required_permissions if not permissions.get(key, False)
    ]
    if require_permissions and missing_permissions:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "Device owner has not granted the required permissions",
                "required_permissions": required_permissions,
                "missing_permissions": missing_permissions,
            },
        )

    return _CommandTarget(
        device=device,
        db_user=db_user,
        command_type=command_type,
        os_family=device_family,
        required_permissions=required_permissions,
        missing_permissions=missing_permissions,
    )


# 1. Queue Command (Requires user with operator access to the device's site)
@router.post(
    "/{device_id}/commands",
    response_model=CommandResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("30/minute")
async def queue_command(
    device_id: str,
    command_request: CreateCommandRequest,
    request: Request,
    sync_db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> CommandResponse:
    """Queue a command for a specific device (by device_id string).

    Requires operator-level access on the device's site.
    """
    target = await _resolve_command_target(
        device_id, command_request, sync_db, current_user
    )
    db_user = target.db_user
    device = target.device
    command_type = target.command_type
    db = await get_database_service()

    # Determine who is sending the command. Prefer the explicitly-provided
    # issued_by (from the frontend, which knows the logged-in user) but verify
    # it matches the authenticated user to prevent spoofing. Fall back to the
    # authenticated user's email if not provided or mismatched.
    sender_email = current_user.get("email")
    if command_request.issued_by and command_request.issued_by == sender_email:
        sender_email = command_request.issued_by

    command = await db.create_device_command(
        device_id=device.id,  # type: ignore
        command_type=command_type,
        payload=command_request.payload,
        # Recorded on the command itself, not only in the audit log, so the
        # dashboard can show who last worked on a device. See the RBAC
        # hardening plan, "Two technicians on one device".
        issued_by=sender_email,
    )

    # Best-effort silent wake-up so a push-capable device polls immediately.
    # The command remains queued regardless; polling is the fallback.
    try:
        await send_command_wakeup(device)
    except Exception:  # noqa: BLE001 - never fail the queue on a wake-up error
        logger.exception("Command wake-up failed for device=%s", device_id)

    # Audit log
    audit_logger = get_audit_logger()
    await audit_logger.log_event(
        AuditEventType.COMMAND_QUEUED,
        f"User '{current_user['email']}' queued {command_type} "
        f"command for device '{device_id}'",
        user_id=db_user.id,  # type: ignore
        device_id=device.id,  # type: ignore
        site_id=device.site_id,  # type: ignore
        new_values={
            "command_id": str(command.command_id),
            "command_type": command_type,
            "payload": command_request.payload,
        },
    )

    return CommandResponse(
        command_id=command.command_id,  # type: ignore
        command_type=command.command_type,  # type: ignore
        payload=command.payload,  # type: ignore
        status=command.status,  # type: ignore
        created_at=command.created_at.isoformat(),  # type: ignore
    )


# 1b. Preview Command (Requires operator access; does not queue anything)
@router.post(
    "/{device_id}/commands/preview",
    response_model=CommandPreviewResponse,
)
@limiter.limit("120/minute")
async def preview_command_endpoint(
    device_id: str,
    command_request: CreateCommandRequest,
    request: Request,
    sync_db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> CommandPreviewResponse:
    """Return the OS command a queued command would execute, without queueing.

    Uses the same command/OS description mapping as the post-execution
    ``command_executed`` audit field so the Compose preview cannot drift from
    the command history. Missing permissions do not block the preview: the
    technician can see what would run while the request-access flow is active.
    """
    target = await _resolve_command_target(
        device_id,
        command_request,
        sync_db,
        current_user,
        require_permissions=False,
    )
    return CommandPreviewResponse(
        command_type=target.command_type,
        os_family=target.os_family,
        command_preview=preview_command(
            target.command_type,
            command_request.payload,
            os_family=target.os_family,
        ),
    )


# 2. Get Pending Commands (Device only)
@router.get("/pending", response_model=List[CommandResponse])
async def get_pending_commands(
    current_device: Device = Depends(get_current_device),
) -> List[CommandResponse]:
    """Get all pending commands for the authenticated device."""
    db = await get_database_service()
    commands = await db.get_pending_commands_for_device(
        current_device.id  # type: ignore
    )
    return [
        CommandResponse(
            command_id=cmd.command_id,  # type: ignore
            command_type=cmd.command_type,  # type: ignore
            payload=cmd.payload,  # type: ignore
            status=cmd.status,  # type: ignore
            created_at=cmd.created_at.isoformat(),  # type: ignore
        )
        for cmd in commands
    ]


# 3. Ack Command (Device only)
@router.post(
    "/{device_id}/commands/{command_id}/ack",
    response_model=CommandResponse,
)
async def ack_command(
    device_id: str,
    command_id: str,
    current_device: Device = Depends(get_current_device),
) -> CommandResponse:
    """Acknowledge receipt of a command, transitioning it from PENDING to SENT.

    Called by the agent after it fetches a pending command to confirm delivery.
    """
    if current_device.device_id != device_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Device ID mismatch",
        )

    db = await get_database_service()
    existing = await db.get_command(command_id)
    terminal_statuses = {
        CommandStatus.COMPLETED.value,
        CommandStatus.FAILED.value,
        CommandStatus.EXPIRED.value,
        CommandStatus.CANCELLED.value,
    }
    if (
        existing is not None
        and existing.device_id == current_device.id
        and str(existing.status) in terminal_statuses
    ):
        # A delayed ACK (for example after an offline retry) must not regress
        # a command that has already reached a terminal result.
        logger.info(
            "Ignoring ACK for terminal command %s (status=%s)",
            command_id,
            existing.status,
        )
        return CommandResponse(
            command_id=existing.command_id,  # type: ignore
            command_type=existing.command_type,  # type: ignore
            payload=existing.payload,  # type: ignore
            status=CommandStatus(cast(Any, existing.status)),  # type: ignore
            created_at=existing.created_at.isoformat(),  # type: ignore
        )

    updated = await db.update_command_status(
        command_id=command_id,
        status=CommandStatus.SENT,
        device_id=cast(int, current_device.id),
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Command not found")

    audit_logger = get_audit_logger()
    await audit_logger.log_event(
        AuditEventType.COMMAND_SENT,
        f"Device '{device_id}' acknowledged command '{command_id}'",
        device_id=current_device.id,  # type: ignore
        new_values={
            "command_id": command_id,
            "sent_at": updated.sent_at.isoformat() if updated.sent_at else None,  # type: ignore
        },
    )

    return CommandResponse(
        command_id=updated.command_id,  # type: ignore
        command_type=updated.command_type,  # type: ignore
        payload=updated.payload,  # type: ignore
        status=updated.status,  # type: ignore
        created_at=updated.created_at.isoformat(),  # type: ignore
    )


# 4. Cancel Command (Operator exit strategy)
@router.post(
    "/{device_id}/commands/{command_id}/cancel",
    response_model=CommandResponse,
)
async def cancel_command(
    device_id: str,
    command_id: str,
    sync_db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> CommandResponse:
    """Terminate a command that is still in flight (PENDING or SENT).

    Lets an operator force a hung command to a terminal ``cancelled`` state so
    it stops blocking the command-queue view and releases the push channel,
    without waiting for the device to report or for the 5-minute expiry sweep.
    Idempotent: commands already in a terminal state are returned unchanged.
    """
    db_user = cast(
        User, sync_db.query(User).filter(User.email == current_user["email"]).first()
    )
    db = await get_database_service()
    device = await db.get_device_by_device_id(device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    verify_device_belongs_to_user(
        db_user, device, sync_db, minimum_role="manager", unified_fleet_access=True
    )

    commands = await db.get_commands_for_device(cast(int, device.id))
    command = next((c for c in commands if c.command_id == command_id), None)
    if command is None:
        raise HTTPException(status_code=404, detail="Command not found")

    was_in_flight = command.status in (CommandStatus.PENDING, CommandStatus.SENT)
    if was_in_flight:
        updated = await db.update_command_status(
            command_id=command_id,
            status=CommandStatus.CANCELLED,
            result={
                "note": "Cancelled by operator",
                "cancelled_by": current_user.get("email"),
                "cancelled_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Command not found")
    else:
        updated = command

    raw_status: Any = updated.status
    if isinstance(raw_status, CommandStatus):
        raw_status = raw_status.value
    final_status = str(raw_status)

    audit_logger = get_audit_logger()
    await audit_logger.log_event(
        (
            AuditEventType.COMMAND_FAILED
            if final_status == CommandStatus.CANCELLED.value
            else AuditEventType.COMMAND_QUEUED
        ),
        (
            f"User '{current_user['email']}' cancelled command '{command_id}' "
            f"for device '{device_id}'"
            if final_status == CommandStatus.CANCELLED.value
            else f"Command '{command_id}' already terminal ({final_status}); "
            f"no change by '{current_user['email']}'"
        ),
        user_id=db_user.id,  # type: ignore
        device_id=device.id,  # type: ignore
        site_id=device.site_id,  # type: ignore
        new_values={"command_id": command_id, "status": final_status},
    )

    return CommandResponse(
        command_id=updated.command_id,  # type: ignore
        command_type=updated.command_type,  # type: ignore
        payload=updated.payload,  # type: ignore
        status=CommandStatus(final_status),  # type: ignore
        created_at=updated.created_at.isoformat(),  # type: ignore
    )


# 5. Update Command Status (Device only)
@router.put("/{command_id}/status", response_model=CommandResponse)
async def update_command_status(
    command_id: str,
    request: UpdateCommandStatusRequest,
    current_device: Device = Depends(get_current_device),
) -> CommandResponse:
    """Update the status of a command (e.g., COMPLETED, FAILED)."""
    db = await get_database_service()

    executed_at = None
    if request.executed_at is not None:
        # device_commands.executed_at is a TIMESTAMP WITH TIME ZONE column;
        # store the aware UTC value so it does not get shifted by the server
        # session timezone (which previously produced negative round-trip times).
        executed_at = request.executed_at.astimezone(timezone.utc)

    # Enrich the result with the executed command description (transparency).
    # The device agent may not include this (older agent versions), so the
    # backend derives it from the stored command type and payload.
    enriched_result = request.result
    if isinstance(enriched_result, dict):
        if "command_executed" not in enriched_result:
            try:
                from homepot.agent.utils.command_poller import (
                    _describe_executed_command,
                )

                cmd = await db.get_command(command_id)
                if cmd is not None:
                    enriched_result = dict(enriched_result)
                    device_family = os_family(
                        cast(Optional[str], current_device.os_details)
                    )
                    enriched_result["command_executed"] = _describe_executed_command(
                        str(cmd.command_type),
                        {"command_type": cmd.command_type, "payload": cmd.payload},
                        is_windows=(device_family == "windows"),
                        os_family=device_family,
                    )
            except Exception:  # noqa: BLE001
                pass

    updated_command = await db.update_command_status(
        command_id=command_id,
        status=request.status,
        result=enriched_result,
        device_id=cast(int, current_device.id),
        executed_at=executed_at,
    )

    if not updated_command:
        raise HTTPException(status_code=404, detail="Command not found")

    audit_logger = get_audit_logger()
    if request.status == CommandStatus.COMPLETED:
        event_type = AuditEventType.COMMAND_COMPLETED
    elif request.status == CommandStatus.FAILED:
        event_type = AuditEventType.COMMAND_FAILED
    else:
        event_type = None
    if event_type is not None:
        await audit_logger.log_event(
            event_type,
            f"Device '{current_device.device_id}' reported command '{command_id}' "
            f"as {request.status.value}",
            device_id=current_device.id,  # type: ignore
            new_values={
                "command_id": command_id,
                "status": request.status.value,
                "executed_at": (
                    updated_command.executed_at.isoformat()
                    if updated_command.executed_at  # type: ignore
                    else None
                ),
            },
        )

    return CommandResponse(
        command_id=updated_command.command_id,  # type: ignore
        command_type=updated_command.command_type,  # type: ignore
        payload=updated_command.payload,  # type: ignore
        status=updated_command.status,  # type: ignore
        created_at=updated_command.created_at.isoformat(),  # type: ignore
    )


def _command_history_entry(cmd: Any, *, compact_result: bool) -> CommandHistoryResponse:
    """Build a history row, optionally trimming the result to its summary."""
    return CommandHistoryResponse(
        command_id=cmd.command_id,
        command_type=cmd.command_type,
        payload=cmd.payload,
        status=cmd.status,
        result=_compact_result(cmd.result) if compact_result else cmd.result,
        created_at=cmd.created_at.isoformat(),
        sent_at=cmd.sent_at.isoformat() if cmd.sent_at else None,
        executed_at=cmd.executed_at.isoformat() if cmd.executed_at else None,
        issued_by=cmd.issued_by,
    )


# 5. Get Device Command History (User-facing)
@router.get(
    "/device/{device_id}/commands",
    response_model=List[CommandHistoryResponse],
)
async def get_device_command_history(
    device_id: str,
    limit: Optional[int] = None,
    offset: int = 0,
    sync_db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> List[CommandHistoryResponse]:
    """Get the latest commands for a device, newest first.

    Supports ``limit`` (default ``API__DEFAULT_PAGE_SIZE``, capped at
    ``API__MAX_PAGE_SIZE``; 50 and 200 out of the box) and ``offset`` pagination. Each row
    carries only a compact result summary so the polled list stays small; fetch
    ``GET .../commands/{command_id}`` for full stdout/stderr.

    Requires viewer-level access on the device's site.
    """
    db_user = cast(
        User, sync_db.query(User).filter(User.email == current_user["email"]).first()
    )
    db = await get_database_service()
    device = await db.get_device_by_device_id(device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    verify_device_belongs_to_user(
        db_user, device, sync_db, minimum_role="viewer", unified_fleet_access=True
    )

    capped_limit = resolve_page_limit(limit)
    safe_offset = max(0, int(offset))
    commands = await db.get_commands_for_device(
        cast(int, device.id), limit=capped_limit, offset=safe_offset
    )
    return [_command_history_entry(cmd, compact_result=True) for cmd in commands]


# 6. Get One Command With Its Full Result (User-facing)
@router.get(
    "/device/{device_id}/commands/{command_id}",
    response_model=CommandHistoryResponse,
)
async def get_device_command_detail(
    device_id: str,
    command_id: str,
    sync_db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> CommandHistoryResponse:
    """Get one command for a device, including the full execution result.

    The history list returns a compact result summary; the Dashboard calls this
    endpoint when a technician opens Command Details so long stdout/stderr is
    only transferred on demand.
    """
    db_user = cast(
        User, sync_db.query(User).filter(User.email == current_user["email"]).first()
    )
    db = await get_database_service()
    device = await db.get_device_by_device_id(device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    verify_device_belongs_to_user(
        db_user, device, sync_db, minimum_role="viewer", unified_fleet_access=True
    )

    command = await db.get_command(command_id)
    if command is None or command.device_id != device.id:
        raise HTTPException(status_code=404, detail="Command not found")

    return _command_history_entry(command, compact_result=False)


@router.get("/device/{device_id}/commands/{command_id}/stream")
async def stream_command_result(
    device_id: str,
    command_id: str,
    sync_db: SASession = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> StreamingResponse:
    """Stream a command's result over SSE once it reaches a terminal state.

    The Remote Access shell subscribes here so command output appears the
    moment the device reports it, instead of polling command history.
    Requires viewer-level access on the device's site.
    """
    db_user = cast(
        User, sync_db.query(User).filter(User.email == current_user["email"]).first()
    )
    db = await get_database_service()
    device = await db.get_device_by_device_id(device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    verify_device_belongs_to_user(
        db_user, device, sync_db, minimum_role="viewer", unified_fleet_access=True
    )

    terminal = {
        CommandStatus.COMPLETED.value,
        CommandStatus.FAILED.value,
        CommandStatus.EXPIRED.value,
        CommandStatus.CANCELLED.value,
    }
    if not try_acquire_sse_slot():
        raise HTTPException(
            status_code=503,
            detail="Too many active event streams; try again shortly.",
            headers={"Retry-After": "5"},
        )

    async def event_stream() -> AsyncGenerator[str, None]:
        # Guard against a command that never reaches a terminal state (e.g. a
        # dead agent): stop polling after ~5.5 minutes instead of forever.
        deadline = asyncio.get_event_loop().time() + 330
        while True:
            command = await db.get_command(command_id)
            if command is None:
                yield (
                    "event: error\n"
                    f"data: {json.dumps({'error': 'command not found'})}\n\n"
                )
                break
            if command.status in terminal:
                payload = {
                    "command_id": command.command_id,
                    "status": command.status,
                    "result": command.result,
                }
                yield f"event: result\ndata: {json.dumps(payload, default=str)}\n\n"
                break
            if asyncio.get_event_loop().time() >= deadline:
                yield (
                    "event: error\n"
                    f"data: {json.dumps({'error': 'timed out waiting for the device'})}\n\n"
                )
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(
        guarded_sse_stream(event_stream()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
