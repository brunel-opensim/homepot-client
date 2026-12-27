"""Pydantic schemas for device provisioning APIs."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from homepot.app.schemas.device_taxonomy import ROLE_LABELS, validate_role_os
from homepot.app.schemas.os_capabilities import os_family


class DeviceProvisionRequest(BaseModel):
    """Request schema for dynamic device provisioning."""

    sso_token: Optional[str] = Field(
        None, description="Optional SSO token used by setup wizard"
    )
    site_id: str = Field(..., min_length=1, description="Business site ID")
    user_identity: Optional[str] = Field(
        None,
        description="Deprecated — ignored; authenticated user identity is used instead",
    )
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

    @model_validator(mode="after")
    def validate_device_role_for_os(self) -> "DeviceProvisionRequest":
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
                "sso_token": "eyJhbGciOi...",
                "site_id": "site-001",
                "user_identity": "agent.setup@dealdio.com",
                "device_name": "Kitchen POS A",
                "device_type": "pos_terminal",
                "os_details": "Android 13",
            }
        }
    )


class DeviceProvisionResponse(BaseModel):
    """Response schema containing provisioned device credentials."""

    device_id: str
    api_key: str
    # Backward-compatible aliases for existing consumers.
    secret_key: Optional[str] = None
    device_token: Optional[str] = None
    site_id: str
    created_at: datetime
    epoch_id: Optional[str] = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "pos-terminal-a1b2c3d4",
                "api_key": "mM2....",
                "secret_key": "mM2....",
                "device_token": "XQw2....",
                "site_id": "site-001",
                "created_at": "2026-03-31T11:00:00Z",
            }
        }
    )
