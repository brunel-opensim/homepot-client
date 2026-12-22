"""Tests for Android Manage-tier device controls through the native bridge.

Android cannot grant root, so the Manage-tier commands implemented with
DevicePolicyManager, AudioManager, Settings.System, PackageManager, and the
embedded supervisor map to ``manage_access``. These tests cover the Python
handlers, native-action payloads, honest error propagation, and audit strings.
"""

import json
from typing import Any, Dict, List, Tuple
from unittest.mock import patch

import pytest

from homepot.agent.utils import command_poller
from homepot.agent.utils.command_poller import (
    _apply_config,
    _describe_executed_command,
    _run_set_app_policy,
    _run_set_screen_lock_policy,
    _run_set_wifi_policy,
    _start_program,
    _stop_program,
    process_command,
)

ANDROID_MANAGE_PERMISSIONS: Dict[str, bool] = {
    "root_access": False,
    "manage_access": True,
    "command_execution": True,
    "process_monitoring": True,
    "filesystem_access": True,
    "network_monitoring": True,
}


@pytest.fixture
def android(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    """Run agent handlers as Android with an app-private files directory."""
    monkeypatch.setattr(command_poller, "is_android", lambda: True)
    monkeypatch.setattr(command_poller, "get_android_files_dir", lambda: tmp_path)
    return tmp_path


def test_android_update_config_uses_native_volume_and_brightness(
    android: Any,
) -> None:
    """Volume and brightness route to native Android actions."""
    calls: List[Tuple[str, Dict[str, Any]]] = []

    def fake_native(action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        calls.append((action, payload))
        return {
            "ok": True,
            "result": {
                "status": "applied",
                "message": f"{action} applied",
                "verification": {"verified": True},
            },
        }

    with patch.object(command_poller, "execute_native_action", side_effect=fake_native):
        result = _apply_config({"volume": 40, "brightness": 80})

    assert result["status"] == "completed"
    assert calls == [
        ("set_volume", {"percent": 40}),
        ("set_brightness", {"percent": 80}),
    ]
    assert result["result"]["results"]["volume"]["status"] == "applied"
    assert result["result"]["results"]["brightness"]["status"] == "applied"


def test_android_update_config_reports_native_failure_and_unsupported_keys(
    android: Any,
) -> None:
    """A failed native key fails the command; unknown keys stay unsupported."""
    with patch.object(
        command_poller,
        "execute_native_action",
        return_value={
            "ok": True,
            "result": {
                "status": "failed",
                "message": "brightness read-back mismatch",
            },
        },
    ) as action:
        result = _apply_config({"brightness": 75, "hostname": "android-pos"})

    action.assert_called_once_with("set_brightness", {"percent": 75})
    assert result["status"] == "failed"
    brightness = result["result"]["results"]["brightness"]
    assert brightness["status"] == "failed"
    assert "read-back mismatch" in brightness["error"]
    hostname = result["result"]["results"]["hostname"]
    assert hostname["status"] == "unsupported"
    assert "Android" in hostname["message"] or "android" in hostname["message"]


def test_android_set_screen_lock_policy_uses_dpm_and_persists(
    android: Any,
) -> None:
    """Screen-lock policy calls the native DPM action and records the policy."""
    with patch.object(
        command_poller,
        "execute_native_action",
        return_value={
            "ok": True,
            "result": {
                "timeout_minutes": 5,
                "password_complexity": 1,
            },
        },
    ) as action:
        result = _run_set_screen_lock_policy(
            {"timeout_minutes": 5, "require_password": True}
        )

    action.assert_called_once_with(
        "set_screen_lock_policy",
        {"timeout_minutes": 5, "require_password": True},
    )
    assert result["status"] == "completed"
    assert result["result"]["platform"] == "Android"
    assert result["result"]["policy_applied"] is True
    policy_path = android / "screen_lock_policy.json"
    assert policy_path.exists()
    persisted = json.loads(policy_path.read_text(encoding="utf-8"))
    assert persisted["timeout_minutes"] == 5
    assert persisted["require_password"] is True


def test_android_set_screen_lock_policy_reports_role_failure(
    android: Any,
) -> None:
    """A missing device owner/admin is surfaced as an explicit failure."""
    with patch.object(
        command_poller,
        "execute_native_action",
        return_value={
            "ok": False,
            "error": "Screen lock password policy needs HOMEPOT Agent to be the device owner.",
        },
    ):
        result = _run_set_screen_lock_policy({"require_password": True})

    assert result["status"] == "failed"
    assert "device owner" in result["result"]["error"]


def test_android_set_app_policy_uses_native_dpm(android: Any) -> None:
    """App policy resolves packages and calls the native hide/unhide action."""
    with patch.object(
        command_poller,
        "execute_native_action",
        return_value={
            "ok": True,
            "result": {
                "hidden": ["com.example.bad"],
                "unhidden": [],
                "failed": [],
            },
        },
    ) as action:
        result = _run_set_app_policy(
            {
                "mode": "blocklist",
                "apps": [{"name": "Bad App", "package": "com.example.bad"}],
                "enforce": True,
                "notify_user": False,
            }
        )

    action.assert_called_once_with(
        "set_app_policy",
        {
            "mode": "blocklist",
            "apps": [
                {
                    "name": "Bad App",
                    "process": "Bad App",
                    "package": "com.example.bad",
                }
            ],
            "enforce": True,
        },
    )
    assert result["status"] == "completed"
    assert result["result"]["hidden"] == ["com.example.bad"]
    assert result["result"]["platform"] == "Android"
    assert (android / "app_policy.json").exists()


def test_android_set_app_policy_fails_when_os_refuses_package(
    android: Any,
) -> None:
    """Packages the OS refuses to hide fail the command explicitly."""
    with patch.object(
        command_poller,
        "execute_native_action",
        return_value={
            "ok": True,
            "result": {
                "hidden": [],
                "unhidden": [],
                "failed": ["com.android.settings"],
            },
        },
    ):
        result = _run_set_app_policy(
            {
                "mode": "blocklist",
                "apps": [{"package": "com.android.settings"}],
                "enforce": True,
            }
        )

    assert result["status"] == "failed"
    assert "com.android.settings" in result["result"]["error"]


def test_android_start_program_uses_native_launch() -> None:
    """Start Program sends the package to the native launcher on Android."""
    with (
        patch.object(command_poller, "is_android", return_value=True),
        patch.object(
            command_poller,
            "execute_native_action",
            return_value={
                "ok": True,
                "result": {
                    "message": "application launched",
                    "package": "com.example.app",
                },
            },
        ) as action,
    ):
        result = _start_program({"package": "com.example.app"})

    action.assert_called_once_with("start_program", {"package": "com.example.app"})
    assert result["status"] == "completed"
    assert result["result"]["package"] == "com.example.app"


def test_android_start_program_validates_package_and_args() -> None:
    """Android app launch requires a package and does not accept args."""
    with patch.object(command_poller, "is_android", return_value=True):
        missing = _start_program({})
        with_args = _start_program({"package": "com.example.app", "args": ["--flag"]})

    assert missing["status"] == "failed"
    assert "package" in missing["result"]["error"]
    assert with_args["status"] == "failed"
    assert "arguments" in with_args["result"]["error"]


def test_android_stop_program_suspends_via_native_bridge() -> None:
    """Stop Program suspends the app package through DevicePolicyManager."""
    with (
        patch.object(command_poller, "is_android", return_value=True),
        patch.object(
            command_poller,
            "execute_native_action",
            return_value={
                "ok": True,
                "result": {
                    "message": "application suspended",
                    "package": "com.example.app",
                },
            },
        ) as action,
    ):
        result = _stop_program({"package": "com.example.app"})

    action.assert_called_once_with("stop_program", {"package": "com.example.app"})
    assert result["status"] == "completed"
    assert result["result"]["package"] == "com.example.app"


def test_android_stop_program_requires_package() -> None:
    """Stop Program cannot stop by PID/name without an Android package."""
    with patch.object(command_poller, "is_android", return_value=True):
        result = _stop_program({"pid": 123})

    assert result["status"] == "failed"
    assert "package" in result["result"]["error"]


def test_android_restart_agent_runs_with_manage_access_only() -> None:
    """Restart Agent is allowed on Android with manage_access and no root."""
    with patch.object(command_poller, "is_android", return_value=True):
        result = process_command(
            {
                "command_id": "cmd-restart-agent",
                "command_type": "restart_agent",
                "payload": {"data": {}},
            },
            ANDROID_MANAGE_PERMISSIONS,
        )

        assert result["status"] == "completed"
        assert result["result"]["message"] == "restart initiated"

        denied = process_command(
            {
                "command_id": "cmd-restart-agent-denied",
                "command_type": "restart_agent",
                "payload": {"data": {}},
            },
            {**ANDROID_MANAGE_PERMISSIONS, "manage_access": False},
        )
        assert denied["status"] == "failed"
        assert "manage_access" in denied["result"]["error"]


def test_android_describe_executed_commands_are_honest() -> None:
    """Android audit strings name the real non-root mechanisms."""
    with patch.object(command_poller, "is_android", return_value=True):
        assert _describe_executed_command(
            "update_config",
            {"payload": {"data": {"volume": 50, "brightness": 75}}},
        ) == (
            "update_config: set volume to 50% (AudioManager.setStreamVolume); "
            "set brightness to 75% "
            "(DevicePolicyManager.setSystemSetting / Settings.System)"
        )
        assert (
            _describe_executed_command(
                "set_app_policy",
                {"payload": {"data": {"mode": "blocklist"}}},
            )
            == "DevicePolicyManager.setApplicationHidden (Android device owner)"
        )
        assert _describe_executed_command(
            "set_screen_lock_policy",
            {"payload": {"data": {"timeout_minutes": 5}}},
        ) == (
            "DevicePolicyManager.setMaximumTimeToLock / "
            "setRequiredPasswordComplexity (Android)"
        )
        assert (
            _describe_executed_command("restart_agent", {"payload": {"data": {}}})
            == "AgentLifecycleResult.RESTART_REQUESTED (Android embedded supervisor)"
        )
        assert (
            _describe_executed_command(
                "start_program",
                {"payload": {"data": {"package": "com.example.app"}}},
            )
            == "PackageManager launch intent (Android package 'com.example.app')"
        )
        assert _describe_executed_command(
            "stop_program",
            {"payload": {"data": {"package": "com.example.app"}}},
        ) == (
            "DevicePolicyManager.setPackagesSuspended "
            "(Android package 'com.example.app')"
        )


def test_android_wifi_policy_is_explicitly_unsupported() -> None:
    """Wi-Fi SSID policy has no Android device-owner API and fails cleanly."""
    with patch.object(command_poller, "is_android", return_value=True):
        result = _run_set_wifi_policy({"mode": "blocklist", "networks": ["BadWiFi"]})

    assert result["status"] == "failed"
    assert "not supported on Android" in result["result"]["error"]
