"""Firebase Cloud Messaging (FCM) provider for Android devices.

Reuses the FCM HTTP v1 transport, service-account authentication, retry/error
handling, and token validation from :class:`FCMLinuxProvider`, while emitting
Android-specific FCM message semantics:

- ``android`` block with priority, TTL, and optional collapse key.
- Data-only high-priority wake-ups for silent command notifications (empty
  title and body).
- A ``notification`` block for user-visible notifications with a non-empty
  title or body, alongside the data fields used by the Android shell.
- ``platform_data["fcm_android"]`` overrides.

Configuration required:
- ``service_account_path``: Path to the FCM service account JSON file.
- ``project_id``: Firebase project ID.
- ``batch_size``: Maximum messages per batch (default: 500).
- ``timeout_seconds``: Request timeout (default: 30).
"""

from typing import Any, Dict

from .base import PushNotificationPayload
from .fcm_linux import FCMLinuxProvider


class FCMAndroidProvider(FCMLinuxProvider):
    """Firebase Cloud Messaging provider for Android devices."""

    PLATFORM_NAME = "fcm_android"

    def _build_fcm_message(
        self, device_token: str, payload: PushNotificationPayload
    ) -> Dict[str, Any]:
        """Build an Android FCM HTTP v1 message from a push payload."""
        message = super()._build_fcm_message(device_token, payload)
        fcm_message = message["message"]
        assert isinstance(fcm_message, dict)

        # Data-only high-priority messages (empty title/body) wake the app
        # without showing a notification. For user-visible notifications, add
        # the FCM notification block so Android can display it even when the
        # app process is in the background.
        if payload.title or payload.body:
            notification: Dict[str, str] = {}
            if payload.title:
                notification["title"] = payload.title
            if payload.body:
                notification["body"] = payload.body
            fcm_message["notification"] = notification

        return message
