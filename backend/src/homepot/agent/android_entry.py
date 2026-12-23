"""Android entry point for the embedded HOMEPOT Python agent runtime.

Chaquopy starts Python inside the Android app process.  The host first calls
:func:`configure_runtime` with the native config store, app-private files
directory, configuration overlay, Android release, and a JSON event callback.
It then calls :func:`run_runtime` on a background thread; the return value is
the typed lifecycle result string (``restart_requested``, ``unpaired``, or
``stopped``) that the Kotlin supervisor maps to restart/cleanup/stop.

Native push callbacks and manual refresh actions can call :func:`wake` to set
the command-poller wake event from any thread, and :func:`request_stop` to
trigger graceful shutdown without using desktop process exit codes.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.metadata
import importlib.util
import json
import logging
from pathlib import Path
import platform
import sys
import threading
from typing import Any, Callable, Dict, Mapping, Optional, Union, cast

from homepot.agent.android_bridge import (
    EVENT_TOKEN_REFRESH_NEEDED,
    NativeAgentStore,
    configure_android_runtime,
    emit_agent_event,
    notify_android_push_token,
    reset_android_runtime,
)
from homepot.agent.real_device_agent import run_agent
from homepot.agent.utils.push_listener import (
    request_push_wake,
    reset_push_wake_state,
)

logger = logging.getLogger(__name__)

REQUIRED_PACKAGES = ("httpx", "psutil", "platformdirs")
RUNTIME_MODULES = (
    "homepot.agent.android_bridge",
    "homepot.agent.credential_storage",
    "homepot.agent.identity",
    "homepot.agent.real_device_agent",
    "homepot.agent.android_entry",
    "homepot.agent.utils.command_journal",
    "homepot.agent.utils.command_poller",
    "homepot.agent.utils.command_support",
    "homepot.agent.utils.http_client",
    "homepot.agent.utils.local_ipc",
    "homepot.agent.utils.os_identity",
    "homepot.agent.utils.push_listener",
)

_STOP_LOCK = threading.Lock()
_RUNTIME_LOOP: Optional[asyncio.AbstractEventLoop] = None
_SHUTDOWN_EVENT: Optional[asyncio.Event] = None
_RUNTIME_ACTIVE = False
_STOP_LATCH = False


def _coerce_config(
    config: Optional[Union[Mapping[str, Any], str]],
) -> Optional[Mapping[str, Any]]:
    """Accept either a mapping or a JSON string for the native overlay."""
    if config is None:
        return None
    if isinstance(config, str):
        if not config.strip():
            return {}
        parsed = json.loads(config)
        if not isinstance(parsed, dict):
            raise ValueError("Native agent config JSON must be an object")
        return parsed
    return config


def _get_callable(obj: Any, *names: str) -> Optional[Callable[..., Any]]:
    """Return the first callable attribute named in ``names``, if any."""
    for name in names:
        try:
            attr = getattr(obj, name)
        except Exception:  # noqa: BLE001 - Chaquopy attribute probing
            attr = None
        if callable(attr):
            return cast(Callable[..., Any], attr)
    return None


class _JsonNativeStore:
    """Expose a Java/JSON native store through ``NativeAgentStore`` methods.

    Chaquopy passes Java ``AgentConfigStore`` methods by their Java names and
    Java maps are awkward to convert directly, so the native store also offers
    JSON string methods.  This adapter keeps the Python credential/identity
    code on the simple mapping protocol.
    """

    def __init__(self, store: Any) -> None:
        """Bind the JSON read/write/clear methods of a native store."""
        self._store = store
        read_json = _get_callable(store, "readAllJson", "read_all_json")
        write_json = _get_callable(store, "writeAllJson", "write_all_json")
        clear = _get_callable(store, "clear")
        if read_json is None or write_json is None or clear is None:
            raise TypeError(
                "Native store must implement read_all/write_all/clear or "
                "readAllJson/writeAllJson/clear"
            )
        self._read_json = read_json
        self._write_json = write_json
        self._clear = clear

    def read_all(self) -> Mapping[str, str]:
        """Return every persisted key/value pair as strings."""
        raw = self._read_json()
        if raw is None:
            return {}
        parsed = json.loads(str(raw)) if str(raw).strip() else {}
        if not isinstance(parsed, dict):
            return {}
        values: Dict[str, str] = {}
        for key, value in parsed.items():
            if value is not None:
                values[str(key)] = str(value)
        return values

    def write_all(self, values: Mapping[str, str]) -> None:
        """Replace the native store contents using its JSON method."""
        payload = {str(key): str(value) for key, value in dict(values).items()}
        self._write_json(json.dumps(payload, sort_keys=True))

    def clear(self) -> None:
        """Clear the native store contents."""
        self._clear()


def _coerce_native_store(store: Any) -> NativeAgentStore:
    """Adapt a Python native store or a Chaquopy Java JSON store."""
    if store is None:
        raise TypeError("native_store cannot be None")
    if (
        _get_callable(store, "read_all") is not None
        and _get_callable(store, "write_all") is not None
        and _get_callable(store, "clear") is not None
    ):
        return cast(NativeAgentStore, store)
    return _JsonNativeStore(store)


def configure_runtime(
    *,
    native_store: Optional[Any] = None,
    files_dir: Optional[Union[str, Path]] = None,
    config: Optional[Union[Mapping[str, Any], str]] = None,
    config_path: Optional[Union[str, Path]] = None,
    event_callback: Optional[Callable[[str], None]] = None,
    android_release: Optional[str] = None,
    native_action_callback: Optional[Callable[[str, str], str]] = None,
) -> None:
    """Configure the process-wide native runtime bridge seams.

    Only supplied values replace existing ones; call :func:`reset_runtime`
    between runtime instances or tests.
    """
    active_store = (
        _coerce_native_store(native_store) if native_store is not None else None
    )
    configure_android_runtime(
        native_store=active_store,
        files_dir=Path(files_dir) if files_dir is not None else None,
        config=_coerce_config(config),
        config_path=Path(config_path) if config_path is not None else None,
        event_callback=event_callback,
        android_release=android_release,
        native_action_callback=native_action_callback,
    )


def configure_for_java(
    native_store: Any,
    files_dir: str,
    config_json: str,
    event_delegate: Any,
    android_release: str,
) -> None:
    """Configure the bridge from a Chaquopy Java host (positional arguments).

    Java can only pass positional arguments through ``callAttr``.  The event
    delegate exposes ``onEvent(String)``/``on_event(String)``; exceptions from
    it propagate to :class:`AgentEventBridge`, which treats them as delivery
    failure while still protecting the runtime from crashing.  It may also
    expose ``executeAction(String, String)``/``execute_action`` for
    request-response native actions.
    """
    reset_runtime()
    try:
        from homepot.agent import real_device_agent as rda

        # Clear any stale lifecycle flags left by a prior embedded run.
        rda._consume_restart_request()
        rda._consume_unpaired_stop()
    except Exception:  # noqa: BLE001 - best-effort cleanup before start
        logger.warning("Could not reset embedded lifecycle flags")
    java_callback: Optional[Callable[[str], None]] = None
    action_callback: Optional[Callable[[str, str], str]] = None
    if event_delegate is not None:
        on_event = _get_callable(event_delegate, "onEvent", "on_event")
        if on_event is None:
            raise TypeError("Event delegate must define onEvent or on_event")

        def _forward(raw: str) -> None:
            on_event(str(raw))

        java_callback = _forward
        execute_action = _get_callable(
            event_delegate, "executeAction", "execute_action"
        )
        if execute_action is not None:

            def _execute(action: str, payload_json: str) -> str:
                return str(execute_action(str(action), str(payload_json)))

            action_callback = _execute

    configure_runtime(
        native_store=native_store,
        files_dir=Path(str(files_dir)) if files_dir else None,
        config=_coerce_config(config_json),
        event_callback=java_callback,
        android_release=str(android_release) if android_release else None,
        native_action_callback=action_callback,
    )


def reset_runtime() -> None:
    """Clear all configured native bridge seams and runtime hooks."""
    global _RUNTIME_LOOP, _SHUTDOWN_EVENT, _RUNTIME_ACTIVE, _STOP_LATCH
    with _STOP_LOCK:
        _RUNTIME_LOOP = None
        _SHUTDOWN_EVENT = None
        _RUNTIME_ACTIVE = False
        _STOP_LATCH = False
    reset_push_wake_state()
    reset_android_runtime()


def run_runtime() -> str:
    """Run the embedded agent runtime on this thread and return its result.

    Returns the typed lifecycle result value as a string so Kotlin can switch
    on ``restart_requested``, ``unpaired``, or ``stopped``.
    """
    global _RUNTIME_LOOP, _SHUTDOWN_EVENT, _RUNTIME_ACTIVE, _STOP_LATCH
    loop = asyncio.new_event_loop()
    shutdown_event = asyncio.Event()
    with _STOP_LOCK:
        if _STOP_LATCH:
            _STOP_LATCH = False
            loop.close()
            logger.info("Embedded runtime stopped before startup completed")
            return "stopped"
        _RUNTIME_LOOP = loop
        _SHUTDOWN_EVENT = shutdown_event
        _RUNTIME_ACTIVE = True
    try:
        asyncio.set_event_loop(loop)
        result = loop.run_until_complete(run_agent(shutdown_event=shutdown_event))
        return result.value
    finally:
        with _STOP_LOCK:
            _RUNTIME_LOOP = None
            _SHUTDOWN_EVENT = None
            _RUNTIME_ACTIVE = False
        try:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
        finally:
            asyncio.set_event_loop(None)
            loop.close()


def request_stop() -> bool:
    """Request graceful runtime shutdown from any thread.

    Returns ``True`` when a running runtime received the stop request.  A stop
    arriving before the runtime starts is latched and applied when
    :func:`run_runtime` begins, preventing a lost shutdown race.
    """
    global _STOP_LATCH
    with _STOP_LOCK:
        loop = _RUNTIME_LOOP
        event = _SHUTDOWN_EVENT
        active = _RUNTIME_ACTIVE
        if not active or event is None:
            _STOP_LATCH = True
            return False
    if loop is not None and not loop.is_closed():
        try:
            loop.call_soon_threadsafe(event.set)
            return True
        except RuntimeError:
            pass
    event.set()
    return True


def wake() -> bool:
    """Wake heartbeat/command polling from any thread (push/network/refresh)."""
    return request_push_wake()


def request_token_refresh(reason: str = "requested") -> bool:
    """Emit the bridge event asking the native host for a fresh push token."""
    return emit_agent_event(EVENT_TOKEN_REFRESH_NEEDED, reason=reason)


def notify_push_token_changed(token: str) -> None:
    """Accept an FCM token update from the native host while running."""
    value = notify_android_push_token(token)
    if value:
        logger.info("Native push token update received")


def _package_status() -> Dict[str, Dict[str, object]]:
    """Import each runtime dependency and report whether it loaded."""
    status: Dict[str, Dict[str, object]] = {}
    for name in REQUIRED_PACKAGES:
        try:
            importlib.import_module(name)
        except Exception as error:  # report any import failure to the caller
            status[name] = {
                "imported": False,
                "error": f"{type(error).__name__}: {error}",
            }
            continue
        try:
            version = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        status[name] = {"imported": True, "version": version}
    return status


def _module_status() -> Dict[str, Dict[str, object]]:
    """Import the staged runtime modules and report any failures."""
    status: Dict[str, Dict[str, object]] = {}
    for name in RUNTIME_MODULES:
        try:
            importlib.import_module(name)
        except Exception as error:
            status[name] = {
                "imported": False,
                "error": f"{type(error).__name__}: {error}",
            }
            continue
        status[name] = {"imported": True}
    return status


def _spec_present(name: str) -> bool:
    """Return True when a module spec can be found in the APK environment."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, AttributeError, ValueError):
        return False


def runtime_info() -> str:
    """Return JSON describing the embedded runtime and staged modules.

    Used by the Android plugin and instrumented test to verify the APK ships
    the runtime kernel (and not the FastAPI backend stack).
    """
    module_status = _module_status()
    packages = _package_status()
    local_ipc = sys.modules.get("homepot.agent.utils.local_ipc")
    local_ipc_available = bool(
        local_ipc is not None and getattr(local_ipc, "FASTAPI_AVAILABLE", False)
    )
    return json.dumps(
        {
            "python": sys.version.split()[0],
            "implementation": platform.python_implementation(),
            "abi": platform.machine(),
            "platform_system": platform.system(),
            "packages": packages,
            "modules": module_status,
            "local_ipc_available": local_ipc_available,
            "excluded_packages_absent": {
                "fastapi": not _spec_present("fastapi"),
                "uvicorn": not _spec_present("uvicorn"),
                "pydantic": not _spec_present("pydantic"),
                "homepot.app": not _spec_present("homepot.app"),
                "homepot.models": not _spec_present("homepot.models"),
                "homepot.database": not _spec_present("homepot.database"),
                "homepot.agent.agent_api": not _spec_present("homepot.agent.agent_api"),
                "homepot.agent.cli": not _spec_present("homepot.agent.cli"),
            },
        },
        sort_keys=True,
    )
