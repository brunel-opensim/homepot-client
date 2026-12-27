"""Pydantic schemas for device bootstrap provisioning."""

from datetime import datetime
import re
from typing import Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from homepot.app.schemas.device_taxonomy import ROLE_LABELS, validate_role_os
from homepot.app.schemas.os_capabilities import os_family


class BootstrapProvisionRequest(BaseModel):
    """Request schema for provisioning a device via bootstrap key."""

    site_id: str = Field(..., min_length=1, description="Business site ID")
    bootstrap_key: str = Field(..., min_length=1, description="Site bootstrap key")
    device_name: Optional[str] = Field(
        None, description="Optional display name for the new device"
    )
    device_type: str = Field(
        default="pos_terminal", description="Device type for provisioning"
    )
    device_role: Optional[str] = Field(
        None,
        description="Explicit taxonomy role (for example pos, laptop, tablet)",
    )
    os_details: Optional[str] = Field(
        None, description="Operating system name and version reported by the device"
    )
    provisioning_source: Optional[str] = Field(
        "physical",
        description="Source of the device: 'physical' for real hardware, 'emulator' for emulated devices",
    )

    @model_validator(mode="after")
    def validate_device_role_for_os(self) -> "BootstrapProvisionRequest":
        """Reject an explicit role that is not valid for the reported OS."""
        if not self.device_role:
            return self
        family = os_family(self.os_details)
        if family:
            validate_role_os(self.device_role, family)
        elif self.device_role not in ROLE_LABELS:
            raise ValueError("unknown_role")
        return self

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "site_id": "site-001",
                "bootstrap_key": "abc123def456",
                "device_name": "Kitchen POS A",
                "device_type": "pos_terminal",
                "os_details": "Android 13",
            }
        }
    )


class BootstrapProvisionResponse(BaseModel):
    """Response schema containing provisioned device credentials."""

    device_id: str
    api_key: str
    site_id: str
    created_at: datetime
    epoch_id: Optional[str] = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "pos-terminal-a1b2c3d4",
                "api_key": "mM2....",
                "site_id": "site-001",
                "created_at": "2026-03-31T11:00:00Z",
            }
        }
    )


class BootstrapKeyResponse(BaseModel):
    """Response schema after generating a site bootstrap key."""

    bootstrap_key: str
    message: str


class BootstrapKeyEmailRequest(BaseModel):
    """Request schema for emailing site enrolment details to a device owner."""

    recipient_email: EmailStr = Field(
        ..., description="Email address of the device owner"
    )
    download_path: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Relative installer path under /downloads/",
    )
    device_label: Optional[str] = Field(
        default=None,
        max_length=100,
        description="Optional owner or device label included in the email",
    )
    custom_message: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Optional short message from the technician",
    )

    @field_validator("download_path")
    @classmethod
    def validate_download_path(cls, value: str) -> str:
        """Require one safe relative file path under /downloads/."""
        path = value.strip()
        if (
            not re.fullmatch(r"/downloads/[A-Za-z0-9][A-Za-z0-9._+-]*", path)
            or ".." in path
        ):
            raise ValueError(
                "download_path must be a relative file path under /downloads/"
            )
        return path

    @field_validator("device_label", "custom_message")
    @classmethod
    def trim_optional_text(cls, value: Optional[str]) -> Optional[str]:
        """Trim optional text fields and treat blank values as absent."""
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class BootstrapKeyEmailResponse(BaseModel):
    """Response schema after sending enrolment details by email."""

    recipient_email: EmailStr
    download_path: str
    device_label: Optional[str] = None


class BootstrapVerificationRequest(BaseModel):
    """Request schema for the non-mutating pre-enrolment handshake."""

    site_id: str = Field(..., min_length=1, description="Business site ID")
    bootstrap_key: str = Field(..., min_length=1, description="Site bootstrap key")


class BootstrapVerificationResponse(BaseModel):
    """Generic result that does not reveal which credential was invalid."""

    verified: bool


class DeviceNameCheckRequest(BaseModel):
    """Request schema for checking device-name availability in a site."""

    site_id: str = Field(..., min_length=1, description="Business site ID")
    bootstrap_key: str = Field(..., min_length=1, description="Site bootstrap key")
    device_name: str = Field(..., min_length=1, description="Candidate device name")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "site_id": "site-001",
                "bootstrap_key": "abc123def456",
                "device_name": "Kitchen POS A",
            }
        }
    )


class DeviceNameCheckResponse(BaseModel):
    """Response schema for a device-name availability check."""

    available: bool
