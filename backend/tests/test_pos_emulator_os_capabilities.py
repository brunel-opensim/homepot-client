"""Tests for POS emulator OS identity and derived permissions.

The POS emulators are thin wrappers around the shared parameterized engine in
``emulators/pos_engine.py``; each OS only overrides identity defaults
(``os_details``, mock MAC/hostname). This test suite verifies that the engine
carries the OS identity through **both** the CLI-only and ``--config`` paths so
that OS-specific capability maps are honoured (e.g. Android must not report
``root_access``).

Covered:
- derive_os_capabilities() for Linux, Android, Windows, iOS
- derive_push_channel() for FCM/WNS/APNs and polling-only OSes
- push registration hooks (channel + token) on the engine and status report
- CLI-only launch defaulting from an emulator's identity defaults (Android)
- CLI-only launch without defaults (plain Linux defaults)
- --config path honouring the config's os_details
- --os-details CLI override taking precedence over the config value
"""

from pathlib import Path
import sys

import pytest

EMULATORS_DIR = Path(__file__).resolve().parents[2] / "emulators"
sys.path.insert(0, str(EMULATORS_DIR))

import android_pos_emulator  # noqa: E402
import ios_pos_emulator  # noqa: E402
import linux_pos_emulator  # noqa: E402
import macos_pos_emulator  # noqa: E402
import pos_engine as emu  # noqa: E402
import windows_pos_emulator  # noqa: E402


def test_command_wakeup_sets_wake_event():
    """A command_wakeup push makes the command loop poll immediately."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg.os_details = "Android 14"
    eng = emu.POSEmulator(cfg)
    eng._device_id = "device-test-001"
    eng._api_key = "api-key-test"

    async def deliver():
        eng._http = AsyncMock()
        eng._http.post.return_value = SimpleNamespace(status_code=200)
        eng._report_push_log = AsyncMock()
        await eng._deliver_push(
            {
                "message_id": "m1",
                "payload": {
                    "title": "",
                    "body": "",
                    "data": {"type": "command_wakeup", "device_id": "d"},
                },
            }
        )
        return eng._command_wake_event.is_set()

    assert asyncio.run(deliver())


def test_regular_push_does_not_wake_command_loop():
    """A non-wake-up push leaves the command loop on its own interval."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg.os_details = "Android 14"
    eng = emu.POSEmulator(cfg)
    eng._device_id = "device-test-001"
    eng._api_key = "api-key-test"

    async def deliver():
        eng._http = AsyncMock()
        eng._http.post.return_value = SimpleNamespace(status_code=200)
        eng._report_push_log = AsyncMock()
        await eng._deliver_push(
            {"message_id": "m2", "payload": {"title": "Hello", "body": "World"}}
        )
        return eng._command_wake_event.is_set()

    assert not asyncio.run(deliver())


def test_final_offline_heartbeat_sends_online_false():
    """The shutdown heartbeat marks the device OFFLINE on the backend."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg.os_details = "Android 14"
    eng = emu.POSEmulator(cfg)
    eng._device_id = "device-test-001"
    eng._api_key = "api-key-test"

    async def send():
        eng._http = AsyncMock()
        eng._http.post.return_value = SimpleNamespace(status_code=200)
        await eng._send_final_offline_heartbeat()
        return eng._http.post.await_args

    call = asyncio.run(send())
    assert call.args[0].endswith("/agent/heartbeat")
    assert call.kwargs["json"]["online"] is False
    assert call.kwargs["json"]["device_id"] == "device-test-001"


@pytest.mark.parametrize(
    ("os_details", "expected_root_access", "expected_network_monitoring"),
    [
        ("Linux 6.8.0 (Debian 12)", True, True),
        ("Android 14", False, True),
        ("Windows 11", True, True),
        ("iOS", False, True),
        ("", False, False),
    ],
)
def test_derive_os_capabilities(
    os_details, expected_root_access, expected_network_monitoring
):
    """Every supported OS maps to the right root-access and monitoring flags."""
    caps = emu.derive_os_capabilities(os_details)
    assert caps["root_access"] is expected_root_access
    assert caps["network_monitoring"] is expected_network_monitoring


@pytest.mark.parametrize(
    ("os_details", "expected_push_channel"),
    [
        ("Android 14", "fcm"),
        ("Windows 11", "wns"),
        ("iOS 17", "apns"),
        ("iPadOS 17", "apns"),
        ("Linux 6.8.0 (Debian 12)", None),
        ("macOS 14", None),
        ("", None),
    ],
)
def test_derive_push_channel(os_details, expected_push_channel):
    """Push-capable OSes pick FCM/WNS/APNs; desktop runtimes stay polling-only."""
    assert emu.derive_push_channel(os_details) is expected_push_channel


@pytest.mark.parametrize(
    ("os_details", "expected_channel"),
    [
        ("Android 14", "fcm"),
        ("Windows 11", "wns"),
        ("iOS 26", "apns"),
        ("Linux 6.8.0 (Debian 12)", None),
    ],
)
def test_derive_push_channel_and_token_for_os(os_details, expected_channel):
    """The engine hooks expose a synthetic token only for push-capable OSes."""
    if expected_channel is None:
        cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
        cfg.os_details = os_details
        eng = emu.POSEmulator(cfg)
        assert eng.push_channel is None
        assert eng.push_token is None
        assert eng._push_delivery_note("restart") is None
        return
    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg.os_details = os_details
    eng = emu.POSEmulator(cfg)
    assert eng.push_channel is expected_channel
    assert eng.push_token is not None
    if expected_channel == "wns":
        assert "://" in eng.push_token
        host = eng.push_token.split("://")[1]
        assert host.startswith("wns.")
    else:
        assert eng.push_token.startswith(expected_channel)
    note = eng._push_delivery_note("restart")
    assert note is not None
    assert expected_channel in note.lower()


def test_push_token_stability_within_engine():
    """Re-instantiating for the same OS regenerates a fresh token."""
    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg.os_details = "Android 14"
    token_a = emu.POSEmulator(cfg).push_token
    cfg2 = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg2.os_details = "Android 14"
    token_b = emu.POSEmulator(cfg2).push_token
    assert token_a != token_b


def test_android_cli_only_defaults_to_android_os():
    """The pure-CLI path must pick up an emulator's Android identity defaults."""
    cfg = emu.build_config(
        emu.parse_args([], defaults=android_pos_emulator.ANDROID_DEFAULTS),
        defaults=android_pos_emulator.ANDROID_DEFAULTS,
    )
    assert cfg.os_details == "Android 14"
    caps = emu.derive_os_capabilities(cfg.os_details)
    assert caps["root_access"] is False
    assert caps["process_monitoring"] is True


def test_cli_only_defaults_to_linux_when_no_defaults_provided():
    """Without an emulator's defaults, the engine keeps its Linux baseline."""
    cfg = emu.build_config(emu.parse_args([]), defaults=None)
    assert cfg.os_details == "Linux 6.8.0 (Debian 12)"
    assert emu.derive_os_capabilities(cfg.os_details)["root_access"] is True


@pytest.mark.parametrize(
    ("module", "defaults_name", "expected_os", "expected_type", "expected_root"),
    [
        (
            linux_pos_emulator,
            "LINUX_DEFAULTS",
            "Linux 6.8.0 (Debian 12)",
            "pos_terminal",
            True,
        ),
        (android_pos_emulator, "ANDROID_DEFAULTS", "Android 14", "pos_terminal", False),
        (windows_pos_emulator, "WINDOWS_DEFAULTS", "Windows 11", "pos_terminal", True),
        (macos_pos_emulator, "MACOS_DEFAULTS", "macOS 14", "pos_terminal", True),
        (ios_pos_emulator, "IOS_DEFAULTS", "iOS 17", "tablet", False),
    ],
)
def test_os_wrapper_identity_defaults(
    module, defaults_name, expected_os, expected_type, expected_root
):
    """Each OS wrapper's CLI-only path carries its identity and capability map."""
    defaults = getattr(module, defaults_name)
    cfg = emu.build_config(emu.parse_args([], defaults=defaults), defaults=defaults)
    assert cfg.os_details == expected_os
    assert cfg.device_type == expected_type
    caps = emu.derive_os_capabilities(cfg.os_details)
    assert caps["root_access"] is expected_root

    # iOS is the most restricted: network monitoring only.
    if defaults_name == "IOS_DEFAULTS":
        assert caps["process_monitoring"] is False
        assert caps["filesystem_access"] is False
        assert caps["network_monitoring"] is True
    elif defaults_name in (
        "LINUX_DEFAULTS",
        "ANDROID_DEFAULTS",
        "WINDOWS_DEFAULTS",
        "MACOS_DEFAULTS",
    ):
        assert caps["process_monitoring"] is True
        assert caps["filesystem_access"] is True


def test_config_file_honours_android_os_details(tmp_path):
    """The --config path must carry the config's os_details into capabilities."""
    config_file = tmp_path / "android.json"
    config_file.write_text(
        '{"site_id": "site-1", "bootstrap_key": "k", '
        '"device_name": "android-pos-emulator-1", "os_details": "Android 14"}'
    )
    cfg = emu.build_config(
        emu.parse_args(["--config", str(config_file)]),
        defaults=android_pos_emulator.ANDROID_DEFAULTS,
    )
    assert cfg.os_details == "Android 14"
    assert emu.derive_os_capabilities(cfg.os_details)["root_access"] is False


def test_os_details_cli_flag_overrides_config(tmp_path):
    """--os-details on the CLI must override the config-file value."""
    config_file = tmp_path / "linux.json"
    config_file.write_text(
        '{"site_id": "site-1", "bootstrap_key": "k", '
        '"device_name": "device-1", "os_details": "Linux 6.8.0 (Debian 12)"}'
    )
    cfg = emu.build_config(
        emu.parse_args(["--config", str(config_file), "--os-details", "Android 14"]),
        defaults=None,
    )
    assert cfg.os_details == "Android 14"
    assert emu.derive_os_capabilities(cfg.os_details)["root_access"] is False


def test_status_log_omits_graph_metrics():
    """The emulator Live Logs line leaves CPU/mem/disk/latency to the graphs."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg.os_details = "Android 14"
    eng = emu.POSEmulator(cfg)
    eng._device_id = "device-test-001"
    eng._api_key = "api-key-test"
    report = eng._status_report()

    async def send():
        eng._http = AsyncMock()
        eng._http.post.return_value = SimpleNamespace(status_code=200)
        await eng._report_status_log(report)
        return eng._http.post.await_args

    call = asyncio.run(send())
    message = call.kwargs["json"]["message"]
    assert "cpu" not in message
    assert "mem" not in message
    assert "disk" not in message
    assert "net" not in message
    assert "uptime" in message
    assert cfg.mock_firmware in message
    assert cfg.mock_ip in message


def test_emulator_android_manage_commands_use_manage_access():
    """Android emulator follows the canonical manage_access override list."""
    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg.os_details = "Android 14"
    eng = emu.POSEmulator(cfg)
    eng._granted = {key: False for key in emu.ALL_PERMISSION_KEYS}
    eng._granted["manage_access"] = True

    for command_type in (
        "update_app",
        "rollback_app",
        "restart",
        "restart_agent",
        "update_config",
        "run_command_unprivileged",
    ):
        assert eng._permission_denial(command_type, {}) is None

    assert (
        eng._permission_denial("run_command", {})
        == "Command 'run_command' is not supported on Android (supported OS: "
        "Linux, macOS, Windows)"
    )

    eng._granted["manage_access"] = False
    for command_type in ("update_app", "rollback_app", "run_command_unprivileged"):
        assert (
            eng._permission_denial(command_type, {})
            == f"Permission denied: manage_access not granted for '{command_type}'"
        )


def test_emulator_desktop_update_commands_still_require_root():
    """Desktop emulators keep update/rollback gated on root_access."""
    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    eng = emu.POSEmulator(cfg)
    eng._granted = {key: False for key in emu.ALL_PERMISSION_KEYS}
    eng._granted["manage_access"] = True

    assert (
        eng._permission_denial("update_app", {})
        == "Permission denied: root_access not granted for 'update_app'"
    )
    eng._granted["root_access"] = True
    assert eng._permission_denial("update_app", {}) is None


def _linux_engine() -> emu.POSEmulator:
    """Build a deterministic Linux emulator engine for command tests."""
    cfg = emu.build_config(
        emu.parse_args([], defaults=linux_pos_emulator.LINUX_DEFAULTS),
        defaults=linux_pos_emulator.LINUX_DEFAULTS,
    )
    cfg.command_failure_rate = 0.0
    eng = emu.POSEmulator(cfg)
    eng._granted = {key: False for key in emu.ALL_PERMISSION_KEYS}
    eng._granted["root_access"] = True
    eng._granted["command_execution"] = True
    eng._granted["process_monitoring"] = True
    eng._granted["network_monitoring"] = True
    return eng


def test_linux_emulator_direct_connect_is_root_gated():
    """Linux emulator requires root_access for both shell paths."""
    eng = _linux_engine()
    for command_type in (
        "run_command",
        "run_script",
        "run_command_unprivileged",
    ):
        assert eng._permission_denial(command_type, {}) is None

    eng._granted["root_access"] = False
    eng._granted["manage_access"] = True
    for command_type in (
        "run_command",
        "run_script",
        "run_command_unprivileged",
    ):
        assert (
            eng._permission_denial(command_type, {})
            == f"Permission denied: root_access not granted for '{command_type}'"
        )


@pytest.mark.parametrize(
    "command_type",
    [
        "set_wifi_policy",
        "set_screen_lock_policy",
        "install_program",
        "uninstall_program",
        "list_installed_programs",
        "update_program",
        "upgrade_all_programs",
        "bootstrap_winget",
    ],
)
def test_linux_emulator_rejects_unsupported_commands(command_type):
    """Linux emulator fails closed for Windows/Android-only commands."""
    eng = _linux_engine()
    error = eng._permission_denial(command_type, {})
    assert error is not None
    assert "is not supported on Linux" in error


def test_linux_emulator_simulates_direct_connect_shell():
    """Linux shell commands return the agent stdout/stderr result shape."""
    eng = _linux_engine()
    user = eng._simulate_command_result(
        "run_command_unprivileged",
        payload={"data": {"command": "id\nhostname\nuname -a", "timeout_seconds": 300}},
    )
    assert user["status"] == "completed"
    result = user["result"]
    assert result["exit_code"] == 0
    assert "uid=1000(pos)" in result["stdout"]
    assert "linux-pos-001" in result["stdout"]
    assert "Linux" in result["stdout"] and "x86_64 GNU/Linux" in result["stdout"]
    assert result["stderr"] == ""
    assert result["truncated"] is False

    root = eng._simulate_command_result(
        "run_command", payload={"data": {"command": "id"}}
    )
    assert root["status"] == "completed"
    assert "uid=0(root)" in root["result"]["stdout"]

    missing = eng._simulate_command_result(
        "run_command_unprivileged",
        payload={"data": {"command": "definitely-not-a-command"}},
    )
    assert missing["status"] == "failed"
    assert missing["result"]["exit_code"] == 127
    assert "not found" in missing["result"]["stderr"]


def test_linux_emulator_service_commands_use_systemctl():
    """Linux service commands validate input and describe systemctl calls."""
    eng = _linux_engine()
    restart = eng._simulate_command_result(
        "restart_service", payload={"data": {"service_name": "cron"}}
    )
    assert restart["status"] == "completed"
    assert restart["result"]["command_executed"] == "systemctl restart 'cron'"

    missing = eng._simulate_command_result("restart_service", payload={"data": {}})
    assert missing["status"] == "failed"

    enable = eng._simulate_command_result(
        "set_service_state",
        payload={"data": {"service_name": "cron", "action": "enable"}},
    )
    assert enable["status"] == "completed"
    assert enable["result"]["command_executed"] == "systemctl enable 'cron'"

    invalid = eng._simulate_command_result(
        "set_service_state",
        payload={"data": {"service_name": "cron", "action": "bounce"}},
    )
    assert invalid["status"] == "failed"


def test_linux_emulator_linux_specific_command_outputs():
    """Linux outputs use systemd/journalctl/loginctl and the real result shapes."""
    eng = _linux_engine()
    processes = eng._simulate_command_result("list_processes", payload={"data": {}})
    result = processes["result"]
    assert result["count"] == len(result["processes"])
    names = {p["name"] for p in result["processes"]}
    assert "systemd" in names
    assert "launchd" not in names
    assert all("memory" in p and "mem" not in p for p in result["processes"])

    connections = eng._simulate_command_result(
        "list_connections", payload={"data": {"filter_state": "ESTABLISHED"}}
    )
    assert connections["result"]["count"] == 2
    assert all(
        set(row) == {"pid", "status", "laddr", "raddr"}
        for row in connections["result"]["connections"]
    )
    assert all(
        row["status"] == "ESTABLISHED" for row in connections["result"]["connections"]
    )

    drives = eng._simulate_command_result("list_drives", payload={"data": {}})
    assert drives["result"]["count"] == len(drives["result"]["drives"])
    assert drives["result"]["drives"][0]["mountpoint"] == "/"

    sessions = eng._simulate_command_result("list_sessions", payload={"data": {}})
    assert sessions["result"]["count"] == 1
    assert sessions["result"]["sessions"][0]["user"] == "pos"

    scan = eng._simulate_command_result("scan_filesystem", payload={"data": {}})
    assert scan["result"]["root"] == "/"
    assert scan["result"]["count"] == len(scan["result"]["entries"])
    assert scan["result"]["truncated"] is False
    assert scan["result"]["entries"][0] == {
        "path": "/logs",
        "type": "directory",
        "size": None,
    }
    assert scan["result"]["entries"][1]["path"] == "/config.json"
    assert scan["result"]["entries"][2]["path"] == "/logs/app.log"

    deep = eng._simulate_command_result(
        "scan_filesystem",
        payload={"data": {"path": "/var/lib/homepot", "max_depth": 1}},
    )
    assert [entry["path"] for entry in deep["result"]["entries"]] == [
        "/var/lib/homepot/logs",
        "/var/lib/homepot/config.json",
    ]

    logs = eng._simulate_command_result(
        "tail_system_log", payload={"data": {"lines": 10}}
    )
    assert logs["status"] == "completed"
    assert logs["result"]["count"] == 1
    assert logs["result"]["events"][0]["source"] == "journalctl"
    assert logs["result"]["command_executed"] == ("read recent OS error/warning events")

    lock = eng._simulate_command_result("lock_screen", payload={"data": {}})
    assert lock["result"]["command_executed"] == "loginctl lock-session"
    assert lock["result"]["message"] == "screen locked"

    info = eng._simulate_command_result("get_system_info", payload={"data": {}})
    assert info["result"]["os"] == "Linux"
    assert info["result"]["hostname"] == "linux-pos-001"
    assert "cpu_count" in info["result"]

    battery = eng._simulate_command_result("get_battery_status", payload={"data": {}})
    assert battery["result"]["has_battery"] is True
    assert battery["result"]["percent"] == 87.5


def test_emulator_permission_gating_matches_canonical_matrix():
    """Every command/OS pair follows command_support's support and grants."""
    from homepot.agent.utils import command_support

    os_samples = {
        "linux": "Linux 6.8.0 (Debian 12)",
        "windows": "Windows 11",
        "macos": "macOS 14",
        "android": "Android 14",
        "ios": "iOS 17",
        None: "Unknown OS",
    }
    engines = {}
    for family, os_details in os_samples.items():
        cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
        cfg.os_details = os_details
        engines[family] = emu.POSEmulator(cfg)

    for family, eng in engines.items():
        for command_type in command_support.COMMAND_OS_SUPPORT:
            expected_os_error = command_support.command_os_support_error(
                command_type, family
            )
            expected = expected_os_error
            if expected_os_error is None:
                required = command_support.required_permissions_for_command(
                    command_type, os_family=family
                )
                if required:
                    expected = (
                        "Permission denied: "
                        f"{', '.join(required)} not granted for '{command_type}'"
                    )

            eng._granted = {key: False for key in emu.ALL_PERMISSION_KEYS}
            assert eng._permission_denial(command_type, {}) == expected

            eng._granted = {key: True for key in emu.ALL_PERMISSION_KEYS}
            assert eng._permission_denial(command_type, {}) == expected_os_error


@pytest.mark.parametrize(
    ("command_type", "payload", "expected_status"),
    [
        ("run_command", {"data": {"command": "id"}}, "completed"),
        (
            "run_command_unprivileged",
            {"data": {"command": "id"}},
            "completed",
        ),
        ("run_script", {"data": {"script": "id\nhostname"}}, "completed"),
        ("run_script", {"data": {"script": "   "}}, "failed"),
        ("run_command", {"data": {}}, "failed"),
        (
            "run_command_unprivileged",
            {"data": {"command": "id; not-a-command"}},
            "failed",
        ),
        (
            "run_command_unprivileged",
            {"data": {"command": "definitely-not-a-command"}},
            "failed",
        ),
    ],
)
def test_linux_emulator_shell_validation_and_exit_status(
    command_type, payload, expected_status
):
    """Shell commands validate their source key and report final exit status."""
    eng = _linux_engine()
    result = eng._simulate_command_result(command_type, payload=payload)
    assert result["status"] == expected_status


def test_linux_emulator_shell_truncates_output_at_cap():
    """Simulated shell output is capped and flagged like the real agent."""
    eng = _linux_engine()
    payload = {"data": {"command": "echo " + ("x" * (emu.MAX_COMMAND_OUTPUT + 50))}}
    result = eng._simulate_command_result("run_command", payload=payload)
    assert result["status"] == "completed"
    assert result["result"]["truncated"] is True
    assert len(result["result"]["stdout"]) == emu.MAX_COMMAND_OUTPUT


def test_linux_emulator_shell_supports_common_linux_commands():
    """Common Linux diagnostics return plausible OS output in the shell."""
    eng = _linux_engine()
    result = eng._simulate_command_result(
        "run_command_unprivileged",
        payload={
            "data": {
                "command": (
                    "uname -a\npwd\nwhoami\ncat /etc/os-release\n"
                    "ps\nfree\njournalctl -n 5\nsystemctl status cron"
                )
            }
        },
    )
    assert result["status"] == "completed"
    stdout = result["result"]["stdout"]
    assert "Linux linux-pos-001" in stdout
    assert "/home/pos" in stdout
    assert "uid=1000(pos)" not in stdout  # whoami, not id
    assert "Debian GNU/Linux 12" in stdout
    assert "systemd" in stdout
    assert "Mem:" in stdout
    assert "Simulated warning event" in stdout
    assert "Active: active (running)" in stdout
    assert result["result"]["exit_code"] == 0


def test_linux_emulator_matches_os_specific_command_shapes():
    """Desktop/Android commands use OS-appropriate simulated commands."""
    cases = {
        "Windows 11": ("restart_service", "Restart-Service -Name 'cron'"),
        "macOS 14": ("restart_service", "launchctl kickstart -k 'system/cron'"),
        "Linux 6.8.0 (Debian 12)": ("restart_service", "systemctl restart 'cron'"),
    }
    for os_details, (command_type, expected) in cases.items():
        cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
        cfg.os_details = os_details
        cfg.command_failure_rate = 0.0
        eng = emu.POSEmulator(cfg)
        result = eng._simulate_command_result(
            command_type, payload={"data": {"service_name": "cron"}}
        )
        assert result["status"] == "completed"
        assert result["result"]["command_executed"] == expected
        assert result["result"]["exit_code"] == 0

    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg.os_details = "Android 14"
    cfg.command_failure_rate = 0.0
    android = emu.POSEmulator(cfg)
    shell = android._simulate_command_result(
        "run_command_unprivileged",
        payload={"data": {"command": "id\ngetprop ro.build.version.release"}},
    )
    assert shell["status"] == "completed"
    assert "u0_a235" in shell["result"]["stdout"]
    assert "14" in shell["result"]["stdout"]
    assert shell["result"]["command_executed"] == (
        "id\ngetprop ro.build.version.release"
    )


def test_linux_emulator_policy_and_diagnostic_command_results():
    """Policies, network, bundles, cleanup, and app controls return shapes."""
    eng = _linux_engine()
    net = eng._simulate_command_result(
        "network_test",
        payload={"data": {"host": "example.com", "port": 443}},
    )
    assert net["status"] == "completed"
    assert net["result"]["results"]["dns"]["status"] == "pass"
    assert net["result"]["results"]["tcp"] == {"status": "pass", "port": 443}

    invalid_net = eng._simulate_command_result("network_test", payload={"data": {}})
    assert invalid_net["status"] == "failed"

    alert = eng._simulate_command_result(
        "set_battery_alert", payload={"data": {"threshold_percent": 20}}
    )
    assert alert["result"]["policy_applied"] is True
    assert alert["result"]["threshold_percent"] == 20

    policy = eng._simulate_command_result(
        "set_app_policy",
        payload={"data": {"mode": "blocklist", "apps": [{"name": "demo"}]}},
    )
    assert policy["result"]["apps_configured"] == 1
    assert policy["result"]["policy_applied"] is True

    bundle = eng._simulate_command_result(
        "collect_support_bundle", payload={"data": {}}
    )
    assert bundle["result"]["path"].startswith("/tmp/homepot-support-")  # noqa: S108
    assert bundle["result"]["file_count"] >= 1

    cleanup = eng._simulate_command_result("disk_cleanup", payload={"data": {}})
    assert cleanup["result"]["target"] == "/tmp"  # noqa: S108

    notify = eng._simulate_command_result(
        "notify_user", payload={"data": {"message": "Please reboot"}}
    )
    assert notify["result"]["message"] == "notification sent"

    for command_type, expected in (
        ("restart_agent", "restart initiated"),
        ("update_app", "update initiated"),
        ("rollback_app", "rollback initiated"),
    ):
        result = eng._simulate_command_result(command_type, payload={"data": {}})
        assert result["result"]["message"] == expected

    start = eng._simulate_command_result(
        "start_program", payload={"data": {"path": "/usr/bin/pos"}}
    )
    assert start["result"]["message"] == "program started"
    stop = eng._simulate_command_result(
        "stop_program", payload={"data": {"name": "pos-svc"}}
    )
    assert stop["result"]["killed"] == 1
    assert stop["result"]["pids"] == [1180]

    missing_stop = eng._simulate_command_result(
        "stop_program", payload={"data": {"name": "pos"}}
    )
    assert missing_stop["status"] == "completed"
    assert missing_stop["result"]["message"] == "no matching process"
    assert missing_stop["result"]["killed"] == 0


def _engine_for(os_details: str) -> emu.POSEmulator:
    """Build a deterministic emulator engine for a given OS identity."""
    cfg = emu.build_config(emu.parse_args([], defaults=None), defaults=None)
    cfg.os_details = os_details
    cfg.command_failure_rate = 0.0
    eng = emu.POSEmulator(cfg)
    eng._granted = {key: False for key in emu.ALL_PERMISSION_KEYS}
    if "Android" in os_details:
        eng._granted["manage_access"] = True
    else:
        eng._granted["root_access"] = True
    eng._granted["command_execution"] = True
    eng._granted["process_monitoring"] = True
    eng._granted["network_monitoring"] = True
    eng._granted["filesystem_access"] = True
    return eng


def test_fail_result_preserves_frontend_and_legacy_fields():
    """Failure results carry error/message/summary and command_executed."""
    eng = _linux_engine()
    failure = eng._fail_result("Command failed", "Why it failed", {"detail": 1})
    assert failure == {
        "status": "failed",
        "result": {
            "summary": "Command failed",
            "error": "Why it failed",
            "message": "Why it failed",
            "detail": 1,
        },
    }

    simulated = eng._simulate_command_result("restart_service", payload={"data": {}})
    assert simulated["status"] == "failed"
    assert simulated["result"]["summary"] == "Service restart failed"
    assert simulated["result"]["error"] == "'service_name' is required"
    assert simulated["result"]["message"] == "'service_name' is required"
    assert simulated["result"]["command_executed"] == "systemctl restart ''"


@pytest.mark.parametrize(
    ("source", "expected_status", "expected_stdout", "expected_exit"),
    [
        ("true && echo yes", "completed", "yes\n", 0),
        ("false && echo no", "failed", "", 1),
        ("false || echo recovered", "completed", "recovered\n", 0),
        ("true || echo skipped", "completed", "", 0),
        ("false; echo after", "completed", "after\n", 0),
        ("false || false || echo last", "completed", "last\n", 0),
        (
            "echo start # comment\n# full comment line\necho end",
            "completed",
            "start\nend\n",
            0,
        ),
        ("echo foo#bar", "completed", "foo#bar\n", 0),
        ("echo 'x # y'", "completed", "x # y\n", 0),
        ('echo "a;b && c"', "completed", "a;b && c\n", 0),
        ("echo a\\;b", "completed", "a;b\n", 0),
        ("# only a comment", "completed", "", 0),
        ("echo one\necho two\necho three", "completed", "one\ntwo\nthree\n", 0),
    ],
)
def test_linux_emulator_shell_operator_semantics(
    source, expected_status, expected_stdout, expected_exit
):
    """Simulated shell splitting mirrors /bin/sh statement semantics."""
    eng = _linux_engine()
    result = eng._simulate_command_result(
        "run_command_unprivileged",
        payload={"data": {"command": source}},
    )
    assert result["status"] == expected_status
    assert result["result"]["stdout"] == expected_stdout
    assert result["result"]["exit_code"] == expected_exit
    assert result["result"]["command_executed"] == source


def test_linux_emulator_shell_preserves_original_source_in_audit_text():
    """command_executed keeps the raw submitted shell source."""
    eng = _linux_engine()
    source = "  echo raw  "
    result = eng._simulate_command_result(
        "run_command_unprivileged", payload={"data": {"command": source}}
    )
    assert result["status"] == "completed"
    assert result["result"]["stdout"] == "raw\n"
    assert result["result"]["command_executed"] == source


def test_linux_emulator_shell_rejects_whitespace_only_commands():
    """Whitespace-only commands fail validation at every shell entry point."""
    eng = _linux_engine()
    for command_type, key in (
        ("run_command", "command"),
        ("run_command_unprivileged", "command"),
        ("run_script", "script"),
    ):
        result = eng._simulate_command_result(
            command_type, payload={"data": {key: "  \n  "}}
        )
        assert result["status"] == "failed"
        assert result["result"]["error"] == f"A non-empty '{key}' value is required"


def test_android_deferred_update_and_rollback_results():
    """Android update/rollback ack sent then simulate the terminal result."""
    android = _engine_for("Android 14")
    sent = android._simulate_command_result("update_app", payload={"data": {}})
    assert sent["status"] == "sent"
    assert sent["deferred"] is True
    assert sent["result"]["message"] == "update initiated"
    assert sent["result"]["command_executed"] == (
        "update the User App to the latest release"
    )

    sent_rollback = android._simulate_command_result(
        "rollback_app", payload={"data": {}}
    )
    assert sent_rollback["status"] == "sent"
    assert sent_rollback["deferred"] is True
    assert sent_rollback["result"]["message"] == "rollback initiated"
    assert sent_rollback["result"]["command_executed"] == (
        "roll back the User App to the previous release"
    )

    success = android._deferred_update_terminal_result("update_app")
    assert success == {
        "status": "completed",
        "result": {
            "message": f"Update installed {emu.MOCK_APP_VERSION}",
            "version": emu.MOCK_APP_VERSION,
        },
    }
    rollback = android._deferred_update_terminal_result("rollback_app")
    assert rollback == {
        "status": "completed",
        "result": {
            "message": f"Rollback installed {emu.MOCK_APP_VERSION}",
            "version": emu.MOCK_APP_VERSION,
        },
    }

    android.config.command_failure_rate = 1.0
    failed = android._deferred_update_terminal_result("rollback_app")
    assert failed == {
        "status": "failed",
        "result": {
            "message": "Install failed (status 1: INSTALL_FAILED_INVALID_APK)",
            "version": emu.MOCK_APP_VERSION,
        },
    }

    desktop = _linux_engine()
    completed = desktop._simulate_command_result("update_app", payload={"data": {}})
    assert completed["status"] == "completed"
    assert completed["result"]["message"] == "update initiated"
    assert "deferred" not in completed


def test_android_deferred_update_handler_reports_sent_then_terminal(monkeypatch):
    """The handler PUTs sent first, then the later ApkInstallReceiver result."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    eng = _engine_for("Android 14")
    eng._device_id = "device-android-1"
    eng._api_key = "api-key"
    eng._http = AsyncMock()
    eng._http.post.return_value = SimpleNamespace(status_code=200)
    eng._http.put.return_value = SimpleNamespace(status_code=200)
    eng._refresh_device_permissions = AsyncMock(return_value=True)
    eng._report_command_log = AsyncMock()
    eng._record_push_history = AsyncMock()
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(emu.asyncio, "sleep", fake_sleep)
    asyncio.run(
        eng._handle_command(
            {
                "command_id": "cmd-update-1",
                "command_type": "update_app",
                "payload": {"data": {}},
            }
        )
    )

    assert sleeps == [2, 2]
    post_urls = [call.args[0] for call in eng._http.post.await_args_list]
    assert any(
        url.endswith("/devices/device-android-1/commands/cmd-update-1/ack")
        for url in post_urls
    )
    put_payloads = [call.kwargs["json"] for call in eng._http.put.await_args_list]
    assert put_payloads == [
        {
            "status": "sent",
            "result": {
                "message": "update initiated",
                "command_executed": "update the User App to the latest release",
            },
        },
        {
            "status": "completed",
            "result": {
                "message": f"Update installed {emu.MOCK_APP_VERSION}",
                "version": emu.MOCK_APP_VERSION,
            },
        },
    ]
    assert eng._report_command_log.await_count == 2
    assert eng._record_push_history.await_count == 1


def test_android_deferred_update_handler_reports_terminal_failure(monkeypatch):
    """A failed install updates the deferred command to failed."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    eng = _engine_for("Android 14")
    eng.config.command_failure_rate = 1.0
    eng._device_id = "device-android-1"
    eng._api_key = "api-key"
    eng._http = AsyncMock()
    eng._http.post.return_value = SimpleNamespace(status_code=200)
    eng._http.put.return_value = SimpleNamespace(status_code=200)
    eng._refresh_device_permissions = AsyncMock(return_value=True)
    eng._report_command_log = AsyncMock()
    eng._record_push_history = AsyncMock()

    async def fake_sleep(_seconds):
        return None

    monkeypatch.setattr(emu.asyncio, "sleep", fake_sleep)
    asyncio.run(
        eng._handle_command(
            {
                "command_id": "cmd-rollback-1",
                "command_type": "rollback_app",
                "payload": {"data": {}},
            }
        )
    )
    put_payloads = [call.kwargs["json"] for call in eng._http.put.await_args_list]
    assert put_payloads[0]["status"] == "sent"
    assert put_payloads[1] == {
        "status": "failed",
        "result": {
            "message": "Install failed (status 1: INSTALL_FAILED_INVALID_APK)",
            "version": emu.MOCK_APP_VERSION,
        },
    }


def test_emulator_shell_revalidation_fails_closed_when_permissions_unavailable():
    """Shell commands are rejected before ACK if Manage cannot be confirmed."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    eng = _linux_engine()
    eng._device_id = "device-linux-1"
    eng._api_key = "api-key"
    eng._http = AsyncMock()
    eng._http.put.return_value = SimpleNamespace(status_code=200)
    eng._refresh_device_permissions = AsyncMock(return_value=False)
    eng._simulate_command_result = MagicMock()

    asyncio.run(
        eng._handle_command(
            {
                "command_id": "cmd-shell-1",
                "command_type": "run_command_unprivileged",
                "payload": {"data": {"command": "id"}},
            }
        )
    )
    eng._simulate_command_result.assert_not_called()
    eng._http.post.assert_not_awaited()
    payload = eng._http.put.await_args.kwargs["json"]
    assert payload == {
        "status": "failed",
        "result": {
            "error": (
                "Permission revalidation failed for "
                "'run_command_unprivileged': current Manage grant could not "
                "be confirmed"
            )
        },
    }


def test_emulator_shell_revalidates_and_rejects_revoked_manage():
    """A revoked Manage grant blocks Android Direct Connect shell execution."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    eng = _engine_for("Android 14")
    eng._granted["manage_access"] = False
    eng._device_id = "device-android-1"
    eng._api_key = "api-key"
    eng._http = AsyncMock()
    eng._http.put.return_value = SimpleNamespace(status_code=200)
    eng._refresh_device_permissions = AsyncMock(return_value=True)
    eng._simulate_command_result = MagicMock()

    asyncio.run(
        eng._handle_command(
            {
                "command_id": "cmd-shell-2",
                "command_type": "run_command_unprivileged",
                "payload": {"data": {"command": "id"}},
            }
        )
    )
    eng._refresh_device_permissions.assert_awaited_once()
    eng._simulate_command_result.assert_not_called()
    eng._http.post.assert_not_awaited()
    payload = eng._http.put.await_args.kwargs["json"]
    assert payload["status"] == "failed"
    assert payload["result"]["error"] == (
        "Permission denied: manage_access not granted for " "'run_command_unprivileged'"
    )


def test_android_screen_lock_policy_native_result_shape():
    """Android screen-lock policy mirrors DevicePolicyManager native fields."""
    eng = _engine_for("Android 14")
    result = eng._simulate_command_result(
        "set_screen_lock_policy",
        payload={"data": {"timeout_minutes": 5, "require_password": True}},
    )
    assert result["status"] == "completed"
    body = result["result"]
    assert body["timeout_minutes"] == 5
    assert body["maximum_time_to_lock_ms"] == 300000
    assert body["timeout_method"] == "DevicePolicyManager.setMaximumTimeToLock"
    assert body["password_complexity"] == 65536
    assert body["password_method"] == (
        "DevicePolicyManager.setRequiredPasswordComplexity"
    )
    assert body["require_password"] is True
    assert body["method"] == "DevicePolicyManager screen lock policy"
    assert body["applied"] == {
        "timeout_minutes": 5,
        "require_password": True,
    }
    assert body["policy_applied"] is True
    assert body["platform"] == "Android"
    assert body["policy_path"].endswith("/screen_lock_policy.json")
    assert body["command_executed"] == (
        "DevicePolicyManager.setMaximumTimeToLock / "
        "setRequiredPasswordComplexity (Android)"
    )

    password_off = eng._simulate_command_result(
        "set_screen_lock_policy",
        payload={"data": {"require_password": False}},
    )
    off_body = password_off["result"]
    assert off_body["password_complexity"] == 0
    assert off_body["require_password"] is False
    assert "timeout_minutes" not in off_body
    assert "maximum_time_to_lock_ms" not in off_body
    assert "timeout_method" not in off_body

    timeout_only = eng._simulate_command_result(
        "set_screen_lock_policy",
        payload={"data": {"timeout_minutes": 0}},
    )
    timeout_body = timeout_only["result"]
    assert timeout_body["timeout_minutes"] == 0
    assert timeout_body["maximum_time_to_lock_ms"] == 0
    assert "password_complexity" not in timeout_body
    assert "require_password" not in timeout_body


def test_screen_lock_policy_validation_and_unsupported_hosts():
    """Screen lock policy validates input and fails closed off Windows/Android."""
    linux = _linux_engine()
    missing = linux._simulate_command_result(
        "set_screen_lock_policy", payload={"data": {}}
    )
    assert missing["status"] == "failed"
    assert missing["result"]["error"] == (
        "at least one of timeout_minutes or require_password must be provided"
    )

    bad_type = linux._simulate_command_result(
        "set_screen_lock_policy",
        payload={"data": {"timeout_minutes": "five"}},
    )
    assert bad_type["result"]["error"] == "timeout_minutes must be an integer"

    bad_range = linux._simulate_command_result(
        "set_screen_lock_policy",
        payload={"data": {"timeout_minutes": 1441}},
    )
    assert bad_range["result"]["error"] == (
        "timeout_minutes must be between 0 and 1440"
    )

    linux_result = linux._simulate_command_result(
        "set_screen_lock_policy",
        payload={"data": {"timeout_minutes": 5}},
    )
    assert linux_result["status"] == "failed"
    assert linux_result["result"]["error"] == (
        "set_screen_lock_policy is not supported on Linux; enforced "
        "screen-lock policy is supported on Windows and Android only"
    )

    mac = _engine_for("macOS 14")
    mac_result = mac._simulate_command_result(
        "set_screen_lock_policy",
        payload={"data": {"timeout_minutes": 5}},
    )
    assert mac_result["status"] == "failed"
    assert mac_result["result"]["error"] == (
        "set_screen_lock_policy is not supported on macOS; enforced "
        "screen-lock policy is supported on Windows and Android only"
    )

    windows = _engine_for("Windows 11")
    win_result = windows._simulate_command_result(
        "set_screen_lock_policy",
        payload={"data": {"timeout_minutes": 5, "require_password": False}},
    )
    assert win_result["status"] == "completed"
    assert win_result["result"]["platform"] == "Windows"
    assert win_result["result"]["policy_applied"] is True
    assert win_result["result"]["policy_path"] == (
        "C:\\ProgramData\\Homepot\\screen_lock_policy.json"
    )
    assert win_result["result"]["applied"] == {
        "timeout_minutes": 5,
        "require_password": False,
    }
    assert win_result["result"]["command_executed"] == (
        "configure screen lock timeout and requirements"
    )


def test_android_app_policy_native_shapes_and_errors():
    """Android app policy uses DevicePolicyManager hide/unhide result fields."""
    eng = _engine_for("Android 14")
    blocked = eng._simulate_command_result(
        "set_app_policy",
        payload={
            "data": {
                "mode": "blocklist",
                "apps": [{"package": "com.homepot.phone"}],
            }
        },
    )
    assert blocked["status"] == "completed"
    body = blocked["result"]
    assert body["mode"] == "blocklist"
    assert body["hidden"] == ["com.homepot.phone"]
    assert body["unhidden"] == []
    assert body["failed"] == []
    assert body["hidden_count"] == 1
    assert body["managed_count"] == 1
    assert body["scope"] == "requested_packages"
    assert body["method"] == "DevicePolicyManager.setApplicationHidden"
    assert body["apps_configured"] == 1
    assert body["policy_applied"] is True
    assert body["platform"] == "Android"
    assert body["policy_path"].endswith("/app_policy.json")
    assert body["command_executed"] == (
        "DevicePolicyManager.setApplicationHidden (Android device owner)"
    )

    by_label = eng._simulate_command_result(
        "set_app_policy",
        payload={
            "data": {
                "mode": "blocklist",
                "apps": [{"name": "HOMEPOT Phone"}],
            }
        },
    )
    assert by_label["status"] == "completed"
    assert by_label["result"]["hidden"] == ["com.homepot.phone"]

    allowlist = eng._simulate_command_result(
        "set_app_policy",
        payload={
            "data": {
                "mode": "allowlist",
                "apps": [{"package": "com.homepot.phone"}],
            }
        },
    )
    assert allowlist["status"] == "completed"
    assert allowlist["result"]["hidden"] == []
    assert allowlist["result"]["scope"] == "non_system_user_apps"

    allowlist_other = eng._simulate_command_result(
        "set_app_policy",
        payload={
            "data": {
                "mode": "allowlist",
                "apps": [{"package": "com.example.allowed"}],
            }
        },
    )
    assert allowlist_other["status"] == "completed"
    assert allowlist_other["result"]["hidden"] == ["com.homepot.phone"]

    self_block = eng._simulate_command_result(
        "set_app_policy",
        payload={
            "data": {
                "mode": "blocklist",
                "apps": [{"name": "com.homepot.agent"}],
            }
        },
    )
    assert self_block["status"] == "failed"
    assert self_block["result"]["error"] == (
        "Refusing to hide protected package(s): com.homepot.agent"
    )

    unknown = eng._simulate_command_result(
        "set_app_policy",
        payload={"data": {"mode": "blocklist", "apps": [{"name": "demo"}]}},
    )
    assert unknown["status"] == "failed"
    assert unknown["result"]["error"] == (
        "Unknown Android app(s): demo. Use package names from "
        "List Installed Programs."
    )

    invalid_mode = eng._simulate_command_result(
        "set_app_policy",
        payload={
            "data": {
                "mode": "deny",
                "apps": [{"package": "com.homepot.phone"}],
            }
        },
    )
    assert invalid_mode["status"] == "failed"
    assert invalid_mode["result"]["error"] == (
        "mode must be 'blocklist' or 'allowlist', got 'deny'"
    )

    empty = eng._simulate_command_result(
        "set_app_policy", payload={"data": {"mode": "blocklist", "apps": []}}
    )
    assert empty["status"] == "failed"
    assert empty["result"]["error"] == "apps must be a non-empty list"


def test_android_update_config_shapes_and_failures():
    """Android update_config reports native verification and unsupported keys."""
    eng = _engine_for("Android 14")
    result = eng._simulate_command_result(
        "update_config",
        payload={"data": {"volume": 40, "brightness": 80}},
    )
    assert result["status"] == "completed"
    body = result["result"]
    assert body["message"] == "config update applied"
    assert body["applied_keys"] == ["volume", "brightness"]
    assert body["command_executed"] == (
        "update_config: set volume to 40% (AudioManager.setStreamVolume); "
        "set brightness to 80% "
        "(DevicePolicyManager.setSystemSetting / Settings.System)"
    )
    volume = body["results"]["volume"]
    assert volume == {
        "status": "applied",
        "message": "volume set to 40%",
        "method": "AudioManager.setStreamVolume",
        "verification": {
            "before": 50,
            "after": 40,
            "target": 40,
            "verified": True,
        },
    }
    brightness = body["results"]["brightness"]
    assert brightness == {
        "status": "applied",
        "message": "brightness set to 80%",
        "method": "DevicePolicyManager.setSystemSetting",
        "verification": {
            "before": 50,
            "after": 80,
            "target": 80,
            "verified": True,
        },
    }

    failed = eng._simulate_command_result(
        "update_config",
        payload={"data": {"volume": 150, "brightness": 80}},
    )
    assert failed["status"] == "failed"
    assert failed["result"]["message"] == "config update failed"
    assert failed["result"]["results"]["volume"] == {
        "status": "failed",
        "error": "'percent' must be an integer between 0 and 100",
    }
    assert failed["result"]["results"]["brightness"]["status"] == "applied"

    unsupported = eng._simulate_command_result(
        "update_config",
        payload={"data": {"hostname": "android-pos"}},
    )
    assert unsupported["status"] == "completed"
    assert unsupported["result"]["results"]["hostname"] == {
        "status": "unsupported",
        "message": ("no Android action is defined for 'hostname' (platform: Android)"),
    }

    checksum = "a" * 64
    firmware = eng._simulate_command_result(
        "update_config",
        payload={
            "data": {
                "url": "https://example.com/fw.bin",
                "checksum": "sha256:" + checksum,
                "version": "2.4.0",
            }
        },
    )
    assert firmware["status"] == "completed"
    fw = firmware["result"]["results"]["firmware"]
    assert fw["status"] == "downloaded"
    assert fw["version"] == "2.4.0"
    assert fw["size"] == 1048576
    assert fw["sha256"] == checksum
    assert fw["checksum_verified"] is True
    assert "checksum verified" in fw["message"]
    assert firmware["result"]["applied_keys"] == ["firmware"]
    assert firmware["result"]["command_executed"] == (
        "update_config: download+verify firmware 2.4.0"
    )

    unverified = eng._simulate_command_result(
        "update_config",
        payload={
            "data": {
                "url": "http://example.com/fw.bin",
                "checksum": "not-a-sha",
            }
        },
    )
    assert unverified["status"] == "completed"
    unverified_fw = unverified["result"]["results"]["firmware"]
    assert unverified_fw["checksum_verified"] is False
    assert unverified_fw["sha256"] == "0" * 64
    assert unverified_fw["message"].startswith("firmware downloaded (staged")

    bad_scheme = eng._simulate_command_result(
        "update_config",
        payload={"data": {"url": "ftp://example.com/fw.bin"}},
    )
    assert bad_scheme["status"] == "failed"
    assert bad_scheme["result"]["results"]["firmware"] == {
        "status": "failed",
        "message": "unsupported firmware URL scheme: ftp",
    }

    missing_url = eng._simulate_command_result(
        "update_config", payload={"data": {"url": "   "}}
    )
    assert missing_url["status"] == "failed"
    assert missing_url["result"]["results"]["firmware"]["message"] == (
        "firmware 'url' is required"
    )


@pytest.mark.parametrize(
    "os_details",
    ["Linux 6.8.0 (Debian 12)", "macOS 14"],
)
def test_desktop_update_config_applier_shapes(os_details):
    """Linux/macOS volume/brightness success is exactly {status: applied}."""
    eng = _engine_for(os_details)
    result = eng._simulate_command_result(
        "update_config",
        payload={"data": {"volume": 40, "brightness": 80}},
    )
    assert result["status"] == "completed"
    assert result["result"]["message"] == "config update applied"
    assert result["result"]["applied_keys"] == ["volume", "brightness"]
    assert result["result"]["results"] == {
        "volume": {"status": "applied"},
        "brightness": {"status": "applied"},
    }
    assert result["result"]["command_executed"] == (
        "update_config: set volume to 40% (osascript); "
        "set brightness to 80% (brightness helper)"
    )

    invalid = eng._simulate_command_result(
        "update_config", payload={"data": {"brightness": "abc"}}
    )
    assert invalid["status"] == "failed"
    assert invalid["result"]["message"] == "config update failed"
    invalid_brightness = invalid["result"]["results"]["brightness"]
    assert invalid_brightness["status"] == "error"
    assert "invalid literal for int()" in invalid_brightness["message"]

    unsupported = eng._simulate_command_result(
        "update_config", payload={"data": {"hostname": "device-1"}}
    )
    assert unsupported["status"] == "completed"
    assert unsupported["result"]["results"]["hostname"] == {
        "status": "unsupported",
        "message": "no OS action is defined for this key on this device",
    }


def test_windows_update_config_applier_shapes():
    """Windows volume/brightness include detailed read-back verification."""
    eng = _engine_for("Windows 11")
    result = eng._simulate_command_result(
        "update_config",
        payload={"data": {"volume": 40, "brightness": 80}},
    )
    assert result["status"] == "completed"
    body = result["result"]
    assert body["message"] == "config update applied"
    assert body["command_executed"] == (
        "update_config: set volume to 40% (Core Audio); "
        "set brightness to 80% (Monitor Configuration API)"
    )
    volume = body["results"]["volume"]
    assert volume["status"] == "applied"
    assert volume["message"] == "volume set to 40%"
    assert volume["verification"] == {
        "before": 50,
        "after": 40,
        "target": 40,
        "verified": True,
        "was_muted": False,
        "is_muted_after": False,
    }
    brightness = body["results"]["brightness"]
    assert brightness["status"] == "applied"
    assert brightness["message"] == "brightness set to 80% (via dxva2)"
    assert brightness["exit_code"] == 0
    assert brightness["stdout"] == ""
    assert brightness["stderr"] == ""
    assert brightness["verification"] == {
        "before": 80,
        "after": 80,
        "target": 80,
        "verified": True,
    }

    invalid = eng._simulate_command_result(
        "update_config", payload={"data": {"brightness": "abc"}}
    )
    assert invalid["status"] == "failed"
    assert invalid["result"]["results"]["brightness"]["status"] == "error"

    flat_payload = eng._simulate_command_result("update_config", payload={"volume": 40})
    assert flat_payload["status"] == "completed"
    assert flat_payload["result"]["results"]["volume"]["status"] == "applied"


def test_list_installed_programs_per_os_shapes():
    """Program listings use the Windows/Android result shapes and faults."""
    android = _engine_for("Android 14")
    android_result = android._simulate_command_result(
        "list_installed_programs", payload={"data": {}}
    )
    assert android_result["status"] == "completed"
    a_body = android_result["result"]
    assert a_body["count"] == 2
    assert a_body["scope"] == "launcher_apps"
    assert a_body["command_executed"] == ("PackageManager launcher apps (Android)")
    assert all(
        set(program) == {"name", "package", "version", "location"}
        and program["package"]
        and program["location"]
        for program in a_body["programs"]
    )

    windows = _engine_for("Windows 11")
    win_result = windows._simulate_command_result(
        "list_installed_programs", payload={"data": {}}
    )
    assert win_result["status"] == "completed"
    w_body = win_result["result"]
    assert w_body["count"] == 2
    assert "scope" not in w_body
    assert w_body["command_executed"] == (
        "Get-ItemProperty (Add/Remove Programs registry keys)"
    )
    assert all(
        set(program) == {"name", "version", "location", "publisher"}
        for program in w_body["programs"]
    )

    for os_details in ("Linux 6.8.0 (Debian 12)", "macOS 14"):
        eng = _engine_for(os_details)
        result = eng._simulate_command_result(
            "list_installed_programs", payload={"data": {}}
        )
        assert result["status"] == "failed"
        assert result["result"]["error"] == (
            "program listing is only available on Windows and Android"
        )
        assert result["result"]["command_executed"] == "list installed programs"


def test_android_start_stop_program_package_resolution_and_errors():
    """Android app launch/suspend resolves packages and refuses self-stop."""
    eng = _engine_for("Android 14")

    started = eng._simulate_command_result(
        "start_program",
        payload={"data": {"package": "com.homepot.phone"}},
    )
    assert started["status"] == "completed"
    assert started["result"]["message"] == "application launched"
    assert started["result"]["package"] == "com.homepot.phone"
    assert started["result"]["method"] == "PackageManager launch intent"
    assert started["result"]["command_executed"] == (
        "PackageManager launch intent (Android package 'com.homepot.phone')"
    )

    by_label = eng._simulate_command_result(
        "start_program", payload={"data": {"name": "HOMEPOT Phone"}}
    )
    assert by_label["status"] == "completed"
    assert by_label["result"]["package"] == "com.homepot.phone"

    arbitrary = eng._simulate_command_result(
        "start_program", payload={"data": {"package": "com.example.new"}}
    )
    assert arbitrary["status"] == "completed"
    assert arbitrary["result"]["package"] == "com.example.new"

    not_found = eng._simulate_command_result(
        "start_program", payload={"data": {"package": "No Such App"}}
    )
    assert not_found["status"] == "failed"
    assert not_found["result"]["error"] == "Android app not found: No Such App"

    missing = eng._simulate_command_result("start_program", payload={"data": {}})
    assert missing["status"] == "failed"
    assert missing["result"]["error"] == "'package' is required on Android"

    nul = eng._simulate_command_result(
        "start_program", payload={"data": {"package": "com.example.app\x00"}}
    )
    assert nul["status"] == "failed"
    assert nul["result"]["error"] == "invalid Android package name"

    with_args = eng._simulate_command_result(
        "start_program",
        payload={"data": {"package": "com.homepot.phone", "args": ["--flag"]}},
    )
    assert with_args["status"] == "failed"
    assert with_args["result"]["error"] == (
        "launch arguments are not supported for Android apps"
    )

    stopped = eng._simulate_command_result(
        "stop_program",
        payload={"data": {"package": "com.homepot.phone"}},
    )
    assert stopped["status"] == "completed"
    assert stopped["result"]["message"] == "application suspended"
    assert stopped["result"]["package"] == "com.homepot.phone"
    assert stopped["result"]["method"] == ("DevicePolicyManager.setPackagesSuspended")
    assert stopped["result"]["suspended"] is True
    assert stopped["result"]["command_executed"] == (
        "DevicePolicyManager.setPackagesSuspended "
        "(Android package 'com.homepot.phone')"
    )

    self_stop = eng._simulate_command_result(
        "stop_program", payload={"data": {"name": "HOMEPOT Agent"}}
    )
    assert self_stop["status"] == "failed"
    assert self_stop["result"]["error"] == (
        "Refusing to stop HOMEPOT Agent itself; use Restart Agent."
    )

    stop_missing = eng._simulate_command_result(
        "stop_program", payload={"data": {"pid": 123}}
    )
    assert stop_missing["status"] == "failed"
    assert stop_missing["result"]["error"] == ("'package' is required on Android")

    stop_unknown = eng._simulate_command_result(
        "stop_program", payload={"data": {"package": "No Such App"}}
    )
    assert stop_unknown["status"] == "failed"
    assert stop_unknown["result"]["error"] == "Android app not found: No Such App"


def test_os_unsupported_command_results_fail_closed():
    """Unsupported handler paths fail closed even when invoked directly."""
    linux = _linux_engine()
    mac = _engine_for("macOS 14")
    android = _engine_for("Android 14")
    windows = _engine_for("Windows 11")

    linux_wifi = linux._simulate_command_result(
        "set_wifi_policy",
        payload={"data": {"mode": "allowlist", "networks": ["Corp"]}},
    )
    assert linux_wifi["status"] == "failed"
    assert linux_wifi["result"]["error"] == (
        "set_wifi_policy is not supported on Linux; enforced Wi-Fi "
        "allow/block policy is Windows-only"
    )
    mac_wifi = mac._simulate_command_result(
        "set_wifi_policy",
        payload={"data": {"mode": "allowlist", "networks": ["Corp"]}},
    )
    assert mac_wifi["result"]["error"] == (
        "set_wifi_policy is not supported on macOS; enforced Wi-Fi "
        "allow/block policy is Windows-only"
    )
    android_wifi = android._simulate_command_result(
        "set_wifi_policy",
        payload={"data": {"mode": "allowlist", "networks": ["Corp"]}},
    )
    assert android_wifi["result"]["error"] == (
        "set_wifi_policy is not supported on Android; use your Android "
        "EMM/MDM to manage Wi-Fi networks."
    )
    win_wifi = windows._simulate_command_result(
        "set_wifi_policy",
        payload={"data": {"mode": "allowlist", "networks": ["Corp"]}},
    )
    assert win_wifi["status"] == "completed"
    assert win_wifi["result"]["platform"] == "Windows"
    assert win_wifi["result"]["method"] == "netsh"

    android_shutdown = android._simulate_command_result(
        "shutdown", payload={"data": {}}
    )
    assert android_shutdown["status"] == "failed"
    assert android_shutdown["result"]["error"] == (
        "shutdown is not supported on Android; the managed agent cannot "
        "control device power."
    )
    desktop_shutdown = linux._simulate_command_result("shutdown", payload={"data": {}})
    assert desktop_shutdown["status"] == "completed"
    assert desktop_shutdown["result"]["message"] == "shutdown initiated"
    assert desktop_shutdown["result"]["command_executed"] == "shutdown -h now"

    android_sessions = android._simulate_command_result(
        "list_sessions", payload={"data": {}}
    )
    assert android_sessions["status"] == "failed"
    assert android_sessions["result"]["error"] == (
        "list_sessions is not supported on Android; Android apps cannot "
        "enumerate interactive OS sessions"
    )
    android_logs = android._simulate_command_result(
        "tail_system_log", payload={"data": {}}
    )
    assert android_logs["status"] == "failed"
    assert android_logs["result"]["error"] == (
        "tail_system_log is not supported on Android; system log access "
        "is not available through the Android agent"
    )
    android_restart_service = android._simulate_command_result(
        "restart_service", payload={"data": {"service_name": "cron"}}
    )
    assert android_restart_service["result"]["error"] == (
        "restart_service is not supported on Android"
    )
    android_service_state = android._simulate_command_result(
        "set_service_state",
        payload={"data": {"service_name": "cron", "action": "start"}},
    )
    assert android_service_state["result"]["error"] == (
        "set_service_state is not supported on Android"
    )
    for command_type, key in (
        ("run_command", "command"),
        ("run_script", "script"),
    ):
        elevated = android._simulate_command_result(
            command_type, payload={"data": {key: "id"}}
        )
        assert elevated["status"] == "failed"
        assert elevated["result"]["error"] == (
            "Elevated command/script execution is not supported on Android; "
            "the managed agent runs unprivileged."
        )

    for eng in (linux, mac, android):
        for command_type in (
            "install_program",
            "uninstall_program",
            "update_program",
            "upgrade_all_programs",
        ):
            payload = {"data": {"package": "HOMEPOT.Agent"}}
            result = eng._simulate_command_result(command_type, payload=payload)
            assert result["status"] == "failed"
            assert result["result"]["error"] == ("winget is only available on Windows")
        bootstrap = eng._simulate_command_result(
            "bootstrap_winget", payload={"data": {}}
        )
        assert bootstrap["status"] == "failed"
        assert bootstrap["result"]["error"] == ("bootstrap_winget is Windows-only")
    assert (
        windows._simulate_command_result("bootstrap_winget", payload={"data": {}})[
            "status"
        ]
        == "completed"
    )


def test_set_battery_alert_validation_order_and_platform_shapes():
    """Battery alert validation follows the agent's documented order."""
    eng = _linux_engine()
    cases = [
        (
            {
                "threshold_percent": "abc",
                "action": "bogus",
                "check_interval_minutes": "bad",
            },
            "threshold_percent must be an integer",
        ),
        (
            {"threshold_percent": 0, "action": "bogus"},
            "threshold_percent must be between 1 and 100",
        ),
        (
            {"threshold_percent": 101},
            "threshold_percent must be between 1 and 100",
        ),
        (
            {
                "threshold_percent": 20,
                "action": "bogus",
                "check_interval_minutes": "bad",
            },
            "action must be 'notify', 'shutdown', or 'log', got 'bogus'",
        ),
        (
            {"threshold_percent": 20, "check_interval_minutes": "bad"},
            "check_interval_minutes must be an integer",
        ),
        (
            {"threshold_percent": 20, "check_interval_minutes": 0},
            "check_interval_minutes must be between 1 and 1440",
        ),
        (
            {"threshold_percent": 20, "check_interval_minutes": 1441},
            "check_interval_minutes must be between 1 and 1440",
        ),
        (
            {"action": "log"},
            "threshold_percent is required",
        ),
    ]
    for data, expected_error in cases:
        result = eng._simulate_command_result(
            "set_battery_alert", payload={"data": data}
        )
        assert result["status"] == "failed"
        assert result["result"]["error"] == expected_error

    linux_alert = eng._simulate_command_result(
        "set_battery_alert",
        payload={
            "data": {
                "threshold_percent": 90,
                "action": "log",
                "check_interval_minutes": 15,
            }
        },
    )
    assert linux_alert["status"] == "completed"
    body = linux_alert["result"]
    assert body["threshold_percent"] == 90
    assert body["action"] == "log"
    assert body["check_interval_minutes"] == 15
    assert body["current_battery_percent"] == 87.5
    assert body["alert_triggered"] is True
    assert body["policy_applied"] is True
    assert body["platform"] == "Linux"
    assert body["policy_path"] == "/home/pos/Homepot/battery_alert_policy.json"
    assert body["command_executed"] == ("configure battery low-charge alert threshold")

    android = _engine_for("Android 14")
    android_alert = android._simulate_command_result(
        "set_battery_alert",
        payload={"data": {"threshold_percent": 20}},
    )
    assert android_alert["status"] == "completed"
    assert android_alert["result"]["platform"] == "Android"
    assert android_alert["result"]["policy_path"] == (
        "/data/user/0/com.homepot.agent/files/battery_alert_policy.json"
    )
    assert android_alert["result"]["alert_triggered"] is False


def test_battery_status_shapes_per_os():
    """Battery snapshots include Android source and Windows WMI charge."""
    linux = _linux_engine()
    linux_battery = linux._simulate_command_result(
        "get_battery_status", payload={"data": {}}
    )
    assert linux_battery["status"] == "completed"
    assert linux_battery["result"] == {
        "has_battery": True,
        "percent": 87.5,
        "charging": True,
        "seconds_left": None,
        "command_executed": "read battery charge and charging state",
    }

    windows = _engine_for("Windows 11")
    win_battery = windows._simulate_command_result(
        "get_battery_status", payload={"data": {}}
    )
    assert win_battery["result"]["windows_charge_percent"] == 88

    android = _engine_for("Android 14")
    android_battery = android._simulate_command_result(
        "get_battery_status", payload={"data": {}}
    )
    assert android_battery["result"]["source"] == "android"
    assert "windows_charge_percent" not in android_battery["result"]
    assert android_battery["result"]["command_executed"] == (
        "read battery charge and charging state"
    )


def test_ping_and_command_executed_alignment():
    """Ping and representative command results match agent audit strings."""
    eng = _linux_engine()
    ping = eng._simulate_command_result("ping", payload={"data": {}})
    assert ping == {
        "status": "completed",
        "result": {
            "message": "pong",
            "command_executed": "ping (connectivity check)",
        },
    }

    cases = [
        (
            "restart_service",
            {"data": {"service_name": "cron"}},
            "systemctl restart 'cron'",
        ),
        (
            "set_service_state",
            {"data": {"service_name": "cron", "action": "stop"}},
            "systemctl stop 'cron'",
        ),
        ("lock_screen", {"data": {}}, "loginctl lock-session"),
        ("restart", {"data": {}}, "shutdown -r now"),
        ("shutdown", {"data": {}}, "shutdown -h now"),
        (
            "notify_user",
            {"data": {"message": "Please reboot"}},
            "show notification 'Please reboot'",
        ),
        (
            "health_check",
            {"data": {"tests": ["network"]}},
            "health check (network)",
        ),
        (
            "network_test",
            {"data": {"host": "example.com"}},
            "test network connectivity to a host",
        ),
        (
            "update_config",
            {"data": {"brightness": 50}},
            "update_config: set brightness to 50% (brightness helper)",
        ),
        ("list_processes", {"data": {}}, "list running processes"),
        ("scan_filesystem", {"data": {}}, "scan filesystem"),
        (
            "start_program",
            {"data": {"path": "/usr/bin/pos", "args": ["--flag"]}},
            "/usr/bin/pos --flag",
        ),
        (
            "stop_program",
            {"data": {"name": "pos-svc", "force": True}},
            "kill process 'pos-svc'",
        ),
        (
            "rollback_app",
            {"data": {}},
            "roll back the User App to the previous release",
        ),
    ]
    for command_type, payload, expected in cases:
        result = eng._simulate_command_result(command_type, payload=payload)
        assert result["result"]["command_executed"] == expected

    macos = _engine_for("macOS 14")
    mac_lock = macos._simulate_command_result("lock_screen", payload={"data": {}})
    assert mac_lock["status"] == "completed"
    assert mac_lock["result"]["command_executed"] == "pmset displaysleepnow"

    windows = _engine_for("Windows 11")
    install = windows._simulate_command_result(
        "install_program",
        payload={"data": {"package": "Notepad++.Notepad++"}},
    )
    assert install["result"]["command_executed"] == (
        "winget install -e --id 'Notepad++.Notepad++' --silent "
        "--accept-package-agreements --accept-source-agreements "
        "--scope machine"
    )
    bootstrap = windows._simulate_command_result(
        "bootstrap_winget", payload={"data": {}}
    )
    assert bootstrap["result"]["command_executed"] == (
        "bootstrap winget (install App Installer if missing)"
    )
