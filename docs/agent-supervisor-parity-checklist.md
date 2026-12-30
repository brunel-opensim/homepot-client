# Agent Supervisor Parity Checklist

Status: Reference (no runtime code changes)

Companion to [Agent OS Alignment Review](agent-os-alignment-review.md). This checklist covers the three desktop service supervisors that run the device agent before login: the Windows SCM service wrapper, the macOS LaunchDaemon, and the Linux systemd unit. Its purpose is to keep lifecycle behavior aligned while allowing OS-specific service registration and cleanup mechanics.

## Supervisors in scope

| Platform | Supervisor | Service registration | Primary tests |
|---|---|---|---|
| Windows | `backend/utils/homepot_agent_service_frozen.py` (`HomepotAgent` SCM service) | `user_app/electron/privileged/homepot-ctl.ps1` (`install-agent-service`, `uninstall-agent-service`) + `agentService.ts` | `backend/tests/test_agent_service_wrapper.py`, `backend/tests/test_agent_supervisor_contract.py` |
| macOS | `backend/src/homepot/agent/utils/service_supervisor.py` (`--service-supervisor`) | `user_app/electron/launchDaemon.ts` + `user_app/electron/privileged/homepot-ctl` | `backend/tests/test_service_supervisor.py`, `backend/tests/test_agent_supervisor_contract.py` |
| Linux | `backend/src/homepot/agent/utils/service_supervisor.py` (`--service-supervisor`) | `user_app/electron/linuxService.ts` + `user_app/electron/privileged/homepot-ctl` | `backend/tests/test_service_supervisor.py`, `backend/tests/test_agent_supervisor_contract.py` |

Agent core contracts live in `backend/src/homepot/agent/real_device_agent.py` and `backend/src/homepot/agent/utils/command_poller.py`. User App lifecycle/revoke behavior lives in `user_app/electron/agentRuntime.ts`, `user_app/electron/agentService.ts`, `user_app/electron/managedElevation.ts`, and `user_app/electron/ipcHandlers.ts`.

## Parity matrix

| Check | Must-match contract | Windows | macOS | Linux |
|---|---|---|---|---|
| Child heartbeat env | Spawn agent with `HOMEPOT_AGENT_HEARTBEAT=1` | Yes | Yes | Yes |
| Heartbeat marker | Recognize `__HOMEPOT_AGENT_ALIVE__` on child stdout | Yes | Yes | Yes |
| Hang timeout | Kill/terminate child after 60s without marker for the OS supervisor to restart it | 60s; restart via `os._exit(1)` and SCM failure actions | 60s; return 1 so launchd relaunches | 60s; return 1 so systemd restarts |
| Hang grace | Avoid restarting older agents that never emit markers | Gated on `_heartbeat_seen`; `_HEARTBEAT_GRACE_S = 30` is defined but unused | Gated on first marker (`seen`) | Gated on first marker (`seen`) |
| Restart (`restart_agent`, exit 42) | Treat as non-clean exit so OS supervisor restarts | Non-zero exit (`os._exit(1)`) | Return 1 | Return 1 |
| Clean exit (code 0) | Stop cleanly without restart | Service returns from run loop | Return 0 | Return 0 |
| Remote unpair (code 43) | Clean up local identity/service artifacts and exit cleanly so no restart loop occurs | Clears known ProgramData identity files, deletes `HomepotAgent` registration, removes `agent-service.json`, exits cleanly | Clears known POSIX identity files, removes LaunchDaemon plist, returns 0 | Clears known POSIX identity files, removes systemd unit/symlink and `/usr/local/homepot/agent-bin`, attempts plist removal (no-op), returns 0 |
| Clean-shutdown marker | Intentional stop writes `clean-shutdown.marker` before terminating child | Writes `%PROGRAMDATA%\Homepot\clean-shutdown.marker` on SCM stop/shutdown/preshutdown | Writes configured path or `Path.home()/Homepot/clean-shutdown.marker` | Same as macOS |
| Stop handling | Stop child gracefully with 30s grace, then force kill | SCM stop/shutdown/preshutdown signals shutdown event, writes marker, terminates child (30s wait then kill) | SIGTERM/SIGINT sets stop event, writes marker, terminates child (30s wait then kill) | Same as macOS |
| Missing config | Exit cleanly without spawning or crash-looping | Checks `HOMEPOT_AGENT_CONFIG` or `%PROGRAMDATA%\Homepot\agent\agent-config.json` | Returns 0 when resolved `HOMEPOT_AGENT_CONFIG`/argument path is missing | Same as macOS |
| Wake forwarding | Forward wake signals to the running agent child | No supervisor wake-forward path; relies on polling/WNS | SIGUSR1 handled by supervisor and forwarded to child; app uses `homepot-ctl wake-agent-service` | Same as macOS |
| Log location | Root-owned service log | Windows Event Log (service wrapper/SYSTEM) | `/Library/Logs/Homepot/agent-service.log` | `/var/log/homepot/agent-service.log` |
| Service stop before update | Stop without unregistering so service returns at next boot/app launch | `homepot-ctl.ps1` `stop-agent-service` | `homepot-ctl` `stop-agent-service` | `homepot-ctl` `stop-agent-service` (`systemctl stop`) |

## Explicit teardown vs Manage revoke

These checks are desktop-wide invariants, not just supervisor behavior:

- **Manage revoke**: commits backend `root_access: false` only. Do not remove the service, do not remove elevation artifacts (`homepot-ctl`/sudoers/allowlist or Windows scheduled task/marker), and do not restart the agent as a different mode. `elevation.sync_os_elevation()` returns without teardown when `root_access` is revoked.
- **Remembered re-grant**: a later Manage grant reuses the verified local elevation layer and remembered User App approval without a second OS admin prompt.
- **Explicit teardown** (`elevation:deprovision`): removes the service first, then the elevation layer, then resumes the unprivileged child agent when credentials remain. It must not unenrol the device.
- **Unpair / `agent:cleanup`**: removes the service and persisted agent files so the service cannot restart an agent for an unpaired device. Remote unpair also runs supervisor cleanup on exit code 43.
- **Update stop**: `stopAgentServiceForUpdate()` may stop the service for an app update but leaves it registered so it comes back on next boot or app launch.

Useful regression tests:

- `user_app/src/test/permissionConsent.test.tsx` — Manage revoke does not call `elevation.deprovision`.
- `user_app/src/test/managedElevation.test.ts` — POSIX/Windows install, remembered reuse, deprovision.
- `user_app/src/test/agentService.test.ts` — service detection/removal and lifecycle.
- `backend/tests/test_agent_service_wrapper.py` — Windows wrapper contracts, including Manage revoke stop not treated as remote unpair.
- `backend/tests/test_agent_elevation.py` — `sync_os_elevation` retention on revoke and explicit deprovision.
- `backend/tests/test_service_supervisor.py` — POSIX supervisor 42/43, clean marker, config missing, hang, wake, Linux/macOS cleanup.
- `backend/tests/test_agent_supervisor_contract.py` — Electron/Python marker and exit-code literals stay in sync.

## Review checklist for supervisor or lifecycle changes

1. Does the change alter a marker, exit code, timeout, or cleanup file list? Update both wrappers (if applicable), agent core, and contract tests together.
2. Does an intentional stop still write the clean-shutdown marker before terminating the child?
3. Does remote unpair (43) still exit cleanly (no launchd/systemd/SCM restart loop) and remove only known identity files and the owning service artifacts?
4. Is config-missing behavior still clean exit without agent spawn or crash-loop?
5. Does any cleanup path risk running on Manage revoke? It must only run on explicit teardown, unpair, or service update.
6. Update the matrix in [Agent OS Alignment Review](agent-os-alignment-review.md) if a "must-match" behavior or an intentional OS mechanism changes.

## Known drift items to clean up later

- `backend/utils/homepot_agent_service_frozen.py` defines `_HEARTBEAT_GRACE_S = 30` and comments describe a grace period, but the code currently gates hang detection on `_heartbeat_seen` instead. Decide whether to implement a time-based grace period or remove the unused constant/comment.
- `backend/src/homepot/agent/utils/service_supervisor.py` docstrings still describe a launchd/macOS job even though the implementation also handles Linux systemd cleanup; renaming/comments should make the dual-platform role explicit.
- Windows service wrapper has no equivalent of POSIX SIGUSR1 wake forwarding; confirm that polling/WNS wake is the intended behavior and document it if so.
- `test_agent_supervisor_contract.py` currently guards Electron/Python marker and exit-code literals; it does not directly guard the POSIX/Windows supervisor constants against drift.
