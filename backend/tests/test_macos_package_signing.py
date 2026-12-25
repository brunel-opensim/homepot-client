"""Guard the macOS packaging signature fallback.

electron-builder skips signing when no Developer ID identity is configured,
which left the packaged app with Electron's linker signature and made
Gatekeeper report downloaded DMGs as "damaged". The workflow must ad-hoc sign
the bundle until Apple credentials are wired in, verify the signature, and
never expose optional signing secrets to pull-request builds.
"""

from __future__ import annotations

from pathlib import Path

WORKFLOW = (
    Path(__file__).resolve().parents[2] / ".github" / "workflows" / "user-app-build.yml"
)


def test_macos_package_has_adhoc_signing_fallback() -> None:
    """The workflow seals the app bundle when Developer ID is unavailable."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "--config.mac.identity=-" in text
    assert "--config.mac.hardenedRuntime=false" in text
    assert "CSC_FOR_PULL_REQUEST=true" in text
    # Empty CSC_LINK is treated as a certificate path by electron-builder, so
    # only export the standard env vars from the gated shell branch.
    assert 'export CSC_LINK="$MAC_CSC_LINK"' in text
    assert not any(
        line.strip().startswith("CSC_LINK: ${{") for line in text.splitlines()
    )


def test_macos_package_verifies_signature_mode() -> None:
    """CI fails if the bundle does not verify or is not in the expected mode."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "codesign --verify --deep --strict" in text
    assert "Signature=adhoc" in text
    assert "Authority=Developer ID Application" in text


def test_macos_signing_secrets_are_not_exposed_to_pull_requests() -> None:
    """Optional Developer ID/notarization secrets are gated off PR events."""
    text = WORKFLOW.read_text(encoding="utf-8")
    for secret in (
        "MAC_CSC_LINK",
        "MAC_CSC_KEY_PASSWORD",
        "APPLE_ID",
        "APPLE_APP_SPECIFIC_PASSWORD",
        "APPLE_TEAM_ID",
    ):
        expected = f"github.event_name != 'pull_request' && secrets.{secret} || ''"
        assert expected in text
