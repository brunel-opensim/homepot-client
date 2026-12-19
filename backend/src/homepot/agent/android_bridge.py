"""Transport-neutral seams between the Python agent runtime and Android.

The desktop agent talks to its supervisor through stdout markers, reserved
process exit codes, and a localhost FastAPI server.  Android embeds the same
Python runtime inside the app process, so those mechanisms are replaced by a
small native bridge:

* a key/value credential and configuration store owned by the app;
* JSON-serialised event callbacks for status, lifecycle, notifications,
  app-update requests, and push-token refreshes;
* an app-private files directory for runtime state (retry queue, logs,
  submission log);
* the Android release reported by the platform.

The desktop runtime does not configure any of these seams; the helpers in
this module then return inert defaults and desktop behaviour is unchanged.
"""

from dataclasses import dataclass, field
from enum import Enum
import json
import logging
from pathlib import Path
import threading
from typing import (
    Any,
    Callable,
    Dict,
    Mapping,
    Optional,
    Protocol,
    cast,
    runtime_checkable,
)

logger = logging.getLogger(__name__)

# Canonical key used to persist the agent's stable pre-provisioning identity.
# It is deliberately distinct from ``device_id`` (the backend-issued device id)
# so unpair cleanup can clear credentials without discarding the identity
# unless the user explicitly resets it.
AGENT_IDENTITY_KEY = "agent_identity"

# Capacitor Preferences persists keys in Android SharedPreferences with this
# prefix.  Python credentials use unprefixed logical names (plus ``os_details``
# where the UI uses ``device_os``).  The native store adapter reconciles the
# two namespaces so existing onboarding credentials stay visible without
# maintaining a second copy.
NATIVE_KEY_PREFIX = "homepot_"
_KEY_ALIASES: Dict[str, tuple[str, ...]] = {
    "os_details": ("device_os",),
}

# Bridge event names.  Keep these snake_case and stable: the native side
# switches on them and unit tests serialise them directly.
EVENT_UPDATE_APP_REQUESTED = "update_app_requested"
EVENT_ROLLBACK_APP_REQUESTED = "rollback_app_requested"
EVENT_NOTIFY_USER = "notify_user"
EVENT_STATUS_CHANGED = "status_changed"
EVENT_LIFECYCLE_CHANGED = "lifecycle_changed"
EVENT_RUNTIME_ALIVE = "runtime_alive"
EVENT_TOKEN_REFRESH_NEEDED = "token_refresh_needed"


class AgentLifecycleResult(str, Enum):
    """Typed reason the embedded Android runtime stopped.

    Kotlin maps these values to restart, unpair cleanup, or intentional stop
    instead of consuming reserved desktop process exit codes.
    """

    RESTART_REQUESTED = "restart_requested"
    UNPAIRED = "unpaired"
    STOPPED = "stopped"


@runtime_checkable
class NativeAgentStore(Protocol):
    """Key/value store implemented by the Android app's native config store.

    The store is the single source of truth for credentials, configuration
    values, and the stable agent identity.  Implementations persist values in
    app-private storage and return copies from :meth:`read_all`.
    """

    def read_all(self) -> Mapping[str, str]:
        """Return every persisted key/value pair as strings."""
        ...

    def write_all(self, values: Mapping[str, str]) -> None:
        """Replace the persisted map with ``values``."""
        ...

    def clear(self) -> None:
        """Remove every persisted key/value pair."""
        ...


def normalise_native_key(raw_key: object) -> str:
    """Map a physical native storage key to its logical Python key.

    Strips the Capacitor Preferences ``homepot_`` prefix and folds the UI's
    ``device_os`` key onto the agent's ``os_details`` field.
    """
    key = str(raw_key)
    if key.startswith(NATIVE_KEY_PREFIX):
        key = key[len(NATIVE_KEY_PREFIX) :]
    if key == "device_os":
        return "os_details"
    return key


def _native_key_candidates(logical_key: str) -> tuple[str, ...]:
    """Return physical key candidates in read/write precedence order."""
    logical = normalise_native_key(logical_key)
    candidates = [logical, f"{NATIVE_KEY_PREFIX}{logical}"]
    for alias in _KEY_ALIASES.get(logical, ()):
        candidates.extend([alias, f"{NATIVE_KEY_PREFIX}{alias}"])
    return tuple(candidates)


def native_key_for_write(logical_key: str, raw_data: Mapping[str, str]) -> str:
    """Choose the physical key to update without duplicating credentials.

    If the store already contains a matching canonical, prefixed, or aliased
    key, that existing key is reused so no second credential copy is created.
    New keys use the Capacitor Preferences ``homepot_`` namespace (with
    ``device_os`` for ``os_details``) so the WebView keeps seeing the same
    values, except for the stable agent identity which stays unprefixed so a
    UI credential clear that removes ``homepot_*`` keys cannot destroy it.
    """
    logical = normalise_native_key(logical_key)
    for candidate in _native_key_candidates(logical):
        if candidate in raw_data:
            return candidate
    if logical == AGENT_IDENTITY_KEY:
        return logical
    if logical == "os_details":
        return f"{NATIVE_KEY_PREFIX}device_os"
    return f"{NATIVE_KEY_PREFIX}{logical}"


def read_native_store_map(store: NativeAgentStore) -> Dict[str, str]:
    """Return a string-only copy of the native store contents."""
    raw = store.read_all()
    result: Dict[str, str] = {}
    for key, value in dict(raw).items():
        if value is not None:
            result[str(key)] = str(value)
    return result


def _native_key_rank(logical: str, raw_key: str) -> int:
    """Return the candidate precedence rank for a physical native key."""
    candidates = _native_key_candidates(logical)
    try:
        return len(candidates) - candidates.index(raw_key)
    except ValueError:
        return 0


def read_native_logical_values(store: NativeAgentStore) -> Dict[str, str]:
    """Return native store contents keyed by logical Python field names.

    When duplicate canonical/alias keys exist, the highest-precedence key
    matches the order used by :func:`native_key_for_write`.
    """
    values: Dict[str, str] = {}
    ranks: Dict[str, int] = {}
    for raw_key, value in read_native_store_map(store).items():
        logical = normalise_native_key(raw_key)
        rank = _native_key_rank(logical, raw_key)
        if logical not in values or rank > ranks.get(logical, -1):
            values[logical] = value
            ranks[logical] = rank
    return values


@dataclass(frozen=True)
class AgentEvent:
    """A single JSON-serialisable event emitted to the native bridge."""

    event: str
    payload: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Return the event as a plain JSON-compatible dictionary."""
        return {"event": self.event, "payload": dict(self.payload)}

    def to_json(self) -> str:
        """Return a deterministic JSON string for the native bridge callback."""
        return json.dumps(
            self.to_dict(), sort_keys=True, separators=(",", ":"), default=str
        )


class AgentEventBridge:
    """Serialise runtime events and forward them to a native callback."""

    def __init__(self, callback: Optional[Callable[[str], None]] = None) -> None:
        """Create a bridge with an optional callback receiving JSON strings."""
        self._lock = threading.Lock()
        self._callback = callback

    @property
    def configured(self) -> bool:
        """Return True when a native event callback is registered."""
        with self._lock:
            return self._callback is not None

    def set_callback(self, callback: Optional[Callable[[str], None]]) -> None:
        """Replace or clear the native event callback."""
        with self._lock:
            self._callback = callback

    def emit(self, event: str, payload: Optional[Mapping[str, Any]] = None) -> bool:
        """Emit an event, returning True when a native callback handled it.

        Callback failures are logged and swallowed so a broken native bridge
        can never crash the agent runtime; they return ``False`` so callers do
        not report false success.
        """
        with self._lock:
            callback = self._callback
        if callback is None:
            return False
        serialized = AgentEvent(event=event, payload=dict(payload or {})).to_json()
        try:
            callback(serialized)
        except Exception as exc:  # noqa: BLE001 - bridge must not kill runtime
            logger.warning("Native agent event callback failed for %s: %s", event, exc)
            return False
        return True


class AndroidRuntimeBridge:
    """Process-wide Android bridge state configured by ``android_entry``."""

    def __init__(self) -> None:
        """Initialise an unconfigured desktop-inert bridge."""
        self._lock = threading.RLock()
        self._store: Optional[NativeAgentStore] = None
        self._files_dir: Optional[Path] = None
        self._config: Dict[str, Any] = {}
        self._config_path: Optional[Path] = None
        self._android_release: Optional[str] = None
        self._events = AgentEventBridge()
        self._action_callback: Optional[Callable[[str, str], str]] = None

    def configure(
        self,
        *,
        native_store: Optional[NativeAgentStore] = None,
        files_dir: Optional[Path] = None,
        config: Optional[Mapping[str, Any]] = None,
        config_path: Optional[Path] = None,
        event_callback: Optional[Callable[[str], None]] = None,
        android_release: Optional[str] = None,
        native_action_callback: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        """Update configured native bridge seams.

        Only supplied values are replaced; call :meth:`reset` to return to the
        desktop-inert defaults (used between tests and on cleanup).
        """
        with self._lock:
            if native_store is not None:
                self._store = native_store
            if files_dir is not None:
                self._files_dir = Path(files_dir)
            if config is not None:
                self._config = dict(config)
            if config_path is not None:
                self._config_path = Path(config_path)
            if android_release is not None:
                self._android_release = str(android_release)
            if event_callback is not None:
                self._events.set_callback(event_callback)
            if native_action_callback is not None:
                self._action_callback = native_action_callback

    def reset(self) -> None:
        """Clear all configured bridge seams and event callbacks."""
        with self._lock:
            self._store = None
            self._files_dir = None
            self._config = {}
            self._config_path = None
            self._android_release = None
            self._events.set_callback(None)
            self._action_callback = None

    @property
    def store(self) -> Optional[NativeAgentStore]:
        """Return the configured native credential/config store, if any."""
        with self._lock:
            return self._store

    @property
    def files_dir(self) -> Optional[Path]:
        """Return the configured app-private files directory, if any."""
        with self._lock:
            return self._files_dir

    @property
    def config(self) -> Dict[str, Any]:
        """Return a copy of the native configuration overlay."""
        with self._lock:
            return dict(self._config)

    @property
    def config_path(self) -> Optional[Path]:
        """Return the optional native-provided configuration file path."""
        with self._lock:
            return self._config_path

    @property
    def android_release(self) -> Optional[str]:
        """Return the Android ``Build.VERSION.RELEASE`` value, if supplied."""
        with self._lock:
            return self._android_release

    @property
    def events(self) -> AgentEventBridge:
        """Return the event bridge used for runtime callbacks."""
        return self._events

    @property
    def action_callback(self) -> Optional[Callable[[str, str], str]]:
        """Return the configured native action callback, if any."""
        with self._lock:
            return self._action_callback

    @property
    def configured(self) -> bool:
        """Return True when native Android runtime seams are configured."""
        with self._lock:
            return any(
                (
                    self._store is not None,
                    self._files_dir is not None,
                    bool(self._config),
                    self._config_path is not None,
                    self._android_release is not None,
                    self._action_callback is not None,
                )
            )


_BRIDGE = AndroidRuntimeBridge()


def configure_android_runtime(
    *,
    native_store: Optional[NativeAgentStore] = None,
    files_dir: Optional[Path] = None,
    config: Optional[Mapping[str, Any]] = None,
    config_path: Optional[Path] = None,
    event_callback: Optional[Callable[[str], None]] = None,
    android_release: Optional[str] = None,
    native_action_callback: Optional[Callable[[str, str], str]] = None,
) -> None:
    """Configure the process-wide Android runtime bridge seams."""
    _BRIDGE.configure(
        native_store=native_store,
        files_dir=files_dir,
        config=config,
        config_path=config_path,
        event_callback=event_callback,
        android_release=android_release,
        native_action_callback=native_action_callback,
    )


def reset_android_runtime() -> None:
    """Reset all Android bridge seams to desktop-inert defaults."""
    reset_android_push_token_state()
    _BRIDGE.reset()


def get_android_runtime_bridge() -> AndroidRuntimeBridge:
    """Return the process-wide Android runtime bridge (primarily for tests)."""
    return _BRIDGE


def get_native_store() -> Optional[NativeAgentStore]:
    """Return the configured native store, or ``None`` on desktop."""
    return _BRIDGE.store


def get_android_files_dir() -> Optional[Path]:
    """Return the configured Android app-private files directory, if any."""
    return _BRIDGE.files_dir


def get_android_config() -> Dict[str, Any]:
    """Return a copy of the native configuration overlay."""
    return _BRIDGE.config


def get_android_config_path() -> Optional[Path]:
    """Return the native-provided agent configuration path, if any."""
    return _BRIDGE.config_path


def get_android_release() -> Optional[str]:
    """Return the native Android release string, if any."""
    return _BRIDGE.android_release


def is_android_runtime_configured() -> bool:
    """Return True when the native Android runtime bridge is configured."""
    return _BRIDGE.configured


def emit_agent_event(event: str, **payload: Any) -> bool:
    """Emit a runtime event to the native bridge.

    Returns ``True`` when a native callback handled the event.  Desktop
    callers use ``False`` to decide whether to print their legacy stdout
    marker instead.
    """
    return _BRIDGE.events.emit(event, payload)


def execute_native_action(
    action: str, payload: Optional[Mapping[str, Any]] = None
) -> Optional[Dict[str, Any]]:
    """Execute a native Android action through the configured callback.

    Returns ``None`` when no native action handler is configured. Otherwise
    returns the parsed result object from the native host, using
    ``{"ok": False, "error": ...}`` for callback or response failures so
    commands can report an explicit error instead of false success.
    """
    callback = _BRIDGE.action_callback
    if callback is None:
        return None
    action_name = str(action).strip()
    if not action_name:
        return {"ok": False, "error": "Native action name is required"}
    payload_json = json.dumps(
        dict(payload or {}),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    try:
        raw = callback(action_name, payload_json)
    except Exception as exc:  # noqa: BLE001 - bridge failures become errors
        logger.warning("Native action %s failed in bridge: %s", action_name, exc)
        return {"ok": False, "error": f"Native action bridge failed: {exc}"}
    if raw is None or not str(raw).strip():
        return {
            "ok": False,
            "error": f"Native action {action_name} returned no result",
        }
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError) as exc:
        logger.warning("Native action %s returned invalid JSON: %s", action_name, exc)
        return {
            "ok": False,
            "error": f"Native action {action_name} returned invalid JSON",
        }
    if not isinstance(parsed, dict):
        return {
            "ok": False,
            "error": f"Native action {action_name} returned a non-object result",
        }
    return cast(Dict[str, Any], parsed)


# FCM token state and listener hooks. Java persists the token in the shared
# native store and pushes updates here so the running Python runtime can
# re-register device DNA without waiting for a process restart.
_PUSH_TOKEN_LOCK = threading.Lock()
_ANDROID_PUSH_TOKEN: Optional[str] = None
_PENDING_PUSH_TOKEN: Optional[str] = None
_PUSH_TOKEN_LISTENERS: list[Callable[[str], None]] = []


def reset_android_push_token_state() -> None:
    """Clear push-token listeners and pending token values (tests/reset)."""
    global _ANDROID_PUSH_TOKEN, _PENDING_PUSH_TOKEN
    with _PUSH_TOKEN_LOCK:
        _ANDROID_PUSH_TOKEN = None
        _PENDING_PUSH_TOKEN = None
        _PUSH_TOKEN_LISTENERS.clear()


def get_android_push_token() -> Optional[str]:
    """Return the latest native push token, if one has been supplied."""
    with _PUSH_TOKEN_LOCK:
        return _ANDROID_PUSH_TOKEN


def register_push_token_listener(listener: Callable[[str], None]) -> None:
    """Register a runtime listener and replay any pending token update."""
    global _PENDING_PUSH_TOKEN
    pending: Optional[str] = None
    with _PUSH_TOKEN_LOCK:
        if listener not in _PUSH_TOKEN_LISTENERS:
            _PUSH_TOKEN_LISTENERS.append(listener)
        if _PENDING_PUSH_TOKEN is not None:
            pending = _PENDING_PUSH_TOKEN
            _PENDING_PUSH_TOKEN = None
    if pending is not None:
        try:
            listener(pending)
        except Exception as exc:  # noqa: BLE001 - listener must not break bridge
            logger.warning("Push token listener replay failed: %s", exc)


def unregister_push_token_listener(listener: Callable[[str], None]) -> None:
    """Remove a previously registered push-token listener."""
    with _PUSH_TOKEN_LOCK:
        if listener in _PUSH_TOKEN_LISTENERS:
            _PUSH_TOKEN_LISTENERS.remove(listener)


def notify_android_push_token(token: str) -> Optional[str]:
    """Record a native FCM token update and notify active runtime listeners."""
    value = str(token).strip() if token is not None else ""
    if not value:
        return None
    global _ANDROID_PUSH_TOKEN, _PENDING_PUSH_TOKEN
    with _PUSH_TOKEN_LOCK:
        if value == _ANDROID_PUSH_TOKEN:
            return value
        _ANDROID_PUSH_TOKEN = value
        listeners = list(_PUSH_TOKEN_LISTENERS)
        if not listeners:
            _PENDING_PUSH_TOKEN = value
    for listener in listeners:
        try:
            listener(value)
        except Exception as exc:  # noqa: BLE001 - listener must not break bridge
            logger.warning("Push token listener failed: %s", exc)
    return value
