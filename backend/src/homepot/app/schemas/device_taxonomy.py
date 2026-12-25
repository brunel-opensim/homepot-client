"""Device taxonomy: roles, OS families, support matrix and capabilities.

Single source of truth for what a device *is*, shared by the backend, the
User App and the dashboard (also consumed by the :mod:`device_catalog`
endpoint). The three axes are:

- ``os_family`` — the canonical platform (``windows``, ``macos``, ``linux``,
  ``android``, ``ios``),
- ``device_role`` — the function or form factor the device performs,
- ``management_mode`` — how HOMEPOT can control the device (``agent``,
  ``inventory``, or the reserved ``network`` mode).

The client sends intent (``device_role``) and evidence (``os_details``); the
server derives ``os_family`` and ``management_mode`` and validates the pair
against :data:`SUPPORT_MATRIX`. Implementation readiness is *not* encoded
here — an agent-capable platform is ``agent`` from enrolment whether or not
the build exists yet; a device enrolled before its agent ships sits in the
``awaiting_agent`` runtime state.

See ``docs/device-taxonomy.md`` for the accepted contract this module
implements.
"""

from typing import Dict, List, Optional

from homepot.app.schemas.os_capabilities import (
    ALL_PERMISSION_KEYS,
    derive_capabilities,
    os_family,
)

# Bump when the taxonomy changes so clients can cache by ETag.
CATALOG_VERSION = "2026-12-25.1"

OS_FAMILIES: List[str] = ["windows", "macos", "linux", "android", "ios"]

MANAGEMENT_MODE_AGENT = "agent"
MANAGEMENT_MODE_INVENTORY = "inventory"
MANAGEMENT_MODE_NETWORK = "network"  # reserved: protocol-managed devices

ROLE_KIND_FUNCTION = "function"
ROLE_KIND_FORM_FACTOR = "form_factor"
ROLE_KIND_OTHER = "other"

ROLE_LABELS: Dict[str, str] = {
    "pos": "POS Terminal",
    "self_service_kiosk": "Self-Service Kiosk",
    "kitchen_display": "Kitchen Display System",
    "printer": "Printer",
    "desktop": "Desktop",
    "laptop": "Laptop",
    "tablet": "Tablet",
    "phone": "Phone",
    "scanner": "Barcode Scanner",
    "sensor": "IoT Sensor",
    "controller": "Industrial Controller",
    "gateway": "Gateway",
    "other": "Other",
}

ROLE_KIND: Dict[str, str] = {
    "pos": ROLE_KIND_FUNCTION,
    "self_service_kiosk": ROLE_KIND_FUNCTION,
    "kitchen_display": ROLE_KIND_FUNCTION,
    "printer": ROLE_KIND_FUNCTION,
    "desktop": ROLE_KIND_FORM_FACTOR,
    "laptop": ROLE_KIND_FORM_FACTOR,
    "tablet": ROLE_KIND_FORM_FACTOR,
    "phone": ROLE_KIND_FORM_FACTOR,
    "scanner": ROLE_KIND_FUNCTION,
    "sensor": ROLE_KIND_FUNCTION,
    "controller": ROLE_KIND_FUNCTION,
    "gateway": ROLE_KIND_FUNCTION,
    "other": ROLE_KIND_OTHER,
}

# role -> family -> management_mode (None = not supported).
SUPPORT_MATRIX: Dict[str, Dict[str, Optional[str]]] = {
    "pos": {
        "windows": MANAGEMENT_MODE_AGENT,
        "macos": MANAGEMENT_MODE_AGENT,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": MANAGEMENT_MODE_AGENT,
        "ios": None,
    },
    "self_service_kiosk": {
        "windows": MANAGEMENT_MODE_AGENT,
        "macos": MANAGEMENT_MODE_AGENT,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": MANAGEMENT_MODE_AGENT,
        "ios": None,
    },
    "kitchen_display": {
        "windows": MANAGEMENT_MODE_AGENT,
        "macos": MANAGEMENT_MODE_AGENT,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": MANAGEMENT_MODE_AGENT,
        "ios": None,
    },
    "printer": {
        "windows": MANAGEMENT_MODE_INVENTORY,
        "macos": MANAGEMENT_MODE_INVENTORY,
        "linux": MANAGEMENT_MODE_INVENTORY,
        "android": MANAGEMENT_MODE_INVENTORY,
        "ios": MANAGEMENT_MODE_INVENTORY,
    },
    "desktop": {
        "windows": MANAGEMENT_MODE_AGENT,
        "macos": MANAGEMENT_MODE_AGENT,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": None,
        "ios": None,
    },
    "laptop": {
        "windows": MANAGEMENT_MODE_AGENT,
        "macos": MANAGEMENT_MODE_AGENT,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": None,
        "ios": None,
    },
    "tablet": {
        "windows": MANAGEMENT_MODE_AGENT,
        "macos": None,
        "linux": None,
        "android": MANAGEMENT_MODE_AGENT,
        "ios": None,
    },
    "phone": {
        "windows": None,
        "macos": None,
        "linux": None,
        "android": MANAGEMENT_MODE_AGENT,
        "ios": None,
    },
    "scanner": {
        "windows": MANAGEMENT_MODE_AGENT,
        "macos": None,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": MANAGEMENT_MODE_AGENT,
        "ios": None,
    },
    "sensor": {
        "windows": MANAGEMENT_MODE_INVENTORY,
        "macos": MANAGEMENT_MODE_INVENTORY,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": MANAGEMENT_MODE_INVENTORY,
        "ios": None,
    },
    "controller": {
        "windows": MANAGEMENT_MODE_INVENTORY,
        "macos": MANAGEMENT_MODE_INVENTORY,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": MANAGEMENT_MODE_INVENTORY,
        "ios": None,
    },
    "gateway": {
        "windows": MANAGEMENT_MODE_INVENTORY,
        "macos": MANAGEMENT_MODE_INVENTORY,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": MANAGEMENT_MODE_INVENTORY,
        "ios": None,
    },
    "other": {
        "windows": MANAGEMENT_MODE_AGENT,
        "macos": MANAGEMENT_MODE_AGENT,
        "linux": MANAGEMENT_MODE_AGENT,
        "android": MANAGEMENT_MODE_AGENT,
        "ios": None,
    },
}

# Map of role -> set of families supported with a roadmap caveat.
PROVISIONAL: Dict[str, set] = {
    "pos": {"macos"},
    "self_service_kiosk": {"macos"},
    "kitchen_display": {"macos"},
}

ROLE_CAPABILITIES: Dict[str, Dict[str, bool]] = {
    "pos": {
        "telemetry": True,
        "commands": True,
        "peripherals": True,
        "os_actions": True,
    },
    "self_service_kiosk": {
        "telemetry": True,
        "commands": True,
        "peripherals": True,
        "os_actions": True,
    },
    "kitchen_display": {
        "telemetry": True,
        "commands": True,
        "peripherals": True,
        "os_actions": True,
    },
    "desktop": {
        "telemetry": True,
        "commands": True,
        "peripherals": True,
        "os_actions": True,
    },
    "laptop": {
        "telemetry": True,
        "commands": True,
        "peripherals": True,
        "os_actions": True,
    },
    "tablet": {
        "telemetry": True,
        "commands": True,
        "peripherals": True,
        "os_actions": True,
    },
    "phone": {
        "telemetry": True,
        "commands": True,
        "peripherals": True,
        "os_actions": True,
    },
    "scanner": {
        "telemetry": True,
        "commands": True,
        "peripherals": False,
        "os_actions": False,
    },
    "sensor": {
        "telemetry": True,
        "commands": False,
        "peripherals": False,
        "os_actions": False,
    },
    "controller": {
        "telemetry": True,
        "commands": True,
        "peripherals": False,
        "os_actions": False,
    },
    "gateway": {
        "telemetry": True,
        "commands": True,
        "peripherals": False,
        "os_actions": False,
    },
    "printer": {
        "telemetry": False,
        "commands": False,
        "peripherals": False,
        "os_actions": False,
    },
    "other": {
        "telemetry": True,
        "commands": True,
        "peripherals": False,
        "os_actions": False,
    },
}

# Every legacy ``device_type`` value maps to exactly one role.
LEGACY_DEVICE_TYPE_MAP: Dict[str, str] = {
    "pos_terminal": "pos",
    "virtual_terminal": "pos",
    "kiosk": "self_service_kiosk",
    "signage": "kitchen_display",
    "tablet": "tablet",
    "phone": "phone",
    "desktop": "desktop",
    "laptop": "laptop",
    "mobile_scanner": "scanner",
    "printer": "printer",
    "iot_sensor": "sensor",
    "industrial_controller": "controller",
    "gateway": "gateway",
    "unknown": "other",
}


def role_label(role: str) -> str:
    """Return the human label for ``role``."""
    return ROLE_LABELS.get(role, role)


def role_kind(role: str) -> str:
    """Return the kind (function, form factor, other) for ``role``."""
    return ROLE_KIND.get(role, ROLE_KIND_OTHER)


def legacy_role(device_type: str) -> str:
    """Map a legacy ``device_type`` value to its ``device_role``."""
    return LEGACY_DEVICE_TYPE_MAP.get(device_type, "other")


def resolve_role(device_type: str, device_role: Optional[str] = None) -> str:
    """Return the effective role from an explicit role or a legacy type."""
    if device_role:
        return device_role
    return legacy_role(device_type or "other")


def resolve_management_mode(role: str, family: Optional[str]) -> str:
    """Return the management mode for ``role``/``family``.

    Defaults to ``inventory`` when the family is unknown or the pair is not in
    the support matrix, so fixed-function assets without an OS are never
    treated as agent-managed.
    """
    if family in OS_FAMILIES:
        mode = management_mode_for(role, family)
        if mode:
            return mode
    return MANAGEMENT_MODE_INVENTORY


def resolve_device_taxonomy(
    device_type: str,
    os_details: Optional[str],
    device_role: Optional[str] = None,
) -> tuple:
    """Return ``(role, family, management_mode)`` for a device's type and OS.

    Falls back to the legacy mapping when no explicit role is provided and
    derives the OS family from ``os_details`` via ``os_capabilities``.
    """
    role = resolve_role(device_type, device_role)
    family = os_family(os_details)
    mode = resolve_management_mode(role, family)
    return role, family, mode


def management_mode_for(role: str, family: str) -> Optional[str]:
    """Return the management mode for ``role`` on ``family``, or ``None``.

    Raises ``KeyError`` for an unknown role; returns ``None`` when the pair is
    not in the support matrix.
    """
    return SUPPORT_MATRIX[role].get(family)


def is_provisional(role: str, family: str) -> bool:
    """Return whether ``role`` on ``family`` is supported with a caveat."""
    return family in PROVISIONAL.get(role, set())


def is_supported(role: str, family: str) -> bool:
    """Return whether ``role`` is valid on ``family``."""
    return management_mode_for(role, family) is not None


def platform_entry(role: str, family: str) -> Optional[Dict[str, object]]:
    """Return the catalog platform entry for ``role`` on ``family``.

    The entry carries the management mode and, when applicable, a provisional
    flag. Returns ``None`` for an unknown role or an unsupported pair.
    """
    if role not in SUPPORT_MATRIX:
        return None
    mode = management_mode_for(role, family)
    if mode is None:
        return None
    entry: Dict[str, object] = {"mode": mode}
    if is_provisional(role, family):
        entry["provisional"] = True
    return entry


def role_capabilities(role: str) -> Dict[str, bool]:
    """Return the declared capabilities for ``role``."""
    return dict(
        ROLE_CAPABILITIES.get(
            role,
            {
                "telemetry": True,
                "commands": True,
                "peripherals": False,
                "os_actions": False,
            },
        )
    )


def family_capabilities(family: str) -> Dict[str, bool]:
    """Return the OS-level capabilities for ``family``.

    Delegates to :func:`homepot.app.schemas.os_capabilities.derive_capabilities`
    so there is one source of truth for platform limits.
    """
    if family not in OS_FAMILIES:
        return {key: False for key in ALL_PERMISSION_KEYS}
    return derive_capabilities(family)


def effective_capabilities(role: str, family: str) -> Dict[str, bool]:
    """Return capabilities for ``role`` on ``family``.

    Role capabilities are gated by the OS family: ``commands`` and
    ``os_actions`` require OS-level ``command_execution``. The result never
    exceeds the role's declared capabilities.
    """
    role_caps = role_capabilities(role)
    family_caps = family_capabilities(family)
    effective = dict(role_caps)
    if not family_caps.get("command_execution", False):
        effective["commands"] = False
        effective["os_actions"] = False
    return effective


def validate_role_os(role: str, family: str) -> None:
    """Validate that ``role`` is known and valid on ``family``.

    Raises ``ValueError`` with a machine-readable ``role_not_supported_on_os``
    message when the pair is invalid, and a specific message for unknown
    roles or families.
    """
    if role not in SUPPORT_MATRIX:
        raise ValueError("unknown_role")
    if family not in OS_FAMILIES:
        raise ValueError("unknown_os_family")
    if not is_supported(role, family):
        raise ValueError("role_not_supported_on_os")


def catalog_payload() -> Dict[str, object]:
    """Build the catalog document served by ``GET /api/v1/device-catalog``."""
    roles: List[Dict[str, object]] = []
    for role in ROLE_LABELS:
        platforms: Dict[str, object] = {}
        for family in OS_FAMILIES:
            entry = platform_entry(role, family)
            if entry is not None:
                platforms[family] = entry
        roles.append(
            {
                "key": role,
                "label": role_label(role),
                "kind": role_kind(role),
                "platforms": platforms,
                "capabilities": role_capabilities(role),
            }
        )
    return {
        "version": CATALOG_VERSION,
        "os_families": list(OS_FAMILIES),
        "management_modes": [
            MANAGEMENT_MODE_AGENT,
            MANAGEMENT_MODE_INVENTORY,
            MANAGEMENT_MODE_NETWORK,
        ],
        "roles": roles,
        "family_capabilities": {
            family: family_capabilities(family) for family in OS_FAMILIES
        },
        "legacy_device_types": dict(LEGACY_DEVICE_TYPE_MAP),
    }
