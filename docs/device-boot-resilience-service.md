# Device Boot Resilience — Windows Service (Design)

Reference design for running the device agent as a **Windows service** so the
Food Tech fleet (POS/SSK/KDS, PIN-protected) stays online at the lock screen
before any user logs in. This document is the point of reference for the
implementation: each component is specified here, and the Windows-only steps are
validated on a real device against the test plan at the end.

Complements [Offline Resilience](device-offline-resilience.md) and the
[Implementation Plan](device-resilience-implementation-plan.md).

## Goal

- The agent comes back after **any** interruption — reboot, crash, hung process,
  app update — without a user logging in.
- The Electron User App becomes the interactive UI/supervisor on top of a
  service-owned agent; it must not spawn a second agent.

## Non-goals (for now)

- Mobile platforms (Android uses its own foreground-service/bridge lifecycle).
  Windows, macOS, and Linux all have a root/service-owned pre-login agent host
  (see the platform sections below).
- Retiring the Electron child-process model entirely: it remains the fallback
  for source/dev checkouts and for devices without the service.

## Current state

Already landed, and assumed by this design:

- **Identity in `ProgramData`** — the User App writes the agent config to
  `%PROGRAMDATA%\Homepot\agent\agent-config.json` (PR #1214, with a legacy-file
  migration).
- **Agent reads `ProgramData`** — `load_agent_config()` prefers the machine-wide
  config on Windows when `HOMEPOT_AGENT_CONFIG` is unset (PR #1215).
- **Supervision + hang recovery** — crash-loop supervisor, reserved exit codes
  (`restart_agent` = 42, `unpair` = 43), and a `__HOMEPOT_AGENT_ALIVE__` heartbeat
  with SIGKILL-on-hang (PR #1213).

Existing pieces to reuse or replace:

- `backend/utils/homepot_agent_service.py` — pywin32 service that runs the
  **pip-installed** package in-process. **Not** suitable for the Electron model,
  which ships a **frozen binary**. It is the reference for SCM start/stop and
  `sc failure` recovery, but the launch path must change.
- `backend/src/homepot/agent/utils/local_ipc.py` — token-authenticated FastAPI on
  `127.0.0.1:8765`. Its command-routing endpoints (`GET /ipc/commands/pending`,
  `POST /ipc/commands/{id}/result`) are exactly the channel the service model uses
  to hand app/session commands to the app (`update_app`, `rollback_app`,
  `notify_user`, `lock_screen`, `start_program`, `stop_program`, and
  `run_command_unprivileged`); only the routing set and the app-side consumer
  are new.

## Architecture

```
Windows boot (no login)
   └─ HomepotAgent service (SYSTEM, Automatic, restart-on-failure)
        └─ homepot-agent.exe run  (HOMEPOT_AGENT_CONFIG=ProgramData config)
             └─ local IPC 127.0.0.1:8765  ←── Electron app (when a user logs in)
```

The service owns the agent's lifetime. The app, when it runs, talks to the agent
over IPC and never spawns its own child. When the service is absent (source/dev),
the app falls back to the existing child-process model.

## Trust model (Monitor / Manage)

The device owner grants access through the User App's **Monitor** and **Manage**
toggles, which map to `device_permissions` on the backend:

- **Monitor** — `command_execution`, `process_monitoring`, `filesystem_access`,
  `network_monitoring`.
- **Manage** — `root_access` on desktop/server OSes, or the non-root
  `manage_access` key on Android (app update/rollback and supported
  DevicePolicyManager/AudioManager/Settings/PackageManager controls).
  Manage depends on Monitor, so revoking Monitor also clears Manage.

This is the single authority and is **unchanged** by the service model:

- `pending_commands_loop` fetches `device_permissions` and runs
  `_check_permission` (against `REQUIRED_PERMISSION`) **before** any command is
  ACKed, routed or executed. Whether the agent runs as SYSTEM (service) or as a
  child (app), an ungranted command is refused the same way.
- Commands routed to the app over IPC have already passed that gate, so the app
  only ever receives owner-granted commands.
- `sync_os_elevation` repairs the `homepot-ctl` allowlist while `root_access`
  is granted and retains the installed elevation layer and service when
  revoked so the device stays connected and a later grant needs no second OS
  prompt. Under the service the agent is already SYSTEM, so the `homepot-ctl`
  hop is redundant, but the permission gate and the owner's toggle remain the
  authority and refuse Manage commands while the grant is absent.

Elevated access therefore still requires the owner's **Manage** grant. Running
the agent as a SYSTEM service widens the *transport* (the agent can run granted
privileged commands directly) but does not change *who decides* — that stays the
owner's toggles and the backend `device_permissions`.

## Components

### 1. Service wrapper (launch the frozen binary)

Decision: a **second frozen binary** (`homepot-agent-service.exe`) that embeds
pywin32 + the service class and spawns the frozen `homepot-agent` binary. This
avoids a Python runtime on the device (no pip) and a third-party service wrapper
(NSSM/WinSW). The wrapper:

1. Reads `%PROGRAMDATA%\Homepot\agent-service.json` (written by the installer)
   for the absolute path to the frozen `homepot-agent` binary.
2. Spawns it as a subprocess — no arguments (the frozen entry runs
   `asyncio.run(run_agent())`), reading its identity from the machine-wide
   config via the `load_agent_config` fallback.
3. Maps SCM controls:
   - **Stop / Shutdown / Preshutdown** → terminate the child (hard stop; the
     server's 5-minute staleness detector is the offline backstop, since a
     console child has no reliable graceful-signal path under a service).
   - **Start** → spawn.
   - **Unexpected child exit** → the service exits non-zero so `sc failure`
     restarts it.

Files: `backend/utils/homepot_agent_service_frozen.py` (service class),
`packaging/agent-service.spec` (PyInstaller), and the
`homepot-ctl.ps1` `install-agent-service` / `uninstall-agent-service` ops.

Details that the SCM start path and runtime depend on:

- **With no arguments the binary hosts the service.** `win32serviceutil`
  `HandleCommandLine` only prints usage when it receives no command, so the
  wrapper calls `servicemanager.Initialize()` / `PrepareToHostSingle()` /
  `StartServiceCtrlDispatcher()` itself for the SCM case and reserves
  `HandleCommandLine` for `install` / `remove` / `start` / `stop`.
- **A remote unpair cleans the identity.** When the agent exits with the unpair
  code (43) the service removes `credentials`, `identity`,
  `agent\agent-config.json` and `agent\ipc-token` under
  `%PROGRAMDATA%\Homepot` before exiting cleanly, so the next app launch starts
  unpaired. Only those known files are deleted, never a directory tree.
- **Wake behavior:** Windows has no POSIX `SIGUSR1`; the wrapper has no
  wake-forward path. The service-owned agent relies on its polling loops and the
  WNS push channel for wake and recovery after resume or network changes. The
  User App's `wakeAgent()` helper only forwards POSIX wake signals.

The binary is built in CI on the Windows runner only
(`.github/workflows/user-app-build.yml`) and shipped as
`resources/bin/homepot-agent-service/homepot-agent-service.exe`; the package job
fails if it is missing.

### 2. Service registration via elevation

The installed `homepot-ctl.ps1` provides two ops in its `execute-request`
dispatch, **not** allowlist-gated, since they only install/remove the service and
take no free-form input:

- `install-agent-service` — write `%PROGRAMDATA%\Homepot\agent-service.json`
  (`agent_binary`), register the service, set `start= auto`, set `sc failure`
  recovery, start it.
- `uninstall-agent-service` — stop and remove the service.

The app calls them the same way the agent calls the helper: write
`elevation-request.json`, trigger the `HOMEPOT-Elevation` task with
`schtasks /run`, poll the per-request result file
(`main.ts: runWindowsElevationOp`). When it runs:

- **At launch**, `startDeviceAgentIfProvisioned()` calls `ensureAgentService()`
  before choosing a mode, so the app never spawns a child while a service is
  being installed. It requires a packaged build (the binaries), an enrolled
  device, and the owner's **Manage** grant (managed elevation provisioned), and
  it writes the service-mode config *before* starting the service so the agent
  reads the right IPC token at boot.
- **On "Manage device" revoked** the app commits only the backend
  `root_access: false` change. The service, scheduled task, and elevation
  helper stay installed so the device remains enrolled and connected; the
  backend permission gate refuses Manage commands until access is granted
  again, and a later grant reuses the locally remembered approval without
  another UAC prompt. Explicit teardown (`elevation:deprovision`) removes the
  service first, then the elevation layer, and resumes the unprivileged child
  agent.
- **On unpair** (`agent:cleanup`) the service is removed before the agent files
  are deleted, so it cannot restart an agent for a device that was just removed.

### 3. App detection + skip-child-spawn

In `main.ts`:

- `agentServiceRunning()` — `sc query HomepotAgent`, cached for 15 s, treating
  `RUNNING` and `START_PENDING` as "the service owns the agent". Fail-closed:
  any error keeps the child-process model rather than leaving no agent.
- `startDeviceAgentIfProvisioned()` — if the service is running, **skip**
  `startAgentProcess()`, write the service-mode config and start the IPC
  executor instead.
- If the service is absent, fall back to the current child-process model (where
  the #1213 supervisor and hang-watcher keep applying).

This flip **must** land together with component 4, otherwise the app loses
self-update/toasts/unpair.

### 4. Command routing and the app-side executor

Key realization: under the Windows service the agent runs as **SYSTEM**, so it is
already privileged and can execute OS commands locally — `run_command`,
`run_script`, `health_check`, `set_app_policy`, `collect_support_bundle`,
`restart`, `shutdown`, and so on. It does not need the app for those, and the
existing `schtasks` elevation is unnecessary when the agent is SYSTEM.

The app is only required for the actions the agent itself cannot perform:

- `update_app` / `rollback_app` — the app self-updates (the agent cannot update
  the Electron app).
- `notify_user` — a native toast (GUI only).

So the service model routes **only** `update_app`, `rollback_app` and
`notify_user` to the app, and executes every other command locally in the SYSTEM
agent.

Concretely:

1. Add an explicit service-mode signal in the agent config (e.g.
   `command_consumer: "app"` set by the service registration) so the Windows
   service is distinguished from the standalone non-root agent (which routes all
   non-local commands to a privileged consumer over IPC).
2. `pending_commands_loop` routes the app/session command types (`update_app`,
   `rollback_app`, `notify_user`, `lock_screen`, `start_program`,
   `stop_program`, and `run_command_unprivileged`) to the IPC pending queue in
   service mode; everything else is processed locally.
3. The app polls `GET /ipc/commands/pending`, executes those command types
   (self-update, rollback, toast, session controls, and the device-user shell)
   and posts results via `POST /ipc/commands/{id}/result`.
4. `restart_agent` stays local: the agent exits 42, the service exits non-zero,
   and SCM restarts it.
5. Unpair stays local: the agent exits 43, the service exits cleanly, and the app
   detects the stopped service and clears its UI.

| Today (child stdout marker) | Under a service (SYSTEM agent + IPC) |
|---|---|
| `UPDATE_APP_MARKER` / `ROLLBACK_APP_MARKER` → app runs one-shot update | agent routes `update_app`/`rollback_app` to the app via IPC; the app runs the update and posts the result |
| `NOTIFY_USER_MARKER` → app shows a toast | agent routes `notify_user` to the app via IPC; the app shows the toast |
| `UNPAIRED_MARKER` → app cleans up | agent exits 43 → service stops → app detects the stopped service and clears UI |
| `restart_agent` (exit 42) → app respawns | agent exits 42 → service exits non-zero → SCM restarts |
| `unpair` (exit 43) → app cleans up | agent exits 43 → service exits cleanly → SCM does not restart |

This supersedes the earlier "app-action queue" idea: `update_app`/`rollback_app`/
`notify_user` already flow through the existing command IPC pending queue, so no
new queue is needed.

## macOS LaunchDaemon (pre-login resilience)

macOS uses the same service-mode command protocol without pywin32: a root
`launchd` job runs the bundled frozen `homepot-agent` binary directly with
`--service-supervisor`.

- **Plist and install:** packaged builds stage a plist rendered by
  `user_app/electron/launchDaemon.ts` and install it through the existing
  managed-elevation helper:
  `sudo -n homepot-ctl install-agent-service <staged-plist>` (requires the
  owner's Manage device grant; the plist lands at
  `/Library/LaunchDaemons/com.homepot.agent.service.plist`).
- **Supervisor:** `backend/src/homepot/agent/utils/service_supervisor.py`
  starts the real agent child with `HOMEPOT_AGENT_HEARTBEAT=1`, tracks
  `__HOMEPOT_AGENT_ALIVE__`, and returns non-zero to launchd on crash,
  `restart_agent` (42), or a 60 s heartbeat stall. Clean exit (0) and remote
  unpair (43) exit 0 so `KeepAlive` (`SuccessfulExit=false`) does not restart
  them; unpair clears the known local identity files and removes the installed
  LaunchDaemon plist first. A missing config exits cleanly and waits for the
  app to regenerate it rather than launch-looping.
- **Identity and IPC:** the plist points `HOMEPOT_AGENT_CONFIG` at the app's
  service-mode config (`~/.homepot/agent/agent-config.json`, `0o600`) with
  `ipc_enabled: true`, `command_consumer: "app"`, and the stable `ipc_token`.
  The app detects the loaded job with
  `launchctl print system/com.homepot.agent.service`, skips spawning its own
  child agent, and drains the same IPC pending queue for app-executed commands.
  The app executor adds macOS handling for `lock_screen` and POSIX
  `stop_program`.
- **Lifecycle:** the job is installed when Manage is granted (and re-checked at
  app launch), stopped before updates, and woken after sleep/network changes
  through `sudo -n homepot-ctl wake-agent-service` (launchd PID → `SIGUSR1`).
  Revoking Manage updates backend consent only and retains the job, helper, and
  drop-in so the device stays connected and re-grant reuses the remembered
  approval without another admin prompt. Unpair or explicit teardown removes
  the job; `homepot-ctl deprovision` removes the Darwin plist and boots out the
  job as part of explicit elevation teardown, and the app then resumes the
  child agent because credentials remain.
- **Wake forwarding:** `wake-agent-service` sends `SIGUSR1` to the launchd job
  process (the supervisor). The supervisor installs a `SIGUSR1` handler and
  forwards the signal to the agent child, so the agent resets HTTP keep-alive
  connections and wakes its runtime loops without restarting the job.
- **Clean stop:** launchd sends `SIGTERM`; the supervisor writes the
  clean-shutdown marker, terminates the child gracefully (plist
  `ExitTimeOut=45`), and exits 0.

## Linux systemd service (pre-login resilience)

Linux uses the same service-mode protocol with a root systemd unit:

- **Unit and install:** packaged builds stage a unit rendered by
  `user_app/electron/linuxService.ts` and install it through the POSIX
  elevation helper:
  `sudo -n homepot-ctl install-agent-service <staged-unit> <packaged-agent>`.
  The helper copies the PyInstaller agent directory out of the AppImage into
  `/usr/local/homepot/agent-bin`, installs the unit at
  `/etc/systemd/system/com.homepot.agent.service`, enables it for
  `multi-user.target`, and starts it (requires the owner's Manage grant).
- **Supervisor:** the same `service_supervisor.py` runs the frozen agent with
  `HOMEPOT_AGENT_HEARTBEAT=1`; systemd uses `Restart=on-failure` with
  `RestartSec=10`, `TimeoutStopSec=45`, and `KillMode=mixed`. Clean exits and
  remote unpair exit 0 so they are not restarted; unpair clears identity files
  and removes the systemd unit/symlink so the next boot does not start a dead
  job.
- **Identity and IPC:** the unit sets `HOMEPOT_AGENT_CONFIG` to
  `~/.homepot/agent/agent-config.json` with `ipc_enabled: true`,
  `command_consumer: "app"`, and the stable IPC token. The app detects the
  unit with `systemctl is-active com.homepot.agent.service`, skips spawning its
  own child, and drains the same IPC pending queue for app-executed commands.
- **Lifecycle:** installed when Manage is granted (and re-checked at app
  launch), stopped before updates, woken with `sudo -n homepot-ctl
  wake-agent-service` (signals the agent child with `SIGUSR1`), and retained
  when Manage is revoked so the device stays connected and re-grant needs no
  second OS prompt. Unpair or explicit teardown removes it. The existing Linux
  XDG autostart entry still starts the Electron tray UI at login.
- **Logs:** systemd appends supervisor/agent stdout to
  `/var/log/homepot/agent-service.log`; `collect_support_bundle` includes it at
  `homepot_data/logs/agent-service.log` alongside the Homepot data directory.

### Linux systemd test plan

1. Grant Manage device, relaunch the app, and confirm
   `systemctl is-active com.homepot.agent.service` reports `active`.
2. Reboot and do not log in; the device reports online from the systemd agent.
3. `sudo kill -9 <agent pid>`; systemd restarts the unit after `RestartSec` and
   the device returns online.
4. Launch the app after login; confirm service mode and only one agent/heartbeat
   stream.
5. Revoke Manage; confirm the device stays connected and Manage commands are
   refused while the unit and copied agent directory remain. Then unpair or
   explicitly deprovision; confirm the unit and copied agent directory are
   removed and the child agent/model resumes as appropriate.
6. On a source checkout or AppImage without Manage, the child-process model
   still works.

### macOS LaunchDaemon test plan

1. Grant Manage device, relaunch the app, and confirm
   `launchctl print system/com.homepot.agent.service` shows the running job.
2. Reboot and do not log in (disk unlocked); the device reports online from the
   pre-login agent.
3. `sudo kill -9 <agent pid>`; launchd relaunches the supervisor/agent within
   the throttle interval and the device returns online.
4. Launch the app after login; confirm it uses service mode and only one agent
   process/heartbeat stream exists.
5. Issue `notify_user`, `lock_screen`, `start_program`, `stop_program`,
   `update_app`, and `run_command_unprivileged`; the app executor handles them
   over IPC and the unprivileged shell runs as the logged-in user, not root.
6. Revoke Manage; confirm the device stays connected and the backend refuses
   Manage commands while the plist, job, and helper remain installed. Re-grant
   Manage and confirm no second admin prompt appears. Then unpair or explicitly
   deprovision; confirm the plist and job are removed before the elevation
   helper is uninstalled and the child agent/model resumes as appropriate.
7. On a source checkout (no packaged helper) the child-process model still
   works.

## Build order

1. **Service wrapper + registration** — components 1 and 2 (build on Windows,
   validate the service starts and the agent heartbeats).
2. **Command routing in service mode** — the config flag plus the
   `pending_commands_loop` change so the app/session command types go to IPC
   (agent-side, testable).
3. **App detection + command executor** — component 3 plus the app-side poller
   that executes the three app commands via IPC and posts results. Land together,
   otherwise the app loses self-update/toasts.

Each step is independently reviewable; 1 can be tested on a Windows device before
2 and 3 are attempted.

## Windows-device test plan

Run on a real Windows device after each build step:

1. **Boot at lock screen** — reboot, do not log in; after ~1 min the device
   reports online on the Dashboard.
2. **Crash recovery** — `Stop-Process -Name homepot-agent -Force`; the service
   restarts it and the device returns online.
3. **Hung-agent recovery** — freeze the agent (e.g. attach a debugger or SIGSTOP
   equivalent); it is restarted within the hang window.
4. **No double agent** — with the service running, launch the app; confirm only
   one agent process and one heartbeat stream.
5. **`update_app` / `rollback_app`** — issue from the Dashboard; the app runs the
   update and restarts.
6. **`notify_user`** — issue from the Dashboard; a native toast appears (app
   running).
7. **Remote unpair** — unpair from the Dashboard; the service stops,
   credentials are removed, the service registration/config are removed so the
   next boot does not restart a dead agent, and the device reports unpaired.
   If the machine config is missing at boot (for example before the app
   regenerates it), the service exits cleanly and waits for the app instead of
   spawn-looping or falling back to bundled placeholder credentials.
8. **Fallback** — on a source checkout (no service), the child-process model
   still works.

## Risks and rollback

- `notify_user` toasts and self-update become "only when the app is running" for
  a headless/kiosk device — a documented semantic change.
- Identity is machine-wide in `%PROGRAMDATA%` (broader visibility); the config
  and credentials keep `0o600`/ACL lockdown.
- Double-agent is a failure mode if service detection is wrong — the detection
  must be fail-closed (skip child spawn only when the service positively reports
  `Running`).
- Rollback: `uninstall-agent-service` removes the service; the app's
  child-process fallback resumes automatically on the next launch.
