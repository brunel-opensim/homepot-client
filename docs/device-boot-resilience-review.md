# Boot Resilience Review — Windows Agent Service

A review of how the Windows device agent survives reboots, crashes, and
interruptions without a user logging in, how the Electron User App and the
agent share responsibility, and how everything is delivered without a Python
runtime on the device.

Companion to `device-boot-resilience-service.md` (design) and
`device-offline-resilience.md` (offline behaviour). This document describes
what was actually shipped.

## 1. Goal and constraints

- The agent must come back after **any** interruption (reboot, crash, hung
  process, app update, remote unpair) with **no user logged in**.
- The Electron User App becomes the interactive UI/supervisor on top of a
  service-owned agent and must **never spawn a second agent**.
- **No Python runtime on the device.** The agent and its service wrapper are
  shipped as frozen PyInstaller binaries.
- **No third-party service wrappers** (NSSM/WinSW). Registration goes through
  the existing scoped `homepot-ctl.ps1` elevation helper.
- Trust model is unchanged: the owner's **Monitor/Manage** toggles map to
  `device_permissions`, and `_check_permission` + `REQUIRED_PERMISSION` gate
  every command before ACK.

## 2. Single source of truth on disk: `%PROGRAMDATA%\Homepot`

Everything machine-wide lives under one root so a SYSTEM service and a
logged-in user app share state:

| Path | Owner | Purpose |
|---|---|---|
| `agent\agent-config.json` | User App (written), Agent (read) | Identity + backend URL + IPC token + `command_consumer` |
| `agent\ipc-token` | User App | IPC bearer token |
| `credentials` / `identity` | Agent | Enrolment credentials |
| `agent-service.json` | User App (via elevation) | Path to the frozen `homepot-agent` binary |
| `homepot-ctl.ps1` (+ `.bak`) | User App installer | Elevation helper |
| `allowlist.json` | Elevation helper | Granted ops (`restart`, `shutdown`, `exec`) |
| `elevation_installed.marker` | Elevation helper | Provisioned flag |
| `app-events.json` | User App | Local event log surfaced on the Dashboard |
| `logs\` | Agent | Rotating agent logs |
| `.agent_restart_count` | Agent | Crash-loop budget |
| `.agent_retry_queue.json` | Agent | Offline command retry queue |

The agent prefers the machine-wide config when `HOMEPOT_AGENT_CONFIG` is unset
(`load_agent_config()` in `real_device_agent.py`), so the service and the app
read the same identity. A legacy per-user config is migrated once
(`migrateAgentConfigToMachineRoot` in `main.ts`).

## 3. No Python on the device: two frozen binaries

- **`homepot-agent.exe`** — the agent itself (PyInstaller, `console=False`),
  shipped as `resources/bin/homepot-agent/`.
- **`homepot-agent-service.exe`** — a *second* frozen binary (pywin32 + stdlib
  only, no `homepot` package) that registers as the `HomepotAgent` Windows
  service and spawns the agent binary as a child. Built from
  `backend/utils/homepot_agent_service_frozen.py` via `packaging/agent-service.spec`.
- The CI package job (`user-app-build.yml`) **fails** if the service binary is
  missing, so an installer cannot ship without boot-time support.
- The user app itself is Electron; it discovers both binaries via
  `packagedBinary()` and ships them through `extraResources` → `resources/bin`.

## 4. Service wrapper (`homepot_agent_service_frozen.py`)

- Reads `%PROGRAMDATA%\Homepot\agent-service.json` for the agent binary path.
- Spawns it with no arguments; the agent reads its identity from the
  machine-wide config.
- SCM controls: Start → spawn; Stop/Shutdown/Preshutdown → terminate the child.
- Unexpected child exit → service exits non-zero so `sc failure` restarts it.
- Reserved exit codes: `42` (`restart_agent`) → non-zero exit → SCM restart;
  `43` (unpair) → clean exit → SCM does not restart, and the service removes
  the identity files itself (`_clear_identity_files`).
- With **no arguments** it hosts the service (calls `servicemanager.Initialize` /
  `PrepareToHostSingle` / `StartServiceCtrlDispatcher`); any argument is a
  management command delegated to `HandleCommandLine` (`install`, `remove`,
  `start`, `stop`, `debug`).

## 5. Service registration via elevation (`homepot-ctl.ps1`)

Two ops in the `execute-request` dispatch, **not** allowlist-gated (they take no
free-form input):

- `install-agent-service` — writes `agent-service.json`, registers the service,
  sets `start= auto`, sets `sc failure` recovery (`restart/60000 × 3`), starts
  it.
- `uninstall-agent-service` — stops and removes the service.

The app calls them through the existing scoped elevation protocol: write
`elevation-request.json`, trigger `HOMEPOT-Elevation` via `schtasks /run`, poll
the per-request result file (`runWindowsElevationOp` in `main.ts`).

Lifecycle ordering enforced by the app:

- **At launch** (`startDeviceAgentIfProvisioned`): install the service *before*
  choosing a mode, so two agents never heart-beat. Requires a packaged build,
  an enrolled device, and the owner's **Manage** grant.
- The service-mode config is written **before** the service starts, so the
  agent reads the right IPC token at boot.
- **Manage revoked**: commit only the backend `root_access: false` change; the
  service and elevation layer stay installed so the device remains connected
  and a later grant reuses the remembered approval. Explicit teardown
  (`elevation:deprovision`) removes the service *first*, then tears down
  elevation — otherwise an unremovable SYSTEM service would remain.
- **Unpair** (`agent:cleanup`): remove the service before deleting agent files,
  so it cannot restart an agent for a removed device.

## 6. App detection + skip-child-spawn

- `queryAgentService()` runs `sc query HomepotAgent`; fail-closed (any error →
  `absent`), so the app keeps the child-process model rather than ending up
  with no agent.
- `agentServiceRunning()` caches for 15 s; treats `RUNNING`/`START_PENDING`
  as "service owns the agent".
- `startDeviceAgentIfProvisioned()`: if the service is running, write the
  service-mode config and start the IPC executor instead of spawning a child.
  Otherwise fall back to `startAgentProcess()` (child model).

## 7. Command routing in service mode

Key realization: under the service the agent runs as **SYSTEM**, so it executes
OS commands locally and does not need the app for them. The app is only required
for what the agent cannot do: `update_app`, `rollback_app`, `notify_user`.

- `command_consumer: "app"` in the service-mode config
  (`writeAgentConfig({ serviceMode: true })`).
- `should_route_command_to_ipc()` in `command_poller.py`: in `"app"` mode only
  `APP_EXECUTED_COMMAND_TYPES = {update_app, rollback_app, notify_user}` go to
  IPC; everything else (`run_command`, `run_script`, `health_check`, …) runs
  locally in the SYSTEM agent.
- The app drains `GET /ipc/commands/pending` (`pollServiceCommands`) and
  executes those three types, posting results via
  `POST /ipc/commands/{id}/result`.
- `restart_agent` stays local (exit 42 → service exits non-zero → SCM restarts).
- Unpair stays local (exit 43 → service exits cleanly → app detects stopped
  service and clears UI).

## 8. Trust model (unchanged)

- Monitor/Manage toggles → `device_permissions` (backend).
- `_check_permission` + `REQUIRED_PERMISSION` gate every command before ACK,
  regardless of whether the agent runs as SYSTEM or as a child.
- Commands routed to the app over IPC have already passed the gate.
- `sync_os_elevation` repairs the `homepot-ctl` allowlist while `root_access`
  is granted and retains the installed layer on revoke, so the owner's Manage
  toggle and backend permission gate remain the authority even though the agent
  is already SYSTEM.

## 9. Centralised ProgramData (no scattered files)

Logs, credentials, identity, config, elevation state and the service spec all
live under `%PROGRAMDATA%\Homepot`. The agent defaults its rotating log and
submission log there (`real_device_agent.py`). This is what lets a SYSTEM
service and a logged-in user app share one identity without per-user paths.

## 10. Delivery without a Python runtime

- Agent + service wrapper are frozen with PyInstaller (Windows-only build in
  CI).
- The user app is Electron, distributed via a generic provider pointing at
  `/downloads`.
- `homepot-ctl.ps1` is shipped via `extraResources` → `user_app/electron/privileged`.
- Version 0.3.51 is the release carrying the service binary; `previous*.yml`
  still serve 0.3.50 for rollback.

## 11. Known issues found during review

1. **`win32service.NO_ERROR` is undefined** (fixed in PR #1230): `_report_status`
   passed it as the Win32 exit code, raising `AttributeError` in `SvcDoRun`, so
   the service exited with `SERVICE_SPECIFIC_ERROR` (0x20000001) before spawning
   the agent. The service was registered AUTO_START but never ran.
2. **Install-time working directory**: `homepot-ctl.ps1`'s `install-agent-service`
   runs `& $serviceBinary install` without changing to the binary's directory.
   The PyInstaller onedir build cannot find its `_internal` folder from
   `C:\ProgramData\Homepot`, so the install fails silently. Workaround on the
   device: run `homepot-agent-service.exe install` from its own directory, then
   `sc.exe config HomepotAgent start= auto`. A code fix should `Set-Location` to
   the binary's directory (or use `Start-Process -WorkingDirectory`).
3. **`sc.exe config` never runs**: because `& $serviceBinary install` fails (issue 2), the
   subsequent `sc.exe config HomepotAgent start= auto` and `sc.exe failure` lines
   are skipped, leaving the service DEMAND_START with no recovery. The helper
   relies on `sc.exe config` for auto-start (it does not pass `--startup auto`
   to the service binary), so fixing the working directory (issue 2) is enough
   to make the whole sequence succeed.
4. **Write-Host capture** (fixed in PR #1229): elevated `exec` captured only
   `2>&1`, dropping the Information stream where `Write-Host` writes.
5. **Posture tab** (PR #1227): the redundant "CURRENT" grid was removed; only
   the history list remains, capped at 10 rows with a `LATEST n OF m` header.
6. **Remote Shell newlines** (PR #1226): multi-line input is routed to
   `run_script` (stdin) instead of being flattened by a single-line `<input>`.

## 12. Test plan status (from the design doc)

| # | Test | Status |
|---|---|---|
| 1 | Boot at lock screen | Not yet verified (service crashes — blocked by issue 1, now fixed in source) |
| 2 | Crash recovery | Not yet verified |
| 3 | Hung-agent recovery | Not yet verified |
| 4 | No double agent | Not yet verified |
| 5 | `update_app` / `rollback_app` | Not yet verified |
| 6 | `notify_user` | Not yet verified |
| 7 | Remote unpair | Not yet verified |
| 8 | Fallback (source checkout) | Verified (child model still works) |

## 13. Recommended next steps

1. Merge PR #1230 and let CI rebuild the frozen service binary.
2. Fix `homepot-ctl.ps1` install-agent-service to run from the binary's
   directory (issue 2) and pass `--startup auto` before `install` (issue 3);
   this is a small follow-up PR.
3. Reinstall/update the user app on the demo device so the fixed binary and
   helper land.
4. Run the `DIAGNOSE_AGENT_SERVICE` Compose template, then execute the
   eight-point test plan above.
5. Update `docs/ai-delegation-plan.md` §17.7 status matrix once a gap closes.

