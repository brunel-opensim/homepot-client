"""Push-wake-up listener that triggers command polling on incoming notifications."""

import asyncio
import json
import logging
import sys
import threading
from typing import Any, Awaitable, Callable, Dict, Optional

from homepot.agent.utils.wns_push import WNSPushChannelManager

logger = logging.getLogger(__name__)

_WAKE_LOCK = threading.Lock()
_ACTIVE_LISTENER: Optional["PushWakeupListener"] = None
_PENDING_WAKE = False


class PushWakeupListener:
    """Listens for push notifications and signals the command poller to wake up.

    Supports MQTT subscription and WNS push channel registration.  When a
    notification arrives on the device's MQTT topic the internal
    ``asyncio.Event`` is set, allowing the polling loop to check for pending
    commands immediately.

    On Windows the listener also starts a :class:`WNSPushChannelManager` to
    create / refresh a WNS push channel URI so the backend can push
    notifications without MQTT.

    If no MQTT broker is configured and WNS is unavailable the listener
    operates in *simulated* mode: it never sets the event, and the polling
    loop relies on its own interval.
    """

    def __init__(
        self,
        device_id: str,
        *,
        mqtt_broker_host: Optional[str] = None,
        mqtt_broker_port: int = 1883,
        mqtt_username: Optional[str] = None,
        mqtt_password: Optional[str] = None,
        topic_prefix: str = "devices",
        wns_channel_mgr: Optional[WNSPushChannelManager] = None,
    ) -> None:
        """Initialise the listener with device identity and optional MQTT config."""
        self._device_id = device_id
        self._mqtt_host = mqtt_broker_host
        self._mqtt_port = mqtt_broker_port
        self._mqtt_username = mqtt_username
        self._mqtt_password = mqtt_password
        self._topic = f"{topic_prefix}/{device_id}/commands"
        self._event = asyncio.Event()
        self._heartbeat_event = asyncio.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._client: Any = None
        self._wns_mgr = wns_channel_mgr
        self._wake_callback: Optional[Callable[[], Awaitable[None]]] = None
        self._wake_scheduled = False
        self._wake_task: Optional[asyncio.Task[None]] = None

    @property
    def wake_event(self) -> asyncio.Event:
        """Return the command-poller event set when a push arrives."""
        return self._event

    @property
    def heartbeat_wake_event(self) -> asyncio.Event:
        """Return the heartbeat event set when a push/network wake arrives."""
        return self._heartbeat_event

    @property
    def wns_channel_mgr(self) -> Optional[WNSPushChannelManager]:
        """Return the optional WNS channel manager."""
        return self._wns_mgr

    def set_wake_callback(
        self, callback: Optional[Callable[[], Awaitable[None]]]
    ) -> None:
        """Set an async callback to run before waking receivers.

        The agent uses this to reset stale HTTP connections after a network
        handoff or Doze resume before heartbeat and command polling resume.
        """
        self._wake_callback = callback

    def _set_wake_events(self) -> None:
        """Set both wake events on the event-loop thread."""
        self._wake_scheduled = False
        self._event.set()
        self._heartbeat_event.set()

    async def _run_wake_callback(self) -> None:
        """Run the optional connection reset callback, then wake receivers."""
        callback = self._wake_callback
        try:
            if callback is not None:
                try:
                    await callback()
                except Exception as exc:  # noqa: BLE001 - never lose the wake signal
                    logger.warning("Wake callback failed: %s", exc)
            self._set_wake_events()
        except asyncio.CancelledError:
            self._wake_scheduled = False
            raise
        finally:
            self._wake_task = None

    def _handle_loop_wake(self) -> None:
        """Schedule one wake callback run on the event-loop thread."""
        if self._wake_scheduled:
            return
        self._wake_scheduled = True
        if self._wake_callback is None:
            self._set_wake_events()
            return
        self._wake_task = asyncio.ensure_future(self._run_wake_callback())

    def wake(self) -> None:
        """Set the wake events safely from any thread.

        Native FCM callbacks, network-change callbacks, and manual refresh
        actions can call this without running on the asyncio event loop thread.
        """
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._handle_loop_wake)
                return
            except RuntimeError:
                pass
        self._event.set()
        self._heartbeat_event.set()

    async def start(self) -> None:
        """Connect to the MQTT broker and start WNS channel registration."""
        self._loop = asyncio.get_running_loop()
        _register_active_listener(self)
        if self._wns_mgr is not None:
            self._wns_mgr.get_or_create_channel()
            self._wns_mgr.start_background_refresh()

        if not self._mqtt_host:
            logger.info(
                "PushWakeupListener: no MQTT broker configured; "
                "running in simulated mode (no wake-ups)"
            )
            return

        try:
            import paho.mqtt.client as mqtt

            self._client = mqtt.Client(
                client_id=f"agent-{self._device_id}-push",
                protocol=mqtt.MQTTv5,
            )
            if self._mqtt_username and self._mqtt_password:
                self._client.username_pw_set(self._mqtt_username, self._mqtt_password)

            self._client.on_connect = self._on_connect
            self._client.on_message = self._on_message

            logger.info(
                "Connecting to MQTT broker %s:%s", self._mqtt_host, self._mqtt_port
            )
            self._client.connect_async(self._mqtt_host, self._mqtt_port)
            self._client.loop_start()
            logger.info("PushWakeupListener subscribed to %s", self._topic)
        except ImportError:
            logger.warning(
                "paho-mqtt not installed; push wake-up disabled. "
                "Install with: pip install paho-mqtt"
            )
        except Exception as exc:
            logger.warning("Failed to start MQTT push listener: %s", exc, exc_info=True)

    def _on_connect(
        self, client: Any, userdata: Any, flags: Any, reason_code: int, properties: Any
    ) -> None:
        """Handle MQTT connection established event and subscribe to device topic."""
        if reason_code == 0:
            logger.info("MQTT connected, subscribing to %s", self._topic)
            client.subscribe(self._topic, qos=1)
        else:
            logger.warning("MQTT connection failed reason_code=%s", reason_code)

    def _on_message(self, client: Any, userdata: Any, msg: Any) -> None:
        """Decode incoming MQTT message and signal the poller to wake up."""
        try:
            payload_str = msg.payload.decode("utf-8") if msg.payload else "{}"
            payload = json.loads(payload_str)
            logger.info("Push notification received on %s: %s", msg.topic, payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            logger.warning("Failed to decode push message payload: %s", exc)
        self.wake()

    async def stop(self) -> None:
        """Stop WNS refresh and disconnect from MQTT broker."""
        _unregister_active_listener(self)
        self._loop = None
        self._wake_callback = None
        wake_task = self._wake_task
        self._wake_task = None
        if wake_task is not None and not wake_task.done():
            wake_task.cancel()
            try:
                await wake_task
            except asyncio.CancelledError:
                pass
        if self._wns_mgr is not None:
            await self._wns_mgr.stop_background_refresh()
        if self._client is not None:
            self._client.loop_stop()
            self._client.disconnect()
            self._client = None
            logger.info("PushWakeupListener stopped")


def _register_active_listener(listener: "PushWakeupListener") -> None:
    """Register the listener used by native/manual wake-up calls."""
    global _ACTIVE_LISTENER, _PENDING_WAKE
    with _WAKE_LOCK:
        _ACTIVE_LISTENER = listener
        pending = _PENDING_WAKE
        _PENDING_WAKE = False
    if pending:
        listener.wake()


def _unregister_active_listener(listener: "PushWakeupListener") -> None:
    """Clear the active listener when it is the registered instance."""
    global _ACTIVE_LISTENER
    with _WAKE_LOCK:
        if _ACTIVE_LISTENER is listener:
            _ACTIVE_LISTENER = None


def request_push_wake() -> bool:
    """Wake the active command poller from any thread.

    Returns ``True`` when an active listener accepted the wake-up.  If the
    runtime has not started yet the wake-up is remembered and applied when
    the listener starts.
    """
    global _PENDING_WAKE
    with _WAKE_LOCK:
        listener = _ACTIVE_LISTENER
        if listener is None:
            _PENDING_WAKE = True
            return False
    listener.wake()
    return True


def reset_push_wake_state() -> None:
    """Clear active listener and pending wake state (tests and shutdown)."""
    global _ACTIVE_LISTENER, _PENDING_WAKE
    with _WAKE_LOCK:
        _ACTIVE_LISTENER = None
        _PENDING_WAKE = False


def create_push_listener(
    config: Dict[str, Any],
    cred: Optional[Any] = None,
) -> PushWakeupListener:
    """Build a ``PushWakeupListener`` from agent configuration.

    Reads the following configuration keys (all optional):

    * ``mqtt_broker_host``
    * ``mqtt_broker_port`` (default ``1883``)
    * ``mqtt_username``
    * ``mqtt_password``

    If *cred* is supplied and the platform is Windows, a
    :class:`WNSPushChannelManager` is attached for WNS push registration.
    """
    wns_mgr: Optional[WNSPushChannelManager] = None
    if sys.platform == "win32" and cred is not None:
        wns_mgr = WNSPushChannelManager(cred)

    return PushWakeupListener(
        device_id=config.get("device_id", ""),
        mqtt_broker_host=config.get("mqtt_broker_host"),
        mqtt_broker_port=int(config.get("mqtt_broker_port", 1883)),
        mqtt_username=config.get("mqtt_username"),
        mqtt_password=config.get("mqtt_password"),
        wns_channel_mgr=wns_mgr,
    )
