"""Tests for command polling and push wake-up utilities."""

import base64
from datetime import datetime
import hashlib
import json
import os
import sys
from unittest.mock import patch

import psutil
import pytest

from homepot.agent.utils import command_poller as cp
from homepot.agent.utils.command_poller import (
    APP_EXECUTED_COMMAND_TYPES,
    COMMAND_TYPES,
    _download_firmware,
    _parse_firmware_checksum,
    _parse_lsof_connection,
    _parse_macos_airport_json,
    _parse_macos_default_interface,
    _parse_macos_hardware_ports,
    _parse_macos_powermetrics_cpu,
    _run_bootstrap_winget,
    _sensor_cache,
    _signal_percent_to_dbm,
    _ttl_cache,
    build_status_report,
    build_status_update_payload,
    get_active_connections,
    get_battery_health,
    get_cpu_max_speed_mhz,
    get_cpu_speed,
    get_network_connection_info,
    get_wifi_signal_info,
    parse_pending_commands,
    process_command,
    required_permissions_for_command,
    should_route_command_to_ipc,
)
from homepot.agent.utils.push_listener import PushWakeupListener


class TestParsePendingCommands:
    """Tests for ``parse_pending_commands``."""

    def test_none_returns_empty_list(self):
        """None input returns an empty list."""
        assert parse_pending_commands(None) == []

    def test_empty_list_returns_empty_list(self):
        """Empty list input returns an empty list."""
        assert parse_pending_commands([]) == []

    def test_list_of_dicts_returns_same(self):
        """A list of command dicts is returned as-is."""
        cmds = [{"command_id": "1"}, {"command_id": "2"}]
        result = parse_pending_commands(cmds)
        assert len(result) == 2
        assert result[0]["command_id"] == "1"

    def test_filters_non_dict_items(self):
        """Non-dict items in a list are filtered out."""
        cmds = [{"command_id": "1"}, "not-a-dict", {"command_id": "2"}]
        result = parse_pending_commands(cmds)
        assert len(result) == 2

    def test_dict_with_commands_key(self):
        """A dict with a 'commands' key is unwrapped."""
        data = {"commands": [{"command_id": "1"}, {"command_id": "2"}]}
        result = parse_pending_commands(data)
        assert len(result) == 2

    def test_dict_without_commands_key(self):
        """A plain dict without a 'commands' key returns empty list."""
        assert parse_pending_commands({"status": "ok"}) == []

    def test_dict_with_non_list_commands_value(self):
        """A dict with a non-list 'commands' value returns empty list."""
        assert parse_pending_commands({"commands": "invalid"}) == []

    def test_empty_dict_returns_empty_list(self):
        """An empty dict returns empty list."""
        assert parse_pending_commands({}) == []


ALLOW_ALL: dict[str, bool] = {
    "root_access": True,
    "command_execution": True,
    "process_monitoring": True,
    "filesystem_access": True,
    "network_monitoring": True,
}

DENY_ALL: dict[str, bool] = {
    "root_access": False,
    "command_execution": False,
    "process_monitoring": False,
    "filesystem_access": False,
    "network_monitoring": False,
}


# The command-builders below assert POSIX sudo command construction. On Windows
# the agent (correctly) builds platform-native commands instead (no sudo;
# ``shutdown /r /t 0``; ``powershell -Command -``), so these assertions are
# POSIX-only and are skipped on Windows.
skip_if_windows = pytest.mark.skipif(
    os.name == "nt" or sys.platform == "win32",
    reason="asserts POSIX sudo command construction",
)


@pytest.fixture
def fake_elevation(tmp_path, monkeypatch):
    """Install a fake ``homepot-ctl`` + sudoers drop-in under a temp root.

    Redirects ``HOMEPOT_ELEVATION_ROOT`` / ``HOMEPOT_CTL_PATH`` so the agent's
    elevation layer believes a scoped helper is provisioned without touching
    ``/etc``. The helper itself is inert (``exit 0``); assertions focus on the
    argv the agent builds.
    """
    root = tmp_path / "elevation"
    root.mkdir()
    ctl = root / "homepot-ctl"
    ctl.write_text("#!/bin/sh\nexit 0\n")
    ctl.chmod(0o755)
    dropin_dir = root / "sudoers.d"
    dropin_dir.mkdir()
    (dropin_dir / "homepot").write_text("user ALL=(ALL) NOPASSWD: /tmp/homepot-ctl\n")
    monkeypatch.setenv("HOMEPOT_ELEVATION_ROOT", str(root))
    monkeypatch.setenv("HOMEPOT_CTL_PATH", str(ctl))
    return {"root": root, "ctl": ctl, "dropin": dropin_dir / "homepot"}


def test_restart_service_builds_os_command(monkeypatch):
    """_restart_service builds PowerShell/launchctl/systemctl per OS."""
    from homepot.agent.utils.command_poller import _restart_service

    calls = []

    def fake_execute(command, script):
        calls.append(command)
        return {"status": "completed", "result": {}}

    monkeypatch.setattr(
        "homepot.agent.utils.command_poller._execute_local", fake_execute
    )
    monkeypatch.setattr(
        "homepot.agent.utils.command_poller._is_windows_platform", lambda: True
    )
    _restart_service({"service_name": "Spooler"})
    assert calls[-1]["payload"]["data"]["command"] == "Restart-Service -Name 'Spooler'"

    monkeypatch.setattr(
        "homepot.agent.utils.command_poller._is_windows_platform", lambda: False
    )
    monkeypatch.setattr(
        "homepot.agent.utils.command_poller.platform.system", lambda: "Linux"
    )
    _restart_service({"service_name": "spooler"})
    assert calls[-1]["payload"]["data"]["command"] == "systemctl restart 'spooler'"

    monkeypatch.setattr(
        "homepot.agent.utils.command_poller.platform.system", lambda: "Darwin"
    )
    _restart_service({"service_name": "com.apple.syslogd"})
    assert (
        calls[-1]["payload"]["data"]["command"]
        == "launchctl kickstart -k 'system/com.apple.syslogd'"
    )

    # Missing service_name fails cleanly without touching _execute_local.
    calls.clear()
    result = _restart_service({})
    assert result["status"] == "failed"
    assert calls == []


def test_set_service_state_builds_os_command(monkeypatch):
    """_set_service_state maps actions to PowerShell/launchctl/systemctl per OS."""
    from homepot.agent.utils.command_poller import _set_service_state

    calls = []

    def fake_execute(command, script):
        calls.append(command)
        return {"status": "completed", "result": {}}

    monkeypatch.setattr(
        "homepot.agent.utils.command_poller._execute_local", fake_execute
    )
    monkeypatch.setattr(
        "homepot.agent.utils.command_poller._is_windows_platform", lambda: True
    )
    _set_service_state({"service_name": "Spooler", "action": "start"})
    assert calls[-1]["payload"]["data"]["command"] == "Start-Service -Name 'Spooler'"
    _set_service_state({"service_name": "Spooler", "action": "stop"})
    assert calls[-1]["payload"]["data"]["command"] == "Stop-Service -Name 'Spooler'"
    _set_service_state({"service_name": "Spooler", "action": "enable"})
    assert (
        calls[-1]["payload"]["data"]["command"]
        == "Set-Service -Name 'Spooler' -StartupType Automatic"
    )
    _set_service_state({"service_name": "Spooler", "action": "disable"})
    assert (
        calls[-1]["payload"]["data"]["command"]
        == "Set-Service -Name 'Spooler' -StartupType Disabled"
    )

    monkeypatch.setattr(
        "homepot.agent.utils.command_poller._is_windows_platform", lambda: False
    )
    monkeypatch.setattr(
        "homepot.agent.utils.command_poller.platform.system", lambda: "Linux"
    )
    _set_service_state({"service_name": "spooler", "action": "start"})
    assert calls[-1]["payload"]["data"]["command"] == "systemctl start 'spooler'"
    _set_service_state({"service_name": "spooler", "action": "disable"})
    assert calls[-1]["payload"]["data"]["command"] == "systemctl disable 'spooler'"

    monkeypatch.setattr(
        "homepot.agent.utils.command_poller.platform.system", lambda: "Darwin"
    )
    _set_service_state({"service_name": "com.apple.syslogd", "action": "start"})
    assert (
        calls[-1]["payload"]["data"]["command"]
        == "launchctl kickstart 'system/com.apple.syslogd'"
    )
    _set_service_state({"service_name": "com.apple.syslogd", "action": "stop"})
    assert (
        calls[-1]["payload"]["data"]["command"]
        == "launchctl kill SIGTERM 'system/com.apple.syslogd'"
    )
    _set_service_state({"service_name": "com.apple.syslogd", "action": "enable"})
    assert (
        calls[-1]["payload"]["data"]["command"]
        == "launchctl enable 'system/com.apple.syslogd'"
    )
    _set_service_state({"service_name": "com.apple.syslogd", "action": "disable"})
    assert (
        calls[-1]["payload"]["data"]["command"]
        == "launchctl disable 'system/com.apple.syslogd'"
    )

    # Missing service_name / invalid action fail cleanly without executing.
    calls.clear()
    assert _set_service_state({})["status"] == "failed"
    assert (
        _set_service_state({"service_name": "Spooler", "action": "explode"})["status"]
        == "failed"
    )
    assert calls == []


def test_set_service_state_in_command_types_and_permission():
    """set_service_state is registered and gated on root_access."""
    assert "set_service_state" in COMMAND_TYPES
    assert required_permissions_for_command("set_service_state") == ["root_access"]


def test_describe_executed_command_matches_actual_os_command():
    """The stored audit description mirrors the command that actually runs."""
    from homepot.agent.utils.command_poller import _describe_executed_command

    restart = {
        "command_type": "restart_service",
        "payload": {"data": {"service_name": "Spooler"}},
    }
    assert (
        _describe_executed_command("restart_service", restart, is_windows=True)
        == "Restart-Service -Name 'Spooler'"
    )
    assert (
        _describe_executed_command("restart_service", restart, is_windows=False)
        == "systemctl restart 'Spooler'"
    )
    assert (
        _describe_executed_command(
            "restart_service", restart, is_windows=False, os_family="macos"
        )
        == "launchctl kickstart -k 'system/Spooler'"
    )

    set_state = {
        "command_type": "set_service_state",
        "payload": {"data": {"service_name": "Spooler", "action": "stop"}},
    }
    assert (
        _describe_executed_command("set_service_state", set_state, is_windows=True)
        == "Stop-Service -Name 'Spooler'"
    )
    assert (
        _describe_executed_command("set_service_state", set_state, is_windows=False)
        == "systemctl stop 'Spooler'"
    )
    assert (
        _describe_executed_command(
            "set_service_state", set_state, is_windows=False, os_family="macos"
        )
        == "launchctl kill SIGTERM 'system/Spooler'"
    )

    notify = {
        "command_type": "notify_user",
        "payload": {"data": {"message": "hello", "title": "Test"}},
    }
    assert (
        _describe_executed_command("notify_user", notify, is_windows=True)
        == "show notification 'hello'"
    )
    assert (
        _describe_executed_command("notify_user", notify, is_windows=False)
        == "show notification 'hello'"
    )

    install = {
        "command_type": "install_program",
        "payload": {"data": {"package": "Notepad++.Notepad++"}},
    }
    assert _describe_executed_command("install_program", install) == (
        "winget install -e --id 'Notepad++.Notepad++' "
        "--silent --accept-package-agreements --accept-source-agreements "
        "--scope machine"
    )


def test_describe_executed_command_covers_remaining_commands():
    """The audit string describes the real OS action for every command."""
    from homepot.agent.utils.command_poller import _describe_executed_command

    def d(command_type, data, is_windows=None):
        return _describe_executed_command(
            command_type, {"payload": {"data": data}}, is_windows=is_windows
        )

    # Power control
    assert d("restart", {}, is_windows=True) == "shutdown /r /t 0"
    assert d("restart", {}, is_windows=False) == "shutdown -r now"
    assert d("shutdown", {}, is_windows=True) == "shutdown /s /t 0"
    assert d("shutdown", {}, is_windows=False) == "shutdown -h now"

    # Unprivileged command
    assert d("run_command_unprivileged", {"command": "ipconfig"}) == "ipconfig"

    # Programs
    assert (
        d("start_program", {"path": "notepad.exe", "args": ["/A"]}) == "notepad.exe /A"
    )
    assert (
        d("stop_program", {"name": "notepad.exe"}) == "terminate process 'notepad.exe'"
    )
    assert (
        d("stop_program", {"name": "notepad.exe", "force": True})
        == "kill process 'notepad.exe'"
    )

    # Config (two-layer model: describe intent + mechanism)
    assert d("update_config", {"volume": 50, "brightness": 75}, is_windows=True) == (
        "update_config: set volume to 50% (Core Audio); "
        "set brightness to 75% (Monitor Configuration API)"
    )
    assert (
        d("update_config", {"url": "x", "version": "2.4.0"}, is_windows=False)
        == "update_config: download+verify firmware 2.4.0"
    )

    # List installed programs
    assert d("list_installed_programs", {}, is_windows=True) == (
        "Get-ItemProperty (Add/Remove Programs registry keys)"
    )

    # Read-only / ack commands get a friendly description
    assert d("health_check", {"tests": ["network", "memory"]}) == (
        "health check (network, memory)"
    )
    assert d("list_processes", {}) == "list running processes"
    assert d("restart_agent", {}) == "restart the agent process"
    assert d("status_request", {}) == "collect a device status snapshot"

    # Read-only diagnostics added after the original soak-test set
    assert d("list_drives", {}) == "list mounted drives and free space"
    assert d("list_sessions", {}) == "list users logged into the device"
    assert d("get_system_info", {}) == "collect a hardware/OS inventory snapshot"
    assert d("tail_system_log", {}) == "read recent OS error/warning events"
    assert d("network_test", {}) == "test network connectivity to a host"


def test_preview_command_uses_target_os_family_without_executing():
    """Pre-execution preview reuses the audit mapping for the device's OS."""
    from homepot.agent.utils.command_poller import preview_command

    assert (
        preview_command("lock_screen", {"data": {}}, os_family="windows")
        == "rundll32.exe user32.dll,LockWorkStation"
    )
    assert (
        preview_command("lock_screen", {"data": {}}, os_family="macos")
        == "pmset displaysleepnow"
    )
    assert (
        preview_command("lock_screen", {"data": {}}, os_family="linux")
        == "loginctl lock-session"
    )
    assert (
        preview_command("lock_screen", {"data": {}}, os_family="android")
        == "DevicePolicyManager.lockNow() (Android device admin)"
    )

    with patch("homepot.agent.utils.command_poller.subprocess.run") as run:
        assert (
            preview_command("restart", {"data": {}}, os_family="windows")
            == "shutdown /r /t 0"
        )
        assert (
            preview_command("restart", {"data": {}}, os_family="android")
            == "DevicePolicyManager.reboot() (Android device owner)"
        )
        assert (
            preview_command(
                "restart_service",
                {"data": {"service_name": "Spooler"}},
                os_family="macos",
            )
            == "launchctl kickstart -k 'system/Spooler'"
        )
        assert (
            preview_command(
                "update_config",
                {"data": {"volume": 50, "brightness": 75}},
                os_family="android",
            )
            == "update_config: set volume to 50% (AudioManager.setStreamVolume); "
            "set brightness to 75% "
            "(DevicePolicyManager.setSystemSetting / Settings.System)"
        )
        assert preview_command("restart", {}, os_family="ios") is None
        assert preview_command("restart", {}, os_family=None) is None
    run.assert_not_called()


def test_list_drives_returns_volume_usage():
    """list_drives enumerates mounted volumes with free space."""
    from homepot.agent.utils.command_poller import _run_list_drives

    class _Part:
        def __init__(self, device, mountpoint, fstype):
            self.device = device
            self.mountpoint = mountpoint
            self.fstype = fstype

    class _Usage:
        def __init__(self, total, used, free, percent):
            self.total = total
            self.used = used
            self.free = free
            self.percent = percent

    with (
        patch(
            "homepot.agent.utils.command_poller.psutil.disk_partitions",
            return_value=[
                _Part("/dev/sda1", "/", "ext4"),
                _Part("/dev/sda2", "/mnt/data", "ext4"),
            ],
        ),
        patch(
            "homepot.agent.utils.command_poller.psutil.disk_usage",
            side_effect=[
                _Usage(100_000_000_000, 50_000_000_000, 50_000_000_000, 50.0),
                _Usage(200_000_000_000, 190_000_000_000, 10_000_000_000, 95.0),
            ],
        ),
    ):
        result = _run_list_drives({})

    assert result["status"] == "completed"
    assert result["result"]["count"] == 2
    drives = result["result"]["drives"]
    assert drives[0]["mountpoint"] == "/"
    assert drives[0]["percent"] == 50.0
    assert drives[1]["mountpoint"] == "/mnt/data"
    assert drives[1]["percent"] == 95.0


def test_list_drives_in_command_types_and_permission():
    """list_drives is registered and gated on command_execution."""
    assert "list_drives" in COMMAND_TYPES
    assert required_permissions_for_command("list_drives") == ["command_execution"]


def test_tail_system_log_windows_parses_event_log():
    """tail_system_log (Windows) parses Get-WinEvent JSON output."""
    from homepot.agent.utils.command_poller import _run_tail_system_log

    stdout = (
        '[{"time":"2026-11-14T12:00:00","level":"Error","source":"Disk",'
        '"message":"disk error"},'
        '{"time":"2026-11-14T12:01:00","level":"Warning","source":"Kernel",'
        '"message":"warning"}]'
    )

    from types import SimpleNamespace

    completed = SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    with (
        patch(
            "homepot.agent.utils.command_poller._is_windows_platform",
            return_value=True,
        ),
        patch(
            "homepot.agent.utils.command_poller.subprocess.run",
            return_value=completed,
        ),
    ):
        result = _run_tail_system_log({"lines": 10})

    assert result["status"] == "completed"
    assert result["result"]["count"] == 2
    events = result["result"]["events"]
    assert events[0]["level"] == "Error"
    assert events[0]["message"] == "disk error"
    assert events[1]["level"] == "Warning"


def test_tail_system_log_in_command_types_and_permission():
    """tail_system_log is registered and gated on command_execution."""
    assert "tail_system_log" in COMMAND_TYPES
    assert required_permissions_for_command("tail_system_log") == ["command_execution"]


def test_network_test_reports_dns_ping_tcp():
    """network_test reports DNS, ping, and TCP port results."""
    from homepot.agent.utils.command_poller import _run_network_test

    addrinfo = [
        (None, None, None, None, ("93.184.216.34",)),
        (None, None, None, None, ("2606:2800:220:1:248:1893:25c8:1946",)),
    ]

    class _Completed:
        returncode = 0
        stdout = ""
        stderr = ""

    class _Sock:
        def close(self):
            pass

    with (
        patch(
            "homepot.agent.utils.command_poller._is_windows_platform",
            return_value=False,
        ),
        patch(
            "homepot.agent.utils.command_poller.socket.getaddrinfo",
            return_value=addrinfo,
        ),
        patch(
            "homepot.agent.utils.command_poller.subprocess.run",
            return_value=_Completed(),
        ),
        patch(
            "homepot.agent.utils.command_poller.socket.create_connection",
            return_value=_Sock(),
        ),
    ):
        result = _run_network_test({"host": "example.com", "port": 443})

    assert result["status"] == "completed"
    res = result["result"]["results"]
    assert res["dns"]["status"] == "pass"
    assert "93.184.216.34" in res["dns"]["address"]
    assert res["ping"]["status"] == "pass"
    assert res["tcp"]["status"] == "pass"
    assert res["tcp"]["port"] == 443


def test_network_test_requires_host():
    """network_test fails cleanly without a host."""
    from homepot.agent.utils.command_poller import _run_network_test

    result = _run_network_test({})
    assert result["status"] == "failed"
    assert "host" in result["result"]["error"]


def test_network_test_in_command_types_and_permission():
    """network_test is registered and gated on network_monitoring."""
    assert "network_test" in COMMAND_TYPES
    assert required_permissions_for_command("network_test") == ["network_monitoring"]


def test_list_sessions_returns_logged_in_users():
    """list_sessions enumerates logged-in users cross-platform."""
    from homepot.agent.utils.command_poller import _run_list_sessions

    class _User:
        def __init__(self, name, terminal, host, started):
            self.name = name
            self.terminal = terminal
            self.host = host
            self.started = started

    with patch(
        "homepot.agent.utils.command_poller.psutil.users",
        return_value=[
            _User("alice", "console", "localhost", 1700000000.0),
            _User("bob", "pts/0", "10.0.0.5", None),
        ],
    ):
        result = _run_list_sessions({})

    assert result["status"] == "completed"
    assert result["result"]["count"] == 2
    sessions = result["result"]["sessions"]
    assert sessions[0]["user"] == "alice"
    assert sessions[0]["started"] is not None
    assert sessions[1]["user"] == "bob"
    assert sessions[1]["started"] is None


def test_list_sessions_in_command_types_and_permission():
    """list_sessions is registered and gated on command_execution."""
    assert "list_sessions" in COMMAND_TYPES
    assert required_permissions_for_command("list_sessions") == ["command_execution"]


def test_get_system_info_returns_inventory():
    """get_system_info returns a cross-platform hardware/OS inventory."""
    from types import SimpleNamespace

    from homepot.agent.utils.command_poller import _run_get_system_info

    with (
        patch(
            "homepot.agent.utils.command_poller._is_windows_platform",
            return_value=False,
        ),
        patch(
            "homepot.agent.utils.command_poller.psutil.cpu_count",
            side_effect=[8, 4],
        ),
        patch(
            "homepot.agent.utils.command_poller.psutil.cpu_freq",
            return_value=SimpleNamespace(current=2400.0),
            create=True,
        ),
        patch(
            "homepot.agent.utils.command_poller.psutil.virtual_memory",
            return_value=SimpleNamespace(total=16 * 1024**3),
        ),
        patch(
            "homepot.agent.utils.command_poller.psutil.boot_time",
            return_value=1700000000.0,
        ),
    ):
        result = _run_get_system_info({})

    assert result["status"] == "completed"
    info = result["result"]
    assert info["hostname"]
    assert info["os"]
    assert info["cpu_count"] == 8
    assert info["cpu_physical"] == 4
    assert info["cpu_freq_mhz"] == 2400.0
    assert info["total_memory_gb"] == 16.0
    assert info["boot_time"] is not None


def test_get_system_info_in_command_types_and_permission():
    """get_system_info is registered and gated on command_execution."""
    assert "get_system_info" in COMMAND_TYPES
    assert required_permissions_for_command("get_system_info") == ["command_execution"]


def test_notify_user_requires_message():
    """notify_user fails cleanly without a message."""
    from homepot.agent.utils.command_poller import _run_notify_user

    result = _run_notify_user({})
    assert result["status"] == "failed"
    assert "message" in result["result"]["error"]


def test_notify_user_sends_message():
    """notify_user emits the reserved marker the Electron app renders as a toast."""
    import base64
    import json

    from homepot.agent.utils.command_poller import NOTIFY_USER_MARKER, _run_notify_user

    with patch(
        "homepot.agent.utils.command_poller.print",
    ) as emit:
        result = _run_notify_user({"message": "hello", "title": "Test"})

    assert result["status"] == "completed"
    assert result["result"]["message"] == "notification sent"

    line = emit.call_args.args[0]
    assert isinstance(line, str)
    marker, payload_b64 = line.split(" ", 1)
    assert marker == NOTIFY_USER_MARKER
    decoded = json.loads(base64.b64decode(payload_b64).decode("utf-8"))
    assert decoded == {"title": "Test", "message": "hello"}


def test_notify_user_defaults_title():
    """notify_user falls back to the HOMEPOT title when none is supplied."""
    import base64
    import json

    from homepot.agent.utils.command_poller import (
        DEFAULT_NOTIFY_TITLE,
        _run_notify_user,
    )

    with patch("homepot.agent.utils.command_poller.print") as emit:
        result = _run_notify_user({"message": "hello"})

    assert result["status"] == "completed"
    payload_b64 = emit.call_args.args[0].split(" ", 1)[1]
    decoded = json.loads(base64.b64decode(payload_b64).decode("utf-8"))
    assert decoded["title"] == DEFAULT_NOTIFY_TITLE
    assert decoded["message"] == "hello"


def test_notify_user_round_trips_multiline_message():
    """A message with newlines survives the marker encoding unchanged."""
    import base64
    import json

    from homepot.agent.utils.command_poller import _run_notify_user

    with patch("homepot.agent.utils.command_poller.print") as emit:
        result = _run_notify_user({"message": "line one\nline two"})

    assert result["status"] == "completed"
    payload_b64 = emit.call_args.args[0].split(" ", 1)[1]
    decoded = json.loads(base64.b64decode(payload_b64).decode("utf-8"))
    assert decoded["message"] == "line one\nline two"


def test_notify_user_in_command_types_and_permission():
    """notify_user is registered and gated on command_execution."""
    assert "notify_user" in COMMAND_TYPES
    assert required_permissions_for_command("notify_user") == ["command_execution"]


def test_collect_support_bundle_creates_zip():
    """collect_support_bundle writes a zip with the diagnostic snapshots."""
    from homepot.agent.utils import command_poller

    with (
        patch.object(
            command_poller,
            "_MACOS_SERVICE_LOG_PATH",
            command_poller.Path("/nonexistent/homepot-agent-service.log"),
        ),
        patch.object(
            command_poller,
            "_LINUX_SERVICE_LOG_PATH",
            command_poller.Path("/nonexistent/homepot-linux-service.log"),
        ),
        patch.object(
            command_poller,
            "_homepot_data_dir",
            return_value="/nonexistent/homepot-data",
        ),
    ):
        result = command_poller._run_collect_support_bundle({})

    assert result["status"] == "completed"
    info = result["result"]
    assert info["path"].endswith(".zip")
    assert info["file_count"] == 4
    assert isinstance(info["size_bytes"], int)
    assert info["size_bytes"] > 0
    assert os.path.exists(info["path"])
    try:
        os.remove(info["path"])
    except OSError:
        pass


def test_collect_support_bundle_includes_linux_service_log(tmp_path):
    """A Linux support bundle includes the systemd supervisor log."""
    import zipfile

    from homepot.agent.utils import command_poller

    service_log = tmp_path / "agent-service.log"
    service_log.write_text("systemd supervisor log\n", encoding="utf-8")
    with (
        patch.object(command_poller, "is_android", return_value=False),
        patch.object(command_poller, "_is_macos_platform", return_value=False),
        patch.object(command_poller.platform, "system", return_value="Linux"),
        patch.object(command_poller, "_LINUX_SERVICE_LOG_PATH", service_log),
        patch.object(
            command_poller,
            "_homepot_data_dir",
            return_value=str(tmp_path / "missing-homepot-data"),
        ),
    ):
        result = command_poller._run_collect_support_bundle({})

    assert result["status"] == "completed"
    zip_path = result["result"]["path"]
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = set(archive.namelist())
            assert "homepot_data/logs/agent-service.log" in names
            assert archive.read("homepot_data/logs/agent-service.log").decode(
                "utf-8"
            ).splitlines() == ["systemd supervisor log"]
    finally:
        try:
            os.remove(zip_path)
        except OSError:
            pass


def test_collect_support_bundle_includes_macos_service_log(tmp_path):
    """A macOS support bundle includes the LaunchDaemon supervisor log."""
    import zipfile

    from homepot.agent.utils import command_poller

    service_log = tmp_path / "agent-service.log"
    service_log.write_text("launchd supervisor log\n", encoding="utf-8")
    with (
        patch.object(command_poller, "_is_macos_platform", return_value=True),
        patch.object(command_poller, "_MACOS_SERVICE_LOG_PATH", service_log),
        patch.object(
            command_poller,
            "_homepot_data_dir",
            return_value=str(tmp_path / "missing-homepot-data"),
        ),
    ):
        result = command_poller._run_collect_support_bundle({})

    assert result["status"] == "completed"
    zip_path = result["result"]["path"]
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = set(archive.namelist())
            assert "homepot_data/logs/agent-service.log" in names
            assert archive.read("homepot_data/logs/agent-service.log").decode(
                "utf-8"
            ).splitlines() == ["launchd supervisor log"]
    finally:
        try:
            os.remove(zip_path)
        except OSError:
            pass


def test_collect_support_bundle_in_command_types_and_permission():
    """collect_support_bundle is registered and gated on command_execution."""
    assert "collect_support_bundle" in COMMAND_TYPES
    assert required_permissions_for_command("collect_support_bundle") == [
        "command_execution"
    ]


def test_disk_cleanup_removes_stale_and_prefixed_temp_files(tmp_path):
    """disk_cleanup removes homepot-prefixed and stale temp files only."""
    from homepot.agent.utils.command_poller import _run_disk_cleanup

    prefixed = tmp_path / "homepot-test.tmp"
    prefixed.write_bytes(b"prefixed")

    old = tmp_path / "old.tmp"
    old.write_bytes(b"old-data")
    os.utime(old, (946684800, 946684800))  # 2000-01-01, older than 7 days

    recent = tmp_path / "recent.tmp"
    recent.write_bytes(b"recent")

    result = _run_disk_cleanup({"target": str(tmp_path), "max_age_days": 7})

    assert result["status"] == "completed"
    assert result["result"]["removed_files"] == 2
    assert not prefixed.exists()
    assert not old.exists()
    assert recent.exists()


def test_disk_cleanup_in_command_types_and_permission():
    """disk_cleanup is registered and gated on command_execution."""
    assert "disk_cleanup" in COMMAND_TYPES
    assert required_permissions_for_command("disk_cleanup") == ["command_execution"]


def test_lock_screen_builds_os_command():
    """lock_screen uses rundll32 on Windows, pmset on macOS, loginctl on Linux."""
    from types import SimpleNamespace

    from homepot.agent.utils.command_poller import _run_lock_screen

    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch(
            "homepot.agent.utils.command_poller.subprocess.run",
            side_effect=fake_run,
        ),
        patch(
            "homepot.agent.utils.command_poller._is_windows_platform",
            return_value=True,
        ),
    ):
        result = _run_lock_screen({})

    assert result["status"] == "completed"
    assert result["result"]["message"] == "screen locked"
    assert calls[-1] == ["rundll32.exe", "user32.dll,LockWorkStation"]

    with (
        patch(
            "homepot.agent.utils.command_poller.subprocess.run",
            side_effect=fake_run,
        ),
        patch(
            "homepot.agent.utils.command_poller._is_windows_platform",
            return_value=False,
        ),
        patch(
            "homepot.agent.utils.command_poller.platform.system",
            return_value="Linux",
        ),
    ):
        _run_lock_screen({})
    assert calls[-1] == ["loginctl", "lock-session"]

    with (
        patch(
            "homepot.agent.utils.command_poller.subprocess.run",
            side_effect=fake_run,
        ),
        patch(
            "homepot.agent.utils.command_poller._is_windows_platform",
            return_value=False,
        ),
        patch(
            "homepot.agent.utils.command_poller.platform.system",
            return_value="Darwin",
        ),
    ):
        _run_lock_screen({})
    assert calls[-1] == ["pmset", "displaysleepnow"]


def test_list_installed_programs_uses_native_bridge_on_android():
    """On Android, installed apps come from the native PackageManager action."""
    from homepot.agent.utils.command_poller import (
        _describe_executed_command,
        _run_list_installed_programs,
    )

    native = {
        "ok": True,
        "result": {
            "count": 2,
            "programs": [
                {"name": "Chrome", "package": "com.android.chrome"},
                "not-a-dict",
                {"name": "HOMEPOT Agent", "package": "com.homepot.agent"},
            ],
            "scope": "launcher_apps",
        },
    }
    with (
        patch(
            "homepot.agent.utils.command_poller.is_android",
            return_value=True,
        ),
        patch(
            "homepot.agent.utils.command_poller.execute_native_action",
            return_value=native,
        ) as action,
        patch("homepot.agent.utils.command_poller.subprocess.run") as run,
    ):
        result = _run_list_installed_programs()
        described = _describe_executed_command(
            "list_installed_programs",
            {"command_type": "list_installed_programs", "payload": {}},
        )

    action.assert_called_once_with("list_installed_programs", {})
    run.assert_not_called()
    assert result["status"] == "completed"
    assert result["result"]["count"] == 2
    assert [p["package"] for p in result["result"]["programs"]] == [
        "com.android.chrome",
        "com.homepot.agent",
    ]
    assert result["result"]["scope"] == "launcher_apps"
    assert described == "PackageManager launcher apps (Android)"


@pytest.mark.parametrize(
    "native, expected_error",
    [
        (None, "without a native bridge callback"),
        ({"ok": False, "error": "boom"}, "boom"),
        ({"ok": True, "result": None}, "returned no result"),
    ],
)
def test_list_installed_programs_android_reports_bridge_failures(
    native, expected_error
):
    """Bridge failures on Android are explicit errors, never a false success."""
    from homepot.agent.utils.command_poller import _run_list_installed_programs

    with (
        patch(
            "homepot.agent.utils.command_poller.is_android",
            return_value=True,
        ),
        patch(
            "homepot.agent.utils.command_poller.execute_native_action",
            return_value=native,
        ),
    ):
        result = _run_list_installed_programs()

    assert result["status"] == "failed"
    assert expected_error in result["result"]["error"]


@pytest.mark.parametrize(
    "runner, native_action, described_type, described",
    [
        (
            "lock",
            "lock_screen",
            "lock_screen",
            "DevicePolicyManager.lockNow() (Android device admin)",
        ),
        (
            "reboot",
            "reboot",
            "restart",
            "DevicePolicyManager.reboot() (Android device owner)",
        ),
    ],
)
def test_android_lock_and_reboot_use_device_policy_bridge(
    runner, native_action, described_type, described
):
    """Android lock/reboot go through the native bridge, never a subprocess."""
    from homepot.agent.utils.command_poller import (
        _describe_executed_command,
        _run_lock_screen,
        _system_control,
    )

    native = {"ok": True, "result": {"message": "done"}}
    with (
        patch(
            "homepot.agent.utils.command_poller.is_android",
            return_value=True,
        ),
        patch(
            "homepot.agent.utils.command_poller.execute_native_action",
            return_value=native,
        ) as action,
        patch("homepot.agent.utils.command_poller.subprocess.run") as run,
    ):
        result = (
            _run_lock_screen({}) if runner == "lock" else _system_control("restart")
        )
        text = _describe_executed_command(
            described_type, {"command_type": described_type, "payload": {}}
        )

    action.assert_called_once_with(native_action, {})
    run.assert_not_called()
    assert result == {"status": "completed", "result": {"message": "done"}}
    assert text == described


@pytest.mark.parametrize(
    "native, expected_error",
    [
        (None, "without a native bridge callback"),
        (
            {
                "ok": False,
                "error": "Screen lock needs HOMEPOT Agent to be a device admin.",
            },
            "device admin",
        ),
        ({"ok": True, "result": "bad"}, "returned no result"),
    ],
)
def test_android_lock_screen_reports_native_failures(native, expected_error):
    """A missing device admin or bridge is an explicit failure, never success."""
    from homepot.agent.utils.command_poller import _run_lock_screen

    with (
        patch(
            "homepot.agent.utils.command_poller.is_android",
            return_value=True,
        ),
        patch(
            "homepot.agent.utils.command_poller.execute_native_action",
            return_value=native,
        ),
    ):
        result = _run_lock_screen({})

    assert result["status"] == "failed"
    assert expected_error in result["result"]["error"]


def test_android_shutdown_stays_unsupported():
    """Only reboot is routed natively on Android; shutdown stays refused."""
    from homepot.agent.utils.command_poller import _system_control

    with (
        patch(
            "homepot.agent.utils.command_poller.is_android",
            return_value=True,
        ),
        patch("homepot.agent.utils.command_poller.execute_native_action") as action,
    ):
        result = _system_control("shutdown")

    action.assert_not_called()
    assert result["status"] == "failed"
    assert "not supported on Android" in result["result"]["error"]


def test_android_manage_commands_use_manage_access_while_unsupported_stay_root():
    """Android maps the supported Manage-tier commands to manage_access."""
    android_manage_commands = [
        "restart",
        "restart_agent",
        "update_app",
        "rollback_app",
        "update_config",
        "set_screen_lock_policy",
        "set_app_policy",
        "start_program",
        "stop_program",
        "run_command_unprivileged",
    ]
    for command_type in android_manage_commands:
        assert required_permissions_for_command(command_type) == ["root_access"]
        assert required_permissions_for_command(
            command_type, is_android_device=True
        ) == ["manage_access"]

    for command_type in (
        "shutdown",
        "run_command",
        "run_script",
        "scan_filesystem",
        "restart_service",
        "set_service_state",
        "set_wifi_policy",
        "bootstrap_winget",
        "install_program",
        "uninstall_program",
        "update_program",
        "upgrade_all_programs",
    ):
        assert required_permissions_for_command(
            command_type, is_android_device=True
        ) == ["root_access"]


def test_lock_screen_in_command_types_and_permission():
    """lock_screen is registered and gated on command_execution."""
    assert "lock_screen" in COMMAND_TYPES
    assert required_permissions_for_command("lock_screen") == ["command_execution"]


def test_restart_agent_returns_completed():
    """restart_agent acknowledges success; the exit is driven by the poll loop."""
    from homepot.agent.utils.command_poller import _restart_agent

    result = _restart_agent({})
    assert result["status"] == "completed"
    assert result["result"]["message"] == "restart initiated"


def test_restart_agent_in_command_types_and_permission():
    """restart_agent is registered and gated on root_access."""
    assert "restart_agent" in COMMAND_TYPES
    assert required_permissions_for_command("restart_agent") == ["root_access"]


def test_update_app_returns_completed():
    """update_app acknowledges success; the one-shot is driven by the supervisor."""
    from homepot.agent.utils.command_poller import _update_app

    result = _update_app({})
    assert result["status"] == "completed"
    assert result["result"]["message"] == "update initiated"


def test_update_app_in_command_types_and_permission():
    """update_app is gated on root_access on desktop and manage_access on Android."""
    assert "update_app" in COMMAND_TYPES
    assert required_permissions_for_command("update_app") == ["root_access"]
    assert required_permissions_for_command("update_app", is_android_device=True) == [
        "manage_access"
    ]


def test_update_app_dispatches_through_process_command():
    """A well-formed update_app command resolves to the completed handler result."""
    result = process_command(
        {"command_id": "c1", "command_type": "update_app", "payload": {"data": {}}},
        ALLOW_ALL,
    )
    assert result["status"] == "completed"
    assert result["result"]["message"] == "update initiated"


def test_rollback_app_returns_completed():
    """rollback_app acknowledges success; the rollback is driven by the supervisor."""
    from homepot.agent.utils.command_poller import _rollback_app

    result = _rollback_app({})
    assert result["status"] == "completed"
    assert result["result"]["message"] == "rollback initiated"


def test_rollback_app_in_command_types_and_permission():
    """rollback_app uses manage_access on Android and root_access on desktop."""
    assert "rollback_app" in COMMAND_TYPES
    assert required_permissions_for_command("rollback_app") == ["root_access"]
    assert required_permissions_for_command("rollback_app", is_android_device=True) == [
        "manage_access"
    ]


def test_rollback_app_dispatches_through_process_command():
    """A well-formed rollback_app command resolves to the completed handler result."""
    result = process_command(
        {"command_id": "c1", "command_type": "rollback_app", "payload": {"data": {}}},
        ALLOW_ALL,
    )
    assert result["status"] == "completed"
    assert result["result"]["message"] == "rollback initiated"


class TestProcessCommand:
    """Tests for ``process_command``."""

    def test_unknown_command_type_returns_failed(self):
        """Unknown command_type returns status 'failed'."""
        result = process_command({"command_id": "c1", "command_type": "unknown_cmd"})
        assert result["status"] == "failed"
        assert "error" in result["result"]

    def test_ping_returns_completed_with_pong(self):
        """Ping command returns status 'completed' with 'pong' message."""
        result = process_command({"command_id": "c1", "command_type": "ping"})
        assert result["status"] == "completed"
        assert result["result"]["message"] == "pong"

    @skip_if_windows
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_restart_allowed_with_root_access(self, run, fake_elevation):
        """Restart elevates through homepot-ctl, not blanket sudo."""
        run.return_value.returncode = 0
        run.return_value.stdout = ""
        run.return_value.stderr = ""
        result = process_command(
            {"command_id": "c1", "command_type": "restart"}, ALLOW_ALL
        )
        assert result["status"] == "completed"
        assert run.call_args.args[0] == [
            "sudo",
            "-n",
            str(fake_elevation["ctl"]),
            "run",
            "restart",
        ]

    @skip_if_windows
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_restart_without_elevation_reports_actionable_failure(
        self, run, fake_elevation
    ):
        """On macOS/Linux restart without the elevation layer fails clearly.

        A real device never falls back to guessing at a passwordless sudo rule;
        when ``homepot-ctl`` is absent the agent reports that the Manage
        elevation layer must be installed through the User App first.

        ``subprocess.run`` is patched (and this test skipped on Windows,
        where ``restart`` takes an entirely different, non-elevation code
        path) so a misconfigured environment can never fall through to a
        real ``shutdown``/reboot call.
        """
        fake_elevation["ctl"].unlink()
        result = process_command(
            {"command_id": "c1", "command_type": "restart"}, ALLOW_ALL
        )
        run.assert_not_called()
        assert result["status"] == "failed"
        assert "Manage elevation layer" in result["result"]["error"]

    @skip_if_windows
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_restart_missing_dropin_reports_reinstall_required(
        self, run, fake_elevation
    ):
        """A missing sudoers rule points the owner at re-provisioning.

        When ``homepot-ctl`` exists but the scoped drop-in was removed the
        agent must not guess at a repair (there is no NOPASSWD rule to go
        through ``sudo -n``) — it reports that re-granting Manage reinstalls
        the rule.
        """
        fake_elevation["dropin"].unlink()
        result = process_command(
            {"command_id": "c1", "command_type": "restart"}, ALLOW_ALL
        )
        run.assert_not_called()
        assert result["status"] == "failed"
        assert "sudoers rule is missing" in result["result"]["error"]
        assert "Re-grant 'Manage device'" in result["result"]["error"]

    def test_restart_denied_without_root_access(self):
        """Restart fails when root_access is denied."""
        result = process_command(
            {"command_id": "c1", "command_type": "restart"}, DENY_ALL
        )
        assert result["status"] == "failed"
        assert "denied" in result["result"]["error"]

    @skip_if_windows
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_shutdown_allowed_with_root_access(self, run, fake_elevation):
        """Shutdown elevates through homepot-ctl, not blanket sudo."""
        run.return_value.returncode = 0
        run.return_value.stdout = ""
        run.return_value.stderr = ""
        result = process_command(
            {"command_id": "c1", "command_type": "shutdown"}, ALLOW_ALL
        )
        assert result["status"] == "completed"
        assert run.call_args.args[0] == [
            "sudo",
            "-n",
            str(fake_elevation["ctl"]),
            "run",
            "shutdown",
        ]

    def test_shutdown_denied_without_root_access(self):
        """Shutdown fails when root_access is denied."""
        result = process_command(
            {"command_id": "c1", "command_type": "shutdown"}, DENY_ALL
        )
        assert result["status"] == "failed"
        assert "denied" in result["result"]["error"]

    def test_update_config_allowed_with_root_access(self):
        """Update_config succeeds when root_access is granted."""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "update_config",
                "payload": {"theme": "dark", "polling_rate": 30},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert set(result["result"]["applied_keys"]) == {"theme", "polling_rate"}
        # Keys with no OS adapter are reported honestly instead of looking
        # like they were applied.
        assert result["result"]["results"]["theme"]["status"] == "unsupported"
        assert result["result"]["results"]["polling_rate"]["status"] == "unsupported"

    @patch(
        "homepot.agent.utils.command_poller._is_windows_platform",
        return_value=False,
    )
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.shutil.which")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_update_config_brightness_applies_os_action(
        self, run, which, system, _is_windows
    ):
        """A known config key (brightness) runs the platform OS action."""
        system.return_value = "Darwin"
        which.return_value = "/usr/local/bin/brightness"
        run.return_value.returncode = 0
        run.return_value.stdout = ""
        run.return_value.stderr = ""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "update_config",
                "payload": {"data": {"brightness": 75}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert run.call_args.args[0] == ["/usr/local/bin/brightness", "0.75"]
        assert result["result"]["results"]["brightness"]["status"] == "applied"

    @patch(
        "homepot.agent.utils.command_poller._is_windows_platform",
        return_value=False,
    )
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.shutil.which")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_update_config_brightness_missing_helper_reported_cleanly(
        self, run, which, system, _is_windows
    ):
        """A missing OS helper yields a clean failure, not a raw OSError."""
        system.return_value = "Darwin"
        which.return_value = None
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "update_config",
                "payload": {"data": {"brightness": 75}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert run.call_count == 0
        brightness = result["result"]["results"]["brightness"]
        assert brightness["status"] == "failed"
        assert "required OS helper is not installed" in brightness["message"]

    @patch(
        "homepot.agent.utils.command_poller._is_windows_platform",
        return_value=False,
    )
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_update_config_brightness_failure_is_reported(
        self, run, system, _is_windows
    ):
        """A failed OS action is reported as failed, not silently dropped."""
        system.return_value = "Linux"
        run.return_value.returncode = 1
        run.return_value.stdout = ""
        run.return_value.stderr = "brightnessctl: no such device"
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "update_config",
                "payload": {"data": {"brightness": 50}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert result["result"]["results"]["brightness"]["status"] == "failed"
        assert "no such device" in result["result"]["results"]["brightness"]["stderr"]

    @patch(
        "homepot.agent.utils.command_poller._set_windows_volume_ctypes",
        return_value={"status": "applied", "message": "volume set to 50%"},
    )
    @patch("homepot.agent.utils.command_poller.platform.system")
    def test_update_config_windows_volume_uses_core_audio(self, system, set_vol):
        """Windows volume applies via the in-process Core Audio (ctypes) helper."""
        system.return_value = "Windows"
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "update_config",
                "payload": {"data": {"volume": 50}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        set_vol.assert_called_once_with(50)
        assert result["result"]["results"]["volume"]["status"] == "applied"

    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_update_config_windows_brightness_uses_monitor_config(self, run, system):
        """Windows brightness applies via the dxva2 SetMonitorBrightness API."""
        system.return_value = "Windows"
        run.return_value.returncode = 0
        run.return_value.stdout = (
            "Brightness before: 75\ndxva2 rc=0\nBrightness after: 75\n"
        )
        run.return_value.stderr = ""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "update_config",
                "payload": {"data": {"brightness": 75}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        argv = run.call_args.args[0]
        assert argv[0] == "powershell"
        assert argv[3] == "-EncodedCommand"
        script = base64.b64decode(argv[4].encode("ascii")).decode("utf-16-le")
        assert "SetMonitorBrightness" in script
        assert "[B]::Set(75)" in script
        assert result["result"]["results"]["brightness"]["status"] == "applied"

    def test_update_config_without_payload(self):
        """Update_config command with no payload returns empty applied_keys."""
        result = process_command(
            {"command_id": "c1", "command_type": "update_config"}, ALLOW_ALL
        )
        assert result["status"] == "completed"
        assert result["result"]["applied_keys"] == []


class TestFirmwareDownloadVerify:
    """Tests for the firmware download + checksum-verify mechanism."""

    @staticmethod
    def _resp(data: bytes):
        class _FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, n=-1):
                return data[:n] if n >= 0 else data

        return _FakeResponse()

    def test_parse_firmware_checksum_strips_prefix(self):
        """A 'sha256:<hex>' checksum parses to the bare lowercase hex."""
        assert _parse_firmware_checksum("sha256:" + "a" * 64) == "a" * 64

    def test_parse_firmware_checksum_accepts_plain_hex(self):
        """A bare hex checksum is accepted and lowercased."""
        assert _parse_firmware_checksum("B" * 64) == "b" * 64

    def test_parse_firmware_checksum_rejects_malformed(self):
        """Malformed/missing checksums parse to None (unverified, not fatal)."""
        assert _parse_firmware_checksum("sha256:...") is None
        assert _parse_firmware_checksum("not-a-hex") is None
        assert _parse_firmware_checksum(None) is None

    @patch("homepot.agent.utils.command_poller.urllib.request.urlopen")
    def test_download_verifies_checksum(self, urlopen):
        """A matching checksum yields a downloaded + verified result."""
        data = b"firmware-bytes"
        expected = hashlib.sha256(data).hexdigest()
        urlopen.return_value = self._resp(data)
        result = _download_firmware(
            "https://example.com/fw.bin", "sha256:" + expected, "2.4.0"
        )
        assert result["status"] == "downloaded"
        assert result["checksum_verified"] is True
        assert result["sha256"] == expected
        assert result["size"] == len(data)
        assert result["version"] == "2.4.0"

    @patch("homepot.agent.utils.command_poller.urllib.request.urlopen")
    def test_download_reports_checksum_mismatch(self, urlopen):
        """A mismatching checksum fails with a clear integrity error."""
        urlopen.return_value = self._resp(b"firmware-bytes")
        result = _download_firmware(
            "https://example.com/fw.bin", "sha256:" + "0" * 64, "2.4.0"
        )
        assert result["status"] == "failed"
        assert "checksum mismatch" in result["message"]

    @patch("homepot.agent.utils.command_poller.urllib.request.urlopen")
    def test_download_without_checksum_is_unverified(self, urlopen):
        """Download without a checksum succeeds but is flagged unverified."""
        data = b"firmware-bytes"
        urlopen.return_value = self._resp(data)
        result = _download_firmware("https://example.com/fw.bin", None, "2.4.0")
        assert result["status"] == "downloaded"
        assert result["checksum_verified"] is False

    def test_download_rejects_non_http_scheme(self):
        """A non-http(s) URL is rejected before any network call."""
        result = _download_firmware("file:///etc/passwd", None, None)
        assert result["status"] == "failed"
        assert "unsupported" in result["message"]

    def test_download_requires_url(self):
        """A missing URL fails cleanly."""
        assert _download_firmware(None, None, None)["status"] == "failed"

    @patch("homepot.agent.utils.command_poller.urllib.request.urlopen")
    def test_apply_config_firmware_payload(self, urlopen):
        """An update_config with url/checksum/version drives the firmware path."""
        data = b"firmware"
        expected = hashlib.sha256(data).hexdigest()
        urlopen.return_value = self._resp(data)
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "update_config",
                "payload": {
                    "data": {
                        "url": "https://example.com/fw.bin",
                        "checksum": "sha256:" + expected,
                        "version": "2.4.0",
                    }
                },
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert "firmware" in result["result"]["applied_keys"]
        firmware = result["result"]["results"]["firmware"]
        assert firmware["status"] == "downloaded"
        assert firmware["checksum_verified"] is True
        # The firmware keys are excluded from the per-key config loop.
        assert "url" not in result["result"]["results"]

    @patch("homepot.agent.utils.command_poller.urllib.request.urlopen")
    def test_apply_config_firmware_failure_marks_command_failed(self, urlopen):
        """A failed firmware download is a failed command, not a completed one."""
        urlopen.side_effect = OSError("name resolution failed")
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "update_config",
                "payload": {
                    "data": {
                        "url": "https://firmware.homepot.io/v2.4.0.bin",
                        "checksum": "sha256:...",
                        "version": "2.4.0",
                    }
                },
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert result["result"]["results"]["firmware"]["status"] == "failed"


class TestProgramInstallUninstall:
    """Tests for the winget install/uninstall commands."""

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch(
        "homepot.agent.utils.command_poller._resolve_winget_path", return_value="winget"
    )
    def test_install_program_builds_winget_install(self, resolve, elev, system):
        """Installs via 'winget install' with the package id, elevated."""
        system.return_value = "Windows"
        elev.is_elevation_installed.return_value = True
        elev.is_provisioned.return_value = True
        elev.is_windows_task_stale.return_value = False
        elev.run_elevated.return_value = {
            "ok": True,
            "exit_code": 0,
            "stdout": "Successfully installed",
            "stderr": "",
        }
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "install_program",
                "payload": {"data": {"package": "Notepad++.Notepad++"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        script = elev.run_elevated.call_args.args[1]
        assert "install" in script and "winget" in script
        assert "Notepad++.Notepad++" in script
        assert "--silent" in script
        assert result["result"]["command_executed"] == (
            "winget install -e --id 'Notepad++.Notepad++' "
            "--silent --accept-package-agreements --accept-source-agreements "
            "--scope machine"
        )

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch(
        "homepot.agent.utils.command_poller._resolve_winget_path", return_value="winget"
    )
    def test_uninstall_program_builds_winget_uninstall(self, resolve, elev, system):
        """uninstall_program runs 'winget uninstall' with the package id."""
        system.return_value = "Windows"
        elev.is_elevation_installed.return_value = True
        elev.is_provisioned.return_value = True
        elev.is_windows_task_stale.return_value = False
        elev.run_elevated.return_value = {
            "ok": True,
            "exit_code": 0,
            "stdout": "Successfully uninstalled",
            "stderr": "",
        }
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "uninstall_program",
                "payload": {"data": {"package": "Notepad++.Notepad++"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        script = elev.run_elevated.call_args.args[1]
        assert "uninstall" in script and "winget" in script
        assert "Notepad++.Notepad++" in script
        assert result["result"]["command_executed"] == (
            "winget uninstall -e --id 'Notepad++.Notepad++' " "--silent --scope machine"
        )

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch(
        "homepot.agent.utils.command_poller._resolve_winget_path", return_value="winget"
    )
    def test_install_program_requires_package(self, resolve, elev, system):
        """A missing package id fails with a clear error."""
        system.return_value = "Windows"
        elev.is_windows_task_stale.return_value = False
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "install_program",
                "payload": {"data": {}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert "package" in result["result"]["error"]

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch("homepot.agent.utils.command_poller._run_bootstrap_winget")
    def test_install_program_rejects_bad_package_before_bootstrap(
        self, bootstrap, elev, system
    ):
        """An invalid package id fails before probing elevation or bootstrapping."""
        system.return_value = "Windows"
        elev.is_elevation_installed.return_value = True
        elev.is_provisioned.return_value = True
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "install_program",
                "payload": {"data": {"package": "bad;package"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert "Invalid package id" in result["result"]["error"]
        bootstrap.assert_not_called()
        elev.is_windows_task_current.assert_not_called()
        elev.is_windows_task_stale.assert_not_called()
        elev.run_elevated.assert_not_called()

    @patch("homepot.agent.utils.command_poller.os.name", "posix")
    @patch("homepot.agent.utils.command_poller.platform.system")
    def test_install_program_rejected_on_non_windows(self, system):
        """Winget is Windows-only, so non-Windows hosts are rejected."""
        system.return_value = "Linux"
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "install_program",
                "payload": {"data": {"package": "Notepad++.Notepad++"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert "Windows" in result["result"]["error"]

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch(
        "homepot.agent.utils.command_poller._resolve_winget_path", return_value="winget"
    )
    def test_install_program_reports_winget_failure(self, resolve, elev, system):
        """A winget failure is surfaced as a failed command."""
        system.return_value = "Windows"
        elev.is_elevation_installed.return_value = True
        elev.is_provisioned.return_value = True
        elev.is_windows_task_stale.return_value = False
        elev.run_elevated.return_value = {"ok": False, "error": "winget failed"}
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "install_program",
                "payload": {"data": {"package": "Notepad++.Notepad++"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert "winget failed" in result["result"]["error"]

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch(
        "homepot.agent.utils.command_poller._resolve_winget_path", return_value="winget"
    )
    @patch(
        "homepot.agent.utils.command_poller._run_bootstrap_winget",
        return_value={"status": "completed", "result": {}},
    )
    def test_install_program_marks_truncated_output(
        self, bootstrap, resolve, elev, system
    ):
        """Truncated winget output is flagged so the UI can warn the technician."""
        from homepot.agent.utils.command_poller import MAX_COMMAND_OUTPUT

        system.return_value = "Windows"
        elev.is_elevation_installed.return_value = True
        elev.is_provisioned.return_value = True
        elev.is_windows_task_stale.return_value = False
        elev.run_elevated.return_value = {
            "ok": True,
            "exit_code": 0,
            "stdout": "x" * (MAX_COMMAND_OUTPUT + 5),
            "stderr": "",
        }
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "install_program",
                "payload": {"data": {"package": "Notepad++.Notepad++"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert result["result"]["truncated"] is True
        assert len(result["result"]["stdout"]) == MAX_COMMAND_OUTPUT

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch(
        "homepot.agent.utils.command_poller._resolve_winget_path", return_value="winget"
    )
    def test_update_program_builds_winget_upgrade(self, resolve, elev, system):
        """update_program runs 'winget upgrade' with the package id."""
        system.return_value = "Windows"
        elev.is_elevation_installed.return_value = True
        elev.is_provisioned.return_value = True
        elev.is_windows_task_stale.return_value = False
        elev.run_elevated.return_value = {
            "ok": True,
            "exit_code": 0,
            "stdout": "ok",
            "stderr": "",
        }
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "update_program",
                "payload": {"data": {"package": "Notepad++.Notepad++"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        script = elev.run_elevated.call_args.args[1]
        assert "upgrade" in script and "winget" in script
        assert "Notepad++.Notepad++" in script
        assert result["result"]["command_executed"] == (
            "winget upgrade -e --id 'Notepad++.Notepad++' "
            "--silent --accept-package-agreements --accept-source-agreements "
            "--scope machine"
        )

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch(
        "homepot.agent.utils.command_poller._resolve_winget_path", return_value="winget"
    )
    def test_upgrade_all_programs_needs_no_package(self, resolve, elev, system):
        """upgrade_all_programs runs 'winget upgrade --all' with no package."""
        system.return_value = "Windows"
        elev.is_elevation_installed.return_value = True
        elev.is_provisioned.return_value = True
        elev.is_windows_task_stale.return_value = False
        elev.run_elevated.return_value = {
            "ok": True,
            "exit_code": 0,
            "stdout": "ok",
            "stderr": "",
        }
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "upgrade_all_programs",
                "payload": {"data": {}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        script = elev.run_elevated.call_args.args[1]
        assert "upgrade --all" in script and "winget" in script

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller._is_windows_platform", return_value=True)
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_list_installed_programs_runs_registry_list(self, run, system, _is_win):
        """list_installed_programs returns structured program data."""
        system.return_value = "Windows"
        run.return_value.returncode = 0
        run.return_value.stdout = (
            '[{"Name": "Notepad++", "Version": "8.6", '
            '"Location": "C:/Program Files/Notepad++", "Publisher": "Notepad++ Team"}]'
        )
        run.return_value.stderr = ""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "list_installed_programs",
                "payload": {},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert result["result"]["count"] == 1
        assert result["result"]["programs"][0]["name"] == "Notepad++"
        assert run.call_args.args[0][0] == "powershell"
        assert "ConvertTo-Json" in run.call_args.args[0][4]

    @patch("homepot.agent.utils.telemetry.collect_system_telemetry")
    def test_health_check_reports_per_test_results(self, telemetry):
        """Health check reports pass/fail per requested test."""
        telemetry.return_value = {
            "cpu_usage": 12.0,
            "memory_usage": 45.0,
            "disk_usage": 95.0,
            "uptime_seconds": 1000,
        }
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "health_check",
                "payload": {"data": {"tests": ["cpu", "memory", "storage"]}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        results = result["result"]["results"]
        assert results["cpu"]["status"] == "pass"
        assert results["memory"]["status"] == "pass"
        assert results["storage"]["status"] == "fail"

    @patch("homepot.agent.utils.command_poller.psutil.process_iter")
    def test_list_processes_returns_snapshot(self, process_iter):
        """List processes returns a bounded, sorted snapshot."""
        import types

        process_iter.return_value = [
            types.SimpleNamespace(
                info={
                    "pid": 1,
                    "name": "low-memory",
                    "cpu_percent": 10,
                    "memory_percent": 1,
                }
            ),
            types.SimpleNamespace(
                info={
                    "pid": 2,
                    "name": "high-memory",
                    "cpu_percent": 5,
                    "memory_percent": 2,
                }
            ),
        ]
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "list_processes",
                "payload": {"data": {"max_results": 5, "sort_by": "memory"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert result["result"]["count"] == 2
        assert [process["pid"] for process in result["result"]["processes"]] == [2, 1]

    @patch("homepot.agent.utils.command_poller.psutil.net_connections")
    def test_list_connections_filters_by_state(self, net_connections):
        """List connections filters to the requested state."""
        import types

        laddr = types.SimpleNamespace(ip="127.0.0.1", port=9000)
        raddr = types.SimpleNamespace(ip="10.0.0.5", port=443)
        net_connections.return_value = [
            types.SimpleNamespace(
                pid=1, status="ESTABLISHED", laddr=laddr, raddr=raddr
            ),
            types.SimpleNamespace(pid=2, status="LISTEN", laddr=laddr, raddr=None),
        ]
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "list_connections",
                "payload": {"data": {"filter_state": "ESTABLISHED", "limit": 10}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert result["result"]["count"] == 1
        assert result["result"]["connections"][0]["pid"] == 1

    @patch("homepot.agent.utils.command_poller.psutil.net_connections")
    @patch("homepot.agent.utils.command_poller.shutil.which")
    def test_list_connections_falls_back_to_lsof_on_access_denied(
        self, which, net_connections
    ):
        """An AccessDenied (macOS) error falls back to a lsof snapshot."""
        import types

        which.return_value = "/usr/bin/lsof"
        net_connections.side_effect = psutil.AccessDenied(pid=1)
        lsof_lines = (
            "COMMAND     PID  USER FD TYPE DEVICE SIZE/OFF NODE NAME\n"
            "Python    1234 bob   12u IPv4  0x1    0t0  TCP "
            "127.0.0.1:52083->10.0.0.1:443 (ESTABLISHED)\n"
            "node      9999 bob   16u IPv4  0x2    0t0  TCP "
            "[::1]:5175 (LISTEN)\n"
        )
        with patch(
            "homepot.agent.utils.command_poller.subprocess.run",
            return_value=types.SimpleNamespace(
                returncode=0, stdout=lsof_lines, stderr=""
            ),
        ):
            result = process_command(
                {
                    "command_id": "c2",
                    "command_type": "list_connections",
                    "payload": {"data": {"filter_state": "ESTABLISHED"}},
                },
                ALLOW_ALL,
            )
        assert result["status"] == "completed"
        conns = result["result"]["connections"]
        assert result["result"]["source"] == "lsof"
        assert len(conns) == 1
        assert conns[0]["pid"] == 1234
        assert conns[0]["laddr"] == "127.0.0.1:52083"
        assert conns[0]["raddr"] == "10.0.0.1:443"

    def test_parse_lsof_connection_handles_states_and_ipv6(self):
        """Lsof rows parse into pid/laddr/raddr/status for v4 and v6."""
        row = (
            "app_inkwe 12316 owner 17u IPv4 0xb04 0t0 TCP "
            "127.0.0.1:52733->127.0.0.1:52734 (ESTABLISHED)"
        )
        parsed = _parse_lsof_connection(row, None)
        assert parsed is not None
        assert parsed["pid"] == 12316
        assert parsed["status"] == "ESTABLISHED"
        assert parsed["laddr"] == "127.0.0.1:52733"
        assert parsed["raddr"] == "127.0.0.1:52734"

        listen = _parse_lsof_connection(
            "node 9999 owner 16u IPv4 0xb 0t0 TCP [::1]:5175 (LISTEN)", None
        )
        assert listen is not None
        assert listen["status"] == "LISTEN"
        assert listen["laddr"] == "[::1]:5175"
        assert listen["raddr"] is None

        assert (
            _parse_lsof_connection(
                "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME", None
            )
            is None
        )

    def test_scan_filesystem_walks_bounded_dirs(self, tmp_path):
        """Scan filesystem returns entries within the requested depth."""
        (tmp_path / "a").mkdir()
        (tmp_path / "a" / "b").mkdir()
        (tmp_path / "file1.txt").write_text("x")
        (tmp_path / "a" / "file2.txt").write_text("yy")
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "scan_filesystem",
                "payload": {"data": {"path": str(tmp_path), "max_depth": 1}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        paths = {e["path"] for e in result["result"]["entries"]}
        assert str(tmp_path / "a") in paths
        assert str(tmp_path / "file1.txt") in paths

    def test_missing_command_id_does_not_raise(self):
        """Missing command_id does not raise."""
        result = process_command({"command_type": "ping"})
        assert result["status"] == "completed"

    def test_missing_command_type_uses_empty_string(self):
        """Missing command_type is treated as empty string (unknown)."""
        result = process_command({"command_id": "c1"})
        assert result["status"] == "failed"

    def test_denied_without_permissions(self):
        """Privileged command fails when permissions dict is None."""
        result = process_command({"command_id": "c1", "command_type": "restart"})
        assert result["status"] == "failed"
        assert "not available" in result["result"]["error"]

    def test_run_command_requires_root_access(self):
        """Command execution is denied without the root_access grant."""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_command",
                "payload": {"data": {"command": "whoami"}},
            },
            DENY_ALL,
        )
        assert result["status"] == "failed"
        assert "root_access" in result["result"]["error"]

    def test_run_command_unprivileged_requires_manage_access(self):
        """Free-form shell commands require the Manage grant."""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_command_unprivileged",
                "payload": {"data": {"command": "whoami"}},
            },
            {**ALLOW_ALL, "root_access": False},
        )
        assert result["status"] == "failed"
        assert "root_access" in result["result"]["error"]

    @patch(
        "homepot.agent.utils.command_poller._is_windows_platform",
        return_value=False,
    )
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_run_command_unprivileged_runs_locally(self, run, _is_windows):
        """Unprivileged commands run in the local shell without elevation."""
        run.return_value.returncode = 0
        run.return_value.stdout = "ok\n"
        run.return_value.stderr = ""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_command_unprivileged",
                "payload": {"data": {"command": "whoami"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert run.call_args.args[0] == ["/bin/sh", "-c", "whoami"]

    @patch(
        "homepot.agent.utils.command_poller._is_windows_platform",
        return_value=False,
    )
    @patch(
        "homepot.agent.utils.command_poller._running_as_privileged_service_account",
        return_value=True,
    )
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_run_command_unprivileged_refuses_to_run_as_root_service(
        self, run, _privileged, _is_windows
    ):
        """An unrouted unprivileged shell fails closed under service mode."""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_command_unprivileged",
                "payload": {"data": {"command": "id"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert "User App" in result["result"]["error"]
        run.assert_not_called()

    @patch(
        "homepot.agent.utils.command_poller._is_windows_platform",
        return_value=True,
    )
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_run_command_unprivileged_windows_uses_powershell(self, run, _is_windows):
        """On Windows unprivileged commands run through PowerShell."""
        run.return_value.returncode = 0
        run.return_value.stdout = "ok\n"
        run.return_value.stderr = ""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_command_unprivileged",
                "payload": {"data": {"command": "whoami"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert run.call_args.args[0][0] == "powershell"
        assert run.call_args.args[0][-1] == "whoami"

    def test_scan_filesystem_requires_root_access(self):
        """Filesystem scans are denied without the root_access grant."""
        result = process_command(
            {"command_id": "c1", "command_type": "scan_filesystem"}, DENY_ALL
        )
        assert result["status"] == "failed"
        assert "root_access" in result["result"]["error"]

    def test_health_check_requires_command_execution(self):
        """Diagnostics are a manage-tier command, denied without the manage grant."""
        result = process_command(
            {"command_id": "c1", "command_type": "health_check"},
            {**ALLOW_ALL, "command_execution": False},
        )
        assert result["status"] == "failed"
        assert "command_execution" in result["result"]["error"]

    @skip_if_windows
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_run_command_runs_via_scoped_helper_on_posix(
        self, run, system, fake_elevation
    ):
        """Free-form run_command elevates through homepot-ctl exec, not blanket sudo."""
        system.return_value = "Darwin"
        run.return_value.returncode = 0
        run.return_value.stdout = "root\n"
        run.return_value.stderr = ""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_command",
                "payload": {"data": {"command": "id -u", "timeout_seconds": 10}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert run.call_args.args[0] == [
            "sudo",
            "-n",
            str(fake_elevation["ctl"]),
            "run",
            "exec",
        ]
        assert run.call_args.kwargs["input"] == "id -u"

    @skip_if_windows
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_script_runs_via_scoped_helper_on_posix(self, run, system, fake_elevation):
        """Free-form run_script elevates through homepot-ctl exec, not blanket sudo."""
        system.return_value = "Darwin"
        run.return_value.returncode = 0
        run.return_value.stdout = "root\n"
        run.return_value.stderr = ""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_script",
                "payload": {
                    "data": {
                        "script": "id -u",
                        "timeout_seconds": 10,
                    }
                },
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert run.call_args.args[0] == [
            "sudo",
            "-n",
            str(fake_elevation["ctl"]),
            "run",
            "exec",
        ]
        assert run.call_args.kwargs["input"] == "id -u"

    @skip_if_windows
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_run_command_missing_elevation_fails_actionably(
        self, run, system, monkeypatch, tmp_path
    ):
        """A device without the elevation layer reports an actionable failure."""
        system.return_value = "Darwin"
        monkeypatch.setenv("HOMEPOT_ELEVATION_ROOT", str(tmp_path / "missing-root"))
        monkeypatch.setenv("HOMEPOT_CTL_PATH", str(tmp_path / "missing-ctl"))
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_command",
                "payload": {"data": {"command": "id -u"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert "Manage elevation layer" in result["result"]["error"]
        run.assert_not_called()

    @skip_if_windows
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_run_script_missing_sudoers_rule_fails_actionably(
        self, run, system, monkeypatch, tmp_path
    ):
        """A missing sudoers rule points the owner at re-provisioning."""
        system.return_value = "Darwin"
        root = tmp_path / "elevation"
        root.mkdir()
        ctl = root / "homepot-ctl"
        ctl.write_text("#!/bin/sh\nexit 0\n")
        ctl.chmod(0o755)
        monkeypatch.setenv("HOMEPOT_ELEVATION_ROOT", str(root))
        monkeypatch.setenv("HOMEPOT_CTL_PATH", str(ctl))
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_script",
                "payload": {"data": {"script": "id -u"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "failed"
        assert "sudoers rule is missing" in result["result"]["error"]
        run.assert_not_called()

    def test_script_with_embedded_sudo_requires_root_grant(self):
        """Embedded sudo in a script still requires the root_access grant."""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_script",
                "payload": {"data": {"script": "echo ready\nsudo id"}},
            },
            {**ALLOW_ALL, "root_access": False},
        )
        assert result["status"] == "failed"
        assert "root_access" in result["result"]["error"]

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_run_command_windows_no_sudo(self, run, elev, system):
        """On Windows run_command runs without a sudo prefix."""
        system.return_value = "Windows"
        elev.is_elevation_supported.return_value = False
        elev.elevated_exec_argv.return_value = None
        run.return_value.returncode = 0
        run.return_value.stdout = "hello\n"
        run.return_value.stderr = ""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_command",
                "payload": {"data": {"command": "echo hello"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        assert run.call_args.args[0] == ["echo", "hello"]

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_restart_windows_uses_shutdown_exe(self, run, elev, system):
        """On Windows restart uses the shutdown.exe tool directly."""
        system.return_value = "Windows"
        elev.is_elevation_supported.return_value = False
        elev.elevated_command_argv.return_value = None
        run.return_value.returncode = 0
        run.return_value.stdout = ""
        run.return_value.stderr = ""
        result = process_command(
            {"command_id": "c1", "command_type": "restart"}, ALLOW_ALL
        )
        assert result["status"] == "completed"
        assert run.call_args.args[0][0] == "shutdown"
        assert "/r" in run.call_args.args[0]

    @patch("homepot.agent.utils.command_poller.os.name", "nt")
    @patch("homepot.agent.utils.command_poller.platform.system")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    @patch("homepot.agent.utils.command_poller.subprocess.run")
    def test_script_windows_uses_powershell(self, run, elev, system):
        """On Windows scripts run through PowerShell, not /bin/sh."""
        system.return_value = "Windows"
        elev.is_elevation_supported.return_value = False
        elev.elevated_exec_argv.return_value = None
        run.return_value.returncode = 0
        run.return_value.stdout = ""
        run.return_value.stderr = ""
        result = process_command(
            {
                "command_id": "c1",
                "command_type": "run_script",
                "payload": {"data": {"script": "Get-Date"}},
            },
            ALLOW_ALL,
        )
        assert result["status"] == "completed"
        argv = run.call_args.args[0]
        assert argv[0] == "powershell"
        assert run.call_args.kwargs["input"] == "Get-Date"


class TestBootstrapWingetScript:
    """bootstrap_winget must only install App Installer when winget is missing."""

    @patch("homepot.agent.utils.command_poller._is_windows_platform", return_value=True)
    @patch("homepot.agent.utils.command_poller.os.name", "posix")
    @patch("homepot.agent.utils.command_poller.elevation_util")
    def test_install_path_is_in_else_branch(self, elev, _is_win):
        """Download/install runs only when winget is absent, without an early exit."""
        elev.is_elevation_installed.return_value = True
        elev.is_provisioned.return_value = True
        elev.is_windows_task_stale.return_value = False
        elev.run_elevated.return_value = {
            "ok": True,
            "exit_code": 0,
            "stdout": "winget ready",
            "stderr": "",
        }

        result = _run_bootstrap_winget({"timeout_seconds": 30})

        assert result["status"] == "completed"
        script = elev.run_elevated.call_args.args[1]
        else_at = script.index("} else {")
        assert script.index("winget already available") < else_at
        assert script.index("Invoke-WebRequest") > else_at
        assert script.index("Add-AppxPackage") > else_at
        # Never exit the script: that also exits the elevated helper before it
        # can write its result file.
        assert "exit" not in script.lower()
        assert script.rstrip().endswith('Write-Output "winget ready: $wingetExe"')


class TestBuildStatusUpdatePayload:
    """Tests for ``build_status_update_payload``."""

    def test_minimal_payload(self):
        """Payload with just command_id and status."""
        payload = build_status_update_payload("c1", "completed")
        assert payload["status"] == "completed"
        assert "executed_at" in payload
        datetime.fromisoformat(payload["executed_at"])  # must be parseable

    def test_payload_with_result(self):
        """Payload includes result dict when provided."""
        payload = build_status_update_payload("c1", "completed", {"message": "done"})
        assert payload["status"] == "completed"
        assert payload["result"] == {"message": "done"}

    def test_payload_without_result(self):
        """Payload omits result key when not provided."""
        payload = build_status_update_payload("c1", "failed")
        assert "result" not in payload


class TestStatusRequest:
    """Tests for the ``status_request`` command and status report builder."""

    def test_status_request_is_supported(self):
        """The backend accepts the status_request command type."""
        assert "status_request" in COMMAND_TYPES

    def test_status_request_requires_no_permission(self):
        """A status check is read-only and needs no device permission grant."""
        assert required_permissions_for_command("status_request") == []

    def test_build_status_report_returns_snapshot(self):
        """The report contains the expected live device fields."""
        report = build_status_report(
            {
                "device_id": "DEVICE-TEST-0001",
                "device_name": "test-pos",
                "device_type": "pos_terminal",
                "os_details": "macOS 14",
            }
        )
        assert report["device_id"] == "DEVICE-TEST-0001"
        assert report["device_name"] == "test-pos"
        assert report["status"] == "online"
        assert report["connectivity_state"] == "online"
        assert isinstance(report["uptime_seconds"], int)
        assert isinstance(report["cpu_usage"], float)
        assert isinstance(report["memory_usage"], float)
        assert isinstance(report["disk_usage"], float)
        assert "hostname" in report
        assert "timestamp" in report
        # firmware_version comes from the host when the local agent config does
        # not carry one (previously it was always an empty string).
        assert report["firmware_version"]
        # Network data-layer fields are always present (None when unavailable).
        assert "network_download_bytes_s" in report
        assert "network_upload_bytes_s" in report
        assert "active_connections" in report
        assert "wifi_signal_dbm" in report
        assert "wifi_link_rate_mbps" in report

    def test_signal_percent_to_dbm_approximation(self):
        """Windows signal percentages map to the documented dBm approximation."""
        assert _signal_percent_to_dbm(100.0) == -50.0
        assert _signal_percent_to_dbm(20.0) == -90.0
        assert _signal_percent_to_dbm(0.0) == -100.0

    def test_get_wifi_signal_info_returns_shape(self):
        """The Wi-Fi signal helper returns a dict with the expected keys."""
        info = get_wifi_signal_info()
        assert set(info.keys()) == {"signal_dbm", "link_rate_mbps"}
        assert info["signal_dbm"] is None or isinstance(info["signal_dbm"], float)
        assert info["link_rate_mbps"] is None or isinstance(
            info["link_rate_mbps"], float
        )

    def test_get_active_connections_returns_count_or_none(self):
        """The active-connection helper returns an int count or None."""
        count = get_active_connections()
        assert count is None or isinstance(count, int)

    def test_ttl_cache_memoizes_within_window(self):
        """A cached collector runs once for repeated calls within the TTL."""
        calls = []

        @_ttl_cache
        def fake_sensor():
            calls.append(1)
            return {"value": len(calls)}

        # Populate the cache
        first = fake_sensor()
        second = fake_sensor()
        # Both calls within the TTL must return the same cached object.
        assert first == second == {"value": 1}
        assert len(calls) == 1

    def test_ttl_cache_refreshes_after_expiry(self):
        """A cached collector re-runs once the TTL has elapsed."""
        calls = []

        @_ttl_cache
        def fake_sensor():
            calls.append(1)
            return {"value": len(calls)}

        fake_sensor()
        # Force the cached entry to be stale by ageing its timestamp.
        key = f"{fake_sensor.__module__}.{fake_sensor.__qualname__}"
        _sensor_cache[key] = (0.0, _sensor_cache[key][1])
        fake_sensor()
        assert len(calls) == 2
        # Clean up so other tests start fresh.
        _sensor_cache.pop(key, None)


class TestMacOSCollectors:
    """Tests for macOS parity with Windows status/telemetry collectors."""

    AIRPORT_JSON = json.dumps(
        {
            "SPAirPortDataType": [
                {
                    "spairport_airport_interfaces": [
                        {
                            "_name": "awdl0",
                            "spairport_current_network_information": {
                                "spairport_network_type": (
                                    "spairport_network_type_station"
                                )
                            },
                        },
                        {
                            "_name": "en0",
                            "spairport_status_information": (
                                "spairport_status_connected"
                            ),
                            "spairport_current_network_information": {
                                "_name": "<redacted>",
                                "spairport_network_channel": "40 (5GHz, 160MHz)",
                                "spairport_network_rate": 2401,
                                "spairport_signal_noise": "-31 dBm / -93 dBm",
                            },
                        },
                    ]
                }
            ]
        }
    )

    def test_parse_macos_default_interface(self):
        """Default route output maps to the active BSD interface."""
        assert (
            _parse_macos_default_interface("   route to: default\ninterface: en0\n")
            == "en0"
        )
        assert _parse_macos_default_interface("") is None

    def test_parse_macos_hardware_ports(self):
        """Hardware port listings map devices to Wi-Fi and Ethernet."""
        ports = _parse_macos_hardware_ports(
            "Hardware Port: Ethernet Adapter (en4)\n"
            "Device: en4\n"
            "Ethernet Address: aa:bb:cc:dd:ee:ff\n\n"
            "Hardware Port: Wi-Fi\n"
            "Device: en0\n"
            "Ethernet Address: 11:22:33:44:55:66\n"
        )
        assert ports == {"en4": "Ethernet Adapter (en4)", "en0": "Wi-Fi"}

    def test_parse_macos_airport_json_signal_and_band(self):
        """system_profiler JSON yields RSSI, link rate, channel, and band."""
        info = _parse_macos_airport_json(self.AIRPORT_JSON)
        assert info["connected_interface"] == "en0"
        assert info["interfaces"] == ["awdl0", "en0"]
        assert info["signal_dbm"] == -31.0
        assert info["link_rate_mbps"] == 2401.0
        assert info["channel"] == 40
        assert info["band"] == "5GHz"
        # macOS privacy redaction must not leak as a literal SSID.
        assert info["ssid"] is None

    def test_parse_macos_airport_json_accepts_visible_ssid(self):
        """When macOS exposes the SSID, it is parsed for the Live Logs line."""
        raw = self.AIRPORT_JSON.replace('"<redacted>"', '"CafeWiFi"')
        assert _parse_macos_airport_json(raw)["ssid"] == "CafeWiFi"

    def test_parse_macos_powermetrics_cpu(self):
        """Powermetrics cluster frequencies map to current and max MHz."""
        current, maximum = _parse_macos_powermetrics_cpu(
            "E-Cluster HW active frequency: 1566 MHz\n"
            "E-Cluster HW active residency: 25.32% (1020 MHz: 9.1% "
            "2592 MHz: 0%)\n"
            "P1-Cluster HW active frequency: 3208 MHz\n"
            "P1-Cluster HW active residency: 33.50% (1260 MHz: 8.4% "
            "4512 MHz: 10%)\n"
        )
        assert current == 3208.0
        assert maximum == 4512.0

    def test_macos_network_reports_wifi_not_unknown(self, monkeypatch):
        """The macOS collector detects Wi-Fi via default route and hardware port."""
        _sensor_cache.clear()
        monkeypatch.setattr(cp.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cp, "_is_windows_platform", lambda: False)
        monkeypatch.setattr(
            cp,
            "_macos_airport_info",
            lambda: {
                "interfaces": ["en0"],
                "connected_interface": "en0",
                "ssid": None,
                "signal_dbm": -31.0,
                "link_rate_mbps": 2401.0,
                "channel": 40,
                "band": "5GHz",
            },
        )
        monkeypatch.setattr(cp, "_macos_default_interface", lambda: "en0")
        monkeypatch.setattr(cp, "_macos_hardware_ports", lambda: {"en0": "Wi-Fi"})
        try:
            info = get_network_connection_info()
        finally:
            _sensor_cache.clear()
        assert info["connection_type"] == "wifi"
        assert info["interface"] == "en0"

    def test_macos_battery_health_uses_raw_capacity(self, monkeypatch):
        """Apple Silicon MaxCapacity=100 must not report 1.6% health."""
        _sensor_cache.clear()
        monkeypatch.setattr(cp.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cp, "_is_windows_platform", lambda: False)

        class _Out:
            stdout = (
                '  "MaxCapacity" = 100\n'
                '  "CycleCount" = 89\n'
                '  "BatteryData" = {"AppleRawMaxCapacity"=6061,'
                '"DesignCapacity"=6249,"MaxCapacity"=100}\n'
            )

        monkeypatch.setattr(cp.subprocess, "run", lambda *a, **k: _Out())
        try:
            health = get_battery_health()
        finally:
            _sensor_cache.clear()
        assert health["battery_soh_percent"] == 97.0
        assert health["battery_cycle_count"] == 89
        assert health["source"] == "ioreg"

    def test_macos_cpu_speed_falls_back_to_powermetrics(self, monkeypatch):
        """Apple Silicon CPU speed comes from powermetrics when root."""
        _sensor_cache.clear()
        monkeypatch.setattr(cp.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(cp, "_is_windows_platform", lambda: False)
        monkeypatch.setattr(cp.psutil, "cpu_freq", lambda: None, raising=False)

        class _Out:
            stdout = ""

        monkeypatch.setattr(cp.subprocess, "run", lambda *a, **k: _Out())
        monkeypatch.setattr(cp, "_macos_powermetrics_cpu", lambda: (3208.0, 4512.0))
        try:
            assert get_cpu_speed() == 3208.0
            assert get_cpu_max_speed_mhz() == 4512.0
        finally:
            _sensor_cache.clear()


class TestCommandRouting:
    """Tests for the agent's IPC/app command routing (service mode)."""

    def test_app_mode_routes_only_app_commands(self):
        """Service mode hands update/rollback/notify to the app, runs the rest."""
        app_types = {
            "update_app",
            "rollback_app",
            "notify_user",
            "lock_screen",
            "start_program",
            "stop_program",
            "run_command_unprivileged",
        }
        for command_type in COMMAND_TYPES:
            routed = should_route_command_to_ipc(command_type, "app")
            assert routed is (command_type in app_types), command_type

    def test_app_mode_executes_os_commands_locally(self):
        """OS commands are not routed to the app under the SYSTEM service."""
        for command_type in (
            "run_command",
            "run_script",
            "health_check",
            "restart",
            "set_app_policy",
            "collect_support_bundle",
            "list_drives",
            "install_program",
        ):
            assert not should_route_command_to_ipc(command_type, "app"), command_type
        assert should_route_command_to_ipc("run_command_unprivileged", "app")

    def test_ipc_mode_routes_everything_but_local_types(self):
        """Default mode keeps the existing non-root routing behaviour."""
        local_types = {"run_command", "run_script", "status_request", "restart_agent"}
        for command_type in COMMAND_TYPES:
            routed = should_route_command_to_ipc(command_type, "ipc")
            assert routed is (command_type not in local_types), command_type

    def test_ipc_mode_routes_app_commands(self):
        """App-dependent commands also go through IPC in default mode."""
        for command_type in ("update_app", "rollback_app", "notify_user"):
            assert should_route_command_to_ipc(command_type, "ipc"), command_type

    def test_unknown_consumer_falls_back_to_ipc(self):
        """An unrecognised mode behaves like the existing default."""
        for mode in ("", "bogus"):
            assert should_route_command_to_ipc("update_app", mode)
            assert not should_route_command_to_ipc("run_command", mode)

    def test_app_executed_types_remain_permission_gated(self):
        """Routing never bypasses the permission gate: every type needs a grant."""
        for command_type in APP_EXECUTED_COMMAND_TYPES:
            assert required_permissions_for_command(command_type), command_type


class TestPushWakeupListener:
    """Tests for ``PushWakeupListener``."""

    def test_creates_event(self):
        """Listener creates an asyncio Event."""
        listener = PushWakeupListener("dev-1")
        assert listener.wake_event is not None

    def test_event_cleared_by_default(self):
        """Wake event is not set by default."""
        listener = PushWakeupListener("dev-1")
        assert not listener.wake_event.is_set()

    def test_stop_without_start_does_not_raise(self):
        """Calling stop without start does not raise."""
        import asyncio

        listener = PushWakeupListener("dev-1")
        asyncio.run(listener.stop())

    def test_simulated_mode_when_no_mqtt_host(self):
        """Listener logs simulated mode when no MQTT host is configured."""
        import asyncio

        listener = PushWakeupListener("dev-1")
        # Should not raise when MQTT is not configured
        asyncio.run(listener.start())
        asyncio.run(listener.stop())

    def test_mqtt_device_topic_format(self):
        """Device topic follows expected format."""
        listener = PushWakeupListener("dev-42")
        assert listener._topic == "devices/dev-42/commands"

    def test_custom_topic_prefix(self):
        """Topic prefix can be customised."""
        listener = PushWakeupListener("dev-1", topic_prefix="custom")
        assert listener._topic == "custom/dev-1/commands"
