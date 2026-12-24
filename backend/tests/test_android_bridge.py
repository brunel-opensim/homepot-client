"""Tests for the embedded Android runtime bridge seams (slice 2A)."""

import asyncio
import json
import os
from pathlib import Path
import subprocess  # noqa: S404 - runs an isolated import verification
import sys
import threading
import time
from typing import Any, Dict, Mapping, Optional
from unittest.mock import patch

import pytest

from homepot.agent import android_entry, identity
from homepot.agent import real_device_agent as rda
from homepot.agent.android_bridge import (
    AGENT_IDENTITY_KEY,
    AgentEvent,
    AgentLifecycleResult,
    configure_android_runtime,
    emit_agent_event,
    execute_native_action,
    get_android_push_token,
    get_android_runtime_bridge,
    native_key_for_write,
    normalise_native_key,
    notify_android_push_token,
    register_push_token_listener,
    reset_android_runtime,
    unregister_push_token_listener,
)
from homepot.agent.credential_storage import (
    AndroidNativeStorage,
    SimulationStorage,
    create_credential_storage,
)
from homepot.agent.utils import command_poller as cp
from homepot.agent.utils import elevation, os_identity, telemetry
from homepot.agent.utils.push_listener import (
    PushWakeupListener,
    request_push_wake,
    reset_push_wake_state,
)
from homepot.agent.utils.retry_queue import RetryQueue


class MemoryNativeStore:
    """In-memory stand-in for the Android ``AgentConfigStore`` bridge."""

    def __init__(self, data: Optional[Mapping[str, str]] = None) -> None:
        """Initialise the store with optional raw key/value pairs."""
        self.data: Dict[str, str] = dict(data or {})

    def read_all(self) -> Mapping[str, str]:
        """Return a copy of every persisted value."""
        return dict(self.data)

    def write_all(self, values: Mapping[str, str]) -> None:
        """Replace the persisted map with string values."""
        self.data = {str(key): str(value) for key, value in values.items()}

    def clear(self) -> None:
        """Remove every persisted value."""
        self.data.clear()


class JavaJsonStore:
    """Store double shaped like the Chaquopy ``AgentConfigStore`` methods."""

    def __init__(self, data: Optional[Mapping[str, str]] = None) -> None:
        """Initialise with raw key/value pairs."""
        self.data: Dict[str, str] = dict(data or {})
        self.clear_calls = 0

    def readAllJson(self) -> str:
        """Return persisted values as a JSON object string."""
        return json.dumps(self.data)

    def writeAllJson(self, payload: str) -> None:
        """Replace persisted values from a JSON object string."""
        parsed = json.loads(payload)
        self.data = {str(key): str(value) for key, value in parsed.items()}

    def clear(self) -> None:
        """Clear persisted values."""
        self.clear_calls += 1
        self.data.clear()


class JavaEventDelegate:
    """Event delegate double shaped like ``PythonBridgeCallback``."""

    def __init__(self) -> None:
        """Capture every raw JSON event and native action request."""
        self.events: list[str] = []
        self.actions: list[tuple[str, Dict[str, Any]]] = []

    def onEvent(self, raw: str) -> None:
        """Record one bridge event."""
        self.events.append(raw)

    def executeAction(self, action: str, payload_json: str) -> str:
        """Record one native action request and return a success envelope."""
        self.actions.append((action, json.loads(payload_json)))
        return json.dumps({"ok": True, "result": {"action": action}})


@pytest.fixture(autouse=True)
def _reset_bridge_state() -> Any:
    """Isolate the process-wide bridge and wake hooks for every test."""
    reset_android_runtime()
    reset_push_wake_state()
    android_entry.reset_runtime()
    rda._consume_restart_request()
    rda._consume_unpaired_stop()
    yield
    reset_android_runtime()
    reset_push_wake_state()
    android_entry.reset_runtime()
    rda._consume_restart_request()
    rda._consume_unpaired_stop()


def _events_sink() -> tuple[list[str], Any]:
    """Return a list and callback capturing serialized bridge event strings."""
    events: list[str] = []

    def callback(raw: str) -> None:
        events.append(raw)

    return events, callback


def _decoded_events(events: list[str]) -> list[Dict[str, Any]]:
    """Decode captured JSON bridge events."""
    return [json.loads(item) for item in events]


# ---------------------------------------------------------------------------
# Event serialization and bridge helpers
# ---------------------------------------------------------------------------


def test_agent_event_serializes_sorted_json() -> None:
    """Serialized AgentEvent JSON is deterministic with event and payload."""
    event = AgentEvent("notify_user", {"message": "hi", "title": "Test"})
    assert event.to_json() == (
        '{"event":"notify_user","payload":{"message":"hi","title":"Test"}}'
    )


def test_event_bridge_swallows_callback_errors() -> None:
    """A broken native callback cannot crash the runtime and reports failure."""

    def broken(_raw: str) -> None:
        raise RuntimeError("bridge down")

    configure_android_runtime(event_callback=broken)
    assert emit_agent_event("status_changed", status="ONLINE") is False


def test_request_stop_before_run_runtime_is_latched() -> None:
    """A stop during startup is not lost before run_runtime becomes active."""
    android_entry.reset_runtime()
    assert android_entry.request_stop() is False
    assert android_entry.run_runtime() == "stopped"


def test_watchdog_emits_runtime_alive_bridge_event(tmp_path: Path) -> None:
    """Python watchdog emits dedicated liveness independently of heartbeat."""
    events, callback = _events_sink()
    configure_android_runtime(
        files_dir=tmp_path, android_release="14", event_callback=callback
    )
    shutdown_event = asyncio.Event()

    async def _wait_once(_interval: int, event: asyncio.Event) -> None:
        event.set()

    with patch.object(rda, "_wait_with_shutdown", _wait_once):
        asyncio.run(
            rda._watchdog_loop(
                shutdown_event,
                1,
                config={"device_id": "device-alive-1"},
            )
        )

    alive = [
        item for item in _decoded_events(events) if item["event"] == "runtime_alive"
    ]
    assert alive
    assert alive[0]["payload"]["device_id"] == "device-alive-1"


def test_unconfigured_bridge_returns_false() -> None:
    """Without a callback, emitters fall back to legacy desktop behaviour."""
    assert emit_agent_event("notify_user", message="hello") is False


# ---------------------------------------------------------------------------
# Native FCM push-token bridge
# ---------------------------------------------------------------------------


def test_push_token_bridge_replays_pending_and_notifies_listeners() -> None:
    """A token arriving before registration is replayed once listeners attach."""
    assert notify_android_push_token("  fcm-token-pending  ") == "fcm-token-pending"
    assert get_android_push_token() == "fcm-token-pending"
    assert notify_android_push_token("   ") is None

    seen: list[str] = []

    def _listener(token: str) -> None:
        seen.append(token)

    register_push_token_listener(_listener)
    assert seen == ["fcm-token-pending"]

    assert notify_android_push_token("fcm-token-live") == "fcm-token-live"
    assert seen == ["fcm-token-pending", "fcm-token-live"]
    assert notify_android_push_token("fcm-token-live") == "fcm-token-live"
    assert seen == ["fcm-token-pending", "fcm-token-live"]
    unregister_push_token_listener(_listener)
    assert notify_android_push_token("fcm-token-after") == "fcm-token-after"
    assert seen == ["fcm-token-pending", "fcm-token-live"]


def test_android_entry_notify_push_token_changed_updates_bridge() -> None:
    """The Java entry hook stores the latest token without logging it."""
    android_entry.notify_push_token_changed("  fcm-entry-token  ")
    assert get_android_push_token() == "fcm-entry-token"
    android_entry.notify_push_token_changed("")
    assert get_android_push_token() == "fcm-entry-token"


def _patch_registration_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep registration payload construction offline and deterministic."""
    monkeypatch.setattr(rda, "get_mac_address", lambda: "00:11:22:33:44:55")
    monkeypatch.setattr(rda, "get_local_ip", lambda: "192.0.2.10")
    monkeypatch.setattr(rda, "get_wan_ip", lambda: None)
    monkeypatch.setattr(rda, "get_connected_peripherals", lambda: [])
    monkeypatch.setattr(rda, "_firmware_version", lambda: "test-firmware")


def test_push_token_refresh_loop_reregisters_device_dna(tmp_path: Path) -> None:
    """A native token update re-registers device DNA with the new token."""
    config: Dict[str, Any] = {
        "device_id": "device-android-1",
        "site_id": "site-1",
        "backend_url": "https://api.example.com",
    }
    calls: list[Dict[str, Any]] = []
    queue = RetryQueue(tmp_path / "retry.json")

    async def run_refresh() -> None:
        loop = asyncio.get_running_loop()
        token_event = asyncio.Event()
        registered = asyncio.Event()

        def _on_token(_token: str) -> None:
            loop.call_soon_threadsafe(token_event.set)

        async def fake_send_registration(
            _client: Any,
            changed_config: Dict[str, Any],
            _retry_queue: Any,
            push_channel_uri: Optional[str] = None,
        ) -> None:
            calls.append(
                {
                    "device_token": changed_config.get("device_token"),
                    "push_channel_uri": push_channel_uri,
                }
            )
            registered.set()

        register_push_token_listener(_on_token)
        task = asyncio.ensure_future(
            rda._push_token_refresh_loop(
                object(),  # type: ignore[arg-type]
                config,
                queue,
                token_event,
                asyncio.Lock(),
            )
        )
        try:
            with patch.object(rda, "send_registration", fake_send_registration):
                assert notify_android_push_token("fcm-token-1") == "fcm-token-1"
                await asyncio.wait_for(registered.wait(), timeout=1.0)
        finally:
            unregister_push_token_listener(_on_token)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run_refresh())

    assert calls == [{"device_token": "fcm-token-1", "push_channel_uri": "fcm-token-1"}]
    assert config["device_token"] == "fcm-token-1"


def test_send_registration_success_discards_stale_device_dna_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful registration supersedes older queued DNA retries."""
    _patch_registration_network(monkeypatch)
    queue = RetryQueue(tmp_path / "retry.json")
    dna_url = "https://api.example.com/api/v1/agent/device-dna"
    heartbeat_url = "https://api.example.com/api/v1/agent/heartbeat"
    queue.enqueue({"url": dna_url, "payload": {"device_token": "old-token"}})
    queue.enqueue({"url": heartbeat_url, "payload": {"online": True}})
    config: Dict[str, Any] = {
        "device_id": "device-android-1",
        "site_id": "site-1",
        "backend_url": "https://api.example.com",
        "api_key": "secret-key",
    }
    sent: list[Dict[str, Any]] = []

    async def fake_post_json(
        _client: Any,
        url: str,
        payload: Dict[str, Any],
        _headers: Dict[str, str],
    ) -> bool:
        sent.append({"url": url, "payload": payload})
        return True

    monkeypatch.setattr(rda, "post_json", fake_post_json)
    asyncio.run(
        rda.send_registration(
            object(),  # type: ignore[arg-type]
            config,
            queue,
            push_channel_uri="new-token",
        )
    )

    assert [item["url"] for item in queue.load()] == [heartbeat_url]
    assert sent[0]["payload"]["device_token"] == "new-token"


def test_retry_flush_drops_stale_device_dna_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Queued DNA retries for an old token are dropped before posting."""
    queue = RetryQueue(tmp_path / "retry.json")
    dna_url = "https://api.example.com/api/v1/agent/device-dna"
    heartbeat_url = "https://api.example.com/api/v1/agent/heartbeat"
    queue.save(
        [
            {
                "url": dna_url,
                "payload": {"device_token": "old-token"},
                "retry_count": 0,
            },
            {
                "url": heartbeat_url,
                "payload": {"online": True},
                "retry_count": 0,
            },
        ]
    )
    config: Dict[str, Any] = {
        "device_id": "device-android-1",
        "backend_url": "https://api.example.com",
        "device_token": "new-token",
        "retry_flush_interval_seconds": 1,
        "api_key": "secret-key",
    }
    sent_urls: list[str] = []

    async def fake_post_json(
        _client: Any,
        url: str,
        _payload: Dict[str, Any],
        _headers: Dict[str, str],
        **_kwargs: Any,
    ) -> bool:
        sent_urls.append(url)
        return True

    async def run_flush_once() -> None:
        task = asyncio.ensure_future(
            rda.retry_flush_loop(
                object(),  # type: ignore[arg-type]
                config,
                queue,
                registration_lock=asyncio.Lock(),
            )
        )
        try:
            with patch.object(rda, "post_json", fake_post_json):
                for _ in range(100):
                    if sent_urls and not queue.load():
                        break
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run_flush_once())

    assert sent_urls == [heartbeat_url]
    assert queue.load() == []


def test_token_refresh_replaces_stale_retry_when_new_registration_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed refresh queues only the new token, not the old retry."""
    _patch_registration_network(monkeypatch)
    queue = RetryQueue(tmp_path / "retry.json")
    dna_url = "https://api.example.com/api/v1/agent/device-dna"
    queue.save(
        [
            {
                "url": dna_url,
                "payload": {"device_token": "old-token"},
                "retry_count": 0,
            }
        ]
    )
    config: Dict[str, Any] = {
        "device_id": "device-android-1",
        "site_id": "site-1",
        "backend_url": "https://api.example.com",
        "api_key": "secret-key",
        "device_token": "old-token",
    }
    sent_tokens: list[Optional[str]] = []

    async def run_refresh() -> None:
        loop = asyncio.get_running_loop()
        token_event = asyncio.Event()
        attempted = asyncio.Event()

        def _on_token(_token: str) -> None:
            loop.call_soon_threadsafe(token_event.set)

        async def fake_post_json(
            _client: Any,
            url: str,
            payload: Dict[str, Any],
            _headers: Dict[str, str],
        ) -> bool:
            if url == dna_url:
                sent_tokens.append(payload.get("device_token"))
                attempted.set()
            return False

        register_push_token_listener(_on_token)
        task = asyncio.ensure_future(
            rda._push_token_refresh_loop(
                object(),  # type: ignore[arg-type]
                config,
                queue,
                token_event,
                asyncio.Lock(),
            )
        )
        try:
            with patch.object(rda, "post_json", fake_post_json):
                assert notify_android_push_token("new-token") == "new-token"
                await asyncio.wait_for(attempted.wait(), timeout=1.0)
                for _ in range(100):
                    dna_items = [
                        item
                        for item in queue.load()
                        if rda._is_device_dna_url(item.get("url", ""))
                    ]
                    if any(
                        item["payload"].get("device_token") == "new-token"
                        for item in dna_items
                    ):
                        break
                    await asyncio.sleep(0.01)
        finally:
            unregister_push_token_listener(_on_token)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run_refresh())

    assert sent_tokens == ["new-token"]
    dna_items = [
        item for item in queue.load() if rda._is_device_dna_url(item.get("url", ""))
    ]
    assert [item["payload"]["device_token"] for item in dna_items] == ["new-token"]


# ---------------------------------------------------------------------------
# Native credential storage key reconciliation
# ---------------------------------------------------------------------------


def test_native_key_helpers_strip_prefix_and_fold_device_os() -> None:
    """Capacitor Preferences keys map to logical Python field names."""
    assert normalise_native_key("homepot_device_id") == "device_id"
    assert normalise_native_key("homepot_device_os") == "os_details"
    assert normalise_native_key("device_os") == "os_details"
    assert native_key_for_write("device_id", {}) == "homepot_device_id"
    assert native_key_for_write("os_details", {}) == "homepot_device_os"
    assert native_key_for_write(AGENT_IDENTITY_KEY, {}) == AGENT_IDENTITY_KEY


def test_android_storage_reads_capacitor_prefixed_credentials() -> None:
    """Values written by the web onboarding flow are visible to Python."""
    store = MemoryNativeStore(
        {
            "homepot_device_id": "device-123",
            "homepot_api_key": "secret-key",
            "homepot_site_id": "site-1",
            "homepot_backend_url": "https://api.example.com",
            "homepot_device_name": "Front POS",
            "homepot_device_type": "pos_terminal",
            "homepot_device_os": "Android 14",
            "homepot_enrollment_method": "self-enrolled",
        }
    )
    storage = AndroidNativeStorage(store)
    assert storage.is_provisioned() is True
    assert storage.get_device_id() == "device-123"
    assert storage.get_api_key() == "secret-key"
    assert storage.get_backend_url() == "https://api.example.com"
    assert storage.get_metadata("site_id") == "site-1"
    assert storage.get_metadata("device_name") == "Front POS"
    assert storage.get_metadata("device_type") == "pos_terminal"
    assert storage.get_metadata("device_os") == "Android 14"
    assert storage.get_metadata("os_details") == "Android 14"


def test_android_storage_writes_prefixed_keys_without_duplicates() -> None:
    """Python writes into the shared Capacitor key namespace once per field."""
    store = MemoryNativeStore()
    storage = AndroidNativeStorage(store)
    storage.save(
        {
            "device_id": "device-1",
            "api_key": "key-1",
            "site_id": "site-1",
            "backend_url": "https://api.example.com",
            "os_details": "Android 14",
        }
    )
    assert store.data == {
        "homepot_device_id": "device-1",
        "homepot_api_key": "key-1",
        "homepot_site_id": "site-1",
        "homepot_backend_url": "https://api.example.com",
        "homepot_device_os": "Android 14",
    }
    storage.save({"api_key": "key-2"})
    assert len(store.data) == 5
    assert store.data["homepot_api_key"] == "key-2"


def test_android_storage_reuses_existing_unprefixed_keys() -> None:
    """Legacy/native logical keys are updated in place, never duplicated."""
    store = MemoryNativeStore({"device_id": "device-legacy", "device_os": "Android 13"})
    storage = AndroidNativeStorage(store)
    assert storage.get_device_id() == "device-legacy"
    assert storage.get_metadata("os_details") == "Android 13"
    storage.save({"os_details": "Android 14"})
    assert store.data == {"device_id": "device-legacy", "device_os": "Android 14"}


def test_android_storage_clear_preserves_agent_identity() -> None:
    """Unpair cleanup removes credentials but keeps the stable agent identity."""
    store = MemoryNativeStore(
        {
            "homepot_device_id": "device-1",
            "homepot_api_key": "secret",
            AGENT_IDENTITY_KEY: "device-identity-1",
        }
    )
    AndroidNativeStorage(store).clear()
    assert store.data == {AGENT_IDENTITY_KEY: "device-identity-1"}


class FailingReadStore(MemoryNativeStore):
    """Store double whose reads fail while writes would still succeed."""

    def __init__(self, data: Optional[Mapping[str, str]] = None) -> None:
        """Initialise with read failures enabled and mutation counters."""
        super().__init__(data)
        self.fail_reads = True
        self.write_calls = 0
        self.clear_calls = 0

    def read_all(self) -> Mapping[str, str]:
        """Raise while reads are configured to fail."""
        if self.fail_reads:
            raise RuntimeError("native bridge read failed")
        return super().read_all()

    def write_all(self, values: Mapping[str, str]) -> None:
        """Record a mutation attempt before writing."""
        self.write_calls += 1
        super().write_all(values)

    def clear(self) -> None:
        """Record a clear attempt before clearing."""
        self.clear_calls += 1
        super().clear()


def test_android_storage_mutations_abort_on_read_failure() -> None:
    """Failed native reads must not turn save/clear into destructive writes."""
    initial = {
        "homepot_device_id": "device-1",
        "homepot_api_key": "secret",
        AGENT_IDENTITY_KEY: "device-identity-1",
    }
    store = FailingReadStore(initial)
    storage = AndroidNativeStorage(store)

    storage.save({"api_key": "rotated"})
    storage.clear()

    assert store.write_calls == 0
    assert store.clear_calls == 0
    assert store.data == initial


def test_android_storage_read_precedence_matches_write() -> None:
    """Read precedence follows the same key order used for writes."""
    store = MemoryNativeStore(
        {
            "homepot_api_key": "old-prefixed",
            "api_key": "rotated-logical",
            "homepot_device_os": "Android 12",
            "device_os": "Android 14",
        }
    )
    storage = AndroidNativeStorage(store)
    assert storage.get_api_key() == "rotated-logical"
    assert storage.get_metadata("os_details") == "Android 14"
    storage.save({"api_key": "rotated-again"})
    assert store.data["api_key"] == "rotated-again"
    assert storage.get_api_key() == "rotated-again"


def test_credential_factory_uses_native_store_and_simulation_fallback(
    tmp_path: Path,
) -> None:
    """Native store wins on Android; no store degrades to memory with warning."""
    store = MemoryNativeStore()
    assert isinstance(
        create_credential_storage(native_store=store), AndroidNativeStorage
    )
    configure_android_runtime(files_dir=tmp_path, android_release="14")
    assert isinstance(create_credential_storage(), SimulationStorage)


# ---------------------------------------------------------------------------
# Identity and OS details
# ---------------------------------------------------------------------------


def test_native_identity_round_trip_and_reset(tmp_path: Path) -> None:
    """Identity lives in the native store and reset preserves credentials."""
    store = MemoryNativeStore({"homepot_device_id": "cred-device"})
    configure_android_runtime(
        native_store=store,
        files_dir=tmp_path,
        android_release="14",
    )
    base_data = dict(store.data)
    try:
        assert identity.get_device_id() is None
        created = identity.get_or_create_device_id()
        assert created.startswith("device-")
        assert store.data[AGENT_IDENTITY_KEY] == created
        assert identity.get_or_create_device_id() == created
        assert identity.get_device_id() == created
        assert identity.identity_dir() == tmp_path
        assert identity._platform_machine_id() is None
        identity.reset_device_id()
        assert identity.get_device_id() is None
        assert store.data == base_data
    finally:
        store.write_all(base_data)


def test_native_identity_read_error_is_not_treated_as_absent(tmp_path: Path) -> None:
    """A bridge read failure must not overwrite an existing agent identity."""
    initial = {
        "homepot_device_id": "cred-device",
        AGENT_IDENTITY_KEY: "device-existing-identity",
    }
    store = FailingReadStore(initial)
    configure_android_runtime(
        native_store=store,
        files_dir=tmp_path,
        android_release="14",
    )

    with pytest.raises(RuntimeError, match="native bridge read failed"):
        identity.get_or_create_device_id()
    with pytest.raises(RuntimeError, match="native bridge read failed"):
        identity.get_device_id()

    assert store.write_calls == 0
    assert store.clear_calls == 0
    assert store.data == initial


def test_identity_never_probes_machine_id_on_android(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Android identity never reads /etc/machine-id or POSIX data dirs."""
    configure_android_runtime(files_dir=tmp_path, android_release="14")

    def fail_machine_id() -> Optional[str]:
        raise AssertionError("/etc/machine-id must not be probed on Android")

    monkeypatch.setattr(identity, "_machine_id_identity", fail_machine_id)
    assert identity._platform_machine_id() is None


def test_os_identity_tolerates_simulated_windows_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows-simulating tests must not crash is_android() on POSIX hosts."""
    monkeypatch.setattr(
        os_identity,
        "_build_prop_path",
        lambda: (_ for _ in ()).throw(NotImplementedError("WindowsPath")),
    )
    assert os_identity.is_android() is False


def test_android_release_drives_os_identity(tmp_path: Path) -> None:
    """The native Build.VERSION.RELEASE is authoritative on Android."""
    configure_android_runtime(
        files_dir=tmp_path,
        android_release="14",
    )
    assert os_identity.is_android() is True
    assert os_identity.detect_os_details() == "Android 14"
    assert os_identity.ensure_android_os_details("Linux 6.1") == "Android 14"


def test_load_agent_config_uses_native_config_path_overlay_and_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Android config overlays native file/config/store and app-private paths."""
    monkeypatch.delenv("HOMEPOT_AGENT_CONFIG", raising=False)
    monkeypatch.delenv("HOMEPOT_BACKEND_URL", raising=False)
    native_config = tmp_path / "agent-config.json"
    native_config.write_text(
        json.dumps(
            {
                "command_poll_interval_seconds": 7,
                "security_checks_enabled": False,
                "os_details": "Linux 6.1",
            }
        ),
        encoding="utf-8",
    )
    files_dir = tmp_path / "files"
    store = MemoryNativeStore(
        {
            "homepot_device_id": "device-android-1",
            "homepot_api_key": "secret-key",
            "homepot_site_id": "site-1",
            "homepot_backend_url": "https://api.example.com",
            "homepot_device_name": "Counter POS",
            "homepot_device_type": "pos_terminal",
            "homepot_device_os": "Android 12",
        }
    )
    configure_android_runtime(
        native_store=store,
        files_dir=files_dir,
        config_path=native_config,
        config={"heartbeat_interval_seconds": 12, "alerts_enabled": False},
        android_release="14",
    )

    config = rda.load_agent_config()

    assert config["device_id"] == "device-android-1"
    assert config["api_key"] == "secret-key"
    assert config["site_id"] == "site-1"
    assert config["backend_url"] == "https://api.example.com"
    assert config["device_name"] == "Counter POS"
    assert config["command_poll_interval_seconds"] == 7
    assert config["heartbeat_interval_seconds"] == 12
    assert config["alerts_enabled"] is False
    assert config["security_checks_enabled"] is False
    assert config["os_details"] == "Android 14"
    assert config["ipc_enabled"] is False
    assert config["log_file"] == str(files_dir / "logs" / "agent.log")
    assert config["submission_log_path"] == str(files_dir / "submissions.jsonl")


@pytest.mark.parametrize(
    "token_key",
    [
        "homepot_device_token",
        "homepot_push_token",
        "homepot_fcm_token",
    ],
)
def test_load_agent_config_reads_native_push_token_aliases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    token_key: str,
) -> None:
    """Native FCM token keys are all supplied to runtime registration."""
    monkeypatch.delenv("HOMEPOT_AGENT_CONFIG", raising=False)
    monkeypatch.delenv("HOMEPOT_BACKEND_URL", raising=False)
    store = MemoryNativeStore(
        {
            "homepot_device_id": "device-android-1",
            "homepot_api_key": "secret-key",
            "homepot_site_id": "site-1",
            "homepot_backend_url": "https://api.example.com",
            token_key: "fcm-token-from-store",
        }
    )
    configure_android_runtime(
        native_store=store,
        files_dir=tmp_path / "files",
        android_release="14",
    )

    config = rda.load_agent_config()

    assert config["device_token"] == "fcm-token-from-store"


def test_load_agent_config_android_without_config_file_uses_overlay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing native config path does not read a repo checkout path."""
    monkeypatch.delenv("HOMEPOT_AGENT_CONFIG", raising=False)
    monkeypatch.delenv("HOMEPOT_BACKEND_URL", raising=False)
    configure_android_runtime(
        native_store=MemoryNativeStore(),
        files_dir=tmp_path / "files",
        config_path=tmp_path / "missing.json",
        config={
            "backend_url": "https://api.example.com",
            "device_id": "from-overlay",
            "site_id": "site-1",
            "api_key": "overlay-key",
        },
        android_release="15",
    )

    config = rda.load_agent_config()

    assert config["device_id"] == "from-overlay"
    assert config["api_key"] == "overlay-key"
    assert config["os_details"] == "Android 15"
    assert config["log_file"] == str(tmp_path / "files" / "logs" / "agent.log")


def test_load_agent_config_android_ignores_repo_config_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Android without a native config path uses code defaults, not the repo file."""
    monkeypatch.delenv("HOMEPOT_AGENT_CONFIG", raising=False)
    monkeypatch.delenv("HOMEPOT_BACKEND_URL", raising=False)
    configure_android_runtime(
        native_store=MemoryNativeStore(
            {
                "homepot_device_id": "device-android-1",
                "homepot_api_key": "secret-key",
                "homepot_site_id": "site-1",
                "homepot_backend_url": "https://api.example.com",
            }
        ),
        files_dir=tmp_path / "files",
        android_release="14",
    )

    config = rda.load_agent_config()

    assert config["device_id"] == "device-android-1"
    assert config["api_key"] == "secret-key"
    assert config["os_details"] == "Android 14"
    assert config["ipc_enabled"] is False
    assert config["log_file"] == str(tmp_path / "files" / "logs" / "agent.log")
    assert config["submission_log_path"] == str(
        tmp_path / "files" / "submissions.jsonl"
    )


# ---------------------------------------------------------------------------
# Events, command routing, lifecycle, and elevation guards
# ---------------------------------------------------------------------------


def test_android_notify_and_update_events_replace_stdout_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Android emits bridge events and never prints reserved desktop markers."""
    events, callback = _events_sink()
    configure_android_runtime(
        files_dir=tmp_path,
        android_release="14",
        event_callback=callback,
    )
    printed: list[Any] = []
    monkeypatch.setattr(
        "builtins.print", lambda *args, **kwargs: printed.append(args), raising=False
    )

    notify_result = cp._run_notify_user({"title": "Test", "message": "hello"})
    assert notify_result["status"] == "completed"

    update_result = cp._update_app({})
    rollback_result = cp._rollback_app({})
    assert update_result["status"] == "failed"
    assert "native bridge callback" in update_result["result"]["error"]
    assert rollback_result["status"] == "failed"
    assert "native bridge callback" in rollback_result["result"]["error"]

    cp._emit_app_action_request("update_app", "cmd-update")
    cp._emit_app_action_request("rollback_app", "cmd-rollback")

    decoded = _decoded_events(events)
    assert decoded[0] == {
        "event": "notify_user",
        "payload": {"message": "hello", "title": "Test"},
    }
    assert {
        "event": "update_app_requested",
        "payload": {"command_id": "cmd-update"},
    } in decoded
    assert {
        "event": "rollback_app_requested",
        "payload": {"command_id": "cmd-rollback"},
    } in decoded
    assert printed == []


def test_desktop_app_action_still_prints_marker() -> None:
    """Without a bridge, update/rollback keep the Electron stdout contract."""
    with patch("homepot.agent.utils.command_poller.print") as emit:
        cp._emit_app_action_request("update_app", "cmd-1")
    emit.assert_called_once_with(f"{cp.UPDATE_APP_MARKER} cmd-1", flush=True)


def test_android_notify_without_callback_fails_explicitly(tmp_path: Path) -> None:
    """Android notify_user never reports false success without the bridge."""
    configure_android_runtime(files_dir=tmp_path, android_release="14")
    result = cp._run_notify_user({"message": "hello"})
    assert result["status"] == "failed"
    assert "native bridge callback" in result["result"]["error"]


def test_android_elevation_and_service_commands_fail_without_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Android never invokes POSIX/Windows elevation or service helpers."""
    configure_android_runtime(files_dir=tmp_path, android_release="14")

    assert elevation.is_elevation_supported() is False

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("elevation helper must not be called on Android")

    with (
        patch.object(cp.elevation_util, "is_elevation_supported", fail),
        patch.object(cp.elevation_util, "elevated_command_argv", fail),
        patch.object(cp.elevation_util, "run_elevated", fail),
    ):
        assert (
            cp._execute_local({"payload": {"data": {"command": "id"}}}, script=False)[
                "status"
            ]
            == "failed"
        )
        assert cp._system_control("restart")["status"] == "failed"
        assert cp._restart_service({"service_name": "svc"})["status"] == "failed"
        assert (
            cp._set_service_state({"service_name": "svc", "action": "start"})["status"]
            == "failed"
        )

    monkeypatch.setattr(
        elevation,
        "provision_elevation",
        lambda: (_ for _ in ()).throw(AssertionError("must not provision")),
    )
    monkeypatch.setattr(
        elevation,
        "deprovision_elevation",
        lambda: (_ for _ in ()).throw(AssertionError("must not deprovision")),
    )
    elevation.sync_os_elevation({"root_access": True})
    elevation.sync_os_elevation({"root_access": False})


def test_resolve_lifecycle_result_flags() -> None:
    """Lifecycle flags map to typed results and are consumed once."""
    assert rda._resolve_lifecycle_result() is AgentLifecycleResult.STOPPED
    rda._request_agent_restart()
    assert rda._resolve_lifecycle_result() is AgentLifecycleResult.RESTART_REQUESTED
    assert rda._resolve_lifecycle_result() is AgentLifecycleResult.STOPPED
    rda._request_unpaired_stop()
    assert rda._resolve_lifecycle_result() is AgentLifecycleResult.UNPAIRED
    assert rda._resolve_lifecycle_result() is AgentLifecycleResult.STOPPED
    rda._request_agent_restart()
    rda._request_unpaired_stop()
    assert rda._resolve_lifecycle_result() is AgentLifecycleResult.RESTART_REQUESTED
    assert rda._resolve_lifecycle_result() is AgentLifecycleResult.STOPPED


@pytest.mark.parametrize(
    (
        "restart_reason",
        "prior_restart_count",
        "expected_unclean",
        "expected_lifecycle_log",
    ),
    [
        (
            "Agent runtime hung: no activity for 90000ms",
            False,
            True,
            True,
        ),
        (None, False, False, False),
        (None, True, True, True),
    ],
)
def test_run_agent_returns_typed_lifecycle_on_android(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    restart_reason: Any,
    prior_restart_count: bool,
    expected_unclean: bool,
    expected_lifecycle_log: bool,
) -> None:
    """Android run_agent classifies restart context and returns a typed result."""
    if prior_restart_count:
        (tmp_path / ".agent_restart_count").write_text("1")
    events, callback = _events_sink()
    configure_android_runtime(
        files_dir=tmp_path,
        android_release="14",
        event_callback=callback,
    )
    config = {
        "backend_url": "https://api.example.com",
        "device_id": "device-android-1",
        "api_key": "secret-key",
        "site_id": "site-1",
        "os_details": "Android 14",
        "submission_log_path": str(tmp_path / "submissions.jsonl"),
        "security_checks_enabled": False,
        "watchdog_interval_seconds": 1,
        "shutdown_timeout_seconds": 1,
        "command_poll_interval_seconds": 1,
    }
    if restart_reason is not None:
        config["last_restart_reason"] = restart_reason

    class FakePushListener:
        """Minimal push listener double for run_agent lifecycle testing."""

        def __init__(self) -> None:
            """Create a fresh wake event for the running loop."""
            self.wake_event = asyncio.Event()
            self.wns_channel_mgr = None

        async def start(self) -> None:
            """No-op start."""
            return None

        async def stop(self) -> None:
            """No-op stop."""
            return None

    class FakeAsyncClient:
        """Async context manager standing in for httpx.AsyncClient."""

        def __init__(self, **_kwargs: Any) -> None:
            """Accept client kwargs."""

        async def __aenter__(self) -> "FakeAsyncClient":
            """Enter the client context."""
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            """Exit the client context."""
            return None

    async def noop_loop(*_args: Any, **_kwargs: Any) -> None:
        """Return immediately so run_agent reaches its shutdown path."""
        return None

    async def noop_async(*_args: Any, **_kwargs: Any) -> None:
        """No-op async lifecycle helper."""
        return None

    monkeypatch.setattr(rda, "load_agent_config", lambda: dict(config))
    monkeypatch.setattr(rda, "configure_agent_logging", lambda **_kwargs: None)
    monkeypatch.setattr(rda, "logging_config_from_config", lambda _cfg: {})
    monkeypatch.setattr(rda, "create_credential_storage", SimulationStorage)
    monkeypatch.setattr(rda, "start_local_ipc_server", lambda _cfg: None)
    monkeypatch.setattr(
        rda, "create_push_listener", lambda *_a, **_k: FakePushListener()
    )
    monkeypatch.setattr(rda, "send_registration", noop_async)
    monkeypatch.setattr(rda, "send_final_offline_heartbeat", noop_async)
    for loop_name in (
        "heartbeat_loop",
        "telemetry_loop",
        "live_logs_loop",
        "retry_flush_loop",
        "alerts_loop",
        "pending_commands_loop",
        "command_result_loop",
        "_watchdog_loop",
        "_push_token_refresh_loop",
        "security_loop",
    ):
        monkeypatch.setattr(rda, loop_name, noop_loop)
    monkeypatch.setattr(rda.httpx, "AsyncClient", FakeAsyncClient)
    import homepot.agent.utils.event_reporter as event_reporter

    log_events: list[Dict[str, Any]] = []
    audit_events: list[Dict[str, Any]] = []

    async def capture_log_event(_client: Any, _config: Any, **kwargs: Any) -> None:
        log_events.append(kwargs)

    async def capture_audit_event(_client: Any, _config: Any, **kwargs: Any) -> None:
        audit_events.append(kwargs)

    monkeypatch.setattr(event_reporter, "emit_log_event", capture_log_event)
    monkeypatch.setattr(event_reporter, "emit_audit_event", capture_audit_event)
    rda._request_unpaired_stop()

    result = asyncio.run(rda.run_agent())

    assert result is AgentLifecycleResult.UNPAIRED
    lifecycle_events = [
        item for item in _decoded_events(events) if item["event"] == "lifecycle_changed"
    ]
    assert any(item["payload"].get("result") == "unpaired" for item in lifecycle_events)
    running_event = next(
        item for item in lifecycle_events if item["payload"].get("state") == "running"
    )
    assert running_event["payload"]["unclean_shutdown"] is expected_unclean
    assert running_event["payload"]["restart_count"] >= 1
    if restart_reason is not None:
        assert running_event["payload"]["last_restart_reason"] == restart_reason
    else:
        assert "last_restart_reason" not in running_event["payload"]
    restart_logs = [
        event for event in log_events if event.get("category") == "lifecycle"
    ]
    if expected_lifecycle_log:
        assert len(restart_logs) == 1
        assert restart_logs[0]["level"] == "warning"
        assert (
            restart_reason or "previous session did not exit cleanly"
        ) in restart_logs[0]["message"]
        assert restart_logs[0]["context"]["unclean_shutdown"] is True
        if restart_reason is not None:
            assert restart_logs[0]["context"]["last_restart_reason"] == restart_reason
    else:
        assert restart_logs == []
    started_audit = next(
        event for event in audit_events if event.get("event_type") == "agent_started"
    )
    assert started_audit["metadata"]["unclean_shutdown"] is expected_unclean
    if restart_reason is not None:
        assert started_audit["metadata"]["last_restart_reason"] == restart_reason
    else:
        assert "last_restart_reason" not in started_audit["metadata"]
    assert (tmp_path / "clean-shutdown.marker").exists()


# ---------------------------------------------------------------------------
# Thread-safe wake hook
# ---------------------------------------------------------------------------


def test_wake_hook_applies_pending_wake_when_listener_starts() -> None:
    """A wake-up arriving before start is applied once polling starts."""
    listener = PushWakeupListener("dev-pending")
    assert request_push_wake() is False

    async def run() -> None:
        await listener.start()
        try:
            await asyncio.wait_for(listener.wake_event.wait(), timeout=1.0)
        finally:
            await listener.stop()

    asyncio.run(run())


def test_wake_hook_is_thread_safe_while_listener_runs() -> None:
    """A native callback thread can wake a listener running on the loop."""
    results: list[bool] = []

    async def run() -> None:
        listener = PushWakeupListener("dev-thread")
        await listener.start()
        try:
            worker = threading.Thread(
                target=lambda: results.append(request_push_wake())
            )
            worker.start()
            await asyncio.to_thread(worker.join, 2.0)
            await asyncio.wait_for(listener.wake_event.wait(), timeout=1.0)
        finally:
            await listener.stop()

    asyncio.run(run())
    assert results == [True]


# ---------------------------------------------------------------------------
# Android entry point
# ---------------------------------------------------------------------------


def test_android_entry_configure_wake_refresh_and_runtime_info(
    tmp_path: Path,
) -> None:
    """The entry configures the bridge, emits token events, and reports info."""
    events, callback = _events_sink()
    store = MemoryNativeStore({"homepot_device_id": "device-1"})
    android_entry.configure_runtime(
        native_store=store,
        files_dir=tmp_path,
        config='{"alerts_enabled": false}',
        event_callback=callback,
        android_release="14",
    )
    bridge = get_android_runtime_bridge()
    assert bridge.store is store
    assert bridge.files_dir == tmp_path
    assert bridge.config == {"alerts_enabled": False}
    assert get_android_runtime_bridge().android_release == "14"

    assert android_entry.request_token_refresh("registration") is True
    assert _decoded_events(events)[-1] == {
        "event": "token_refresh_needed",
        "payload": {"reason": "registration"},
    }
    assert android_entry.wake() is False

    info = json.loads(android_entry.runtime_info())
    assert info["implementation"] == "CPython"
    assert set(info["modules"]) >= {"homepot.agent.android_entry"}
    assert all(status["imported"] for status in info["modules"].values())
    assert all(status["imported"] for status in info["packages"].values())


def test_android_entry_run_runtime_returns_lifecycle_and_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Entry returns the typed result and supports cross-thread stop."""
    started = threading.Event()
    seen_shutdown = threading.Event()

    async def fake_run_agent(
        shutdown_event: Optional[asyncio.Event] = None,
    ) -> AgentLifecycleResult:
        assert shutdown_event is not None
        started.set()
        await shutdown_event.wait()
        seen_shutdown.set()
        return AgentLifecycleResult.STOPPED

    monkeypatch.setattr(android_entry, "run_agent", fake_run_agent)
    result_holder: list[str] = []
    worker = threading.Thread(
        target=lambda: result_holder.append(android_entry.run_runtime())
    )
    worker.start()
    assert started.wait(2.0)
    assert android_entry.request_stop() is True
    worker.join(2.0)
    assert not worker.is_alive()
    assert seen_shutdown.is_set()
    assert result_holder == ["stopped"]


def test_android_entry_configure_for_java_adapts_store_and_events(
    tmp_path: Path,
) -> None:
    """Chaquopy can configure the bridge with Java-shaped store/callback."""
    store = JavaJsonStore(
        {
            "homepot_device_id": "device-java-1",
            "homepot_api_key": "secret-key",
            "homepot_backend_url": "https://api.example.com",
        }
    )
    delegate = JavaEventDelegate()
    rda._request_unpaired_stop()

    android_entry.configure_for_java(
        store,
        str(tmp_path),
        '{"alerts_enabled": false}',
        delegate,
        "14",
    )

    bridge = get_android_runtime_bridge()
    assert bridge.files_dir == tmp_path
    assert bridge.config == {"alerts_enabled": False}
    assert bridge.android_release == "14"
    # Stale lifecycle flags from an earlier run are cleared on configure.
    assert rda._resolve_lifecycle_result() is AgentLifecycleResult.STOPPED

    cred = create_credential_storage()
    assert isinstance(cred, AndroidNativeStorage)
    assert cred.get_device_id() == "device-java-1"
    assert cred.get_api_key() == "secret-key"
    cred.save({"site_id": "site-java-1"})
    assert store.data["homepot_site_id"] == "site-java-1"

    assert android_entry.request_token_refresh("java") is True
    assert _decoded_events(delegate.events)[-1] == {
        "event": "token_refresh_needed",
        "payload": {"reason": "java"},
    }
    assert execute_native_action("get_battery_status", {"probe": True}) == {
        "ok": True,
        "result": {"action": "get_battery_status"},
    }
    assert delegate.actions == [("get_battery_status", {"probe": True})]
    cred.clear()
    assert store.data == {}
    assert store.clear_calls == 1


def test_execute_native_action_reports_bridge_failures(tmp_path: Path) -> None:
    """Missing and failing native action callbacks produce explicit errors."""
    configure_android_runtime(files_dir=tmp_path, android_release="14")
    assert execute_native_action("get_battery_status") is None

    def broken(_action: str, _payload: str) -> str:
        raise RuntimeError("native bridge down")

    configure_android_runtime(native_action_callback=broken)
    result = execute_native_action("get_battery_status")
    assert result is not None
    assert result["ok"] is False
    assert "native bridge down" in result["error"]


def test_android_command_journal_uses_embedded_files_dir(tmp_path: Path) -> None:
    """The durable command journal is stored inside the Android files dir."""
    from homepot.agent.utils.command_journal import CommandJournal

    android_entry.configure_runtime(files_dir=tmp_path, android_release="17")
    journal = CommandJournal()
    assert journal.path == tmp_path / ".agent_command_journal.json"
    journal.record(
        "cmd-android-journal",
        "ping",
        "completed",
        {"message": "pong"},
    )
    assert (tmp_path / ".agent_command_journal.json").is_file()
    loaded = CommandJournal().get("cmd-android-journal")
    assert loaded is not None
    assert loaded["status"] == "completed"
    assert loaded["result"] == {"message": "pong"}


def test_android_update_commands_start_native_updater(tmp_path: Path) -> None:
    """Android update/rollback commands start the native updater action."""
    calls: list[tuple[str, Dict[str, Any]]] = []

    def native_action(action: str, payload_json: str) -> str:
        calls.append((action, json.loads(payload_json)))
        return json.dumps(
            {
                "ok": True,
                "result": {
                    "message": (
                        "rollback initiated"
                        if action == "rollback_app"
                        else "update initiated"
                    )
                },
            }
        )

    configure_android_runtime(
        files_dir=tmp_path,
        android_release="14",
        native_action_callback=native_action,
    )
    update = cp.process_command(
        {"command_id": "cmd-update", "command_type": "update_app"},
        {"manage_access": True, "root_access": False},
    )
    rollback = cp.process_command(
        {"command_id": "cmd-rollback", "command_type": "rollback_app"},
        {"manage_access": True, "root_access": False},
    )

    assert update["status"] == "sent"
    assert update["deferred"] is True
    assert update["result"]["message"] == "update initiated"
    assert rollback["status"] == "sent"
    assert rollback["deferred"] is True
    assert rollback["result"]["message"] == "rollback initiated"
    assert calls == [
        ("update_app", {"command_id": "cmd-update"}),
        ("rollback_app", {"command_id": "cmd-rollback"}),
    ]


def test_android_update_command_reports_native_error(tmp_path: Path) -> None:
    """Native updater errors fail the command instead of reporting success."""
    configure_android_runtime(
        files_dir=tmp_path,
        android_release="14",
        native_action_callback=lambda _a, _p: json.dumps(
            {"ok": False, "error": "An app update is already in progress"}
        ),
    )
    result = cp._update_app({"command_id": "cmd-update"})
    assert result["status"] == "failed"
    assert "already in progress" in result["result"]["error"]


def test_android_battery_status_uses_native_action(tmp_path: Path) -> None:
    """Android battery commands and status snapshots use BatteryManager."""

    def native_action(action: str, payload: str) -> str:
        assert action == "get_battery_status"
        assert json.loads(payload) == {}
        return json.dumps(
            {
                "ok": True,
                "result": {
                    "has_battery": True,
                    "percent": 73.5,
                    "charging": True,
                    "seconds_left": None,
                    "source": "android",
                },
            }
        )

    configure_android_runtime(
        files_dir=tmp_path,
        android_release="14",
        native_action_callback=native_action,
    )
    result = cp._run_get_battery_status({})
    assert result == {
        "status": "completed",
        "result": {
            "has_battery": True,
            "percent": 73.5,
            "charging": True,
            "seconds_left": None,
            "source": "android",
        },
    }
    snapshot = cp.get_battery_snapshot()
    assert snapshot["percent"] == 73.5
    assert snapshot["charging"] is True


def test_android_system_metrics_prefer_native_bridge() -> None:
    """Android telemetry uses the native system metrics action when available."""
    calls: list[tuple[str, Dict[str, Any]]] = []

    def native_action(action: str, payload_json: str) -> str:
        calls.append((action, json.loads(payload_json)))
        if action != "get_system_metrics":
            return json.dumps({"ok": False, "error": f"unexpected action {action}"})
        return json.dumps(
            {
                "ok": True,
                "result": {
                    "cpu_usage": 12.3,
                    "memory_usage": 45.6,
                    "disk_usage": 16.0,
                    "uptime_seconds": 1234,
                    "network_download_bytes_s": 2048.0,
                    "network_upload_bytes_s": 512.0,
                    "source": "android",
                },
            }
        )

    configure_android_runtime(
        android_release="14",
        native_action_callback=native_action,
    )
    metrics = telemetry.collect_system_telemetry()
    assert metrics["cpu_usage"] == 12.3
    assert metrics["memory_usage"] == 45.6
    assert metrics["disk_usage"] == 16.0
    assert metrics["uptime_seconds"] == 1234
    assert metrics["network_download_bytes_s"] == 2048.0
    assert metrics["network_upload_bytes_s"] == 512.0
    assert telemetry.collect_uptime_seconds() == 1234
    assert calls
    assert all(action == "get_system_metrics" for action, _ in calls)


def test_android_network_info_uses_native_bridge_and_omits_connection_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Android Live Logs network fields come from native APIs, not blocked /proc."""
    monkeypatch.setattr(
        "homepot.agent.utils.device_dna.get_local_ip",
        lambda: "192.0.2.10",
    )

    def native_action(action: str, _payload: str) -> str:
        if action != "get_system_metrics":
            return json.dumps({"ok": False, "error": f"unexpected action {action}"})
        return json.dumps(
            {
                "ok": True,
                "result": {
                    "network_connection_type": "wifi",
                    "network_interface": "wlan0",
                    "network_ssid": None,
                },
            }
        )

    configure_android_runtime(
        files_dir=tmp_path,
        android_release="14",
        native_action_callback=native_action,
    )
    cp._sensor_cache.clear()
    info = cp.get_network_connection_info()
    assert info["connection_type"] == "wifi"
    assert info["interface"] == "wlan0"
    assert info["ip_address"] == "192.0.2.10"
    cp._sensor_cache.clear()
    assert cp.get_active_connections() is None


def test_android_system_metrics_fall_back_when_native_action_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed native metrics action falls back to psutil values."""
    configure_android_runtime(
        files_dir=tmp_path,
        android_release="14",
        native_action_callback=lambda _action, _payload: json.dumps(
            {"ok": False, "error": "native metrics unavailable"}
        ),
    )
    monkeypatch.setattr(telemetry.psutil, "cpu_percent", lambda interval=None: 33.3)
    monkeypatch.setattr(
        telemetry.psutil,
        "virtual_memory",
        lambda: type("Mem", (), {"percent": 44.4})(),
    )
    monkeypatch.setattr(
        telemetry.psutil,
        "disk_usage",
        lambda path: type("Disk", (), {"percent": 55.5})(),
    )
    monkeypatch.setattr(telemetry.psutil, "boot_time", lambda: time.time() - 60.0)

    metrics = telemetry.collect_system_telemetry()
    assert metrics["cpu_usage"] == 33.3
    assert metrics["memory_usage"] == 44.4
    assert metrics["disk_usage"] == 55.5
    assert metrics["uptime_seconds"] >= 59


def test_android_battery_status_without_native_bridge_fails_explicitly(
    tmp_path: Path,
) -> None:
    """Android never fabricates battery status without the native bridge."""
    configure_android_runtime(files_dir=tmp_path, android_release="14")
    result = cp._run_get_battery_status({})
    assert result["status"] == "failed"
    assert "native bridge callback" in result["result"]["error"]


def test_android_set_battery_alert_uses_native_battery_and_app_files_dir(
    tmp_path: Path,
) -> None:
    """Battery alert policy persists inside the app files directory."""

    def native_action(_action: str, _payload: str) -> str:
        return json.dumps(
            {
                "ok": True,
                "result": {
                    "has_battery": True,
                    "percent": 80.0,
                    "charging": False,
                    "seconds_left": None,
                    "source": "android",
                },
            }
        )

    configure_android_runtime(
        files_dir=tmp_path,
        android_release="14",
        native_action_callback=native_action,
    )
    result = cp._run_set_battery_alert({"threshold_percent": 30, "action": "log"})
    assert result["status"] == "completed"
    assert result["result"]["current_battery_percent"] == 80.0
    policy_path = tmp_path / "battery_alert_policy.json"
    assert result["result"]["policy_path"] == str(policy_path)
    assert policy_path.exists()


def test_android_set_battery_alert_fails_when_native_battery_unavailable(
    tmp_path: Path,
) -> None:
    """Battery alert policy is not persisted when native battery read fails."""
    configure_android_runtime(files_dir=tmp_path, android_release="14")
    result = cp._run_set_battery_alert({"threshold_percent": 30, "action": "log"})
    assert result["status"] == "failed"
    assert "native bridge callback" in result["result"]["error"]
    assert not (tmp_path / "battery_alert_policy.json").exists()


def test_runtime_imports_without_fastapi_or_uvicorn() -> None:
    """Desktop-only IPC imports stay conditional for the Android APK."""
    code = """
import importlib
import json
import sys

class BlockBackendStack:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in {"fastapi", "uvicorn", "pydantic"}:
            raise ModuleNotFoundError(fullname)
        return None

sys.meta_path.insert(0, BlockBackendStack())
import psutil

def denied(*_args, **_kwargs):
    raise PermissionError("/proc/stat")

for attr in (
    "cpu_percent",
    "virtual_memory",
    "disk_usage",
    "disk_io_counters",
    "net_io_counters",
    "boot_time",
):
    setattr(psutil, attr, denied)

import homepot.agent.real_device_agent as rda
assert rda._LOCAL_IPC_AVAILABLE is False
assert rda.start_local_ipc_server({"ipc_enabled": True}) is None
import homepot.agent.android_entry as ae
info = json.loads(ae.runtime_info())
assert info["local_ipc_available"] is False
assert all(status["imported"] for status in info["modules"].values())
assert all(
    info["excluded_packages_absent"][name]
    for name in ("fastapi", "uvicorn", "pydantic")
)
from homepot.agent.utils import telemetry
metrics = telemetry.collect_system_telemetry()
assert metrics["cpu_usage"] == 0.0, metrics
assert metrics["memory_usage"] == 0.0, metrics
assert metrics["disk_usage"] == 0.0, metrics
print("ok")
"""
    workspace_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    backend_src = str(workspace_root / "backend" / "src")
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (backend_src, env.get("PYTHONPATH", "")) if part
    )
    completed = subprocess.run(  # noqa: S603 - fixed interpreter argv
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "ok"
