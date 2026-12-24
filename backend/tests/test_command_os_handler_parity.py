"""Handler-level OS parity tests for follow-up command support decisions."""

import json
import os
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

import pytest

from homepot.agent.utils import command_poller
from homepot.agent.utils.command_poller import (
    _run_collect_support_bundle,
    _run_command_unprivileged,
    _run_list_sessions,
    _run_set_screen_lock_policy,
    _run_set_wifi_policy,
    _run_tail_system_log,
)

ANDROID_PERMISSIONS = {
    "root_access": False,
    "manage_access": True,
    "command_execution": True,
    "process_monitoring": True,
    "filesystem_access": True,
    "network_monitoring": True,
}


@pytest.mark.parametrize(
    ("handler", "command_type"),
    [
        (_run_tail_system_log, "tail_system_log"),
        (_run_list_sessions, "list_sessions"),
    ],
)
def test_android_unsupported_handlers_fail_closed(handler, command_type) -> None:
    """Direct Android handler calls fail closed with clear OS errors."""
    with (
        patch.object(command_poller, "is_android", return_value=True),
        patch.object(command_poller, "psutil") as psutil_mock,
    ):
        result = handler({})

    psutil_mock.users.assert_not_called()
    assert result["status"] == "failed"
    assert command_type in result["result"]["error"]
    assert "not supported on Android" in result["result"]["error"]


def test_android_run_command_unprivileged_uses_android_shell() -> None:
    """Android unprivileged commands use the platform shell path."""
    completed = SimpleNamespace(returncode=0, stdout="uid=10000\n", stderr="")
    with (
        patch.object(command_poller, "is_android", return_value=True),
        patch.object(command_poller, "_is_windows_platform", return_value=False),
        patch.object(
            command_poller.subprocess, "run", return_value=completed
        ) as run_mock,
    ):
        result = _run_command_unprivileged({"command": "id"})

    assert result["status"] == "completed"
    assert run_mock.call_args.args[0] == ["/system/bin/sh", "-c", "id"]


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_wifi_policy_fails_closed_outside_windows(tmp_path, system: str) -> None:
    """Linux/macOS do not claim Wi-Fi policy enforcement they lack."""
    label = "macOS" if system == "Darwin" else "Linux"
    with (
        patch.object(command_poller, "is_android", return_value=False),
        patch.object(command_poller, "_is_windows_platform", return_value=False),
        patch.object(command_poller.platform, "system", return_value=system),
        patch.object(command_poller, "_homepot_data_dir", return_value=str(tmp_path)),
    ):
        result = _run_set_wifi_policy({"mode": "blocklist", "networks": ["BadWiFi"]})

    assert result["status"] == "failed"
    assert "set_wifi_policy is not supported on" in result["result"]["error"]
    assert label in result["result"]["error"]
    assert not (tmp_path / "wifi_policy.json").exists()


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_screen_lock_policy_fails_closed_outside_windows_and_android(
    tmp_path, system: str
) -> None:
    """Linux/macOS do not persist a screen-lock policy they cannot enforce."""
    label = "macOS" if system == "Darwin" else "Linux"
    with (
        patch.object(command_poller, "is_android", return_value=False),
        patch.object(command_poller, "_is_windows_platform", return_value=False),
        patch.object(command_poller.platform, "system", return_value=system),
        patch.object(command_poller, "_homepot_data_dir", return_value=str(tmp_path)),
    ):
        result = _run_set_screen_lock_policy({"timeout_minutes": 5})

    assert result["status"] == "failed"
    assert "set_screen_lock_policy is not supported on" in result["result"]["error"]
    assert label in result["result"]["error"]
    assert not (tmp_path / "screen_lock_policy.json").exists()


def test_android_support_bundle_collects_native_and_app_private_data(
    tmp_path,
) -> None:
    """Android support bundles include native metrics, battery, logs, policies."""
    android_files = tmp_path / "android_files"
    logs_dir = android_files / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "agent.log").write_text("agent log line\n", encoding="utf-8")
    (android_files / "app_policy.json").write_text(
        '{"mode": "blocklist"}', encoding="utf-8"
    )
    (android_files / "screen_lock_policy.json").write_text(
        '{"timeout_minutes": 5}', encoding="utf-8"
    )
    (android_files / "credentials.json").write_text(
        '{"secret": true}', encoding="utf-8"
    )

    native_calls = []

    def fake_native(action: str, payload: dict) -> dict:
        native_calls.append(action)
        if action == "get_system_metrics":
            return {
                "ok": True,
                "result": {
                    "source": "android",
                    "cpu_usage": 12.3,
                    "memory_usage": 45.6,
                },
            }
        if action == "get_battery_status":
            return {
                "ok": True,
                "result": {"has_battery": True, "percent": 80, "charging": True},
            }
        return {"ok": False, "error": f"unexpected native action {action}"}

    with (
        patch.object(command_poller, "is_android", return_value=True),
        patch.object(
            command_poller, "get_android_files_dir", return_value=android_files
        ),
        patch.object(command_poller, "execute_native_action", side_effect=fake_native),
        patch.object(
            command_poller,
            "_run_get_system_info",
            return_value={"status": "completed", "result": {"os": "Android"}},
        ),
        patch.object(
            command_poller,
            "_run_list_drives",
            return_value={"status": "completed", "result": {"count": 0, "drives": []}},
        ),
        patch.object(
            command_poller,
            "_run_list_processes",
            return_value={
                "status": "completed",
                "result": {"count": 0, "processes": []},
            },
        ),
    ):
        result = _run_collect_support_bundle({})

    assert result["status"] == "completed"
    zip_path = result["result"]["path"]
    assert zip_path.endswith(".zip")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = set(archive.namelist())
            assert {
                "system_info.json",
                "drives.json",
                "processes.json",
                "metrics.json",
                "battery.json",
                "homepot_data/logs/agent.log",
                "homepot_data/app_policy.json",
                "homepot_data/screen_lock_policy.json",
            } <= names
            assert "homepot_data/credentials.json" not in names
            metrics = json.loads(archive.read("metrics.json"))
            assert metrics["source"] == "android"
            assert metrics["cpu_usage"] == 12.3
            battery = json.loads(archive.read("battery.json"))
            assert battery["percent"] == 80
    finally:
        os.remove(zip_path)

    assert set(native_calls) == {"get_system_metrics", "get_battery_status"}


def test_android_process_command_allows_support_bundle() -> None:
    """The Android OS gate accepts collect_support_bundle."""
    expected = {"status": "completed", "result": {"path": "bundle.zip"}}
    with (
        patch.object(command_poller, "is_android", return_value=True),
        patch.object(
            command_poller,
            "_run_collect_support_bundle",
            return_value=expected,
        ) as handler,
    ):
        result = command_poller.process_command(
            {
                "command_id": "cmd-bundle",
                "command_type": "collect_support_bundle",
                "payload": {"data": {}},
            },
            ANDROID_PERMISSIONS,
        )

    handler.assert_called_once()
    assert result["status"] == "completed"
    assert result["result"]["path"] == "bundle.zip"
