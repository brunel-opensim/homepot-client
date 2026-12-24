"""Tests for durable command delivery, at-most-once execution, and reboot semantics."""

import asyncio
from pathlib import Path
import time
from typing import Any, Callable, Dict, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homepot.agent import real_device_agent as rda
from homepot.agent.utils.command_journal import CommandJournal
from homepot.agent.utils.retry_queue import RetryQueue

CONFIG: Dict[str, Any] = {
    "device_id": "DEVICE-DURABILITY-1",
    "api_key": "test-api-key",
    "backend_url": "http://testserver",
    "command_poll_interval_seconds": 60,
}


def _command(command_id: str = "cmd-1", command_type: str = "ping") -> Dict[str, Any]:
    """Return a minimal pending command payload."""
    return {
        "command_id": command_id,
        "command_type": command_type,
        "payload": {},
    }


async def _run_loop_until(
    loop_coro: Any,
    predicate: Callable[[], bool],
    *,
    timeout: float = 2.0,
) -> None:
    """Run a poll loop until ``predicate`` is true, then cancel it cleanly."""
    task = asyncio.create_task(loop_coro)
    deadline = time.monotonic() + timeout
    try:
        while not predicate():
            if time.monotonic() > deadline:
                raise AssertionError("Timed out waiting for command loop state")
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def _loop(
    journal: CommandJournal,
    retry_queue: RetryQueue,
    **kwargs: Any,
) -> Any:
    """Build a pending_commands_loop coroutine with test defaults."""
    return rda.pending_commands_loop(
        object(),  # client is patched out by the caller
        CONFIG,
        retry_queue,
        None,
        asyncio.Event(),
        asyncio.Event(),
        command_journal=journal,
        **kwargs,
    )


def _common_patches() -> Any:
    """Return an ExitStack-like context manager for common loop patches."""
    from contextlib import ExitStack

    stack = ExitStack()
    stack.enter_context(
        patch.object(
            rda,
            "fetch_device_permissions",
            new=AsyncMock(
                return_value={
                    "root_access": True,
                    "manage_access": True,
                    "command_execution": True,
                    "process_monitoring": True,
                    "filesystem_access": True,
                    "network_monitoring": True,
                }
            ),
        )
    )
    stack.enter_context(
        patch(
            "homepot.agent.utils.event_reporter.emit_log_event",
            new=AsyncMock(return_value=True),
        )
    )
    stack.enter_context(
        patch(
            "homepot.agent.utils.event_reporter.emit_audit_event",
            new=AsyncMock(return_value=True),
        )
    )
    return stack


def test_ack_failure_does_not_skip_execution_or_strand_sent(
    tmp_path: Path,
) -> None:
    """A failed ACK still executes, journals the result, and reports terminal status."""
    journal = CommandJournal(tmp_path / "journal.json")
    retry_queue = RetryQueue(tmp_path / "retry.json")
    process = MagicMock(
        side_effect=lambda cmd, perms: {
            "command_id": cmd["command_id"],
            "status": "completed",
            "result": {"message": "pong"},
        }
    )
    ack = AsyncMock(return_value=False)
    status = AsyncMock(return_value=True)
    get_json = AsyncMock(return_value=[_command()])

    async def run() -> None:
        with _common_patches() as stack:
            stack.enter_context(patch.object(rda, "process_command", new=process))
            stack.enter_context(patch.object(rda, "ack_command_backend", new=ack))
            stack.enter_context(patch.object(rda, "update_command_status", new=status))
            stack.enter_context(patch.object(rda, "get_json", new=get_json))
            await _run_loop_until(
                _loop(journal, retry_queue),
                lambda: journal.get("cmd-1") is not None
                and (journal.get("cmd-1") or {}).get("reported") is True,
            )

    asyncio.run(run())

    assert process.call_count == 1
    assert ack.await_count == 1
    assert status.await_count == 1
    entry = journal.get("cmd-1")
    assert entry is not None
    assert entry["status"] == "completed"
    assert entry["result"] == {"message": "pong"}
    assert entry["reported"] is True
    # No separate ACK retry should be queued after the terminal report.
    assert retry_queue.load() == []


def test_re_poll_skips_already_journaled_command(tmp_path: Path) -> None:
    """Re-polling an already executed command never executes it a second time."""
    journal = CommandJournal(tmp_path / "journal.json")
    retry_queue = RetryQueue(tmp_path / "retry.json")
    process = MagicMock(
        side_effect=lambda cmd, perms: {
            "command_id": cmd["command_id"],
            "status": "completed",
            "result": {"message": "pong"},
        }
    )
    status = AsyncMock(return_value=True)

    async def run() -> None:
        for _run in range(2):
            get_json = AsyncMock(return_value=[_command()])
            with _common_patches() as stack:
                stack.enter_context(patch.object(rda, "process_command", new=process))
                stack.enter_context(
                    patch.object(
                        rda, "ack_command_backend", new=AsyncMock(return_value=True)
                    )
                )
                stack.enter_context(
                    patch.object(rda, "update_command_status", new=status)
                )
                stack.enter_context(patch.object(rda, "get_json", new=get_json))
                await _run_loop_until(
                    _loop(journal, retry_queue),
                    lambda: get_json.await_count >= 1
                    and (journal.get("cmd-1") or {}).get("reported") is True,
                )
                await asyncio.sleep(0.02)

    asyncio.run(run())

    assert process.call_count == 1
    # The second poll skipped execution and did not re-report a reported entry.
    assert status.await_count == 1


def test_result_post_failure_flushes_from_journal_after_restart(
    tmp_path: Path,
) -> None:
    """A result lost from the network is reported by the next process from disk."""
    journal_path = tmp_path / "journal.json"
    journal = CommandJournal(journal_path)
    retry_queue = RetryQueue(tmp_path / "retry.json")
    process = MagicMock(
        side_effect=lambda cmd, perms: {
            "command_id": cmd["command_id"],
            "status": "completed",
            "result": {"message": "pong"},
        }
    )
    status = AsyncMock(return_value=False)

    async def first_process() -> None:
        get_json = AsyncMock(return_value=[_command()])
        with _common_patches() as stack:
            stack.enter_context(patch.object(rda, "process_command", new=process))
            stack.enter_context(
                patch.object(
                    rda, "ack_command_backend", new=AsyncMock(return_value=True)
                )
            )
            stack.enter_context(patch.object(rda, "update_command_status", new=status))
            stack.enter_context(patch.object(rda, "get_json", new=get_json))
            await _run_loop_until(
                _loop(journal, retry_queue),
                lambda: get_json.await_count >= 1
                and journal.get("cmd-1") is not None
                and status.await_count >= 1,
            )

    asyncio.run(first_process())
    assert (journal.get("cmd-1") or {}).get("reported") is False
    queued = retry_queue.load()
    assert len(queued) == 1
    assert queued[0]["url"].endswith("/api/v1/devices/cmd-1/status")

    # Simulate a new process reading the same journal: no command poll needed
    # for the startup flush to deliver the persisted result.
    journal2 = CommandJournal(journal_path)
    status_after = AsyncMock(return_value=True)

    async def second_process() -> None:
        get_json = AsyncMock(return_value=[])
        with _common_patches() as stack:
            stack.enter_context(
                patch.object(rda, "update_command_status", new=status_after)
            )
            stack.enter_context(patch.object(rda, "get_json", new=get_json))
            stack.enter_context(
                patch.object(
                    rda, "ack_command_backend", new=AsyncMock(return_value=True)
                )
            )
            await _run_loop_until(
                _loop(journal2, retry_queue),
                lambda: (journal2.get("cmd-1") or {}).get("reported") is True,
            )

    asyncio.run(second_process())

    assert process.call_count == 1
    assert (journal2.get("cmd-1") or {}).get("reported") is True
    assert status_after.await_args.args[2] == "cmd-1"
    assert status_after.await_args.args[3] == "completed"


@pytest.mark.parametrize("command_type", ["restart", "shutdown"])
def test_reboot_restart_result_is_journaled_before_status_report(
    tmp_path: Path, command_type: str
) -> None:
    """Fire-and-forget reboot actions persist before network I/O and recover."""
    journal = CommandJournal(tmp_path / "journal.json")
    retry_queue = RetryQueue(tmp_path / "retry.json")
    process = MagicMock(
        side_effect=lambda cmd, perms: {
            "command_id": cmd["command_id"],
            "status": "completed",
            "result": {"message": f"{command_type} initiated"},
        }
    )
    journal_at_status_call: Dict[str, Optional[Dict[str, Any]]] = {}

    async def status_side_effect(
        client: Any, config: Dict[str, Any], cid: str, status: str, result: Any
    ) -> bool:
        journal_at_status_call["entry"] = journal.get(cid)
        return False

    async def run() -> None:
        get_json = AsyncMock(return_value=[_command("cmd-reboot", command_type)])
        with _common_patches() as stack:
            stack.enter_context(patch.object(rda, "process_command", new=process))
            stack.enter_context(
                patch.object(
                    rda, "ack_command_backend", new=AsyncMock(return_value=True)
                )
            )
            stack.enter_context(
                patch.object(
                    rda,
                    "update_command_status",
                    new=AsyncMock(side_effect=status_side_effect),
                )
            )
            stack.enter_context(patch.object(rda, "get_json", new=get_json))
            await _run_loop_until(
                _loop(journal, retry_queue),
                lambda: get_json.await_count >= 1
                and journal.get("cmd-reboot") is not None
                and len(retry_queue.load()) >= 1,
            )

    asyncio.run(run())

    recorded = journal_at_status_call["entry"]
    assert recorded is not None
    assert recorded["status"] == "completed"
    assert recorded["result"]["message"] == f"{command_type} initiated"
    assert (journal.get("cmd-reboot") or {}).get("reported") is False
    assert process.call_count == 1

    # Simulate the agent restarting after the reboot: the persisted result is
    # flushed without re-executing the reboot action.
    journal_after = CommandJournal(tmp_path / "journal.json")
    status_after = AsyncMock(return_value=True)

    async def after_reboot() -> None:
        get_json = AsyncMock(return_value=[])
        with _common_patches() as stack:
            stack.enter_context(
                patch.object(rda, "update_command_status", new=status_after)
            )
            stack.enter_context(patch.object(rda, "get_json", new=get_json))
            stack.enter_context(
                patch.object(
                    rda, "ack_command_backend", new=AsyncMock(return_value=True)
                )
            )
            await _run_loop_until(
                _loop(journal_after, retry_queue),
                lambda: (journal_after.get("cmd-reboot") or {}).get("reported") is True,
            )

    asyncio.run(after_reboot())
    assert process.call_count == 1
    assert status_after.await_args.args[2] == "cmd-reboot"
    assert status_after.await_args.args[3] == "completed"


def test_shell_command_revalidates_permissions_before_execution(
    tmp_path: Path,
) -> None:
    """Shell commands fetch fresh permissions again immediately before running."""
    journal = CommandJournal(tmp_path / "journal.json")
    retry_queue = RetryQueue(tmp_path / "retry.json")
    process = MagicMock(
        side_effect=lambda cmd, perms: {
            "command_id": cmd["command_id"],
            "status": "completed",
            "result": {"stdout": "ok"},
        }
    )
    fetch_mock = AsyncMock(
        return_value={
            "root_access": True,
            "manage_access": True,
            "command_execution": True,
            "process_monitoring": True,
            "filesystem_access": True,
            "network_monitoring": True,
        }
    )
    get_json = AsyncMock(
        return_value=[_command("cmd-shell", "run_command_unprivileged")]
    )

    async def run() -> None:
        with _common_patches() as stack:
            stack.enter_context(
                patch.object(rda, "fetch_device_permissions", new=fetch_mock)
            )
            stack.enter_context(patch.object(rda, "process_command", new=process))
            stack.enter_context(
                patch.object(
                    rda, "ack_command_backend", new=AsyncMock(return_value=True)
                )
            )
            stack.enter_context(
                patch.object(
                    rda, "update_command_status", new=AsyncMock(return_value=True)
                )
            )
            stack.enter_context(patch.object(rda, "get_json", new=get_json))
            await _run_loop_until(
                _loop(journal, retry_queue),
                lambda: (journal.get("cmd-shell") or {}).get("reported") is True,
            )

    asyncio.run(run())

    assert process.call_count == 1
    assert fetch_mock.await_count >= 2
    assert (journal.get("cmd-shell") or {}).get("status") == "completed"


def test_shell_command_fails_closed_when_revalidation_unavailable(
    tmp_path: Path,
) -> None:
    """A shell command is not run if fresh permissions cannot be confirmed."""
    journal = CommandJournal(tmp_path / "journal.json")
    retry_queue = RetryQueue(tmp_path / "retry.json")
    process = MagicMock()
    calls = {"count": 0}

    async def fetch_permissions(*args: Any, **kwargs: Any) -> Optional[Dict[str, bool]]:
        calls["count"] += 1
        if calls["count"] == 1:
            return {
                "root_access": True,
                "manage_access": True,
                "command_execution": True,
                "process_monitoring": True,
                "filesystem_access": True,
                "network_monitoring": True,
            }
        return None

    get_json = AsyncMock(
        return_value=[_command("cmd-shell", "run_command_unprivileged")]
    )

    async def run() -> None:
        with _common_patches() as stack:
            stack.enter_context(
                patch.object(
                    rda,
                    "fetch_device_permissions",
                    new=AsyncMock(side_effect=fetch_permissions),
                )
            )
            stack.enter_context(patch.object(rda, "process_command", new=process))
            stack.enter_context(
                patch.object(
                    rda, "ack_command_backend", new=AsyncMock(return_value=True)
                )
            )
            stack.enter_context(
                patch.object(
                    rda, "update_command_status", new=AsyncMock(return_value=True)
                )
            )
            stack.enter_context(patch.object(rda, "get_json", new=get_json))
            await _run_loop_until(
                _loop(journal, retry_queue),
                lambda: (journal.get("cmd-shell") or {}).get("reported") is True,
            )

    asyncio.run(run())

    process.assert_not_called()
    entry = journal.get("cmd-shell")
    assert entry is not None
    assert entry["status"] == "failed"
    assert "Permission revalidation failed" in entry["result"]["error"]
    assert "could not be confirmed" in entry["result"]["error"]


def test_shell_command_rejects_revoked_manage_on_revalidation(
    tmp_path: Path,
) -> None:
    """A Manage revocation between poll and execution blocks the shell command."""
    journal = CommandJournal(tmp_path / "journal.json")
    retry_queue = RetryQueue(tmp_path / "retry.json")
    process = MagicMock()
    calls = {"count": 0}

    async def fetch_permissions(*args: Any, **kwargs: Any) -> Dict[str, bool]:
        calls["count"] += 1
        base = {
            "root_access": True,
            "manage_access": True,
            "command_execution": True,
            "process_monitoring": True,
            "filesystem_access": True,
            "network_monitoring": True,
        }
        if calls["count"] >= 2:
            base["root_access"] = False
        return base

    get_json = AsyncMock(
        return_value=[_command("cmd-shell", "run_command_unprivileged")]
    )

    async def run() -> None:
        with _common_patches() as stack:
            stack.enter_context(
                patch.object(
                    rda,
                    "fetch_device_permissions",
                    new=AsyncMock(side_effect=fetch_permissions),
                )
            )
            stack.enter_context(patch.object(rda, "process_command", new=process))
            stack.enter_context(
                patch.object(
                    rda, "ack_command_backend", new=AsyncMock(return_value=True)
                )
            )
            stack.enter_context(
                patch.object(
                    rda, "update_command_status", new=AsyncMock(return_value=True)
                )
            )
            stack.enter_context(patch.object(rda, "get_json", new=get_json))
            await _run_loop_until(
                _loop(journal, retry_queue),
                lambda: (journal.get("cmd-shell") or {}).get("reported") is True,
            )

    asyncio.run(run())

    process.assert_not_called()
    entry = journal.get("cmd-shell")
    assert entry is not None
    assert entry["status"] == "failed"
    assert "Permission revalidation rejected" in entry["result"]["error"]
    assert "root_access" in entry["result"]["error"]


def test_pre_recorded_command_is_delivered_without_execution(tmp_path: Path) -> None:
    """A crash-left journal entry is reported on re-poll without re-execution."""
    journal = CommandJournal(tmp_path / "journal.json")
    retry_queue = RetryQueue(tmp_path / "retry.json")
    journal.record(
        "cmd-old",
        "ping",
        "completed",
        {"message": "pong"},
        acked=True,
    )
    process = MagicMock()
    status = AsyncMock(return_value=True)
    get_json = AsyncMock(return_value=[_command("cmd-old")])

    async def run() -> None:
        with _common_patches() as stack:
            stack.enter_context(patch.object(rda, "process_command", new=process))
            stack.enter_context(patch.object(rda, "update_command_status", new=status))
            stack.enter_context(patch.object(rda, "get_json", new=get_json))
            await _run_loop_until(
                _loop(journal, retry_queue),
                lambda: (journal.get("cmd-old") or {}).get("reported") is True,
            )

    asyncio.run(run())

    assert process.call_count == 0
    assert status.await_count == 1
    assert status.await_args.args[2:] == ("cmd-old", "completed", {"message": "pong"})


def test_journal_bounds_entries_and_quarantines_corrupt_file(tmp_path: Path) -> None:
    """The journal stays bounded by count and moves malformed files aside."""
    path = tmp_path / "journal.json"
    journal = CommandJournal(path, max_entries=2, ttl_seconds=3600)
    for index in range(3):
        journal.record(f"cmd-{index}", "ping", "completed", {"n": index})
    entries = journal.entries()
    assert len(entries) == 2
    assert {entry["command_id"] for entry in entries} == {"cmd-1", "cmd-2"}
    # No temp files are left behind by the atomic write.
    assert not list(tmp_path.glob("*.tmp"))

    path.write_text("{not valid json", encoding="utf-8")
    corrupt = CommandJournal(path)
    assert corrupt.get("cmd-1") is None
    assert list(tmp_path.glob("journal.json.corrupt-*"))
