"""Compose the device-owner enrolment email for a site bootstrap key.

The message contains the Site ID, the site's current bootstrap key and the
selected installer link. It is built server-side at send time so the recipient
always receives the key that is currently stored for the site.
"""

from typing import Optional, Tuple


def _single_line(value: str, max_length: int = 200) -> str:
    """Collapse whitespace so a value cannot inject email headers."""
    cleaned = " ".join(value.split())
    return cleaned[:max_length]


def build_bootstrap_enrolment_email(
    *,
    site_name: str,
    site_id: str,
    bootstrap_key: str,
    download_url: str,
    dashboard_url: str,
    device_label: Optional[str] = None,
    custom_message: Optional[str] = None,
) -> Tuple[str, str]:
    """Return ``(subject, body)`` for a site enrolment email.

    All user-supplied text is plain text; the subject is collapsed to a single
    line so newline characters cannot be used for header injection.
    """
    clean_site_name = _single_line(site_name)
    clean_device_label = _single_line(device_label) if device_label else ""
    clean_dashboard_url = dashboard_url.rstrip("/")

    subject = f"HOMEPOT Agent enrolment details for {clean_site_name}"
    if clean_device_label:
        subject = f"{subject} - {clean_device_label}"

    lines = [
        "HOMEPOT Agent enrolment details",
        "",
        f"Site: {clean_site_name}",
        f"Site ID: {site_id}",
        f"Bootstrap Key: {bootstrap_key}",
    ]
    if clean_device_label:
        lines.append(f"Device: {clean_device_label}")
    lines.extend(["", f"Download: {download_url}"])

    clean_custom_message = (custom_message or "").strip()
    if clean_custom_message:
        lines.extend(["", "Message from your technician:", clean_custom_message])

    lines.extend(
        [
            "",
            "Setup steps:",
            "1. Install the HOMEPOT Agent using the download link above.",
            "2. Open the setup wizard.",
            "3. Enter the Site ID and Bootstrap Key shown above.",
            "",
            "Use one HOMEPOT User App installation per device.",
            "Keep the bootstrap key confidential: anyone who has it can enrol "
            "devices into this site. If you were not expecting this email, "
            "contact the technician who sent it.",
            "",
            f"Downloads page: {clean_dashboard_url}/downloads",
            f"Dashboard: {clean_dashboard_url}",
            "",
        ]
    )

    return subject, "\n".join(lines)
