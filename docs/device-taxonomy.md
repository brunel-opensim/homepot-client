# Device Taxonomy

One definition of what a device is, shared by the backend, the User App, the
dashboard and the emulators. The client sends intent (`device_role`) and
evidence (`os_details`); the server derives `os_family`, `management_mode` and
capabilities, validates the pair, and stores the result. Implementation
readiness is not encoded in the data.

## Invariants

1. The client never sends `os_family`, `management_mode` or capabilities.
2. A role is valid only for the OS families listed in the support matrix;
   otherwise the server returns `422 role_not_supported_on_os`.
3. `management_mode` is derived from the matrix, never chosen by the user.
4. Backend and UI behaviour branches on capabilities, not on role string
   equality.
5. `device_type` is accepted and mapped for a deprecation window; responses
   carry both fields.
6. A role is a function when the device has one; a role is a form factor only
   for general-purpose endpoints.

## Enumerations

**`os_family`**: `windows`, `macos`, `linux`, `android`, `ios`. Nullable for
fixed-function assets that have no general-purpose OS.

**`device_role`**

| Key | Label | Kind |
|---|---|---|
| `pos` | POS Terminal | function |
| `self_service_kiosk` | Self-Service Kiosk | function |
| `kitchen_display` | Kitchen Display System | function |
| `printer` | Printer | function |
| `desktop` | Desktop | form factor |
| `laptop` | Laptop | form factor |
| `tablet` | Tablet | form factor |
| `phone` | Phone | form factor |
| `scanner` | Barcode Scanner | function |
| `sensor` | IoT Sensor | function |
| `controller` | Industrial Controller | function |
| `gateway` | Gateway | function |
| `other` | Other | catch-all |

**`management_mode`**: `agent` (a HOMEPOT runtime runs on the device),
`inventory` (asset tracked, no runtime control), `network` (reserved:
protocol-managed devices such as SNMP/IPP printers).

## Support matrix

`A` = agent, `I` = inventory, `A*` = agent provisional, `-` = not supported.

| Role | Windows | macOS | Linux | Android | iOS |
|---|---|---|---|---|---|
| pos | A | A* | A | A | - |
| self_service_kiosk | A | A* | A | A | - |
| kitchen_display | A | A* | A | A | - |
| printer | I | I | I | I | I |
| desktop | A | A | A | - | - |
| laptop | A | A | A | - | - |
| tablet | A | - | - | A | - |
| phone | - | - | - | A | - |
| scanner | A | - | A | A | - |
| sensor | I | I | A | I | - |
| controller | I | I | A | I | - |
| gateway | I | I | A | I | - |
| other | A | A | A | A | - |

`A*` means agent-managed from enrolment, with a roadmap caveat shown to the
operator. It is not a different management mode.

**Promotion criterion for `A*`.** Promote macOS self-service kiosk and kitchen
display to `A` when the agent installs on macOS, registers, sends telemetry
and executes at least one command end-to-end on kiosk or kitchen-display
hardware. Until then the enrolment response logs the selection at INFO so the
untested path is visible.

## Capabilities

**OS family capabilities** (platform limits): `root_access`,
`manage_access`, `command_execution`, `process_monitoring`,
`filesystem_access`, `network_monitoring`.

| Capability | Windows | macOS | Linux | Android | iOS |
|---|---|---|---|---|---|
| root_access | yes | yes | yes | no | no |
| manage_access | no | no | no | yes | no |
| command_execution | yes | yes | yes | yes | yes |
| process_monitoring | yes | yes | yes | own process scope | own process scope |
| filesystem_access | yes | yes | yes | app sandbox | app sandbox |
| network_monitoring | yes | yes | yes | yes | yes |

The Android and iOS entries are platform facts, not roadmap statements.
"Supported" means an agent exists for that family; it does not promise
capabilities the OS does not grant.

**Role capabilities**: `telemetry`, `commands`, `peripherals`, `os_actions`.

| Role | telemetry | commands | peripherals | os_actions |
|---|---|---|---|---|
| pos, self_service_kiosk, kitchen_display | yes | yes | yes | yes |
| desktop, laptop, tablet, phone | yes | yes | yes | yes |
| scanner | yes | yes | no | no |
| sensor | yes | no | no | no |
| controller, gateway | yes | yes | no | no |
| printer | no | no | no | no |
| other | yes | yes | no | no |

Effective capability = role capability AND family capability AND
`management_mode = agent`. A printer therefore has none, and a kitchen display
on iOS gets no `os_actions` it cannot honour.

## Runtime states

| State | Condition |
|---|---|
| `awaiting_agent` | agent mode, active, `last_heartbeat_at IS NULL` |
| `online` | heartbeat within `device_reconnecting_after_seconds` |
| `connecting` | heartbeat within `device_offline_threshold` |
| `offline` | heartbeat older than the threshold, or graceful shutdown |
| `not_managed` | `management_mode != agent` |

`awaiting_agent` and `not_managed` are excluded from offline escalation and
anomaly rules.

## Legacy mapping

| Current `device_type` | New `device_role` |
|---|---|
| `pos_terminal`, `virtual_terminal` | `pos` |
| `kiosk` | `self_service_kiosk` |
| `signage` | `kitchen_display` |
| `tablet` | `tablet` |
| `phone` | `phone` |
| `desktop` | `desktop` |
| `laptop` | `laptop` |
| `mobile_scanner` | `scanner` |
| `printer` | `printer` |
| `iot_sensor` | `sensor` |
| `industrial_controller` | `controller` |
| `gateway` | `gateway` |
| `unknown` | `other` |

## Catalog delivery

Served by the API from day one; no second copy in the clients.

```
GET /api/v1/device-catalog
{
  "version": "2026-12-25.1",
  "os_families": ["windows", "macos", "linux", "android", "ios"],
  "roles": [
    {
      "key": "pos",
      "label": "POS Terminal",
      "kind": "function",
      "platforms": {
        "windows": { "mode": "agent" },
        "macos":   { "mode": "agent", "provisional": true },
        "linux":   { "mode": "agent" },
        "android": { "mode": "agent" }
      },
      "capabilities": { "telemetry": true, "commands": true,
                        "peripherals": true, "os_actions": true }
    }
  ],
  "family_capabilities": { "android": { "root_access": false, "manage_access": true } }
}
```

- `ETag` is derived from `version`; clients revalidate instead of refetching.
- The endpoint is read-only and reachable before login, because the claim
  screen precedes any session. It contains no secrets and is rate-limited.
- In the User App a failed fetch is a blocking error with a retry, not a
  silent fallback to a stale list.

## User App interaction

1. On mount, resolve `nativeOSDetails(DNA)` and the family for display.
2. Show the OS read-only: "Detected: Windows 11".
3. Offer only roles with a matrix cell for that family; show the others
   disabled with a reason. While the OS selector is on Auto-detect, use the
   detected OS family to filter the role list so macOS, Windows, Linux, and
   Android offer the same taxonomy-driven choices.
4. No default role; submission requires an explicit choice. If the selected OS
   changes to a family where the chosen role is invalid, clear the role and
   require a new selection.
5. Submit both the explicit `device_role` and the legacy-compatible
   `device_type` plus raw `os_details`; the server re-derives and validates.
   Bootstrap provisioning accepts `device_role` and rejects a role/OS pair that
   is absent from the support matrix.
6. If detection fails, offer a family selector limited to
   `windows | macos | linux`.

## Decisions log

| Decision | Choice | Consequence |
|---|---|---|
| desktop, laptop, tablet | kept as roles | form-factor roles coexist with function roles; see invariants |
| digital signage | merged into `kitchen_display` | `signage` maps to `kitchen_display`; no separate role |
| SSK and KDS on macOS | supported, provisional | `A*`, promotion criterion above |
| iOS | recognised, no roles | enum value only; the iOS emulator is a test harness outside the matrix |
| scanner and tablet on Android | supported | cells added as `A` |
| phone | supported on Android | form-factor role for Android handsets; iOS remains outside the matrix |
| printers | `inventory` now, `network` reserved | role in scope, no runtime assumed |
| catalog delivery | API from day one | single source of truth; clients cache by ETag |

## Acceptance criteria for the taxonomy module

- Every role has a label, a kind and at least one platform cell.
- Every family appears in every role's `platforms` map (as a mode or
  explicitly absent).
- Every legacy `device_type` value maps to exactly one role.
- Effective capabilities are always a subset of both role and family
  capabilities.
- A role and platform pair absent from the matrix is rejected by a contract
  test.

## Non-goals

No unit or quantity in registration. No fleet-planning table. No vendor or
model catalog table. No change to `enrolment_method`
(`pre-provisioned | self-enrolled | emulated`).
