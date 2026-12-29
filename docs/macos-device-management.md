# macOS Device Management

## Overview

HOMEPOT manages macOS devices through a **polling-based architecture**. Unlike iOS/Android/Windows devices that receive push notifications to wake up, macOS devices rely entirely on HTTP polling for command delivery. This is a deliberate design choice — macOS does not receive a push channel.

**Key architectural principle:** Push notifications are an optional optimization for platforms that support them. macOS does not need push because it polls reliably at 60-second intervals.

---

## Architecture

### Why No Push Channel?

The `derive_push_channel()` function in `backend/src/homepot/app/schemas/os_capabilities.py` explicitly returns `None` for macOS:

| Platform | Push Channel | Protocol |
|----------|-------------|----------|
| Android | `fcm` | Firebase Cloud Messaging |
| Windows | `wns` | Windows Notification Service |
| iOS | `apns` | Apple Push Notification service |
| **macOS** | **`None`** | **HTTP Polling** |
| Linux | `None` | HTTP Polling |
| IoT/MQTT | `mqtt` | MQTT Protocol |

### Command Flow Diagram

```
┌──────────────────────────────┐                              ┌─────────────────────────┐
│         BACKEND              │                              │    macOS DEVICE         │
│                              │         HTTP Polling         │                         │
│  POST /devices/{id}/commands │ ◄─────────────────────────── │  Agent Runtime          │
│  (queue command)             │                              │  - heartbeat_loop()     │
│         │                    │                              │  - telemetry_loop()     │
│         ▼                    │                              │  - pending_commands_    │
│  DeviceCommand (PENDING)     │ ──── GET /devices/pending ── │    loop()               │
│         │                    │                              │                         │
│         │                    │ ◄──── POST .../ack ──────── │  ACK command            │
│  DeviceCommand (SENT)        │                              │                         │
│         │                    │                              │  Execute command        │
│         │                    │ ◄──── PUT .../status ────── │  Report result          │
│  DeviceCommand (COMPLETED)   │                              │                         │
│                              │                              │  IPC server (localhost) │
│  push_channel: None          │                              │  (real device app)      │
│  push_token: None            │                              │                         │
│                              │                              │  OS Elevation Layer     │
│  No push notification sent   │                              │  (homepot-ctl + sudo)   │
│  for macOS devices           │                              │                         │
└──────────────────────────────┘                              └─────────────────────────┘
```

---

## Key Files

| File | Role |
|------|------|
| `backend/src/homepot/app/schemas/os_capabilities.py` | OS classification, capabilities, push channel derivation |
| `backend/src/homepot/agent/real_device_agent.py` | Real agent runtime — heartbeat, telemetry, command polling loops |
| `backend/src/homepot/agent/utils/command_poller.py` | Command polling, permission gating, macOS-specific appliers |
| `backend/src/homepot/agent/utils/elevation.py` | Scoped sudo via `homepot-ctl` helper |
| `backend/src/homepot/agent/credential_storage.py` | Platform-aware storage — macOS uses Keychain or file |
| `backend/src/homepot/push_notifications/wakeup.py` | Wake-up sender — skips macOS since `push_channel` is None |
| `backend/src/homepot/app/api/API_v1/Endpoints/DeviceCommandsEndpoint.py` | API for queuing/polling/acking/reporting commands |

---

## OS Capabilities

macOS is grouped with Linux and receives the full desktop capability set (`os_capabilities.py:60-89`); `manage_access` stays `False` because it is Android-only:

```python
{
    "root_access": True,
    "manage_access": False,
    "command_execution": True,
    "process_monitoring": True,
    "filesystem_access": True,
    "network_monitoring": True,
}
```

This means macOS devices can execute privileged operations (restart, shutdown, script execution) through the scoped elevation layer. Direct Connect shell access is part of Manage on macOS as well: `run_command` / `run_script` use the elevated `homepot-ctl` helper and `run_command_unprivileged` runs `/bin/sh -c` as the device user (in LaunchDaemon service mode it is routed to the User App over IPC rather than the root daemon), all gated on `root_access`.

---

## Command Polling Details

### Agent-Side Loops

The real device agent (`real_device_agent.py`) runs several concurrent loops:

1. **`pending_commands_loop()`** (line 333-476): Polls `GET /api/v1/devices/pending` at `command_poll_interval_seconds` (default 60s)
   - Fetches current device permissions from backend
   - Syncs OS elevation state
   - Checks permission gate before ACK
   - ACKs the command via `POST /api/v1/devices/{device_id}/commands/{command_id}/ack`
   - Routes to IPC (for the real device app to execute) or processes locally

2. **`command_result_loop()`** (line 479-521): Picks up results from IPC and reports them back via `PUT /api/v1/devices/{command_id}/status`

3. **`heartbeat_loop()`** (line 674-721): Sends heartbeats to `POST /api/v1/agent/heartbeat`

4. **`telemetry_loop()`** (line 724-778): Sends telemetry to `POST /api/v1/agent/telemetry`

### Server-Side Wake-Up Attempt

When a command is queued (`DeviceCommandsEndpoint.py:152-155`):

```python
await send_command_wakeup(device)
```

The `send_command_wakeup()` function (`wakeup.py:71-128`) checks `device.push_channel` and `device.push_token`. For macOS: `push_channel` is `None`, so the function returns immediately — no push notification is sent.

---

## macOS-Specific Features

### OS Elevation Layer

macOS uses a scoped sudo mechanism via the `homepot-ctl` helper binary (`elevation.py`):

- **Installation:** Uses `osascript` (macOS) with a one-time admin prompt on the first Manage grant; the User App remembers that approval locally and reuses the installed layer on later grants without prompting again
- **Scope:** Creates a NOPASSWD sudoers drop-in for `restart`, `shutdown`, `exec` operations
- **Security:** Revoking `root_access` withdraws backend consent and the permission gate refuses Manage commands; the installed elevation layer is retained so the device stays connected and re-grant needs no second prompt
- **Usage:** Free-form commands (`run_command`, `run_script`) require `root_access` permission and execute through this helper

### Credential Storage

On macOS (`sys.platform == "darwin"`), the credential storage factory (`credential_storage.py`) tries:

1. **`KeyringCredentialStorage`** — Uses macOS Keychain via the `keyring` library
2. **`MacOSFileStorage`** — Falls back to `~/Library/Application Support/Homepot/credentials` with `0o600` permissions

### macOS-Specific Command Appliers

The command poller (`command_poller.py:589-609`) includes macOS-specific implementations:

| Command | Implementation |
|---------|---------------|
| `brightness` | Uses Homebrew's `brightness` helper (`brew install brightness`) |
| `volume` | Uses `osascript -e 'set volume output volume <value>'` |

Service management commands (`restart_service`, `set_service_state`) build
\"launchctl\" commands targeting `system/<service_name>` (for example
`launchctl kickstart -k 'system/com.apple.syslogd'`) and run them elevated
through the scoped `homepot-ctl` helper; user-domain LaunchAgents are not
covered by the `system/` target. These handlers are unit-tested for command
construction; real-device launchd validation should be included in the next
macOS test pass.

### Telemetry and Live Logs (Windows parity)

The macOS collectors in `command_poller.py` and `security_checks.py` mirror the
Windows status/telemetry fields where macOS exposes them:

| Field | macOS source | Notes |
|-------|--------------|-------|
| Network type | `route -n get default` interface mapped through `networksetup -listallhardwareports` | Reports `wifi`, `ethernet`, or `cellular`; no longer falls back to `net unknown` just because the removed `airport` CLI is missing |
| SSID | `system_profiler SPAirPortDataType -json` (fallback `networksetup -getairportnetwork <iface>`) | Omitted when macOS redacts it as `<redacted>` without Location Services authorization; the Live Logs line shows `net wifi` without an SSID |
| Wi-Fi RSSI and link rate | `system_profiler SPAirPortDataType -json` (`spairport_signal_noise`, `spairport_network_rate`) | Legacy `airport -I` remains a fallback on older macOS releases |
| Wi-Fi band and channel | `spairport_current_network_information.spairport_network_channel` (for example `40 (5GHz, 160MHz)`) | Populates `wifi_band` / `wifi_channel` in telemetry `extra_metrics` |
| CPU speed | `psutil` / `sysctl hw.cpufrequency` on Intel; `powermetrics --samplers cpu_power -n 1 -i 100` on Apple Silicon | `powermetrics` requires root; the packaged LaunchDaemon service runs as root. Unprivileged runs omit the value instead of blocking |
| Battery charge and health | `psutil` charge; `ioreg AppleSmartBattery` for state-of-health and cycle count | On Apple Silicon, top-level `MaxCapacity` is a percentage (`100`), not mAh; health uses `AppleRawMaxCapacity` / `NominalChargeCapacity` / `FullChargeCapacity` against `DesignCapacity` |
| CPU / system temperature | Optional `osx-cpu-temp` utility | No usable non-interactive sensor CLI on Apple Silicon; omitted from Live Logs rather than reported as zero |

The same collectors feed `build_status_report()` / `_report_status_to_live_logs()`
and the telemetry loop. Unit coverage lives in
`backend/tests/test_agent_command_polling.py` (`TestMacOSCollectors`) and
`backend/tests/test_security_checks.py`, using both pure parsers and live
`system_profiler` / `ioreg` / `powermetrics` output samples.

### Security Posture (Posture tab)

`security_loop` collects the posture dictionary in
`backend/src/homepot/agent/utils/security_checks.py` every 15 minutes (slow
fields every fourth cycle) and posts a snapshot to
`POST /api/v1/agent/posture`. The Posture tab renders the pipe-separated
summary sentence; the promoted scalar fields are stored on
`device_posture_events` and returned by
`GET /api/v1/devices/device/{device_id}/posture-events`.

| Field | macOS source / behavior | Limitations and revisit notes |
|-------|-------------------------|-------------------------------|
| `av_status` | `yes` (XProtect ships with macOS and cannot be disabled like a standalone AV) | — |
| `av_real_time_protection` | `yes` when the `xprotectd` daemon is running (`pgrep -x xprotectd`); otherwise `unknown` | Apple does not expose a real-time toggle. `unknown` (rather than `no`) avoids false warnings if the daemon name changes; revisit if Apple exposes a supported API |
| `av_definitions_age_days` | Days since the newest XProtect package receipt install-time (`pkgutil --pkgs` / `--pkg-info`), falling back to the newest XProtect resource file mtime | Depends on Apple's XProtect package names/receipts; falls back to file mtimes, then `None` if neither is readable |
| `active_threat_count` | `None` (unknown) | No supported non-interactive API exposing XProtect detections. Revisit with a reviewed unified-log/XProtect Remediator source if a real count is required; do not report a guessed zero |
| `firewall_status` | `socketfilterfw --getglobalstate` | — |
| `disk_encryption_status` | `fdesetup status` | — |
| `secure_boot_status` | `system_profiler SPiBridgeDataType` / `SPHardwareDataType` | — |
| `pending_reboot` | `softwareupdate --list` (`restart` marker) | — |
| `pending_update_count` | `softwareupdate --list` | — |
| `os_security_update_age_days` | `system_profiler SPInstallHistoryDataType` newest macOS/security entry | App installs are ignored; uses OS/security entries as an update-age proxy |
| `app_service_status` / `app_service_name` | `pgrep -x <monitored_service_name>` when configured | No `monitored_service_name` in the default `agent-config.json`, so unconfigured devices stay `unknown` (same on Windows). On macOS the value must be the process name (for example `homepot-agent`), not the LaunchDaemon label (`com.homepot.agent.service`). Revisit launchctl-label support or a default service name if this signal is needed |
| `clock_skew_seconds` | Compares local clock to the backend `Date` header over HTTP(S) | Uses the certifi CA bundle as a fallback on macOS Python installs without a system CA bundle; `None` when the backend is unreachable |
| `network_quality_status`, `network_interface_errors`, `packet_loss_percent` | psutil interface errors + short ping to the backend host | — |
| `wifi_band`, `wifi_channel` | `system_profiler SPAirPortDataType -json` current network channel string | Fixed in the same release as the Live Logs Wi-Fi collectors; values populate in telemetry and posture context |
| `smart_disk_status` | `diskutil info /` SMART status | `unknown` if diskutil does not report SMART |
| `thermal_throttling` | `pmset -g therm` CPU speed limit; on Apple Silicon the root LaunchDaemon falls back to `powermetrics --samplers thermal` pressure (`Nominal` = `no`, higher levels = `yes`) | `pmset` reports no CPU power status on Apple Silicon; `powermetrics` needs root, so unprivileged runs stay `unknown` |
| `agent_file_integrity_digest` / `scope` / `file_count` | Agent hashes its own executable (frozen build) or source files (dev), backend derives `match`/`mismatch` | Verdict is server-side; first observation is trust-on-first-use |
| `level` / `summary` | Derived by `_security_status_level` / `_format_security_status` | The Posture tab currently shows the summary sentence, not a separate chip grid for each field |

### Remote Access (Direct Connect)

The Dashboard's Direct Connect widget opens a remote terminal to the device.
Direct Connect requires the Manage grant (`root_access`). Monitor-only devices
have no shell access. Each entry is queued as `run_command`/`run_script`
(elevated) or `run_command_unprivileged` (unprivileged desktop shell):

- `run_command` runs through the scoped `homepot-ctl run exec` helper
  (elevated).
- `run_command_unprivileged` runs via `/bin/sh -c` as the device user and is
  also Manage-gated. In LaunchDaemon service mode the root agent routes it to
  the User App over IPC so it does not inherit root; if the app is unavailable
  the agent fails closed instead of running the shell as root.

See `docs/agent-permissions-trust-model.md` (Remote Access section) and
`docs/pos-management.md` (Direct Connect) for tiers, limits and security.

### Code Signing and Auto-Update

macOS release artifacts are **not Developer ID signed or notarized** because
no Apple Developer ID Application identity is configured in CI. Packaging now
ad-hoc signs the complete app bundle when those credentials are absent,
re-signs the main bundle with a stable designated requirement
(`designated => identifier "com.homepot.agent"`), and verifies it with
`codesign --verify --deep --strict`, so downloaded DMG/ZIP builds no longer
fail Gatekeeper as "damaged" and future ad-hoc builds can update each other.
Without notarization the first launch can still require System Settings >
Privacy & Security > Open Anyway; older builds that already show "damaged"
need `xattr -dr com.apple.quarantine "/Applications/HOMEPOT Agent.app"` once.

Older ad-hoc releases (including `v0.3.68` through `v0.3.70`) used the default
CDHash-based designated requirement, which changes every build; Squirrel.Mac
therefore rejects in-app updates from them with a code-signature validation
error. Install one newer build manually from the Downloads page; builds
produced after the stable-requirement fix (applied during electron-builder
signing, before zip/DMG creation) auto-update normally.

The packaging workflow accepts optional `MAC_CSC_LINK`,
`MAC_CSC_KEY_PASSWORD`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, and
`APPLE_TEAM_ID` repository secrets for Developer ID signing and automatic
notarization. Until those are configured and verified, ad-hoc builds rely on
the bundle-identifier requirement (update integrity still comes from the
HTTPS feed and SHA-512 digests); Developer ID remains recommended for stronger
signing identity and notarization.

### Device Recovery and Resilience

Packaged builds of the User App install a per-user **macOS LaunchAgent**
(`~/Library/LaunchAgents/com.homepot.agent.plist`) with `RunAtLoad=true` and
`KeepAlive` (`SuccessfulExit=false`):

- Enabled by default for packaged installs unless the operator turns it off in
  Settings (explicit opt-out is persisted)
- Starts hidden in the tray (`--hidden`)
- Relaunches after abnormal exits/crashes with a 10-second throttle; a normal
  Quit (exit 0) is not restarted
- Source/dev checkouts are exempt (only when `app.isPackaged` is true)
- The plist is refreshed on startup if the executable path changes
- On upgrade from an older release, an existing Electron login item is
  migrated automatically to the LaunchAgent and the legacy login item is
  removed, so KeepAlive applies and the Start at login toggle reflects the real
  state
- Operator control via Device Info → Launch Settings → Start at login; the
  toggle reflects the real plist state
- When enabled from an already-running manual launch, the plist is installed
  immediately and launchd starts supervising at the next login rather than
  spawning a duplicate instance
- Disabling from a launchd-managed session removes the plist without killing
  the running app; the change takes effect at the next login
- Packaged app events live under `~/Homepot/app-events.json` alongside the
  agent data and are included in `collect_support_bundle`; dev runs keep
  Electron's userData directory

Additional resilience for the User App and agent on macOS:

- **Agent supervision:** the Electron supervisor restarts the bundled agent on
  unexpected exit with a crash-loop limit and 10-minute cooldown retry, and
  force-restarts a hung agent after 60 s without its liveness marker.
- **Sleep / wake and network change:** Electron listens to `powerMonitor`
  `suspend`, `resume`, and `unlock-screen`, pauses the hang watchdog during
  sleep, then sends `SIGUSR1` to the child agent on resume. A
  network-interface watcher also sends `SIGUSR1` on Wi-Fi/Ethernet/VPN/DHCP
  changes. The agent handles `SIGUSR1` by resetting its HTTP keep-alive pool
  and waking heartbeat, command-poll, and retry-flush loops immediately. In
  addition, the agent watchdog detects a wall-clock jump after a host
  sleep/hibernate and triggers the same connection reset and loop wake even
  when no Electron power monitor is running (for example, the pre-login
  LaunchDaemon or a standalone agent).
- **Graceful shutdown:** intentional stop writes the clean-shutdown marker and
  gives the agent the 35 s shutdown grace window so the final OFFLINE
  heartbeat can land.

### Pre-login LaunchDaemon (Manage-gated)

With the owner's **Manage device** grant (`root_access`) and the managed
elevation helper installed, packaged macOS builds also install a root
LaunchDaemon at `/Library/LaunchDaemons/com.homepot.agent.service.plist`
through `sudo -n homepot-ctl install-agent-service <staged-plist>`:

- The LaunchDaemon runs the bundled frozen `homepot-agent` binary with
  `--service-supervisor` at boot, before any user logs in, and loads the
  service-mode config (`ipc_enabled: true`, `command_consumer: app`, stable IPC
  token) written by the app to `~/.homepot/agent/agent-config.json`.
- The POSIX supervisor mirrors the Windows service host: it tracks the agent's
  `__HOMEPOT_AGENT_ALIVE__` heartbeat (60 s timeout), exits non-zero on crashes,
  `restart_agent` (42), or hangs so launchd `KeepAlive`
  (`SuccessfulExit=false`) relaunches it; a clean exit (0) and remote unpair
  (43) stop cleanly. On remote unpair it removes the known local identity files
  and the installed LaunchDaemon plist so the device does not keep retrying
  revoked credentials or crash-loop at the next boot before login. If the
  agent config is missing or not yet readable (for example before the app
  regenerates it after login), the supervisor exits cleanly and waits for the
  app to start it again instead of launch-looping.
- The LaunchDaemon is installed as soon as Manage is granted (and re-checked at
  app launch), then removed first on unpair or explicit teardown (before the
  elevation helper is uninstalled). Revoking Manage updates backend consent
  only: the LaunchDaemon, elevation helper, and sudoers drop-in stay installed
  so the device remains enrolled and connected, and a later grant reuses the
  remembered approval without another admin prompt. The `homepot-ctl
  deprovision` helper remains available for explicit cleanup and still removes
  the LaunchDaemon plist and boots out the system job on Darwin. If the service
  stops unexpectedly while device credentials are still present, the app
  resumes the unprivileged child agent in Monitor-only mode instead of wiping
  the enrolment. Install failures are logged and the app keeps the child-process
  agent model.
- The LaunchDaemon and the per-user LaunchAgent have distinct roles: the
  LaunchDaemon owns the agent process pre-login, while the LaunchAgent starts
  the Electron tray UI hidden at login. When the app starts it checks
  `launchctl print system/com.homepot.agent.service`; if the job is loaded it
  skips spawning its own child agent, writes the service-mode config, and
  drains the local IPC command queue for app-executed commands (`update_app`,
  `rollback_app`, `notify_user`, `lock_screen`, `start_program`,
  `stop_program`, `run_command_unprivileged`). Every other command is executed
  locally by the root agent after the existing backend permission gate.
- On resume from sleep or a network change, the app wakes the root agent with
  `sudo -n homepot-ctl wake-agent-service` (the helper resolves the launchd PID
  and sends `SIGUSR1`). The POSIX supervisor receives that signal and forwards
  it to the real agent child, exercising the same keep-alive reset and loop
  wake as child mode.
- Launchd output for the service is written to
  `/Library/Logs/Homepot/agent-service.log`, and `collect_support_bundle`
  includes that log alongside the Homepot data directory.

**Pros and cons of the root LaunchDaemon**

- Pros: the device heartbeats and polls commands at the boot/login screen
  before any user session exists; crash/hang recovery is launchd-driven and
  independent of the UI; Manage revocation does not disconnect the device.
- Cons: the agent process runs as root rather than as the logged-in user. The
  owner's Monitor/Manage toggles and backend `device_permissions` still gate
  every command, and installation requires the existing one-time managed
  elevation prompt, but a device-local admin sees a privileged daemon they did
  not install by hand. Unpairing or explicit teardown removes it; revoking
  Manage withdraws backend consent while retaining it for seamless re-grant.
- Limitation: macOS cannot start any file-backed daemon until the boot volume
  is available (and, with FileVault, until a user unlocks the disk at preboot),
  so the LaunchDaemon is not a pre-unlock firmware agent.

---

## Security Considerations

### Device Authentication

- Each device gets a unique `device_id` and `api_key` (generated via `secrets.token_urlsafe(32)`)
- API key is hashed (`hash_password()`) and stored in `devices.api_key_hash`
- Agent sends credentials via headers: `X-Device-ID` and `X-API-Key`
- Enrolment uses a one-time `claim_token` with intent-based flow

### Command Security

- **Permission gate:** Every command type maps to required device permissions
- **Lifecycle check:** Only devices in `ACTIVE` state accept commands
- **Access control:** Operator-level site access required to queue commands
- **Audit logging:** All command lifecycle transitions are audit-logged
- **Privileged commands:** `run_command` and `run_script` require `root_access` permission

### Credential Security

- macOS uses Keychain (via `keyring` library) or file with strict `0o600` permissions
- Per-run IPC bearer token (random `secrets.token_urlsafe(32)`) for localhost IPC endpoints

---

## Comparison with Push-Based Platforms

| Aspect | macOS (Polling) | iOS/Android/Windows (Push) |
|--------|----------------|---------------------------|
| **Command delivery** | Device polls every 60s | Push notification triggers immediate poll |
| **Latency** | Up to 60 seconds | Near-instant (< 5 seconds) |
| **Network dependency** | Requires outbound HTTP | Requires push service connectivity |
| **Battery impact** | Moderate (periodic polling) | Low (push is event-driven) |
| **Implementation complexity** | Simple polling loop | Platform-specific push SDK integration |
| **Offline behavior** | Commands queue until next poll | Commands queue until push delivery |

---

## Testing

### macOS POS Emulator

A macOS POS emulator is available for testing (`emulators/macos_pos_emulator.py`):

```bash
./scripts/start-emulator.sh --site-id site-it-demo1 --bootstrap-key <key> --device-name demo-mac-pos-1
```

The emulator:
- Uses `os_details: "macOS 14"` and `device_type: "pos_terminal"`
- Gets full *nix permission capability map
- Runs as a thin wrapper around the shared `pos_engine.py`

### Manual Testing

To test command execution on a real macOS device:

1. Register the device via the Dashboard or API
2. Queue a command: `POST /api/v1/devices/{device_id}/commands`
3. Wait for the next polling interval (up to 60 seconds)
4. Verify the command is ACKed and executed
5. Check the result is reported back

---

## OS version detection

The User App's **Auto-detect** reads the macOS marketing version from
`/usr/bin/sw_vers -productVersion` when the Electron bridge is available, so
new releases such as macOS 27.3.1 report their real product version instead of
a Darwin-derived guess. When that probe is unavailable, the Darwin kernel
version from `os.release()` is mapped as a fallback:

| Darwin version | macOS version |
|---------------|---------------|
| 24.x | macOS 15 (Sequoia) |
| 23.x | macOS 14 (Sonoma) |
| 22.x | macOS 13 (Ventura) |
| 21.x | macOS 12 (Monterey) |
| 20.x | macOS 11 (Big Sur) |
| 19.x | macOS 10.15 (Catalina) |
| 18.x | macOS 10.14 (Mojave) |
| 17.x | macOS 10.13 (High Sierra) |
| 16.x | macOS 10.12 (Sierra) |
| 15.x | macOS 10.11 (El Capitan) |
| 14.x | macOS 10.10 (Yosemite) |
| 13.x | macOS 10.9 (Mavericks) |
| 12.x | macOS 10.8 (Mountain Lion) |
| 11.x | macOS 10.7 (Lion) |
| 10.x | macOS 10.6 (Snow Leopard) |

When auto-detection is unavailable, the fallback returns "macOS" (capitalized).
The backend's `os_family()` classifies all macOS variants as "macos" for
capability derivation.

Device DNA registration (`POST /api/v1/agent/device-dna`) also populates the
Dashboard **DEVICE INFO** panel with the hostname, local IP, WAN IP, MAC
address, hardware summary, agent version (shown as `REAL vX.Y.Z` under
**Source**), and firmware/OS build. Firmware strings are capped to the
`VARCHAR(50)` column size on both the agent and the backend, so a long Darwin
kernel version string cannot block registration.

## Summary

macOS device management in HOMEPOT is polling-based by design:

- **No push channel** — macOS relies entirely on HTTP polling (60s interval)
- **Full desktop capability set** — `root_access` and manager/monitor permissions enabled; `manage_access` is Android-only
- **Platform-native tooling** — `osascript` for volume, `brightness` helper for screen brightness
- **Secure elevation** — Scoped sudo via `homepot-ctl` helper
- **No third-party push SDK** — The entire push system is custom; macOS simply doesn't use it

This architecture trades some latency (up to 60s) for simplicity and reliability — macOS devices don't need push infrastructure to receive commands.
