# Agent Command Routing and Privilege Matrix

Status: Reference (no runtime code changes)

Companion to [Agent OS Alignment Review](agent-os-alignment-review.md). This document describes how device commands are routed and which privilege path executes them on Windows, macOS, Linux, and Android.

The canonical OS-support and permission metadata lives in `backend/src/homepot/agent/utils/command_support.py`. Command handlers and IPC routing live in `backend/src/homepot/agent/utils/command_poller.py`. Service-mode app command handling lives in `user_app/electron/serviceCommands.ts`.

## Permission gate

Every command passes through `_check_permission()` in `command_poller.py` before routing or execution:

1. The agent's OS family is resolved (Android first, then Windows/macOS/Linux; unknown OS fails closed).
2. `command_os_support_error()` rejects a command/OS pair that is unsupported, even when broad grants are present.
3. `required_permissions_for_command()` resolves the required device permission key, including per-OS overrides.

Android uses the Manage-tier `manage_access` consent instead of `root_access` for commands in `ANDROID_MANAGE_ACCESS_COMMANDS`:

- `update_app`, `rollback_app`
- `restart`, `restart_agent`
- `update_config`
- `set_screen_lock_policy`, `set_app_policy`
- `start_program`, `stop_program`
- `run_command_unprivileged`

All other gated commands use `REQUIRED_PERMISSION` on their supported OS families. Shell commands (`run_command`, `run_script`, `run_command_unprivileged`) are revalidated against live permissions by `real_device_agent.py` before execution.

## Routing modes

`should_route_command_to_ipc(command_type, command_consumer)` decides whether a command is handed to a local IPC consumer instead of being executed by the agent process.

| Agent mode | `command_consumer` | Routed to IPC | Executed locally at gate |
|---|---|---|---|
| Service mode (root/SYSTEM service agent, Windows/macOS/Linux) | `"app"` | Only `APP_EXECUTED_COMMAND_TYPES`: `update_app`, `rollback_app`, `notify_user`, `lock_screen`, `start_program`, `stop_program`, `run_command_unprivileged` | Everything else, including `run_command`, `run_script`, `restart`, `shutdown`, `restart_service`, `set_service_state`, `update_config`, `collect_support_bundle`, policy commands, and program management |
| Default / standalone non-root agent | `"ipc"` | Every command except `LOCALLY_EXECUTED_COMMAND_TYPES` | `run_command`, `run_script`, `status_request`, `restart_agent` |
| Electron child agent | IPC disabled | None | All commands |

In service mode the privileged service agent executes OS commands itself as root/SYSTEM. App-dependent or session-bound commands are routed over local IPC to the Electron app so they run as the logged-in device user. If the app is unavailable, `run_command_unprivileged` fails closed rather than running an "unprivileged" shell as root/SYSTEM.

## High-value command matrix

Legend: Local means the agent process handles the command directly (subject to routing above). App IPC means the command is routed to the Electron app in service mode.

| Command | OS support | Permission (desktop / Android) | Routing | Execution and privilege path |
|---|---|---|---|---|
| `run_command`, `run_script` | Windows, macOS, Linux | `root_access` / unsupported | Local; never routed over IPC | Desktop only. POSIX: scoped `homepot-ctl exec` helper as root, stdin carries command/script text; fails closed if helper or sudoers rule is missing. Windows: SYSTEM scheduled task request/result helper when elevation is supported; fails closed if task/marker is missing. Without elevation support, falls back to local/power-shell execution (Windows) or `/bin/sh` (POSIX). Android: rejected by OS-support gate. |
| `run_command_unprivileged` | All | `root_access` / `manage_access` | App IPC in service mode; local otherwise | Runs in the device user's context without elevation. Windows uses PowerShell; Android uses `/system/bin/sh`; POSIX uses `/bin/sh -c`. Fails closed when the agent runs as root/SYSTEM and no app consumer is available. |
| `restart` | All | `root_access` / `manage_access` | Local | Windows and POSIX use the scoped elevation helper for `restart` and fail closed if not provisioned; fallback direct `shutdown` only when elevation is unsupported. Android uses DevicePolicyManager-backed native `reboot`. |
| `shutdown` | Windows, macOS, Linux | `root_access` / unsupported | Local | Same scoped elevation helper path as `restart`. Android rejects as unsupported. |
| `restart_agent` | All | `root_access` / `manage_access` | Local; never routed over IPC | Agent acknowledges then exits with reserved code `42` so the supervisor restarts it without consuming crash-loop budget. Android signals typed lifecycle restart through the host. |
| `update_app`, `rollback_app` | All | `root_access` / `manage_access` | App IPC in service mode; routed in default IPC mode; local in child mode | Desktop: agent acknowledges and emits the reserved update/rollback marker (or IPC plan) so the Electron supervisor performs check/download/restart. Android: native bridge action starts asynchronously; command remains acknowledged/deferred until the installer receiver reports terminal outcome. |
| `restart_service`, `set_service_state` | Windows, macOS, Linux | `root_access` / unsupported | Local | Reuse the same elevated execution path as `run_command`: PowerShell `Restart-Service`/`Start-Service`/`Stop-Service`/`Set-Service` on Windows, `launchctl` on macOS, `systemctl` on Linux. Android rejects as unsupported. |
| `notify_user`, `lock_screen` | All | `command_execution` / `command_execution` | App IPC in service mode | Service mode delegates to the app so the logged-in user sees the toast or session lock. Standalone execution: Windows `rundll32 LockWorkStation`, macOS `pmset displaysleepnow`, Linux `loginctl lock-session`; Android DevicePolicyManager `lockNow()` for lock and native toast for notify. Lock screen needs no elevation. |
| `start_program`, `stop_program` | All | `root_access` / `manage_access` | App IPC in service mode | Service mode runs in the user session. Standalone: starts via direct argv with optional wait/timeout; stops by pid or process name with critical-process denylist. Android uses native package-based program actions. |
| `collect_support_bundle` | All | `command_execution` / `command_execution` | Local | Read-only snapshot zip under the system temp dir: system info, drives, processes, metrics, and sanitized Homepot data (credential and secret filenames skipped, per-file size cap). Includes macOS/Linux service logs; Android adds native battery and metrics snapshots. No elevation required. |
| `update_config` | All | `root_access` / `manage_access` | Local | Applies supported configuration keys through OS-specific handlers; firmware downloads are validated by checksum when configured. Android delegates supported keys to native actions. |
| `set_app_policy` | All | `root_access` / `manage_access` | Local | Terminates matching running applications and persists `app_policy.json`; Windows adds best-effort PowerShell block method; Android uses DeviceOwner app hide/unhide via DevicePolicyManager. |
| `set_wifi_policy` | Windows | `root_access` / unsupported | Local | Windows only (`netsh wlan` profile management plus persisted policy). Rejected on macOS, Linux, and Android. |
| `set_screen_lock_policy` | Windows, Android | `root_access` / `manage_access` | Local | Windows writes registry/powercfg policy and persists `screen_lock_policy.json`; Android uses DevicePolicyManager native action and persists policy. macOS/Linux fail closed with explicit unsupported-platform error. |
| `install_program`, `uninstall_program`, `update_program`, `upgrade_all_programs` | Windows | `root_access` / unsupported | Local | Winget through the scoped Windows elevation helper (SYSTEM scheduled task). Fails closed if elevation is not installed or provisioned. Package ids are validated before environment probes. |
| `list_installed_programs` | Windows, Android | `command_execution` / `command_execution` | Local | Read-only inventory. Windows queries winget; Android uses native package inventory. Unsupported on macOS/Linux. |
| `tail_system_log`, `list_sessions`, `scan_filesystem` | Windows, macOS, Linux | `command_execution` / unsupported (`scan_filesystem` is `root_access` on desktop) | Local | Desktop-only diagnostics and filesystem scans; Android rejects as unsupported. |
| `disk_cleanup` | All | `command_execution` / `command_execution` | Local | Removes stale temp files and `homepot-*` artifacts from the target directory without elevation. |
| `ping`, `health_check`, `status_request`, `request_permission` | All | Varies (`health_check` uses `command_execution`; others are ungated or approval flows) | Local | Cross-platform control/diagnostic path with no desktop elevation requirement. |

The complete OS-support map is `COMMAND_OS_SUPPORT` in `command_support.py`; the complete permission map is `REQUIRED_PERMISSION` plus `COMMAND_PERMISSION_BY_OS`. Compose templates, backend validation, the emulator, and the agent consume those maps so new commands do not drift.

## Failure semantics

Command/OS and privilege paths fail closed with actionable messages rather than falling back to a broader privilege:

- Unsupported command/OS pair: `Command '<type>' is not supported on <OS> (supported OS: ...)`.
- Missing permission grant: `Permission denied: <key> not granted for '<type>'`.
- Missing or stale desktop elevation layer: explicit "requires the Manage elevation layer" message telling the owner to grant Manage device access or repair the installer.
- Privileged agent asked to run an unprivileged shell without the app consumer: explicit error instead of running as root/SYSTEM.
- Unknown OS family: explicit "operating system is unknown; command/OS support cannot be verified" message.

## Explicit teardown vs Manage revoke

Command routing does not change consent ownership:

- **Manage revoke** withdraws backend `root_access` consent only. It must not remove the service or elevation layer, and must not disconnect the device. Later re-grant reuses the remembered local elevation layer without another OS admin prompt.
- **Explicit teardown** (`elevation:deprovision`) removes the service first, then the elevation layer, then resumes the unprivileged child agent when credentials remain.
- **Unpair / `agent:cleanup`** removes the service and persisted agent files so an unpaired device cannot be restarted by the service. Remote unpair uses exit code `43` and supervisor cleanup.

See [Agent Supervisor Parity Checklist](agent-supervisor-parity-checklist.md) for the desktop supervisor and lifecycle matrix.

## Related documentation and tests

- [Adding a Device Command](adding-a-device-command.md) — files to update when adding a command.
- [Device Command Results and Validation](device-command-results.md) — result envelope and payload contract.
- [Agent OS Alignment Review](agent-os-alignment-review.md) — cross-OS contracts and drift points.
- `backend/tests/test_agent_command_polling.py` — routing, permission, handler, and result tests.
- `backend/tests/test_command_os_enforcement.py` — OS-support and permission enforcement.
- `backend/tests/test_command_os_handler_parity.py` — handler/OS-support parity.
- `backend/tests/test_pos_emulator_os_capabilities.py` — emulator OS capability matrix.
- `user_app/src/test/serviceCommands.test.ts` — service-mode app command plan tests.
