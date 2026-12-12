"""Tests for local IPC app endpoints used by the real device agent."""

from fastapi.testclient import TestClient

from homepot.agent.utils.local_ipc import (
    LocalAgentState,
    create_local_ipc_app,
    push_app_action,
)


def test_local_ipc_status_and_alias() -> None:
    """Both status routes should return the same agent state payload."""
    app = create_local_ipc_app(
        LocalAgentState(
            device_id="device-1",
            status="ONLINE",
            last_heartbeat="2026-04-13T12:00:00+00:00",
            last_telemetry={"cpu_usage": 20.5},
        )
    )
    client = TestClient(app)

    primary = client.get("/status")
    alias = client.get("/ipc/status")

    assert primary.status_code == 200
    assert alias.status_code == 200
    assert primary.json() == alias.json()
    assert primary.json()["device_id"] == "device-1"


def test_local_ipc_telemetry_and_alias() -> None:
    """Both telemetry routes should expose the same last telemetry payload."""
    app = create_local_ipc_app(
        LocalAgentState(
            device_id="device-1",
            status="ONLINE",
            last_telemetry={"cpu_usage": 20.5},
        )
    )
    client = TestClient(app)

    primary = client.get("/last-telemetry")
    alias = client.get("/ipc/last-telemetry")

    assert primary.status_code == 200
    assert alias.status_code == 200
    assert primary.json() == alias.json()
    assert primary.json()["data"]["cpu_usage"] == 20.5


def test_app_actions_poll_and_ack() -> None:
    """The app-action queue drains on poll and ack."""
    app = create_local_ipc_app(LocalAgentState(device_id="device-1", status="ONLINE"))
    client = TestClient(app)
    push_app_action(app, "notify_user", {"title": "T", "message": "M"})

    pending = client.get("/ipc/app-actions")
    assert pending.status_code == 200
    actions = pending.json()
    assert len(actions) == 1
    assert actions[0]["action_type"] == "notify_user"
    assert actions[0]["payload"] == {"title": "T", "message": "M"}

    ack = client.post(f"/ipc/app-actions/{actions[0]['action_id']}/ack", json={})
    assert ack.status_code == 200
    assert client.get("/ipc/app-actions").json() == []


def test_emit_app_action_noops_without_app(monkeypatch) -> None:
    """emit_app_action is a no-op when no IPC server is running."""
    from homepot.agent.utils import local_ipc

    monkeypatch.setattr(local_ipc, "_current_app", None)
    local_ipc.emit_app_action("update_app", {"command_id": "c1"})
