# AI-delegatable commands reference

This document lists every device-management command that the AI can be delegated
to execute, grouped by risk tier. It is the master checklist for the soak test
and for the automated soak script (Option B). Reboot (`restart`) and shutdown
(`shutdown`) are excluded from automated testing to avoid disrupting the device.

## OS support

Command OS support and permission metadata live in one canonical module,
`backend/src/homepot/agent/utils/command_support.py`
(`COMMAND_OS_SUPPORT`, `REQUIRED_PERMISSION`, `COMMAND_PERMISSION_BY_OS`).
Compose templates expose `supportedOs`, `permissionByOS`, and OS-specific
defaults/descriptions derived from that module.

Current support classes:

- **Windows only:** `bootstrap_winget`, `install_program`, `uninstall_program`,
  `update_program`, `upgrade_all_programs`, `set_wifi_policy`.
- **Windows and Android:** `list_installed_programs`,
  `set_screen_lock_policy`.
- **Windows, macOS, and Linux:** `restart_service`, `set_service_state`
  (launchd on macOS, systemd on Linux, PowerShell services on Windows).
- **Desktop only (Windows, macOS, Linux):** `run_command`, `run_script`,
  `shutdown`, `scan_filesystem`, `tail_system_log`, `list_sessions`.
- **Agent OS families (Windows, macOS, Linux, Android):** diagnostics,
  monitoring, configuration, agent/app updates, screen lock, notification,
  support bundle, and program start/stop commands.
- **iOS:** no commands until an iOS agent runtime exists; devices are
  inventory-only.

Android Manage-tier commands use `manage_access` instead of `root_access` for
the handlers implemented through non-root native APIs. Unsupported command/OS
combinations fail closed rather than silently downgrading:

- The Dashboard hides commands not supported by the target device OS.
- The backend queue endpoint rejects unsupported command/OS pairs with HTTP 422
  and error code `command_not_supported_on_os` before creating a command.
- The device agent also checks the host OS before permissions/handlers and
  returns an explicit OS-unsupported error for direct or legacy commands.
- AI action metadata derives supported OS families from the same matrix.
  `list_compose_templates` filters templates by the focus device OS, the
  system prompt adds a focus-device OS command filter, and the command payload
  reference includes per-command OS support summaries.
- AI proposal validation and `ai_ops/policy.py` plan/step evaluation reject
  actions unsupported on the target device's OS with reasons naming that OS.
  An explicit unrecognised OS fails closed; missing `os_details` keeps legacy
  compatibility until the device reports its OS.

## T1 — Read-only (no state change, no approval required)

| # | Action | Command type | Params | Description |
|---|--------|-------------|--------|-------------|
| 1 | `health_check` | `health_check` | none | CPU, memory, disk, network diagnostics |
| 2 | `list_processes` | `list_processes` | `max_results`, `sort_by`, `include_memory` | List running processes |
| 3 | `scan_filesystem` | `scan_filesystem` | `path`, `max_depth`, `include_sizes` | Scan filesystem for files |
| 4 | `list_installed_programs` | `list_installed_programs` | none | List installed programs (registry) |
| 5 | `list_connections` | `list_connections` | `filter_state`, `limit` | List active network connections |
| 6 | `list_drives` | `list_drives` | none | List mounted drives/volumes and free space |
| 7 | `list_sessions` | `list_sessions` | none | List users currently logged into the device |
| 8 | `get_system_info` | `get_system_info` | none | Hardware/OS inventory (CPU/RAM/GPU, serial, BIOS, OS build) |
| 9 | `get_battery_status` | `get_battery_status` | none | Battery charge %, charging state, and estimated time remaining (POS devices) |
| 10 | `tail_system_log` | `tail_system_log` | `lines` | Recent OS errors (Windows Event Log / `journalctl`) |
| 11 | `network_test` | `network_test` | `host`, `port` (optional), `timeout_seconds` | DNS/ping/TCP-port test to a target |
| 12 | `collect_support_bundle` | `collect_support_bundle` | none | Zip hardware/OS, disk, process, and metrics snapshots into a support artifact |

## T2 — Reversible (requires approval, can be rolled back)

| # | Action | Command type | Params | Description |
|---|--------|-------------|--------|-------------|
| 12 | `update_config` | `update_config` | `config` (dict of settings) | Apply configuration change |
| 13 | `rollback_config` | `update_config` | `config` (previous values) | Roll back a config change |
| 14 | `start_program` | `start_program` | `path`, `args` | Launch a program |
| 15 | `stop_program` | `stop_program` | `name`, `force` | Stop a running process |
| 16 | `install_program` | `install_program` | `package`, `timeout_seconds` | Install via winget |
| 17 | `uninstall_program` | `uninstall_program` | `package`, `timeout_seconds` | Uninstall via winget |
| 18 | `update_program` | `update_program` | `package`, `timeout_seconds` | Update a single program |
| 19 | `run_command_unprivileged` | `run_command_unprivileged` | `command`, `timeout_seconds` | Run command as unprivileged user; Manage-gated (Android uses app-sandbox `/system/bin/sh`) |
| 20 | `notify_user` | `notify_user` | `message`, `title` (optional) | Show a message to the person at the device |
| 21 | `disk_cleanup` | `disk_cleanup` | `max_age_days` | Clear old temp files and caches to reclaim space |
| 22 | `set_service_state` | `set_service_state` | `service_name`, `action` | Enable/disable/start/stop a service |
| 23 | `lock_screen` | `lock_screen` | none | Lock the terminal remotely |

## T3 — Disruptive (requires approval + maintenance window, not reversible)

| # | Action | Command type | Params | Description |
|---|--------|-------------|--------|-------------|
| 24 | `restart_service` | `restart_service` | `service_name` | Restart a named OS service (Windows: PowerShell `Restart-Service`; macOS: `launchctl kickstart -k`; Linux: `systemctl`) |
| 25 | `upgrade_all_programs` | `upgrade_all_programs` | `timeout_seconds` | Upgrade all programs via winget |
| 26 | `run_command` | `run_command` | `command`, `timeout_seconds` | Run elevated command |
| 27 | `run_script` | `run_script` | `script`, `timeout_seconds` | Run elevated script |
| 28 | `update_app` | `update_app` | none | Update the User App to the latest published release (check + download + restart) |
| 29 | `rollback_app` | `rollback_app` | none | Roll the User App back to the previously served release (check `previous` channel + download + restart) |

## Excluded from automated testing

| Action | Reason |
|--------|--------|
| `restart` | Reboots the device — disruptive to soak test |
| `shutdown` | Shuts down the device — disruptive to soak test |
| `update_app` | Restarts the User App — disruptive to soak test |
| `rollback_app` | Restarts the User App and changes its version — disruptive to soak test |

## Fleet variant

All T1/T2/T3 actions can be proposed fleet-wide via `propose_fleet_action(action, site_id, ...)`, which expands into one per-device proposal.

## Testing checklist

For each command, verify:
- [ ] AI proposes the correct action with valid params
- [ ] Plan is approved (plan-level + per-step for T3)
- [ ] Command is dispatched and executed on the device
- [ ] Result is reported back (success or failure)
- [ ] Outcome is recorded (`verified: true` for success)
- [ ] Rollback works (T2 only, if a prior config exists)
- [ ] Retry works on transport failure (T2/T3, transport-level only)

## Manual test sequence (1-2 days)

Run each command once on the demo Windows device, approve, execute & wait, verify result:

1. `health_check` — "Run a health check on the demo Windows device."
2. `list_processes` — "List running processes on the demo Windows device."
3. `scan_filesystem` — "Scan the filesystem of the demo Windows device."
4. `list_installed_programs` — "List installed programs on the demo Windows device."
5. `list_connections` — "List network connections on the demo Windows device."
6. `update_config` — "Apply configuration to set volume to 50 on the demo Windows device."
7. `run_command_unprivileged` — "Run `ipconfig` on the demo Windows device."
8. `start_program` — "Start notepad on the demo Windows device."
9. `stop_program` — "Stop notepad on the demo Windows device."
10. `restart_service` — "Restart the print spooler on the demo Windows device." (needs maintenance window)
11. `run_command` — "Run `systeminfo` on the demo Windows device."
12. `install_program` — "Install Notepad++ on the demo Windows device." (needs network)
13. `update_program` — "Update Notepad++ on the demo Windows device."
14. `uninstall_program` — "Uninstall Notepad++ from the demo Windows device."
15. `upgrade_all_programs` — "Upgrade all programs on the demo Windows device."
16. `run_script` — "Run a script on the demo Windows device."

## Automated soak script (Option B)

Once manual testing is complete, create an automated script that:
- Iterates through all T1 and T2 commands (safe ones).
- For each: proposes via AI, approves, executes & waits, verifies result.
- Logs pass/fail per command.
- Runs overnight to accumulate samples across all action types.
- Skips T3 actions (or runs them only with maintenance window).

This ensures we test the full registry, not just health_check.

## Candidate commands (explored, not yet implemented)

Recorded from the device-management command exploration. These are proposed
additions, each following the same tier classification and the
`adding-a-device-command.md` flow when implemented.

### T1 candidates — read-only diagnostics

| Command type | What it solves | Priority |
|---|---|---|
| `get_patch_status` | Pending OS updates (Windows Update / apt / brew) + last patched | Medium |
| `get_firewall_rules` | Firewall posture + open ports | Medium |
| `get_hardware_sensors` | CPU/GPU temperature, fan speed | Medium |
| `get_battery_status` | Charge %, health, cycle count (laptops/mobile) | Medium |
| `list_peripherals` | Live USB/attached devices | Medium |
| `check_certificates` | TLS certificate expiry (POS/terminal integrations) | Medium |

### T2 candidates — reversible control

| Command type | What it solves | Priority |
|---|---|---|
| `flush_dns` | Flush DNS cache / reset network adapter | Medium |
| `set_device_name` | Rename / tag the device from the dashboard | Medium |
| `sleep` | Power-state control (sleep/hibernate) | Medium |
| `rotate_credential` | Rotate the device's own API key | Medium |
| `set_agent_config` | Toggle telemetry/alerts/collection intervals | Medium |

### T3 candidates — disruptive

| Command type | What it solves | Priority |
|---|---|---|
| `schedule_maintenance` | Shut down/restart at a future time | Medium |
| `quarantine` | Isolate a compromised device (block network / lock) | Low (needs design) |
| `remote_wipe` | Factory reset for lost/stolen | Low (likely a lifecycle action) |

### Server-side actions (not device commands)

| Action | What it solves |
|---|---|
| `wake_on_lan` | Wake an offline device (network broadcast from the server) |