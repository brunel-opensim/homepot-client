# Agent Permissions & Trust Model

HOMEPOT manages heterogeneous devices across multiple OS platforms (Linux,
Windows, iOS, Android, etc.) under a single platform. The canonical command/OS
support and permission mapping lives in
`backend/src/homepot/agent/utils/command_support.py` (stdlib-only, so it is
also staged into the embedded Android runtime and bundled into the frozen
emulator). The backend, Compose templates, AI policy, real agent, and POS
emulators all consume that matrix; the emulator also imports the canonical
`os_capabilities` module. The architecture uses two complementary channels:

| Channel | Role | Auth | Scope |
|---|---|---|---|
| **Push Notifications** | Operational plane — deliver commands to devices (restart, update config, etc.) | Device API key | Works across all OS platforms, no user at terminal required |
| **User App** | Trust plane — device owner sees and consents to what the agent is allowed to do | Device API key + local UI | User-granted permission boundary |

## How they work together

```
  User App                    Backend DB                   Push Notification
 (trust plane)              (enforcement)                (operational plane)
      |                          |                              |
      |  PATCH /permissions      |                              |
      |  {Manage key: true}      |                              |
      |------------------------->|                              |
      |                          | store device_permissions     |
      |                          |                              |
      |                          |     dispatch reboot cmd      |
      |                          |<-----------------------------|
      |                          |                              |
      |                          | check device_permissions     |
      |                          | Manage key granted? ──yes──→ send to device
      |                          |                              |
```

The Manage key is `root_access` on desktop/server OSes and `manage_access`
on Android. The User App does **not** replace push notifications. The User
App **governs** what push notifications are allowed to do on that specific
device.

## Permission lifecycle

1. **Device provisions** (U2) — creates device record, `device_permissions`
   defaults to all `false`
2. **Device owner opens User App** → views current permissions on the
   `/permissions` page
3. **Owner toggles permissions** (U4) — `PATCH /devices/device/{id}/permissions`
   with device-credential auth
4. **Backend stores** the grant in `device_permissions` JSON column (U3)
5. **Push notification arrives** for a privileged operation (U5) — backend
   checks `device_permissions` before dispatching; if the required flag
   is `false`, the command is rejected at the API layer before it ever
   reaches the device
6. **Agent executes** only commands that pass the permission gate (U5)

On desktop/server OSes, technician command and script execution is always
elevated: it requires `root_access` and runs through the scoped `homepot-ctl`
helper via non-interactive `sudo -n` on macOS/Linux (or the PowerShell helper
and scheduled task on Windows); an unavailable helper or elevation rule fails
the command rather than prompting on the device. Android does not support root
access and exposes the non-root `manage_access` key for its Manage tier
instead.

## Heterogeneous device handling

Each OS platform exposes different capabilities. The architecture handles
this through device-reported OS DNA (set at provision/registration time):

| OS | `root_access` | `manage_access` | `command_execution` | `process_monitoring` | `filesystem_access` | `network_monitoring` |
|---|---|---|---|---|---|---|
| Linux | Yes | No | Yes | Yes | Yes | Yes |
| macOS | Yes | No | Yes | Yes | Yes | Yes |
| Windows | Yes | No | Yes | Yes | Yes | Yes |
| iOS (non-jailbroken) | No | No | No | No | No | Yes |
| Android | No | Yes | Yes | Yes | Yes | Yes |

The permission endpoints validate PATCH requests against these capabilities
and reject grants for permissions the device's OS cannot support.

## Command-to-permission mapping

Each command type dispatched to a device requires a specific
`device_permissions` flag. The backend enforces this **before** queueing
(`required_permissions_for_command` in
`backend/src/homepot/agent/utils/command_poller.py`), and the agent
re-checks it **before** executing.

### Privileged commands

Commands are classified into **two owner-facing tiers**: bounded
diagnostics/monitoring (Monitor device) and management access (Manage device).
Monitor is not strictly read-only: it includes bounded actions such as
`notify_user` and `disk_cleanup`. Free-form shell access (Direct Connect) is
part of Manage on every OS. On desktop/server OSes all command/script
execution is elevated — it runs through `sudo` and is gated on `root_access`.
On Android, commands implemented with non-root DevicePolicyManager /
AudioManager / Settings / PackageManager APIs, plus the app-sandbox shell
(`run_command_unprivileged`), are gated on the non-root `manage_access` key.
Commands Android cannot perform (root shells, filesystem scans, OS services,
shutdown, winget program installs, Wi-Fi policy) remain root-gated and are
denied on Android rather than silently downgraded.

| Command type | Required permission | Tier | Notes |
|---|---|---|---|
| `run_command` | `root_access` | Manage | always runs via `sudo`; not supported on Android |
| `run_script` | `root_access` | Manage | always runs via `sudo`; not supported on Android |
| `run_command_unprivileged` | `root_access` (desktop) / `manage_access` (Android) | Manage | free-form shell (Remote Access); Android runs app-sandbox `/system/bin/sh`; revalidated immediately before execution |
| `scan_filesystem` | `root_access` | Manage | full filesystem scan; not supported on Android |
| `set_app_policy` | `root_access` (desktop) / `manage_access` (Android) | Manage | configure app allow/block list (desktop kills blocked apps; Android device owner hides/unhides packages) |
| `restart_agent` | `root_access` (desktop) / `manage_access` (Android) | Manage | restart the agent process (Android embedded supervisor respawns it) |
| `restart_service` | `root_access` | Manage | restart a named OS service; not supported on Android |
| `set_service_state` | `root_access` | Manage | enable/disable/start/stop a named OS service; not supported on Android |
| `update_app` | `root_access` (desktop) / `manage_access` (Android) | Manage | update the User App to latest release |
| `rollback_app` | `root_access` (desktop) / `manage_access` (Android) | Manage | roll back the User App to previous release |
| `bootstrap_winget` | `root_access` | Manage | ensure winget is installed (Windows-only; Linux/macOS/Android fail closed) |
| `update_config` | `root_access` (desktop) / `manage_access` (Android) | Manage | config / firmware / settings; desktop uses OS settings appliers, Android applies volume/brightness and reports unsupported keys; firmware URLs are downloaded and verified |
| `restart` | `root_access` (desktop) / `manage_access` (Android) | Manage | reboot the host system; Android uses DevicePolicyManager.reboot (device owner) |
| `shutdown` | `root_access` | Manage | power off the host system (desktop only; Android fails closed) |
| `install_program` | `root_access` | Manage | install a program via winget (Windows-only; Linux/macOS/Android fail closed) |
| `uninstall_program` | `root_access` | Manage | uninstall a program via winget (Windows-only; Linux/macOS/Android fail closed) |
| `update_program` | `root_access` | Manage | update a program via winget (Windows-only; Linux/macOS/Android fail closed) |
| `upgrade_all_programs` | `root_access` | Manage | upgrade all programs via winget (Windows-only; Linux/macOS/Android fail closed) |
| `start_program` | `root_access` (desktop) / `manage_access` (Android) | Manage | launch a program on the host; Android device owner launches an app package or launcher label |
| `stop_program` | `root_access` (desktop) / `manage_access` (Android) | Manage | stop a process by name or PID (critical system processes protected); Android device owner suspends an app package (refuses to stop HOMEPOT Agent itself) |
| `health_check` | `command_execution` | Monitor | self-tests / diagnostics |
| `list_processes` | `process_monitoring` | Monitor | view running processes |
| `list_connections` | `network_monitoring` | Monitor | view network connections |
| `list_installed_programs` | `command_execution` | Monitor | list installed programs (Windows registry or Android launcher apps) |
| `get_system_info` | `command_execution` | Monitor | hardware/OS inventory snapshot |
| `get_battery_status` | `command_execution` | Monitor | battery charge, charging state, time remaining (POS devices) |
| `list_drives` | `command_execution` | Monitor | list mounted drives and free space |
| `list_sessions` | `command_execution` | Monitor | list users logged into the device; not supported on Android |
| `tail_system_log` | `command_execution` | Monitor | recent OS errors (Event Log / unified log / journalctl); not supported on Android |
| `collect_support_bundle` | `command_execution` | Monitor | zip hardware/OS, disk, process, metrics, logs into support artifact |
| `notify_user` | `command_execution` | Monitor | show a message to the person at the device |
| `disk_cleanup` | `command_execution` | Monitor | clear old temp files and caches |
| `lock_screen` | `command_execution` | Monitor | lock the terminal screen (Android uses DevicePolicyManager.lockNow with device admin) |

### Non-privileged commands

`ping`, `status_request` and `request_permission` are allowed without a grant
(system / read-only).

### Dashboard Compose Command templates

| Template | Command type | Required permission |
|---|---|---|
| Run Command | `run_command` | `root_access` |
| Run Script | `run_script` | `root_access` |
| Apply Configuration | `update_config` | `root_access` (desktop) / `manage_access` (Android) |
| Reboot System | `restart` | `root_access` (desktop) / `manage_access` (Android) |
| Update Firmware | `update_config` | `root_access` (desktop) / `manage_access` (Android) |
| Install Program | `install_program` | `root_access` |
| Uninstall Program | `uninstall_program` | `root_access` |
| List Installed Programs | `list_installed_programs` | `command_execution` |
| Update Program | `update_program` | `root_access` |
| Upgrade All Programs | `upgrade_all_programs` | `root_access` |
| Update User App | `update_app` | `root_access` (desktop) / `manage_access` (Android) |
| Roll Back User App | `rollback_app` | `root_access` (desktop) / `manage_access` (Android) |
| Start Program | `start_program` | `root_access` (desktop) / `manage_access` (Android) |
| Stop Program | `stop_program` | `root_access` (desktop) / `manage_access` (Android) |
| Set App Policy | `set_app_policy` | `root_access` (desktop) / `manage_access` (Android) |
| Set Screen Lock Policy | `set_screen_lock_policy` | `root_access` (desktop) / `manage_access` (Android) |
| Set Wi-Fi Policy | `set_wifi_policy` | `root_access` (not supported on Android) |
| Health Check | `health_check` | `command_execution` |
| List Processes | `list_processes` | `process_monitoring` |
| List Network Connections | `list_connections` | `network_monitoring` |
| Scan Filesystem | `scan_filesystem` | `root_access` |
| Shut Down System | `shutdown` | `root_access` |

Every permission key now gates at least one command, so a grant in the
User App always enables something.

### Remote Access (Direct Connect / Remote Terminal)

The Dashboard's "Direct Connect" widget opens a remote terminal to the device.
It is not an interactive shell: each line typed is queued as a command, executed
in a fresh process on the device, and the result is streamed back over SSE. Each
command is stateless (`cd` and environment changes do not persist), capped at a
300-second timeout, and its output is limited to the last 64 KiB with an explicit
`truncated` flag and no additional redaction gate. Dashboard Push History keeps
the full command entry/result while User App Logs shows the limited history view.

| Tier | Permission | Command type | Capabilities |
|---|---|---|---|
| Manage device | `root_access` (desktop) / `manage_access` (Android) | `run_command` / `run_script` (desktop); `run_command_unprivileged` (Android) | Desktop: elevated shell via PowerShell or scoped helper. Android: app-sandbox shell `/system/bin/sh` as the HOMEPOT app UID, no root or elevation. |
| Monitor only | Monitor keys only | None | Direct Connect disabled; Monitor applies only to diagnostics/monitoring and limited actions. |

Built-in commands handled locally in the browser: `help`, `clear`, `exit`,
`status` (routes through the real `status_request` command). Any other input
is sent to the device.

Characteristics and limits:
- **Stateless**: each command runs in a fresh process; `cd` and environment
  changes do not persist between commands.
- **Timeout**: 300 seconds (5 minutes) hard agent cap per command.
- **Output**: truncated to 64 KiB with an explicit `truncated` flag.
- **No cancellation**: once queued, a command runs to completion or its
  timeout.
- **Batch output**: results are delivered in one batch when the command
  completes, not streamed line-by-line.
- **Honest labeling**: the prompt reflects the actual shell context
  (`root@...:~#` for desktop Manage, `user@...:~$` for unprivileged desktop,
  `app@<device>$` for Android). In boot-time service mode the privileged agent
  routes `run_command_unprivileged` to the User App over IPC so it runs as the
  logged-in device user; if the app is unavailable the agent fails closed rather
  than running the shell as root/SYSTEM.
- **Audit and history**: Dashboard Push History records all command entries and
  results for technicians and AI trust; User App Logs shows the limited history
  view. The agent revalidates current Manage permission immediately before
  executing a shell command and fails closed if it cannot confirm the grant,
  reporting `Permission revalidation failed for '<command_type>': current
  Manage grant could not be confirmed` (or a permission-denial message with the
  multi-key list plus `for '<command_type>'`). The emulator applies the same
  gate and result shape.

See `docs/android-direct-connect.md` for the Android Direct Connect design and
security impact assessment.

### User App presentation (owner-facing)

The User App presents permissions to the device owner as **two grouped
toggles** rather than the six raw keys — owners don't reason about the
per-command granularity, they decide whether the Dashboard may monitor or
manage the device:

| User App toggle | Maps to permissions | Enables |
|---|---|---|
| **Allow Dashboard to monitor this device** | `command_execution`, `filesystem_access`, `process_monitoring`, `network_monitoring` | run diagnostics, view processes & network |
| **Allow Dashboard to manage this device** | `root_access` on desktop/server; `manage_access` on Android | On desktop: run commands/scripts with sudo, allow unprivileged Direct Connect shell, scan the filesystem, update config/firmware, install/uninstall/update programs, reboot or shut down the system. On Android (when monitoring is on): update/roll back the app, apply supported configuration (volume/brightness/firmware verification), set screen-lock/app policy, start/stop apps, restart the agent, allow the app-sandbox shell for Direct Connect, and reboot without root. Device-owner apps can manage apps/brightness/reboot; device admin covers lock and screen-lock timeout. Android still does not support root shell, shutdown, OS services, winget installs, Wi-Fi policy, or full filesystem scans. |

The backend still enforces the strict **per-command** permission checks; the
two-toggles are purely the owner-facing simplification. Only the OS-supported
Manage key is granted by the User App when managing is enabled. Android's
`manage_access` is an app-level consent with no OS elevation step; desktop
`root_access` provisions scoped OS elevation on the first grant and retains the
installed layer on revoke while the backend gate refuses Manage commands. See
`docs/android-manage-capabilities.md` for Android command details, device-admin
vs device-owner roles, and known limitations.

## Command dispatch flow (end-to-end)

```
1. Operator creates job via Dashboard / API
2. Orchestrator selects target devices (by site, segment, etc.)
3. For each device:
   a. Check device_permissions for the required flag(s)
   b. If denied → log rejection, skip
   c. If granted → dispatch via push notification (FCM / APNs / WNS / MQTT)
4. Device agent receives push payload, executes within granted scope
5. Result flows back via heartbeat / telemetry
```

The backend checks grants before queueing and the agent checks them again before
acknowledging or executing. Shell commands also revalidate the current Manage
grant immediately before execution and fail closed if it cannot be confirmed.
Operators may revoke permissions, but grants must come from the device owner
through the User App.

### Deferred app update/rollback

On Android, `update_app` and `rollback_app` acknowledge with `status: "sent"`
and `deferred: true` while the native updater starts. The poller does not
overwrite that with a terminal status; the `ApkInstallReceiver` / result outbox
later reports the terminal `completed` or `failed` result (for example
`Update installed <version>`, `Rollback installed <version>`, or an install
failure detail) via `PUT /devices/{command_id}/status` (with optional `version`).
The backend accepts `sent` as an intermediate status. Desktop platforms report
`completed` with `update initiated` / `rollback initiated` and let the Electron
supervisor perform the update.

### Emulator and Linux validation

The POS emulators reuse the canonical `command_support` and `os_capabilities`
modules and emit the same `{status, result}` shapes, `command_executed` audit
text, structured fields, shell exit/stdout/stderr/truncated semantics, and
per-command error messages as the real agent. Linux emulator behavior is aligned
with the real Linux agent (including `systemctl`, `journalctl`, `loginctl`,
`brightnessctl`/`amixer` appliers, and `/bin/sh` statement semantics) and covered
by automated emulator tests; **real Linux hardware validation is deferred until
Linux hardware is available**.

## Benefits of the split-plane design

- **Trust without friction** — device owner grants consent once in the
  User App; every subsequent push command respects that consent
- **Offline-capable** — permissions are stored server-side; push
  commands are gated at dispatch time, not at execution time
- **Cross-platform** — push notifications work on any OS; the User App
  adapts its UI per OS capabilities
- **Auditable** — every permission change and every command dispatch is
  logged
