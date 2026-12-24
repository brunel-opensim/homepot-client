"""Agent-side enforcement of the command OS-support matrix."""

from typing import Any, Dict
from unittest.mock import patch

from homepot.agent.utils import command_poller
from homepot.agent.utils.command_poller import process_command

ALL_ALLOW: Dict[str, bool] = {
    "root_access": True,
    "manage_access": True,
    "command_execution": True,
    "process_monitoring": True,
    "filesystem_access": True,
    "network_monitoring": True,
}


def _host_os(monkeypatch: Any, *, system: str, android: bool = False) -> None:
    """Patch the host OS detection used by the command permission gate."""
    monkeypatch.setattr(command_poller, "is_android", lambda: android)
    monkeypatch.setattr(
        command_poller,
        "_is_windows_platform",
        lambda: system.lower() == "windows",
    )
    monkeypatch.setattr(command_poller.platform, "system", lambda: system)


def test_agent_rejects_windows_only_command_on_linux(monkeypatch: Any) -> None:
    """A Windows-only command fails before its handler on Linux."""
    _host_os(monkeypatch, system="Linux")
    with patch.object(command_poller, "_run_bootstrap_winget") as handler:
        result = process_command(
            {
                "command_id": "cmd-winget",
                "command_type": "bootstrap_winget",
                "payload": {"data": {}},
            },
            ALL_ALLOW,
        )

    handler.assert_not_called()
    assert result["status"] == "failed"
    assert result["result"]["error"] == (
        "Command 'bootstrap_winget' is not supported on Linux "
        "(supported OS: Windows)"
    )


def test_agent_rejects_desktop_only_command_on_android(monkeypatch: Any) -> None:
    """A desktop-only command fails before its handler on Android."""
    _host_os(monkeypatch, system="Android", android=True)
    with patch.object(command_poller, "_run_tail_system_log") as handler:
        result = process_command(
            {
                "command_id": "cmd-log",
                "command_type": "tail_system_log",
                "payload": {"data": {}},
            },
            ALL_ALLOW,
        )

    handler.assert_not_called()
    assert result["status"] == "failed"
    assert "not supported on Android" in result["result"]["error"]


def test_agent_accepts_macos_service_command(monkeypatch: Any) -> None:
    """The macOS service command reaches the launchd-backed handler."""
    _host_os(monkeypatch, system="Darwin")
    expected = {"message": "restarted"}
    with patch.object(
        command_poller,
        "_restart_service",
        return_value={"status": "completed", "result": expected},
    ) as handler:
        result = process_command(
            {
                "command_id": "cmd-service",
                "command_type": "restart_service",
                "payload": {"data": {"service_name": "com.apple.syslogd"}},
            },
            ALL_ALLOW,
        )

    handler.assert_called_once()
    assert result["status"] == "completed"
    assert result["result"]["message"] == "restarted"


def test_agent_accepts_supported_linux_command(monkeypatch: Any) -> None:
    """Supported OS/command pairs still reach their handler."""
    _host_os(monkeypatch, system="Linux")
    expected = {"count": 0, "events": []}
    with patch.object(
        command_poller,
        "_run_tail_system_log",
        return_value={"status": "completed", "result": expected},
    ) as handler:
        result = process_command(
            {
                "command_id": "cmd-log",
                "command_type": "tail_system_log",
                "payload": {"data": {}},
            },
            ALL_ALLOW,
        )

    handler.assert_called_once()
    assert result["status"] == "completed"
    assert result["result"]["count"] == 0


def test_host_os_detection_uses_platform_when_override_is_patched(
    monkeypatch: Any,
) -> None:
    """Windows host detection still works when only the helper is patched."""
    _host_os(monkeypatch, system="Windows")
    monkeypatch.setattr(command_poller, "_is_windows_platform", lambda: False)
    assert command_poller._current_os_family() == "windows"


def test_agent_rejects_unknown_host_os(monkeypatch: Any) -> None:
    """Unknown host OS detection fails closed instead of running a handler."""
    _host_os(monkeypatch, system="Plan9")
    result = process_command(
        {
            "command_id": "cmd-ping",
            "command_type": "ping",
            "payload": {},
        },
        ALL_ALLOW,
    )

    assert result["status"] == "failed"
    assert "operating system is unknown" in result["result"]["error"]
