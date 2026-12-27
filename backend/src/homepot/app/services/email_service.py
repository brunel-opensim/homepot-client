"""Outbound email delivery through a configurable SMTP relay.

The service is deliberately small: it builds a plain-text message with the
standard library and sends it through the SMTP settings in
``homepot.config.EmailSettings``. Callers are responsible for composing
sensitive content; this module never logs the message body.
"""

from email.message import EmailMessage
from email.utils import formataddr
import logging
import smtplib
from typing import Optional, Union

from homepot.config import EmailSettings, get_settings

logger = logging.getLogger(__name__)


class EmailNotConfiguredError(RuntimeError):
    """Raised when outbound email is disabled or missing required settings."""


class EmailDeliveryError(RuntimeError):
    """Raised when the SMTP server rejects or cannot deliver a message."""


def _sender_address(settings: EmailSettings) -> Optional[str]:
    """Return the configured sender address, falling back to the username."""
    sender = (settings.smtp_from or settings.smtp_username or "").strip()
    return sender or None


def is_email_configured(settings: Optional[EmailSettings] = None) -> bool:
    """Return whether SMTP delivery has the minimum required settings."""
    cfg = settings or get_settings().email
    return bool(cfg.enabled and (cfg.smtp_host or "").strip() and _sender_address(cfg))


def send_email(*, recipient: str, subject: str, body: str) -> None:
    """Send a plain-text email through the configured SMTP server.

    Raises:
        EmailNotConfiguredError: when email delivery is disabled or incomplete.
        EmailDeliveryError: when the SMTP connection or delivery fails.
    """
    settings = get_settings().email
    if not is_email_configured(settings):
        raise EmailNotConfiguredError("Email delivery is not configured")

    sender = _sender_address(settings)
    assert sender is not None  # guarded by is_email_configured
    host = (settings.smtp_host or "").strip()

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = (
        formataddr((settings.smtp_from_name, sender))
        if settings.smtp_from_name
        else sender
    )
    message["To"] = recipient
    message.set_content(body)

    smtp: Union[smtplib.SMTP, smtplib.SMTP_SSL]
    try:
        if settings.use_ssl:
            smtp = smtplib.SMTP_SSL(
                host, settings.smtp_port, timeout=settings.timeout_seconds
            )
        else:
            smtp = smtplib.SMTP(
                host, settings.smtp_port, timeout=settings.timeout_seconds
            )
        with smtp:
            if not settings.use_ssl and settings.use_starttls:
                smtp.starttls()
            if settings.smtp_username and settings.smtp_password:
                smtp.login(settings.smtp_username, settings.smtp_password)
            smtp.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        logger.error(
            "SMTP delivery failed for recipient=%s via %s:%s: %s",
            recipient,
            host,
            settings.smtp_port,
            exc,
        )
        raise EmailDeliveryError("Failed to send email") from exc
