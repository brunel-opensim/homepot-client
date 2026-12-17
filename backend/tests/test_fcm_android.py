"""Tests for the Firebase Cloud Messaging (FCM) Android provider."""

import json
from unittest.mock import AsyncMock, Mock, patch

import pytest

from homepot.push_notifications.base import PushNotificationPayload, PushPriority
from homepot.push_notifications.fcm_android import FCMAndroidProvider


@pytest.fixture
def fcm_config(tmp_path):
    """Provide FCM provider configuration with a temporary service account."""
    service_account_file = tmp_path / "service-account.json"
    service_account_file.write_text(
        json.dumps(
            {
                "type": "service_account",
                "project_id": "test-project",
                "private_key_id": "key123",
                "private_key": (
                    "-----BEGIN PRIVATE KEY-----\n"
                    "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC\n"
                    "-----END PRIVATE KEY-----\n"
                ),
                "client_email": "test@test-project.iam.gserviceaccount.com",
                "client_id": "123456789",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        ),
        encoding="utf-8",
    )
    return {
        "service_account_path": str(service_account_file),
        "project_id": "test-project-id",
    }


@pytest.fixture
def sample_device_token():
    """Provide a valid-length FCM device token."""
    return "f" + "a" * 151


@pytest.fixture
def wakeup_payload():
    """Provide a silent command wake-up payload."""
    return PushNotificationPayload(
        title="",
        body="",
        data={"type": "command_wakeup", "device_id": "device-test-001"},
        priority=PushPriority.HIGH,
        ttl_seconds=300,
        collapse_key="command",
    )


def test_factory_registers_fcm_android() -> None:
    """The factory and platform status expose the Android FCM provider."""
    from homepot.push_notifications import check_platform_availability
    from homepot.push_notifications.factory import is_platform_available

    assert is_platform_available("fcm_android") is True
    assert check_platform_availability()["fcm_android"] is True


def test_android_message_is_data_only_high_priority_for_wakeup(
    fcm_config, sample_device_token, wakeup_payload
) -> None:
    """Silent wake-ups use a data-only high-priority Android message."""
    provider = FCMAndroidProvider(fcm_config)
    assert provider.platform_name == "fcm_android"

    message = provider._build_fcm_message(sample_device_token, wakeup_payload)
    body = message["message"]

    assert body["token"] == sample_device_token
    assert body["android"]["priority"] == "high"
    assert body["android"]["ttl"] == "300s"
    assert body["android"]["collapse_key"] == "command"
    assert body["data"]["type"] == "command_wakeup"
    assert body["data"]["device_id"] == "device-test-001"
    assert body["data"]["priority"] == "high"
    assert "notification" not in body


def test_android_message_includes_notification_for_visible_payload(
    fcm_config, sample_device_token
) -> None:
    """User-visible notifications include an Android notification block."""
    provider = FCMAndroidProvider(fcm_config)
    payload = PushNotificationPayload(
        title="Configuration Update",
        body="New settings available",
        data={"config_version": "v2"},
        priority=PushPriority.NORMAL,
        ttl_seconds=600,
    )

    message = provider._build_fcm_message(sample_device_token, payload)
    body = message["message"]

    assert body["notification"] == {
        "title": "Configuration Update",
        "body": "New settings available",
    }
    assert body["android"]["priority"] == "normal"
    assert body["android"]["ttl"] == "600s"
    assert body["data"]["title"] == "Configuration Update"
    assert body["data"]["body"] == "New settings available"


def test_android_platform_data_override(
    fcm_config, sample_device_token, wakeup_payload
) -> None:
    """platform_data['fcm_android'] overrides top-level FCM fields."""
    provider = FCMAndroidProvider(fcm_config)
    wakeup_payload.platform_data["fcm_android"] = {
        "android": {"priority": "high", "ttl": "120s"}
    }

    message = provider._build_fcm_message(sample_device_token, wakeup_payload)

    assert message["message"]["android"]["ttl"] == "120s"


async def test_send_notification_returns_android_platform(
    fcm_config, sample_device_token, wakeup_payload
) -> None:
    """Sending through the Android provider reports platform fcm_android."""
    provider = FCMAndroidProvider(fcm_config)
    provider._initialized = True
    provider._access_token = "test-token"
    provider._token_expiry = 10**12

    response = Mock()
    response.status = 200
    response.json = AsyncMock(return_value={"name": "projects/test/messages/msg-123"})
    context = AsyncMock()
    context.__aenter__ = AsyncMock(return_value=response)
    context.__aexit__ = AsyncMock(return_value=None)
    session = Mock()
    session.post = Mock(return_value=context)
    provider._session = session

    result = await provider.send_notification(sample_device_token, wakeup_payload)

    assert result.success is True
    assert result.platform == "fcm_android"
    assert result.message_id == "msg-123"


async def test_android_provider_initialize_and_info(fcm_config) -> None:
    """Initialization and platform info identify the Android provider."""
    with (
        patch("homepot.push_notifications.fcm_linux.aiohttp.ClientSession") as session,
        patch(
            "homepot.push_notifications.fcm_linux.service_account."
            "Credentials.from_service_account_file"
        ) as creds,
    ):
        credentials = Mock()
        credentials.token = "test-access-token"
        creds.return_value = credentials
        session.return_value = AsyncMock()

        provider = FCMAndroidProvider(fcm_config)
        with patch.object(provider, "_refresh_access_token", new_callable=AsyncMock):
            assert await provider.initialize() is True

        info = await provider.get_platform_info()
        assert info["platform"] == "fcm_android"
        assert info["project_id"] == "test-project-id"
        assert info["service_status"] == "operational"
        await provider.cleanup()
