# Agent OS Alignment Review

Status: Reference (drift follow-ups resolved; matrix maintenance ongoing)

Reviewed: 2026-12-30 (against `main` after PR #1442, commit `4ee14c32`)

This document reviews how HOMEPOT device agents behave across Windows, macOS, Linux, and Android. It focuses on alignment: which behaviors must match across operating systems, which differences are intentional OS mechanisms, and where drift is likely.

Related documentation:

- [macOS Device Management](macos-device-management.md)
- [Windows Device Management](windows-device-management.md)
- [Device Boot Resilience Service](device-boot-resilience-service.md)
- [Boot Resilience Review](device-boot-resilience-review.md)
- [Agent Supervisor Parity Checklist](agent-supervisor-parity-checklist.md)
- [Agent Command Routing and Privilege Matrix](agent-command-routing-matrix.md)
- [Agent Permissions and Trust Model](agent-permissions-trust-model.md)
- [Android Embedded Agent](android-embedded-agent.md)

## Scope

Surfaces reviewed:

- Shared Python agent runtime: `backend/src/homepot/agent/real_device_agent.py`
- Shared command execution/routing: `backend/src/homepot/agent/utils/command_poller.py`
- Shared command journal: `backend/src/homepot/agent/utils/command_journal.py`
- Shared local IPC: `backend/src/homepot/agent/utils/local_ipc.py`
- Shared elevation reconciliation: `backend/src/homepot/agent/utils/elevation.py`
- Shared POSIX service supervisor (macOS LaunchDaemon + Linux systemd): `backend/src/homepot/agent/utils/service_supervisor.py`
- Windows frozen service wrapper: `backend/utils/homepot_agent_service_frozen.py`
- Android embedded runtime entry: `backend/src/homepot/agent/android_entry.py`
- Backend OS capability and push-channel derivation: `backend/src/homepot/app/schemas/os_capabilities.py`
- User App desktop integration: `user_app/electron/agentRuntime.ts`, `user_app/electron/agentService.ts`, `user_app/electron/managedElevation.ts`, `user_app/electron/ipcHandlers.ts`, `user_app/electron/linuxService.ts`, `user_app/electron/launchDaemon.ts`, `user_app/electron/privileged/homepot-ctl`, `user_app/electron/privileged/homepot-ctl.ps1`

## Summary

The agents are already aligned on the most important control-plane contracts because Windows, macOS, and Linux desktop agents share the same Python core (`real_device_agent.py`). Android also embeds the same Python core through Chaquopy (`android_entry.py` calls `run_agent`), but uses a different lifecycle and process model while preserving the same backend contract shape (registration, heartbeat, telemetry, command result reporting, permission semantics).

The main alignment risks are not in the core loop; they are in OS-specific execution branches and separately implemented supervisors/service wrappers.

## Must-match contracts

These behaviors should remain the same across OSes unless an explicit product decision says otherwise.

| Contract | Expected behavior | Current state |
|---|---|---|
| Permission gate | Commands are checked against device permissions before execution/routing; shell commands are revalidated against live permissions before execution. | Aligned in `real_device_agent.py` (`_check_permission`, shell-command revalidation). |
| Command delivery semantics | Command handling is journaled before ACK/result delivery; re-polled recorded commands are not re-executed. | Aligned in `real_device_agent.py` and `command_journal.py` (ADR-0001). |
| Lifecycle signals | Restart uses reserved code `42`; remote unpair uses reserved code `43` and prints the `__HOMEPOT_UNPAIRED__` marker; clean shutdown writes the `clean-shutdown.marker` file. | Aligned in core agent and POSIX supervisor; Windows wrapper observes the matching exit codes/markers. |
| Manage revoke invariant (desktop) | Manage revoke withdraws backend consent only. It must not tear down local elevation/service, must not disconnect the device, and must allow prompt-free re-grant when the remembered/local layer is still valid. | Aligned after PR #1441 (`elevation.sync_os_elevation` retains on revoke; User App revoke path commits backend change only). |
| Explicit teardown | Unpair/explicit cleanup may remove service/elevation artifacts; this is different from Manage revoke. | Aligned by intent; implementations are OS-specific. User App `elevation:deprovision` removes the service first, then the elevation layer, and resumes the unprivileged child agent when credentials remain. |
| Audit/result reporting | Command results and permission decisions are reported back through the same backend APIs. | Aligned at API contract level; payload details vary by command/OS. |

## OS-specific mechanisms (intentionally different)

| Area | Windows | macOS | Linux | Android |
|---|---|---|---|---|
| Runtime owner | Frozen agent supervised by Windows service (`HomepotAgent`) or child process in dev/app mode | Frozen agent supervised by LaunchDaemon (`com.homepot.agent.service`) or child process | Frozen agent supervised by systemd unit (`com.homepot.agent.service`) or child process | Embedded Python runtime started by Android host (`android_entry.py`) |
| Supervisor | `backend/utils/homepot_agent_service_frozen.py` | `service_supervisor.py` via `--service-supervisor` | `service_supervisor.py` via `--service-supervisor` | Kotlin/native host supervises typed lifecycle result |
| Elevation | Scheduled task `HOMEPOT-Elevation` + `%PROGRAMDATA%\Homepot\homepot-ctl.ps1` + `elevation_installed.marker`/`allowlist.json`; installer via UAC PowerShell | `homepot-ctl` (`/usr/local/homepot/homepot-ctl`) + `/etc/sudoers.d/homepot` + `/etc/homepot/allowlist.json` + LaunchDaemon integration; installer via `osascript` | Same POSIX `homepot-ctl` + sudoers drop-in + allowlist + systemd integration; installer via `pkexec` | No desktop elevation; Android permissions/device-admin/device-owner APIs |
| Push/wake | WNS channel where configured; polling fallback; no POSIX `SIGUSR1` supervisor wake path | No WNS/FCM backend push channel; polling + optional MQTT wake listener + wake signal (`SIGUSR1` via `homepot-ctl wake-agent-service`) | Same as macOS | Native FCM/push token bridge |
| Local IPC | Enabled in service mode (`ipc_enabled: true`, `command_consumer: "app"`) for app-owned commands (`update_app`, `rollback_app`, `notify_user`); disabled in child mode (stdout markers) | Same as Windows | Same as Windows | Disabled/not used |
| Command execution | Windows APIs/PowerShell/commands; service/app split | macOS commands/helpers; service/app split | Linux commands/systemd/sysfs/journalctl/loginctl; service/app split | Android bridge/native actions |

## Linux review

### What is aligned

- Linux uses the same shared Python core as macOS and Windows (`real_device_agent.py`), so registration, heartbeat, telemetry, alerts, live logs, retry queue, command journal, permission gate, and shutdown semantics are aligned.
- Linux service mode uses the shared POSIX supervisor (`service_supervisor.py`) with the same heartbeat marker, hang timeout, SIGUSR1 wake forwarding, clean-shutdown marker handling, and restart/unpair exit-code semantics as macOS.
- Linux managed elevation uses the same POSIX model as macOS (`homepot-ctl`, scoped sudoers drop-in, allowlist, remembered one-time approval in User App).
- Manage revoke is aligned with the new invariant: backend consent is withdrawn, but elevation and systemd service remain installed so the device stays connected and can be re-granted without a second prompt.

### Linux-specific implementation details

- Service install: `user_app/electron/linuxService.ts` renders a systemd unit (`com.homepot.agent.service`) at `/etc/systemd/system/com.homepot.agent.service` that runs `homepot-agent --service-supervisor` as root, with `Restart=on-failure`, `RestartSec=10`, `TimeoutStopSec=45`, and `KillMode=mixed`.
- Persistent binary copy: `user_app/electron/agentService.ts` stages the unit and passes the packaged agent binary to `homepot-ctl install-agent-service`. The privileged helper (`user_app/electron/privileged/homepot-ctl`, `cmd_install_linux_agent_service`) atomically copies the source directory into `/usr/local/homepot/agent-bin`, installs the unit, and enables/starts it. This is required because AppImage mounts are not persistent across reboot. If `systemctl` is unavailable, the helper installs the unit but reports that it was not started.
- Service detection and wake: `agentService.ts` uses `systemctl is-active com.homepot.agent.service`; wake uses `sudo -n /usr/local/homepot/homepot-ctl wake-agent-service`.
- Logs: systemd unit appends stdout/stderr to `/var/log/homepot/agent-service.log` (the helper creates `/var/log/homepot`).
- Elevation install: User App runs the POSIX installer through `pkexec` on Linux (`managedElevation.ts`). The layer installs `/usr/local/homepot/homepot-ctl`, `/etc/sudoers.d/homepot`, and `/etc/homepot/allowlist.json`.
- Elevation probe: on POSIX distributions where `/etc/sudoers.d` is not readable by the desktop user, `managedElevation.ts` treats `sudo -n homepot-ctl status` as the authoritative probe.
- Unpair/explicit cleanup: POSIX supervisor unpair cleanup clears known identity files and calls `_remove_linux_systemd_unit()`, removing `/etc/systemd/system/com.homepot.agent.service`, `/etc/systemd/system/multi-user.target.wants/com.homepot.agent.service`, and `/usr/local/homepot/agent-bin`. The supervisor then calls `_remove_launch_daemon_plist()` unconditionally, which is a harmless no-op on Linux. Explicit User App teardown (`elevation:deprovision`) also calls `homepot-ctl deprovision` via `deprovisionManagedElevation()`.

### Linux command behavior (expected differences)

Linux command execution is OS-specific in `command_poller.py`:

- Shell execution uses `/bin/sh`.
- Power actions run through the scoped `homepot-ctl` helper (`sudo -n /usr/local/homepot/homepot-ctl run restart` or `run shutdown`). The helper invokes `/sbin/shutdown -r now` / `/sbin/shutdown -h now` with fallbacks (`/usr/sbin/shutdown`, then `shutdown` on `PATH`). Without the Manage elevation layer or sudoers rule, the command fails closed with an actionable error. The direct `shutdown -r/-h now` branch in the agent is only for platforms where elevation is unsupported.
- Service management uses `systemctl`.
- Session lock uses `loginctl lock-session`.
- Logs/diagnostics use Linux sources such as `journalctl`, `/proc`, and sysfs.
- Metrics collection uses Linux sysfs/psutil paths (battery, thermal, wireless, disks).
- Commands without an enforced Linux policy path fail closed with explicit unsupported/platform messages (for example policy paths that are Windows/Android specific).

These differences are acceptable when the command contract remains clear: permission gate, audit trail, result schema, and failure semantics should be consistent.

### Linux risks / drift points

- Distro variance: behavior depends on `systemctl`, `pkexec`, sudoers configuration and readability, `journalctl`, `loginctl`, shutdown binary locations, desktop session availability, and sysfs layouts.
- AppImage persistence: Linux service health depends on the copied agent binary remaining valid under `/usr/local/homepot/agent-bin`.
- POSIX supervisor is shared by macOS and Linux; keep platform-specific cleanup and messages aligned when editing `service_supervisor.py`, which documents both the launchd and systemd roles.
- Platform detection is consolidated through `os_identity.py` (`is_windows`, `is_macos`, `is_linux`, `host_os_family`); `command_poller.py` and `elevation.py` delegate to those helpers. Future OS checks should use the same helpers instead of inline `os.name` or `platform.system()` branches.

## Windows and macOS parity notes

- Windows and macOS share the same core agent semantics as Linux, but their service wrappers are separate implementations (Windows SCM wrapper vs POSIX supervisor).
- Windows service wrapper includes config-missing handling, heartbeat hang detection, clean-shutdown marker, unpair identity cleanup, and service registration cleanup (`sc.exe delete HomepotAgent` and removal of `agent-service.json`). This is conceptually aligned with POSIX supervisor but not code-shared.
- Both wrappers exit cleanly when the agent config is missing instead of crash-looping. Both gate hang detection on receiving the first `__HOMEPOT_AGENT_ALIVE__` marker, so older agents that never emit markers are not restarted; there is no time-based grace timer.
- Windows has no POSIX `SIGUSR1` wake signal; the Windows service wrapper intentionally has no wake-forward path and the service-owned agent relies on its polling loops and WNS push. macOS and Linux use `homepot-ctl wake-agent-service` through the POSIX service path.
- macOS service model is closest to Linux because both use `service_supervisor.py`; main differences are LaunchDaemon plist/launchctl paths (`/Library/LaunchDaemons/com.homepot.agent.service.plist`) vs systemd paths (`/etc/systemd/system/com.homepot.agent.service`) and log locations (`/Library/Logs/Homepot/agent-service.log` vs `/var/log/homepot/agent-service.log`).
- The Manage-revoke invariant is now aligned across desktop OSes; regressions are most likely to come from platform-specific service/elevation cleanup paths.

## Android parity notes

- Android runs the shared Python core embedded through Chaquopy (`android_entry.py`). It is a different lifecycle/process model, not a smaller desktop agent, so it should align on contracts, not process mechanics.
- Android entry (`android_entry.py`) returns typed lifecycle results (`restart_requested`, `unpaired`, `stopped`) and uses native bridge callbacks for wake/token/config updates.
- Android disables local IPC and has no desktop sudo/sudoers/LaunchDaemon/systemd elevation model.
- Contract alignment to preserve for Android: permission gate, command status/result schema, audit events, telemetry/heartbeat meaning, and clear unsupported-command failures.

## Gaps and recommended follow-up

Status as of 2026-12-30:

1. Keep this document's OS contract matrix current with "must match" vs "OS mechanism" labels as new commands and lifecycle behavior are added. (Ongoing)
2. Keep the [Agent Supervisor Parity Checklist](agent-supervisor-parity-checklist.md) current for Windows wrapper, macOS LaunchDaemon, and Linux systemd (restart 42, unpair 43, clean marker, hang timeout/grace, config-missing, unpair cleanup, explicit teardown vs Manage revoke). (Done; checklist added)
3. Normalize platform detection helpers used by command execution (`command_poller.py`) to reduce Linux/macOS/Windows branch drift. (Done; `os_identity.py` is canonical and `command_poller.py` / `elevation.py` delegate to it)
4. Document a command routing/privilege matrix for high-value commands (run command/script, restart/shutdown, update/rollback, support bundle, config/policy commands). (Done; see [Agent Command Routing and Privilege Matrix](agent-command-routing-matrix.md))
5. Add/keep tests around the Manage-revoke invariant on every desktop OS path (backend reconcile, User App revoke, service retain/remove boundaries). (Done; parameterized backend reconcile tests across macOS/Linux/Windows plus User App teardown ordering test)
6. Audit command result payload consistency for common commands across OSes. (Done; audited against [Device Command Results and Validation](device-command-results.md); fixed macOS `lock_screen` audit text and `list_installed_programs` unsupported-OS wording, added platform preview/emulator tests, and recorded notes in the results doc)
7. Resolve the remaining supervisor parity drift items in [Agent Supervisor Parity Checklist](agent-supervisor-parity-checklist.md): removed the unused Windows grace constant, documented the dual-platform POSIX supervisor, documented Windows polling/WNS wake behavior, and guarded supervisor constants in contract tests. (Done)

## Evidence checked

Code paths reviewed for this report:

- `backend/src/homepot/agent/real_device_agent.py`
- `backend/src/homepot/agent/utils/command_poller.py`
- `backend/src/homepot/agent/utils/command_journal.py`
- `backend/src/homepot/agent/utils/elevation.py`
- `backend/src/homepot/agent/utils/local_ipc.py`
- `backend/src/homepot/agent/utils/os_identity.py`
- `backend/src/homepot/agent/utils/service_supervisor.py`
- `backend/src/homepot/app/schemas/os_capabilities.py`
- `backend/src/homepot/agent/android_entry.py`
- `backend/utils/homepot_agent_service_frozen.py`
- `user_app/electron/agentRuntime.ts`
- `user_app/electron/agentService.ts`
- `user_app/electron/managedElevation.ts`
- `user_app/electron/ipcHandlers.ts`
- `user_app/electron/linuxService.ts`
- `user_app/electron/launchDaemon.ts`
- `user_app/electron/privileged/homepot-ctl`
- `user_app/electron/privileged/homepot-ctl.ps1`
