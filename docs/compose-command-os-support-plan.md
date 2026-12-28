# OS-Oriented Compose Command Catalog — Draft Design and Implementation Plan

**Status:** Implemented. PR 1 (matrix), PR 2 (Compose picker), PR 3
(queue/agent enforcement), PR 4 (AI proposal/policy awareness), and PR 5+
(handler parity decisions and fixes) are implemented.

This document proposes making the Dashboard Compose Command catalog
OS-oriented so technicians only see commands that can actually run on the
selected device's operating system. It is intended for review before any code
changes are made.

**Related docs:** `docs/device-taxonomy.md`,
`docs/adding-a-device-command.md`, `docs/ai-delegatable-commands.md`,
`docs/android-manage-capabilities.md`,
`docs/ai-command-payload-transparency.md`,
`docs/device-command-results.md`, `docs/device-emulators.md`.

**Emulator alignment status:** the POS emulators reuse this same canonical
`command_support.py` matrix (and `os_capabilities.py`) from the backend package,
with both stdlib-only modules bundled into the frozen emulator. Emulated
results mirror the real agent's `{status, result}` shapes, `command_executed`
audit text, structured list fields, OS-specific Linux outputs, shell statement
and exit semantics, 64 KiB output cap, and deferred Android
`update_app`/`rollback_app` terminal status flow. Linux emulator alignment is
covered by automated tests; real Linux device validation is deferred until
Linux hardware is available.

## 1. Problem statement

The command catalog is currently global. The backend returns all Compose
templates for every device, and the Dashboard renders all of them regardless of
the target device's OS. Some templates contain Windows-only commands,
placeholders, or descriptions, while Android has a separate non-root Manage
path and macOS/Linux have their own platform limits.

This causes three problems:

1. **Noise:** Windows-only commands (winget bootstrap/install/update/uninstall,
   the Windows agent-service diagnostic) appear on Android, Linux, and macOS.
2. **Late failures:** on Linux/macOS, `root_access` can be granted, so a
   Windows-only command can be queued and only fail when the device agent runs
   it. On Android, unsupported root-gated commands appear as `Not Supported`
   only after selection.
3. **Inconsistent defaults and descriptions:** several templates default to
   Windows values on other OSes, and some descriptions promise support that the
   handler does not actually provide.

## 2. Current state

The repository already has partial OS-awareness, but it is not a single
OS-support contract:

| Area | Current implementation | Gap |
|---|---|---|
| OS classification and capabilities | `backend/src/homepot/app/schemas/os_capabilities.py` derives `os_family` (`windows`, `macos`, `linux`, `android`, `ios`) and capability flags | Does not describe which commands each OS can execute |
| Compose templates | `backend/src/homepot/app/ai_ops/compose_templates.py` defines 39 templates | No `supportedOs` field; 8 templates have `defaultDataByOS`; all are returned for every OS |
| Compose UI | `frontend/src/pages/Device/PushReview.jsx` resolves `defaultDataByOS` and maps Android Manage actions to `manage_access` | Dropdown renders all templates; `Not Supported` is only computed for Android and only from missing permission capabilities |
| Agent permission gate | `backend/src/homepot/agent/utils/command_poller.py` has `ANDROID_MANAGE_ACCESS_COMMANDS` and handler-level platform checks | No early command-plus-OS support check; handlers sometimes fail late with generic platform errors |
| Backend queue | `DeviceCommandsEndpoint` validates against global `COMMAND_TYPES` | Does not validate command support against the target device's OS |
| AI registry and policy | `ai/actions.py` and `backend/src/homepot/app/ai_ops/policy.py` check risk and permissions | No OS support metadata; AI can propose commands unsupported on the focus device's OS |
| AI template tool | `ai/tools.py` `list_compose_templates` returns all templates | No OS filtering or OS-support summary |

### 2.1 Existing OS-specific behavior

Useful foundations already exist and should be preserved:

- Android exposes `root_access=false` and `manage_access=true`.
- Android Manage-tier commands are mapped in both the frontend and agent.
- Per-OS default payload overrides exist for selected templates.
- Several handlers already branch by OS or fail explicitly (for example winget
  on non-Windows, Android native reboot/update/lock/app policy, Windows vs
  macOS vs Linux log readers).
- `docs/device-taxonomy.md` already defines the five OS families and their
  capability matrix.

### 2.2 Examples of current mismatches

- `BOOTSTRAP_WINGET`, `INSTALL_PROGRAM`, `UNINSTALL_PROGRAM`, `UPDATE_PROGRAM`,
  and `UPGRADE_ALL_PROGRAMS` are Windows-only handlers but are listed on every
  OS. On Linux/macOS with `root_access`, they can be queued and fail on-device.
- `DIAGNOSE_AGENT_SERVICE` runs a PowerShell diagnostic script and is
  Windows-only, but is visible on every OS.
- `RUN_COMMAND_UNPRIVILEGED` has no Android default, so Android starts with
  `ipconfig`.
- `START_PROGRAM` and `STOP_PROGRAM` fall back to `notepad.exe` on Linux/macOS.
- `SET_SERVICE_STATE` falls back to the Windows service name `Spooler` on
  Linux/macOS.
- `TAIL_SYSTEM_LOG` falls through to the Linux `journalctl` path on Android
  rather than `logcat`.
- `LIST_INSTALLED_PROGRAMS` is implemented on Windows (registry) and Android
  (`PackageManager`) but rejects Linux/macOS, while its template description
  only mentions Windows.
- `RESTART_SERVICE` documents Windows/systemd/launchd support and has a macOS
  default, but the current handler uses `systemctl` for all non-Windows
  platforms.
- `SET_WIFI_POLICY` only applies Windows `netsh` policy; Linux/macOS currently
  persist a policy file without applying it, and Android rejects it.
- `SET_SCREEN_LOCK_POLICY` has real enforcement on Windows and Android;
  Linux/macOS currently only record the policy values.

## 3. Design goals and invariants

1. **One registry, not separate OS lists.** Each command/template declares the
   OSes it supports; renderers and validators derive per-OS views.
2. **Explicit support, fail closed.** Every template has an explicit
   `supportedOs` list. An unknown or unsupported OS exposes or accepts no
   command for that device.
3. **Separate OS support from grants and runtime roles.** OS support answers
   “can this platform run the command?”; permission grants answer “has the
   owner approved it?”; runtime role prerequisites (Android device admin,
   device owner, etc.) remain explicit execution failures/remediation.
4. **One source of truth for permission mapping.** Replace the duplicated
   frontend `ANDROID_MANAGE_ACCESS_ACTIONS` and agent
   `ANDROID_MANAGE_ACCESS_COMMANDS` sets with metadata exposed by the backend
   (or a shared canonical module) and guarded by tests.
5. **OS-appropriate defaults and copy.** Default payloads and descriptions
   must match the selected OS; Windows examples must not leak into Android,
   Linux, or macOS defaults.
6. **Consistent enforcement.** The Dashboard, queue endpoint, AI proposal
   path, and device agent all use the same OS support matrix.
7. **Backward compatibility during rollout.** The backend template endpoint
   continues to return all templates with metadata; older clients can keep
   working while new clients filter. The device agent remains the final
   authority and rejects unsupported commands explicitly.

## 4. Proposed metadata model

### 4.1 Shared command support module

Add a small stdlib-only module shared by the backend, AI, and staged Android
runtime, for example `backend/src/homepot/agent/utils/command_support.py`,
containing:

```python
OS_FAMILIES = ("windows", "macos", "linux", "android", "ios")

COMMAND_OS_SUPPORT: dict[str, frozenset[str]] = {
    "health_check": frozenset({"windows", "macos", "linux", "android"}),
    "bootstrap_winget": frozenset({"windows"}),
    # ...
}

COMMAND_PERMISSION_BY_OS: dict[str, dict[str, str]] = {
    # Optional per-OS permission override; otherwise REQUIRED_PERMISSION applies.
    "restart": {"android": "manage_access"},
    "run_command": {},  # unsupported on Android, not merely a different grant
    # ...
}
```

Helpers:

- `command_supported_on_os(command_type, os_family) -> bool`
- `required_permissions_for_command(command_type, payload=None, *, os_family=None, is_android_device=None) -> list[str]`
- `supported_os_for_template(template_key, template) -> frozenset[str]`
- `template_supported_on_os(template, os_family) -> bool`

`is_android_device` remains accepted as a compatibility keyword while callers
migrate to `os_family`.

### 4.2 Template metadata

Extend every entry in `COMPOSE_TEMPLATES` with:

- `supportedOs`: explicit list of OS family keys (`windows`, `macos`, `linux`,
  `android`, `ios`). Must be a subset of the referenced command action's
  support.
- `permissionByOS` (optional or rendered by the endpoint): resolved permission
  key per supported OS, for example `android: "manage_access"` for Android
  Manage-tier templates. The base `permission` remains the desktop
  manifest/agent permission for compatibility.
- `defaultDataByOS`: required for every supported OS where the default differs;
  Windows-centric global defaults must be removed or made OS-neutral.
- `descriptionByOS`: optional override where wording matters (for example
  list-installed-programs on Windows vs Android).
- Optional `labelByOS` only if a label needs OS-specific wording; avoid unless
  necessary.

Example shape:

```json
{
  "label": "Bootstrap Winget (App Installer)",
  "action": "bootstrap_winget",
  "group": "Programs",
  "permission": "root_access",
  "supportedOs": ["windows"],
  "defaultData": { "timeout_seconds": 300 },
  "description": "Ensure winget is installed on Windows."
}
```

For a cross-platform command with OS-specific values:

```json
{
  "label": "Start Program",
  "action": "start_program",
  "group": "Programs",
  "permission": "root_access",
  "supportedOs": ["windows", "macos", "linux", "android"],
  "defaultData": { "path": "", "args": [] },
  "defaultDataByOS": {
    "windows": { "path": "notepad.exe", "args": [] },
    "macos": { "path": "/Applications/Calculator.app", "args": [] },
    "linux": { "path": "/usr/bin/gedit", "args": [] },
    "android": { "package": "com.example.app" }
  },
  "description": "Launch a program on the device."
}
```

For a worked template-to-execution trace (including why parameterless
templates show `{}` and where the actual OS command is constructed), see
[How a Compose template becomes an executed command](adding-a-device-command.md#how-a-compose-template-becomes-an-executed-command).

## 5. Proposed OS support matrix

The table below is the proposed starting matrix for the 39 existing templates.
`Yes` means the command/template should be offered on that OS and its handler
should be verified or fixed to match. `Partial` means the handler exists but
has limited behavior or needs verification before being exposed as fully
supported. `No` means the template must not be offered or queued on that OS.
iOS has no supported HOMEPOT agent runtime today, so all templates are `No`
on iOS unless a future iOS agent is introduced.

| Template / action | Windows | macOS | Linux | Android | Notes |
|---|---|---|---|---|---|
| `RUN_COMMAND` / `run_command` | Yes | Yes | Yes | No | Elevated shell; Android has no `root_access` |
| `RUN_SCRIPT` / `run_script` | Yes | Yes | Yes | No | Elevated script; Android has no `root_access` |
| `RUN_COMMAND_UNPRIVILEGED` / `run_command_unprivileged` | Yes | Yes | Yes | Yes | Android default `id`; runs through `/system/bin/sh` |
| `APPLY_CONFIG` / `update_config` | Yes | Yes | Yes | Yes | Android limited keys; add OS-specific copy/defaults |
| `REBOOT_SYSTEM` / `restart` | Yes | Yes | Yes | Yes | Android requires device owner |
| `RESTART_AGENT` / `restart_agent` | Yes | Yes | Yes | Yes | Android uses supervisor typed restart |
| `UPDATE_APP` / `update_app` | Yes | Yes | Yes | Yes | Android native APK updater |
| `ROLLBACK_APP` / `rollback_app` | Yes | Yes | Yes | Yes | Android release-build downgrade limits |
| `UPDATE_FIRMWARE` / `update_config` | Yes | Yes | Yes | Yes | Verify firmware verification helper parity on all OSes |
| `START_PROGRAM` / `start_program` | Yes | Yes | Yes | Yes | Android package/device owner |
| `STOP_PROGRAM` / `stop_program` | Yes | Yes | Yes | Yes | Android package suspension/device owner |
| `BOOTSTRAP_WINGET` / `bootstrap_winget` | Yes | No | No | No | Windows-only winget |
| `INSTALL_PROGRAM` / `install_program` | Yes | No | No | No | Windows-only winget |
| `UNINSTALL_PROGRAM` / `uninstall_program` | Yes | No | No | No | Windows-only winget |
| `LIST_INSTALLED_PROGRAMS` / `list_installed_programs` | Yes | No | No | Yes | Windows registry or Android PackageManager; update description by OS |
| `UPDATE_PROGRAM` / `update_program` | Yes | No | No | No | Windows-only winget |
| `UPGRADE_ALL_PROGRAMS` / `upgrade_all_programs` | Yes | No | No | No | Windows-only winget |
| `HEALTH_CHECK` / `health_check` | Yes | Yes | Yes | Yes | Cross-platform |
| `LIST_PROCESSES` / `list_processes` | Yes | Yes | Yes | Yes | Android app-visible/own-process scope |
| `LIST_CONNECTIONS` / `list_connections` | Yes | Yes | Yes | Yes | Cross-platform |
| `LIST_DRIVES` / `list_drives` | Yes | Yes | Yes | Yes | Android app-visible volumes only |
| `TAIL_SYSTEM_LOG` / `tail_system_log` | Yes | Yes | Yes | No | No enabled logcat path; Android handler fails closed |
| `DIAGNOSE_AGENT_SERVICE` / `run_script` | Yes | No | No | No | Windows PowerShell diagnostic |
| `NETWORK_TEST` / `network_test` | Yes | Yes | Yes | Yes | Cross-platform |
| `LIST_SESSIONS` / `list_sessions` | Yes | Yes | Yes | No | Android apps cannot enumerate interactive OS sessions; handler fails closed |
| `GET_SYSTEM_INFO` / `get_system_info` | Yes | Yes | Yes | Yes | Windows adds WMI fields |
| `GET_BATTERY_STATUS` / `get_battery_status` | Yes | Yes | Yes | Yes | Android native battery bridge |
| `SET_BATTERY_ALERT` / `set_battery_alert` | Yes | Yes | Yes | Yes | Verify Android policy path |
| `SET_APP_POLICY` / `set_app_policy` | Yes | Yes | Yes | Yes | Verify Linux/macOS enforcement; Android device owner hides/unhides |
| `SET_WIFI_POLICY` / `set_wifi_policy` | Yes | No | No | No | Windows-only enforced policy; Linux/macOS handlers fail closed |
| `SET_SCREEN_LOCK_POLICY` / `set_screen_lock_policy` | Yes | No | No | Yes | Windows/Android enforce; Linux/macOS handlers fail closed |
| `COLLECT_SUPPORT_BUNDLE` / `collect_support_bundle` | Yes | Yes | Yes | Yes | Android includes app-private logs/policies, native metrics, and battery snapshot |
| `SCAN_FILESYSTEM` / `scan_filesystem` | Yes | Yes | Yes | No | Android has no root filesystem access |
| `SHUT_DOWN` / `shutdown` | Yes | Yes | Yes | No | Android has no public shutdown API |
| `DISK_CLEANUP` / `disk_cleanup` | Yes | Yes | Yes | Yes | Uses temp/app-private paths |
| `LOCK_SCREEN` / `lock_screen` | Yes | Yes | Yes | Yes | Android device admin |
| `RESTART_SERVICE` / `restart_service` | Yes | Yes | Yes | No | macOS uses launchd (`launchctl kickstart -k`) |
| `SET_SERVICE_STATE` / `set_service_state` | Yes | Yes | Yes | No | macOS uses launchd (`launchctl` start/stop/enable/disable) |
| `NOTIFY_USER` / `notify_user` | Yes | Yes | Yes | Yes | Android native notification path |

Decisions needed during review:

- Whether `Partial` templates should be hidden on that OS initially
  (recommended for fail-closed behavior) and enabled only after handler fixes
  and tests.
- Whether `LIST_SESSIONS` should be hidden on Android or exposed as
  best-effort after verification.
- Whether macOS/Linux support for `SET_WIFI_POLICY` and
  `SET_SCREEN_LOCK_POLICY` should be implemented now or explicitly marked
  unsupported.
- Whether `TAIL_SYSTEM_LOG` should gain a `logcat` Android implementation in
  this sequence or stay hidden on Android.

## 6. Implementation sequence

Each step should be a small, independently reviewable PR. Do not mark a
template as supported on an OS until its handler path or explicit unsupported
behavior is covered by tests.

### Phase 0 — Design draft

**Status:** This document.

**Changes:**

- Review and approve the metadata model, OS support matrix, and sequence.
- Resolve the open decisions in section 5.

### PR 1 — Shared command OS support matrix

**Status:** Implemented.

**Goal:** Add the canonical command-to-OS support and permission-by-OS data
without changing user-facing behavior yet.

**Changes:**

- Add `command_support.py` with `COMMAND_OS_SUPPORT`, permission-by-OS
  overrides, and helper functions.
- Add `supportedOs`, `permissionByOS`, and OS-complete defaults/descriptions to
  `COMPOSE_TEMPLATES`, validated against the shared matrix.
- Include metadata in `GET /api/v1/ai/compose-templates`.
- Add tests that every `COMMAND_TYPES` entry has explicit support, every
  template references a supported action, and permission overrides match the
  agent gate.
- Update `docs/adding-a-device-command.md` and
  `docs/ai-delegatable-commands.md`.

**Acceptance criteria:**

- Existing clients still receive the same templates and base fields.
- Tests fail if a new command or template is added without an OS support entry.
- Android permission mapping has one canonical source.

### PR 2 — OS-filtered Compose Command picker

**Status:** Implemented.

**Goal:** Make the Dashboard Compose Command page show OS-appropriate commands
and defaults.

**Changes:**

- Filter the rendered CommandTypeSelect entries by
  `template.supportedOs.includes(osFamily(device.os_details))`.
- Show a short empty-state explanation when no commands support the device's
  OS (for example unknown OS or iOS inventory-only device).
- Recompute selected command/defaults when the device OS changes; choose a
  cross-platform default (`HEALTH_CHECK`) if the current selection becomes
  unsupported.
- Add OS-complete defaults and descriptions for all supported templates.
- Remove duplicated `ANDROID_MANAGE_ACCESS_ACTIONS`/`osFamily` logic in favor
  of metadata/helper values.
- Update the bundled fallback templates to match the backend metadata.
- Add frontend tests for Windows, macOS, Linux, Android, and unknown/iOS
  devices: visible commands, hidden commands, permission mapping, defaults,
  and selected-command fallback.

**Acceptance criteria:**

- Windows-only templates do not appear for Android, Linux, or macOS devices.
- Android-only constraints do not leak into Windows/Linux/macOS pickers.
- Selecting a supported command on each OS produces OS-appropriate default
  payloads and permission labels.
- Unsupported commands cannot be queued from the Compose page.

### PR 3 — Backend queue and agent enforcement

**Status:** Implemented.

**Goal:** Prevent unsupported commands from being accepted and reported only
after device execution.

**Changes:**

- Validate command support against the target device's `os_family` in the
  backend command queue/trigger path, returning a clear structured error (for
  example `command_not_supported_on_os`) before creating a queued command.
- Update `required_permissions_for_command` and the agent permission gate to
  reject unsupported OS/command pairs with an explicit OS-unsupported message.
- Keep role prerequisites (Android device admin/device owner, desktop
  elevation helper presence) as execution-time actionable failures.
- Add backend API tests and agent tests for supported/unsupported OS pairs.

**Acceptance criteria:**

- Queueing a Windows-only command for Linux/macOS/Android returns a clear 4xx
  response and creates no command.
- Direct/legacy commands reaching the agent still fail closed with an explicit
  unsupported-OS error rather than running a partial handler.
- Existing valid command flows continue to pass.

### PR 4 — AI proposal and policy OS awareness

**Status:** Implemented.

**Goal:** Keep AI proposals aligned with the same OS support matrix.

**Changes:**

- Extend AI action metadata with OS support (or derive it from
  `command_support.py`).
- Filter `list_compose_templates` and the AI command payload reference by the
  focus device's OS when available; include OS support summaries.
- Update `ai_ops/policy.py` plan and step evaluation to reject actions
  unsupported on the target device's OS.
- Add tests for policy rejection, template filtering, and prompt/reference
  synchronization.

**Acceptance criteria:**

- AI cannot propose a Windows-only action for a Linux/macOS/Android target.
- AI prompt/template listing reflects the focus device OS.
- Policy reasons name the unsupported OS clearly.

### PR 5+ — Follow-up OS handler parity fixes

**Status:** Implemented. macOS service control now uses launchd; Android
support bundles include app-private files/native metrics/battery; remaining
unsupported pairs fail closed explicitly in their handlers.

### Emulator parity — Linux alignment and canonical matrix reuse

**Status:** Implemented (emulator-only Linux validation).

The shared emulator engine (`emulators/pos_engine.py`) now imports the canonical
`command_support.py` and `os_capabilities.py` modules (bundled by
`packaging/emulator.spec`) instead of keeping a local permission map. It
enforces the same OS-support-then-permission order, revalidates Manage before
shell execution and fails closed when revoked/unconfirmed, uses the agent's
`command_executed` descriptions, returns aligned OS-specific result shapes
(including structured lists and Android native fields), simulates `/bin/sh`
statement semantics and the 64 KiB output cap, and models Android's deferred
`sent` → terminal `ApkInstallReceiver` result flow. Parity tests live in
`backend/tests/test_pos_emulator_os_capabilities.py`,
`backend/tests/test_os_capabilities_parity.py`, and
`backend/tests/test_packaging_specs.py`. Real Linux device validation remains
open until Linux hardware is available.

The follow-up decisions and fixes cover the `Partial` and mismatch items
exposed by the matrix:

1. macOS `RESTART_SERVICE` / `SET_SERVICE_STATE` launchd support or explicit
   removal of macOS support/defaults.
2. Android `TAIL_SYSTEM_LOG` via `logcat` or permanent `No` status.
3. Android default for `RUN_COMMAND_UNPRIVILEGED` and verified
   `LIST_SESSIONS` behavior.
4. Linux/macOS policy enforcement for `SET_WIFI_POLICY` and
   `SET_SCREEN_LOCK_POLICY`, or explicitly mark them unsupported.
5. Android support-bundle parity before enabling that matrix cell.

Each fix should update the matrix, tests, and `docs/compose-command-os-support-plan.md`
status if it changes support.

## 7. Test strategy

Backend and agent:

- Matrix completeness test: every `COMMAND_TYPES` entry is present in
  `COMMAND_OS_SUPPORT`; every template has `supportedOs`; template OSes are a
  subset of action support.
- Permission parity test: frontend/backend/agent permission resolution matches
  for Android Manage-tier and desktop `root_access` commands.
- Queue API tests: unsupported OS returns the structured error; supported OS
  queues normally.
- Agent tests: direct unsupported-OS command fails before handler execution;
  supported defaults resolve per OS.
- AI tests: `list_compose_templates` filters by device OS; policy rejects
  unsupported actions.
- Handler tests for each OS-specific fix added in PR 5+.

Frontend:

- `PushReview` tests with Windows, Android, Linux, macOS, iOS/no-OS devices.
- Test dropdown filtering, empty state, default payload generation, permission
  group/mapping, and fallback when OS/device changes.
- Test that `Not Supported` remains only for supported-command permission
  requests that cannot be granted (if retained), not as the primary mechanism
  for hiding OS-incompatible commands.

Docs:

- Update `docs/adding-a-device-command.md` to require `supportedOs` and
  OS-complete defaults.
- Update `docs/ai-delegatable-commands.md` and
  `docs/device-taxonomy.md` cross-links.
- Keep this plan's status matrix current as phases land.

## 8. Non-goals

- Do not create separate hard-coded command lists per OS.
- Do not change permission/role trust semantics; this plan only adds explicit
  OS support and removes drift.
- Do not add new commands in the initial phases; use the existing 39 templates
  and command types.
- Do not enable partial handlers on an OS just to make the dropdown look
  complete; fail closed and implement follow-ups separately.

## 9. Open questions for review

1. Should unsupported commands be hidden completely, or shown in a separate
   disabled “Not available on this OS” group for discoverability?
   Recommendation: hide them from the normal picker; optionally add the
   disabled group later if operators ask for it.
2. What should happen when `device.os_details` is empty or unrecognised?
   Recommendation: fail closed and show no selectable commands with an
   explanation, while keeping `HEALTH_CHECK` only if the device is known to be
   managed.
3. Should the backend reject unsupported commands at queue time, or only the
   device agent reject them?
   Recommendation: reject at queue time and keep agent rejection as
   defense-in-depth.
4. Should `Partial` matrix entries be exposed initially?
   Recommendation: no; expose only verified `Yes` rows and track the rest as
   follow-up handler PRs.
5. Should Android `TAIL_SYSTEM_LOG` be added via `logcat` in this sequence, or
   marked unsupported for now?
   Recommendation: mark unsupported initially and add logcat as a separate
   focused PR.
