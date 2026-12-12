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

- Linux (already systemd) and macOS (future LaunchDaemon) — this doc is
  Windows-first.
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
  `127.0.0.1:8765`, today used for command routing + status, **not** for app
  orchestration.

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

### 2. Service registration via elevation

Add two ops to `user_app/electron/privileged/homepot-ctl.ps1`
(`execute-request` dispatch), **not** allowlist-gated, since they only install/
remove the service and take no free-form input:

- `install-agent-service` — record the frozen binary path + config path, register
  the service (`win32serviceutil` or `sc.exe create`), set `start= auto`, set
  `sc failure` recovery, start it.
- `uninstall-agent-service` — stop and remove the service.

The app triggers these through the existing elevation path during enrolment with
"Manage device", and on uninstall/unpair.

### 3. App detection + skip-child-spawn

In `main.ts`:

- `isAgentServiceRunning(): boolean` — `Get-Service HomepotAgent` status
  `Running` (Windows only).
- `startDeviceAgentIfProvisioned()` — if the service is running, **skip**
  `startAgentProcess()` and instead connect the renderer to the agent over IPC.
- If the service is absent, fall back to the current child-process model (where
  the #1213 supervisor and hang-watcher keep applying).

This flip **must** land together with component 4, otherwise the app loses
self-update/toasts/unpair.

### 4. Orchestration over IPC

The four stdout markers only work while Electron supervises the child. Under a
service they move to the local IPC socket.

Add a small **app-action queue** to the agent:

- The agent enqueues an app action when it handles `update_app`,
  `rollback_app`, `notify_user`, or detects an unpair (403).
- New IPC endpoints on the existing server:
  - `GET /ipc/app-actions` — the app polls and drains pending actions
    (`update_app`, `rollback_app`, `notify_user`, `unpaired`).
  - `POST /ipc/app-actions/{id}/ack` — mark handled.
- `restart_agent` stays an exit-code signal: the agent exits non-zero (42), SCM
  restarts it (restart-on-failure). No IPC needed.
- `unpair` stays an exit-code signal: the agent exits cleanly (0), SCM does not
  restart it; the service cleans `%PROGRAMDATA%` credentials, and the app (if
  running) clears its UI state when it polls the app-action queue or on next
  launch.

| Today (child stdout marker) | Under a service (IPC) |
|---|---|
| `UPDATE_APP_MARKER` / `ROLLBACK_APP_MARKER` → app runs one-shot update | agent enqueues `update_app`/`rollback_app`; app drains and runs the update if running, otherwise the update waits for the next app launch |
| `NOTIFY_USER_MARKER` → app shows a toast | agent enqueues `notify_user`; app shows the toast if running |
| `UNPAIRED_MARKER` → app cleans up | service cleans ProgramData credentials and stops; app (if running) clears UI state |
| `restart_agent` (exit 42) → app respawns | agent exits 42 → SCM restarts |
| `unpair` (exit 43) → app cleans up, no restart | agent exits 0 → SCM does not restart |

The app-action queue uses the same token auth as the existing IPC (`X-Agent-Token`),
so only the paired app can drain it.

## Build order

1. **Service wrapper + registration** — component 1 and 2 (build on Windows,
   validate the service starts and the agent heartbeats).
2. **App-action IPC** — component 4 agent-side (queue + endpoints + tests).
3. **App detection + flip** — component 3 + the app-side drainer (land together
   with 2's app-side consumer).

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
7. **Remote unpair** — unpair from the Dashboard; the service stops, credentials
   are removed, and the device reports unpaired.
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
