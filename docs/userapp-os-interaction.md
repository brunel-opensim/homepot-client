# User App ↔ Host OS Interaction

## Overview

The User App is a **self-contained application installed on the device or
system it manages** — today a Mac, later a Windows desktop or an Android POS.
The app must be able to:

- receive commands, scripts and instructions pushed from the backend;
- execute them against the host OS it runs on (within the two
  owner-facing permission tiers: **Monitor** and **Manage**);
- report results back so the Dashboard reflects reality.

This document separates the problem into two layers — **delivery** (how a
command travels from the backend to the device) and **local dispatch** (how the
installed app hands a command to the OS) — and records the chosen pattern.

> **Testing:** see the [Testing Runbook](userapp-os-interaction-testing.md)
> for step-by-step instructions on running this end-to-end against a Mac.

## The two layers

### 1. Delivery layer (backend → device)

How a command gets from the server to the installed app. Three mechanisms:

| Mechanism | How it works | Best for |
|---|---|---|
| **HTTP polling** | The app polls `GET /devices/pending` on an interval and executes whatever is queued | Baseline; works on every OS with no external dependency (this is how macOS/Linux work today) |
| **App push** | OS push service delivers a wake-up to the app (FCM / WNS / APNs / MQTT) | Near-instant delivery + battery-friendly on mobile/POS runtimes |
| **MDM** | Device is enrolled in a device-management server; the server sends OS-level commands over the platform's MDM channel | Zero-touch enrollment and OS-level control (restart/shutdown/lock/erase) on managed fleets |

The backend already models the per-OS push channel
(`derive_push_channel` / `derive_capabilities` in
`homepot/app/schemas/os_capabilities.py` — the single source of truth that
`emulators/pos_engine.py` also imports) and ships working providers
(`fcm_linux.py`, `wns_windows.py`, `apns_apple.py`, `mqtt_push.py`,
`simulation.py`).

### 2. Local dispatch layer (on-device)

How the installed app hands a received command to the host OS. IPC is **here**,
not on the delivery path:

- The User App is an Electron shell. It owns a small **local dispatch service**
  and talks to it over IPC — the context-isolated `ipcMain`/preload bridge
  already in `user_app/electron/main.ts`.
- The renderer never talks to the OS directly; every privileged action goes
  through the main process, which performs the OS call and returns the result.

#### Decision: the local dispatch engine is the bundled Python agent

The User App reuses the **bundled Python device agent**
(`homepot.agent.real_device_agent` → `command_poller.process_command`) as a
background child process, rather than reimplementing command execution in
TypeScript. This reuses the real execution for all nine command types
(including the OS settings adapter and `sudo` handling) and the permission
gating, and matches how the app already spawns Python emulators.

- **Spawn**: Electron main runs
  `python -m homepot.agent.real_device_agent` with
  `PYTHONPATH=<repo>/backend/src` and `HOMEPOT_AGENT_CONFIG=<config>`.
- **Config**: Electron writes `~/.homepot/agent/agent-config.json` from the
  stored credentials (`device_id`, `api_key`, `site_id`, `device_type`,
  `os_details`) and resolves `backend_url` from `HOMEPOT_BACKEND_URL` →
  stored `backend_url` → `http://localhost:8000/api/v1`.
- **Credentials handoff**: the agent's `create_credential_storage()` reads the
  same `~/.homepot/credentials` file Electron writes, so provisioned values
  are consistent either way.
- **Lifecycle**: Electron auto-starts the agent on launch when provisioned
  (`enrollment_method !== 'emulated'`, which keeps using the emulator), stops
  it on quit, and exposes `agent:start` / `agent:status` / `agent:stop` IPC.
- The agent then runs registration, heartbeat, telemetry, the pending-command
  loop (poll → permission re-check → `process_command` → report), and a
  watchdog — exactly the on-device command loop the User App needs.

## Platform channel matrix

| Target OS | App push | MDM option | Baseline |
|---|---|---|---|
| macOS | APNs (Developer ID app, bundle ID + push entitlement/cert) | Apple MDM over APNs — OS-level commands + zero-touch (Automated Device Enrollment) | HTTP polling |
| Windows | WNS (requires package identity / AUMID) | Windows MDM / OMA-DM (Pro/Enterprise) | HTTP polling |
| Android POS | FCM (first-class; already modeled) | Android Enterprise device-owner / DPC — privileged device admin | HTTP polling |
| Linux | — | — | HTTP polling |

## Command & script delivery: push as wake-up, pull as payload

**Rule: a push carries only a minimal reference; the authoritative command is
always pulled.** Do not embed scripts or instructions inside a push payload.

Rationale:

- Push payloads are size-limited (FCM / APNs ≈ 4 KB; WNS ≈ 5 KB). Scripts and
  firmware URLs routinely exceed this.
- Commands and scripts are sensitive; keeping them out of push channels means
  they are never logged by third-party push providers.
- The backend already stores every command in `DeviceCommand` and the agent
  pulls it via `GET /devices/pending`; `PushWakeupListener` already exists to
  wake the agent so it polls immediately.

### Sequence

```
1. Operator queues a command in the Dashboard / API
   -> backend stores a DeviceCommand (command_id, type, payload) with status=queued
2. Backend sends a minimal push wake-up to the device token
   data: { "device_id": ..., "command_id": ..., "collapse_key": <command type> }
   (falls back to plain polling when the device has no push channel)
3. The installed app receives the wake-up and pulls the pending command
   GET /devices/pending          (device-credential authenticated)
4. The local dispatch service re-checks device_permissions
   - Monitor tier -> command_execution / process_monitoring / network_monitoring
   - Manage tier  -> root_access on desktop (commands/scripts,
                     scan_filesystem, update_config, restart, shutdown)
                     via the scoped homepot-ctl helper / sudo; on Android
                     manage_access (app update/rollback, configuration,
                     screen-lock/app policy, app launch/suspend, agent
                     restart, app-sandbox shell / Direct Connect,
                     device-owner reboot)
                     without root
5. The dispatch service executes against the host OS
   - renderer -> IPC -> main process -> OS call
6. The app reports the terminal result
   PUT /devices/{command_id}/status  { status, executed_at, result }
```

Because the authoritative state is the queued command, this works even when a
push never arrives: polling picks up the command on the next interval, and
`ttl_seconds` / `collapse_key` govern expiry and de-duplication.

## Worked example: "increase brightness" on a Mac

Assumes the owner has granted **full manage access** (`root_access`) and the
Dashboard is synced. The command is an `update_config` with a `brightness`
key, traced end-to-end against what is built today:

| Step | What happens | Status |
|---|---|---|
| 1. Dashboard compose | `PushReview.jsx` → **Apply Configuration** (`update_config`), sets `brightness`; required group = **Manage device**, granted → **Queue Command** | Yes built |
| 2. Backend queue + gate | `DeviceCommandsEndpoint` computes `required_permissions_for_command` → `["root_access"]`, checks the owner grant, creates `DeviceCommand` (`queued`) + audit | Yes built |
| 3. Delivery | The **emulator** polls `GET /devices/pending` (15s). The **User App itself has no pending-command loop** and no real APNs token/wake-up yet | ~ polling only |
| 4. On-device permission re-check | `command_poller._check_permission` re-verifies `root_access` — exists in the Python agent, not in the Electron app | ~ agent only |
| 5. Execute brightness on macOS | `process_command("update_config")` runs the OS settings adapter (`_config_appliers`): macOS brightness helper with 0..1 level, or `osascript` for volume; Linux uses `brightnessctl`/`amixer`; Windows uses Core Audio/Monitor Configuration API; Android uses `AudioManager`/`DevicePolicyManager`. Invalid/unsupported keys are reported per key. | Yes built |
| 6. Report result | `PUT /devices/{id}/status` with `{status, executed_at, result}` — done by the agent/emulator, not the User App | ~ agent only |
| 7. Dashboard reflects result | Command History / Push History renders the terminal status | Yes built |

### Remaining gaps for this example

1. **Real push delivery** (optional Phase 1) — APNs token registration +
   wake-up listener in Electron; otherwise rely on polling. The User App does
   run the bundled Python agent (poll pending → permission re-check →
   `process_command` → report).
2. **Linux real-device validation** — the Linux command appliers and emulator
   behavior are aligned with the real Linux agent and covered by emulator
   tests; physical Linux hardware validation is deferred until Linux hardware
   is available.

## Execution maturity

The backend agent's `process_command` (`command_poller.py`) is not yet complete
for every command type. Status as of writing:

| Command type | Tier | Execution status |
|---|---|---|
| `run_command` | Manage | Yes real (free-form, via scoped `homepot-ctl run exec` on POSIX / direct on Windows) |
| `run_script` | Manage | Yes real (free-form, via scoped `homepot-ctl run exec` on POSIX / PowerShell on Windows) |
| `run_command_unprivileged` | Manage | Yes real (free-form, Manage-gated on desktop and Android; Android runs `/system/bin/sh` in the app sandbox) |
| `ping` / `status_request` | — | Yes real |
| `update_config` | Manage | Yes real — volume/brightness OS actions (Linux `brightnessctl`/`amixer`, macOS `brightness` helper/`osascript`, Windows Core Audio/Monitor Configuration API, Android `AudioManager`/`DevicePolicyManager`); unsupported keys reported per key; firmware URLs verified; failures mark the command failed |
| `restart` / `shutdown` | Manage | Yes real — desktop via scoped `homepot-ctl run restart/shutdown`; Android reboot via `DevicePolicyManager.reboot` (device owner); Android shutdown fails closed |
| `health_check` | Monitor | Yes real |
| `list_processes` | Monitor | Yes real |
| `list_connections` | Monitor | Yes real (incl. `lsof` fallback for macOS socket reads) |
| `scan_filesystem` | Manage | Yes real (gated on `root_access`) |
| `install_program` | Manage | Yes real — install via winget (Windows) |
| `uninstall_program` | Manage | Yes real — uninstall via winget (Windows) |
| `update_program` | Manage | Yes real — update via winget (Windows) |
| `upgrade_all_programs` | Manage | Yes real — upgrade all via winget (Windows) |
| `list_installed_programs` | Monitor | Yes real — Windows registry entries; Android launcher apps via `PackageManager` (`scope: "launcher_apps"`); Linux/macOS fail closed |
| `start_program` | Manage | Yes real — launch a process (Windows/macOS/Linux); Android launches a package/label through `PackageManager` with device owner |
| `stop_program` | Manage | Yes real — stop a process by name or PID (Windows/macOS/Linux); Android suspends a package through DevicePolicyManager and refuses to stop HOMEPOT Agent itself |
| `set_screen_lock_policy` | Manage | Yes real — Windows registry/powercfg; Android `DevicePolicyManager.setMaximumTimeToLock` / `setRequiredPasswordComplexity`; Linux/macOS fail closed |
| `set_wifi_policy` | Manage | Yes real — Windows `netsh`; Android/Linux/macOS fail closed |
| `update_app` / `rollback_app` | Manage | Yes real — desktop supervisor via reserved markers; native Android APK updater (`sent` with `deferred: true`, then terminal `ApkInstallReceiver` status) |

The emulator (`pos_engine.py`) uses the same canonical `command_support` matrix
and simulates the same result shapes as the real agent
(`command_poller.process_command`), including OS-specific Linux outputs,
`command_executed`, structured list fields, shell statement/exit semantics, and
the 64 KiB output cap. Free-form `run_command`/`run_script` and power ops are
elevated through the scoped `homepot-ctl` helper on desktop; Android uses
non-root native APIs and the app-sandbox `/system/bin/sh` for unprivileged Direct
Connect. Linux emulator parity is covered by automated tests; Linux hardware
validation remains pending until hardware is available.

## Linux User App alignment

The Linux desktop User App uses the shared Electron shell and React UI (the
same setup wizard, Home, Permissions, Logs, and Device Info pages as the other
desktop targets) with Linux-specific runtime behavior:

- **Device identity and permissions.** Setup auto-detects `Linux <kernel>`;
  the backend capability map grants `root_access` plus Monitor permissions and
  no `manage_access`. Linux roles come from the shared device catalog.
- **Runtime paths.** Credentials stay at `~/.homepot/credentials` (mode 0600),
  the agent config at `~/.homepot/agent/agent-config.json`, and the clean
  shutdown marker at `~/Homepot/clean-shutdown.marker`. Packaged builds put
  Electron-captured agent/emulator logs under `~/Homepot/logs/` (writable on
  AppImage mounts and `/opt` installs) and `app-events.json` under `~/Homepot/`,
  matching the Python agent's `~/Homepot/logs/agent.log` and
  `~/Homepot/submissions.jsonl`, so `collect_support_bundle` includes them.
  Dev/source runs keep the repo `logs/` directory.
- **Start at login.** Packaged builds write an XDG autostart entry at
  `~/.config/autostart/homepot-agent.desktop` (honoring `XDG_CONFIG_HOME`).
  It launches the persistent AppImage path when running from an AppImage, or
  the installed executable otherwise, with `--hidden` so the window starts in
  the tray. The entry is refreshed on startup after an AppImage self-update
  changes the filename. Packaged installs enable it by default unless the
  operator explicitly turns off Start at login in Settings, or the desktop
  environment marks the entry disabled (`Hidden=true` or
  `X-GNOME-Autostart-enabled=false`); the startup default preserves that
  desktop-level opt-out while refreshing the `Exec` target after AppImage
  updates. Source/dev runs are exempt.
- **Manage elevation.** Granting Manage (`root_access`) grants the backend flag
  first, then runs the bundled `homepot-ctl-install.sh` through `pkexec` to
  install `/usr/local/homepot/homepot-ctl`, the scoped sudoers drop-in
  `/etc/sudoers.d/homepot`, and (via the helper) the root-owned allowlist
  `/etc/homepot/allowlist.json`; a failed install rolls the backend grant back.
  The User App remembers that one-time approval locally, so later Manage grants
  verify the installed layer and reuse it without prompting again. Verification
  uses the helper's `sudo -n homepot-ctl status` response so it works on
  distributions where `/etc/sudoers.d` is not readable by the desktop user.
  Revoking Manage updates backend consent only: the helper, NOPASSWD drop-in,
  allowlist, and boot-time service stay installed so the device remains
  connected, and the backend permission gate refuses Manage commands until
  access is granted again.
- **Updates.** AppImage updates are silent in-place replacements handled by
  `electron-updater`'s AppImage updater. `.deb` and `.rpm` builds use the
  detected package manager through `pkexec`/`sudo` and may require an admin
  authentication prompt, so unattended `update_app` is best validated on the
  AppImage package. See `docs/update-user-app-command.md`.
- **Validation status.** Linux User App behavior is covered by unit tests
  (runtime paths, XDG autostart, elevation state parsing, consent ordering)
  and the emulator parity suite; physical Linux hardware validation remains
  deferred until Linux hardware is available.

## MDM decision

Treat MDM as a **Phase 2 complement**, not a Phase 1 requirement:

- The full command set (diagnostics, monitoring, command/script execution,
  config/firmware, reboot, shutdown, program management, process control) is
  all deliverable through app push + polling and gated by the Monitor/Manage
  tiers we already built.
- MDM's unique value is **zero-touch enrollment** (provision the app without a
  human) and **OS-level control beyond sudo** (e.g. locked kiosk reboot,
  remote lock/wipe, managed settings on a device with no user session).
- MDM adds real infrastructure: certificates/keys, an MDM server or provider,
  enrollment profiles, and per-OS protocol support.

Recommended path: ship self-contained with app push (APNs/WNS/FCM) + polling
first; add MDM when the fleet needs managed enrollment or kiosk-locked control.

## Implementation checklist

Backend:

- [x] Permission tiers + command→permission mapping (Monitor / Manage).
- [x] Complete `process_command` execution for the full command set, with
      free-form `run_command`/`run_script` and `restart`/`shutdown` elevated
      through the scoped `homepot-ctl` helper on POSIX (and handled natively on
      Windows), plus program management and process control.
- [x] Real `device_token` registration (store per-device token + channel on
      registration / status report).
- [x] Wake-up sending: after queueing a `DeviceCommand`, the backend sends a
      minimal silent wake-up (`push_notifications/wakeup.py`) via the resolved
      provider for the device's channel; no-op for polling-only devices.
- [ ] APNs / WNS credentials (certificate/key, bundle/AUMID) and FCM service
      account wiring.

User App (Electron main):

- [x] **On-device command loop**: resolved by bundling the Python device agent
      (spawn via `HOMEPOT_AGENT_CONFIG` + `PYTHONPATH`; it polls `GET /devices/pending`,
      re-checks `device_permissions`, executes, reports `PUT /devices/{id}/status`).
- [x] **Local dispatch service**: Electron main spawns the agent, auto-starts it
      when provisioned, stops it on quit; `agent:start` / `agent:status` /
      `agent:stop` IPC handlers.
- [ ] Wake-up listener per platform (FCM/WNS/APNs) that triggers a
      `GET /devices/pending` pull; polling interval as fallback.
- [x] Map the nine command types to OS calls per tier (Monitor read-only;
      Manage via the scoped `homepot-ctl` helper). — done in
      `command_poller.process_command`, reused by the bundled agent.
- [x] **Packaging**: the Electron app bundles frozen `homepot-agent` /
      `homepot-emulator` binaries (PyInstaller -> `resources/bin` via
      `extraResources`), so the real device works from an installed app, not just
      a dev checkout. macOS binaries are ad-hoc signed by default (optional
      Developer ID signing/notarization secrets are wired but not configured) and
      arm64-only for now (runner arch). (Gates in the
      [Testing Runbook](userapp-os-interaction-testing.md).)

Docs:

- [x] This page linked from the User App nav.
- [ ] Record the final decision once Phase 2 (MDM) is scoped.

## Open questions

- Should the local dispatch service be embedded Node (TS) or the bundled
  Python agent? → **Resolved: bundled Python agent** (reuses `process_command`
  execution, permission gating, and the emulator-spawn pattern).
- Does Windows POS need a packaged identity for WNS, or will it poll?
- Which MDM provider (if any) targets macOS and Windows fleets first?