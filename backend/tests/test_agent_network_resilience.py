"""Tests for Android network-change wake and HTTP connection reset."""

import asyncio
import logging
import signal
from typing import Any, Dict, List
from unittest.mock import AsyncMock, patch

import pytest

from homepot.agent import android_entry
from homepot.agent import real_device_agent as rda
from homepot.agent.utils import http_client as http_client_module
from homepot.agent.utils.http_client import ResettableAsyncClient
from homepot.agent.utils.push_listener import (
    PushWakeupListener,
    request_push_wake,
    reset_push_wake_state,
)
from homepot.agent.utils.retry_queue import RetryQueue


class FakeAsyncClient:
    """Minimal httpx.AsyncClient stand-in that tracks lifecycle and requests."""

    instances: List["FakeAsyncClient"] = []

    def __init__(self, **kwargs: Any) -> None:
        """Store construction kwargs and register this fake instance."""
        self.kwargs = kwargs
        self.closed = False
        self.requests: List[tuple] = []
        FakeAsyncClient.instances.append(self)

    async def __aenter__(self) -> "FakeAsyncClient":
        """Enter the fake client context."""
        return self

    async def __aexit__(self, *_args: Any) -> None:
        """Close on context exit."""
        await self.aclose()

    async def request(self, *args: Any, **kwargs: Any) -> str:
        """Record and answer a generic request."""
        self.requests.append(("request", args, kwargs))
        return "ok"

    async def get(self, *args: Any, **kwargs: Any) -> str:
        """Record and answer a GET request."""
        self.requests.append(("get", args, kwargs))
        return "ok"

    async def post(self, *args: Any, **kwargs: Any) -> str:
        """Record and answer a POST request."""
        self.requests.append(("post", args, kwargs))
        return "ok"

    async def aclose(self) -> None:
        """Mark the fake client closed."""
        self.closed = True


def test_resettable_client_swaps_and_retires_old_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resetting creates a fresh client and closes the retired one after delay."""
    FakeAsyncClient.instances = []
    monkeypatch.setattr(http_client_module.httpx, "AsyncClient", FakeAsyncClient)

    async def run() -> None:
        wrapper = ResettableAsyncClient({"verify": True}, retire_delay_seconds=0.03)
        async with wrapper:
            assert await wrapper.get("http://example") == "ok"
            first = FakeAsyncClient.instances[0]
            assert first.requests
            await wrapper.reset_connections()
            assert len(FakeAsyncClient.instances) == 2
            second = FakeAsyncClient.instances[1]
            assert await wrapper.post("http://example") == "ok"
            assert second.requests and len(second.requests) == 1
            await asyncio.sleep(0.08)
            assert first.closed is True
            assert second.closed is False
        assert second.closed is True

    asyncio.run(run())
    assert all(client.closed for client in FakeAsyncClient.instances)


def test_push_wake_callback_resets_before_setting_wake_events() -> None:
    """A wake callback runs before heartbeat/command wake events are set."""
    reset_push_wake_state()
    order: List[str] = []

    async def run() -> None:
        listener = PushWakeupListener("device-wake")
        await listener.start()
        try:

            async def reset_connections() -> None:
                order.append("reset")
                await asyncio.sleep(0)

            listener.set_wake_callback(reset_connections)
            listener.wake()
            await asyncio.wait_for(listener.wake_event.wait(), timeout=1.0)
            await asyncio.wait_for(listener.heartbeat_wake_event.wait(), timeout=1.0)
            assert order == ["reset"]
        finally:
            listener.set_wake_callback(None)
            await listener.stop()

    asyncio.run(run())
    reset_push_wake_state()


def test_android_wake_triggers_connection_reset_and_both_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Android entry wake resets connections and wakes both runtime loops."""
    FakeAsyncClient.instances = []
    monkeypatch.setattr(http_client_module.httpx, "AsyncClient", FakeAsyncClient)
    reset_push_wake_state()

    async def run() -> None:
        listener = PushWakeupListener("device-android")
        wrapper = ResettableAsyncClient({}, retire_delay_seconds=0.01)
        listener.set_wake_callback(wrapper.reset_connections)
        async with wrapper:
            await listener.start()
            try:
                assert android_entry.wake() is True
                await asyncio.wait_for(
                    listener.heartbeat_wake_event.wait(), timeout=1.0
                )
                await asyncio.wait_for(listener.wake_event.wait(), timeout=1.0)
                assert len(FakeAsyncClient.instances) == 2
            finally:
                listener.set_wake_callback(None)
                await listener.stop()

    asyncio.run(run())
    reset_push_wake_state()


def test_install_wake_signal_handler_registers_sigusr1() -> None:
    """Desktop POSIX hosts register SIGUSR1 to wake the active listener."""
    if not hasattr(signal, "SIGUSR1"):
        pytest.skip("SIGUSR1 is not available on this platform")

    calls: List[tuple[int, Any]] = []

    class FakeLoop:
        """Capture signal handler registrations."""

        def add_signal_handler(self, sig: int, callback: Any) -> None:
            calls.append((sig, callback))

    assert rda.install_wake_signal_handler(FakeLoop()) is True  # type: ignore[arg-type]
    assert calls == [(signal.SIGUSR1, request_push_wake)]


def test_install_wake_signal_handler_tolerates_unsupported_loop() -> None:
    """Windows-style loops that reject signal handlers degrade cleanly."""

    class UnsupportedLoop:
        """Raise NotImplementedError like the Windows event loop."""

        def add_signal_handler(self, sig: int, callback: Any) -> None:
            raise NotImplementedError("not supported")

    assert rda.install_wake_signal_handler(UnsupportedLoop()) is False  # type: ignore[arg-type]


def test_heartbeat_loop_wakes_before_long_interval() -> None:
    """Setting the heartbeat wake event triggers an immediate next heartbeat."""
    config: Dict[str, Any] = {
        "device_id": "dev-1",
        "site_id": "site-1",
        "api_key": "key",
        "backend_url": "http://testserver",
        "heartbeat_interval_seconds": 60,
    }
    wake_event = asyncio.Event()
    post = AsyncMock(return_value=True)

    async def run() -> None:
        with (
            patch.object(rda, "post_json", new=post),
            patch.object(rda, "emit_agent_event", return_value=False),
        ):
            task = asyncio.create_task(
                rda.heartbeat_loop(
                    object(),
                    config,
                    RetryQueue(),
                    None,
                    wake_event=wake_event,
                )
            )
            try:
                deadline = asyncio.get_running_loop().time() + 1.0
                while post.await_count < 1:
                    if asyncio.get_running_loop().time() > deadline:
                        raise AssertionError("First heartbeat did not run")
                    await asyncio.sleep(0.01)
                wake_event.set()
                deadline = asyncio.get_running_loop().time() + 1.0
                while post.await_count < 2:
                    if asyncio.get_running_loop().time() > deadline:
                        raise AssertionError("Heartbeat wake did not fire early")
                    await asyncio.sleep(0.01)
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    asyncio.run(run())
    assert post.await_count >= 2


def test_retry_flush_loop_wakes_before_long_interval() -> None:
    """Setting the wake event flushes the retry queue without waiting."""

    class CountingQueue:
        """Queue stand-in that counts flush attempts."""

        calls = 0

        def dequeue_ready(self) -> List[Dict[str, Any]]:
            """Count each flush attempt and report no queued items."""
            CountingQueue.calls += 1
            return []

    config: Dict[str, Any] = {"retry_flush_interval_seconds": 60}
    wake_event = asyncio.Event()
    queue = CountingQueue()

    async def run() -> None:
        task = asyncio.create_task(
            rda.retry_flush_loop(
                object(),
                config,
                queue,  # type: ignore[arg-type]
                wake_event=wake_event,
            )
        )
        try:
            deadline = asyncio.get_running_loop().time() + 1.0
            while CountingQueue.calls < 1:
                if asyncio.get_running_loop().time() > deadline:
                    raise AssertionError("First retry flush did not run")
                await asyncio.sleep(0.01)
            wake_event.set()
            deadline = asyncio.get_running_loop().time() + 1.0
            while CountingQueue.calls < 2:
                if asyncio.get_running_loop().time() > deadline:
                    raise AssertionError("Retry flush wake did not fire early")
                await asyncio.sleep(0.01)
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    asyncio.run(run())
    assert CountingQueue.calls >= 2


def test_resettable_client_aclose_closes_retired_before_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shutdown closes a retired client instead of leaking it."""
    FakeAsyncClient.instances = []
    monkeypatch.setattr(http_client_module.httpx, "AsyncClient", FakeAsyncClient)

    async def run() -> None:
        wrapper = ResettableAsyncClient({}, retire_delay_seconds=60.0)
        async with wrapper:
            await wrapper.reset_connections()
            first, second = FakeAsyncClient.instances
            assert first.closed is False
            await wrapper.aclose()
            assert first.closed is True
            assert second.closed is True

    asyncio.run(run())


def test_stop_cancels_pending_wake_callback() -> None:
    """Stopping the listener cancels an in-flight connection reset."""
    reset_push_wake_state()
    started = asyncio.Event()
    cancelled = False

    async def run() -> None:
        listener = PushWakeupListener("device-stop-wake")
        await listener.start()
        try:

            async def slow_reset() -> None:
                nonlocal cancelled
                started.set()
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    cancelled = True
                    raise

            listener.set_wake_callback(slow_reset)
            listener.wake()
            await asyncio.wait_for(started.wait(), timeout=1.0)
            await listener.stop()
            assert cancelled is True
            assert listener.wake_event.is_set() is False
        finally:
            listener.set_wake_callback(None)
            await listener.stop()

    asyncio.run(run())
    reset_push_wake_state()


def test_request_push_wake_still_works_without_callback() -> None:
    """The legacy listener wake path continues to work without a reset hook."""
    reset_push_wake_state()

    async def run() -> None:
        listener = PushWakeupListener("device-legacy")
        await listener.start()
        try:
            assert request_push_wake() is True
            await asyncio.wait_for(listener.wake_event.wait(), timeout=1.0)
            await asyncio.wait_for(listener.heartbeat_wake_event.wait(), timeout=1.0)
        finally:
            await listener.stop()

    asyncio.run(run())
    reset_push_wake_state()


def test_watchdog_detects_sleep_gap_and_requests_wake(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A wall-clock jump across sleep wakes the runtime without Electron."""
    caplog.set_level(logging.INFO)
    wakes: List[bool] = []

    async def run() -> None:
        shutdown = asyncio.Event()
        clock = {"now": 100.0}
        waits = {"count": 0}

        async def fake_wait(_interval: float, event: asyncio.Event) -> None:
            waits["count"] += 1
            if waits["count"] == 1:
                clock["now"] += 30.0
            else:
                event.set()

        monkeypatch.setattr(rda, "_wait_with_shutdown", fake_wait)
        monkeypatch.setattr(rda, "emit_agent_event", lambda *_args, **_kwargs: False)
        monkeypatch.setattr(
            rda, "request_push_wake", lambda: wakes.append(True) or True
        )
        await rda._watchdog_loop(
            shutdown,
            interval=10,
            _now=lambda: clock["now"],
        )

    asyncio.run(run())
    assert wakes == [True]
    assert "System sleep/resume detected" in caplog.text


def test_watchdog_skips_wake_for_normal_ticks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Normal interval waits do not trigger the sleep/resume wake path."""
    wakes: List[bool] = []

    async def run() -> None:
        shutdown = asyncio.Event()
        clock = {"now": 100.0}
        waits = {"count": 0}

        async def fake_wait(interval: float, event: asyncio.Event) -> None:
            waits["count"] += 1
            if waits["count"] == 1:
                clock["now"] += interval
            else:
                event.set()

        monkeypatch.setattr(rda, "_wait_with_shutdown", fake_wait)
        monkeypatch.setattr(rda, "emit_agent_event", lambda *_args, **_kwargs: False)
        monkeypatch.setattr(
            rda, "request_push_wake", lambda: wakes.append(True) or True
        )
        await rda._watchdog_loop(
            shutdown,
            interval=10,
            _now=lambda: clock["now"],
        )

    asyncio.run(run())
    assert wakes == []


def test_watchdog_tolerates_sleep_wake_signal_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing wake callback is logged and the watchdog loop continues."""

    async def run() -> None:
        shutdown = asyncio.Event()
        clock = {"now": 100.0}
        waits = {"count": 0}

        async def fake_wait(_interval: float, event: asyncio.Event) -> None:
            waits["count"] += 1
            if waits["count"] == 1:
                clock["now"] += 30.0
            else:
                event.set()

        def broken_wake() -> bool:
            raise RuntimeError("wake broke")

        monkeypatch.setattr(rda, "_wait_with_shutdown", fake_wait)
        monkeypatch.setattr(rda, "emit_agent_event", lambda *_args, **_kwargs: False)
        monkeypatch.setattr(rda, "request_push_wake", broken_wake)
        await rda._watchdog_loop(
            shutdown,
            interval=10,
            _now=lambda: clock["now"],
        )

    asyncio.run(run())
