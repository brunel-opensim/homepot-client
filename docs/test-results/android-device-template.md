# Android Device Testing Template

Standardised testing template for the first Android device and User App test.
Pair this with `docs/android-engineer-quickstart.md`,
`docs/android-review-guide.md`, `docs/android-device-validation.md`, and
`docs/android-resilience-plan.md`.
Capture read-only snapshots with
`tools/android-device-evidence.py` (raw snapshots stay under the git-ignored
`soak-runs/android-evidence/` directory) and summarize reviewed findings in the
filled report. Copy this file to
`docs/test-results/android-<org>-<YYYY-MM-DD>.md` and fill every field.

## Test environment

| Field | Value |
|-------|-------|
| Device ID | `DEVICE-XXXX-XXXX-XXXX` |
| Device Name | |
| Site | |
| OS | Android 13 / Android 14 (record exact build) |
| Device Model | |
| Android App Version | |
| Agent Version | (check Device Details → Source) |
| Delivery Method | Capacitor Android debug-signed APK / partner build / mobile browser / emulator |
| Tester | |
| Date | |
| Dashboard URL | https://homepot.cabera.com |

## Prerequisites

- [ ] Device enrolled and showing as "online" in Dashboard
- [ ] Device Details shows OS beginning with "Android" (not "Linux")
- [ ] Device record has `os_family = android` and `management_mode = agent`
- [ ] Capabilities: `root_access` not supported; `manage_access` and the other four capabilities enabled
- [ ] Dashboard Device Details **Push** row shows `FCM ready`, `FCM token pending`, or `Unavailable - polling fallback` is recorded on a build without Firebase configuration
- [ ] Monitor/Manage permissions reviewed (no Windows elevation or service prompt)
- [ ] APK installed from the Dashboard Downloads page (Android test build), the CI `release-android` artifact, or a partner build
- [ ] If updating a previous build whose signing key differs (including the debug fallback), uninstalled `com.homepot.agent` before reinstalling
- [ ] Backend `CORS_ORIGINS` includes `https://localhost`

---

## 1. Device Registration & Identity

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 1.1 | Device shows as "online" in Dashboard | Green indicator, last_seen recent | | |
| 1.2 | Device Details → Source shows agent/app version | e.g. "0.3.59" | | |
| 1.3 | Device Details → OS shows Android version | Starts with "Android", not "Linux" | | |
| 1.4 | Device record `os_family` | `android` | | |
| 1.5 | Device record `management_mode` | `agent` | | |
| 1.6 | Capabilities shown for the device | `root_access` unsupported/disabled; `manage_access` and the other four enabled | | |
| 1.7 | Dashboard Device Details Push row shows FCM or documented polling fallback | `FCM ready` when a token is registered; `FCM token pending` / `Unavailable - polling fallback` otherwise | | |
| 1.8 | Site Details and Agents page show the device | Version and mode displayed | | |
| 1.9 | User App Home and Settings match desktop UI parity | No in-app Agent Runtime card or Android-only start/stop/battery controls; runtime details are on the Dashboard | | |

## 2. Permissions & Capabilities

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 2.1 | Monitor/Manage toggles shown | Available for supported capabilities; Monitor must be on before Manage can be enabled | | |
| 2.2 | `root_access` state | Not supported / cannot be granted | | |
| 2.3 | Granting Manage does not trigger Windows elevation | Manage PATCHes `manage_access`; no `homepot-ctl` or scheduled task prompt | | |
| 2.4 | `request_permission` command flow | Result reported back to dashboard | | |
| 2.5 | Root-gated command (e.g. `restart`) without root | Denied cleanly with a permission message | | |
| 2.6 | Revoking a permission stops its commands | Command denied after revoke | | |

## 3. Android User App Setup & UI

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 3.1 | App installs and launches on Android | App opens without crash | | |
| 3.2 | SetupWizard detects Android OS | OS field shows Android | | |
| 3.3 | Default device type for Android | POS terminal | | |
| 3.4 | Provisioning with Site ID and Bootstrap Key | Device created and provisioned | | |
| 3.5 | Home dashboard shows status and telemetry | Status ring and gauges populated | | |
| 3.6 | Device Info shows OS and version | Android version and app version | | |
| 3.7 | Credentials persist across app restart | Reopens without re-enrollment (record storage path) | | |
| 3.8 | Layout usable on phone/tablet screen | No clipped or unreachable controls | | |

## 4. Compose Commands (Capability-Aware)

Allowed commands (capabilities `command_execution`, `process_monitoring`,
`filesystem_access`, `network_monitoring`, and Manage-tier `manage_access`
for app update/rollback):

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 4.1 | Push "Health Check" | CPU/mem/disk/network results shown | | |
| 4.2 | Push "List Processes" | Process list returned | | |
| 4.3 | Push "List Connections" | Network connections returned | | |
| 4.4 | Push "Get System Info" | System details returned | | |
| 4.5 | Push "Get Battery Status" | Battery information returned | | |
| 4.6 | Push "List Installed Programs" | Installed apps list returned | | |
| 4.7 | Push "Network Test" | Connectivity result returned | | |
| 4.8 | Direct Connect / Push "Run Command (Unprivileged)" | Manage required; Monitor-only disables Direct Connect; shell runs as app UID via `/system/bin/sh` with `app@<device>$` prompt; fresh process per entry; agent revalidates Manage; timeout/output limits enforced | | |
| 4.9 | Push "Notify User" | Android notification shown | | |
| 4.10 | Push "Lock Screen" | First time: fails with "needs HOMEPOT Agent to be a device admin" and a notification appears; tap it and Activate, resend, and the screen locks | | |
| 4.11 | Push "Collect Support Bundle" | Bundle returned | | |
| 4.12 | Push "Disk Cleanup" | Cleanup result returned | | |

Root-gated commands (expected denied on Android; Reboot System is the exception and uses Manage plus device owner, see 4.13):

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 4.13 | Push "Reboot System" (needs Manage) | Device owner: "reboot scheduled", device reboots after about 5 s and comes back online. Not device owner: fails with "needs HOMEPOT Agent to be the device owner" | | |
| 4.14 | Push "Shut Down System" | Denied cleanly (root_access) | | |
| 4.15 | Push "Run Command" (privileged) | Denied cleanly (root_access) | | |
| 4.16 | Push "Run Script" | Denied cleanly (root_access) | | |
| 4.17 | Push "Apply Configuration" with `manage_access` | Volume applies via AudioManager; brightness applies with device owner or reports explicit access error; unsupported keys are reported per key | | |
| 4.18 | Push "Scan Filesystem" | Denied cleanly (root_access) | | |
| 4.19 | Push "Install/Uninstall/Update/Upgrade Program" | Denied cleanly (root_access) | | |
| 4.20 | Push "Start/Stop Program" with `manage_access` | Device owner starts the app package or suspends it for Stop; non-owner reports an explicit device-owner error | | |
| 4.21 | Push "Update User App" with `manage_access` | Composer queues the command; Android installer confirmation opens; result reported | | |
| 4.22 | Push "Roll Back User App" on debuggable build | Composer queues the command; rollback flow starts (or reports unsupported cleanly) | | |
| 4.23 | Push "Restart Agent" with `manage_access` | Composer queues; embedded supervisor restarts the runtime and the device returns online | | |
| 4.23a | Push "Set Screen Lock Policy" with `manage_access` | Device admin timeout applies; require_password needs device owner or fails explicitly | | |
| 4.23b | Push "Set App Policy" with `manage_access` | Device owner hides/unhides app packages; non-owner fails explicitly | | |
| 4.24 | Final Payload Preview shows `{ command_type, payload }` | Preview matches queued command | | |
| 4.25 | Push History reuse derives correct template | Reused command has correct params | | |

## 5. Push & Delivery

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 5.1 | Device reports push status | Dashboard Device Details Push row shows `FCM ready` or `FCM token pending` / `Unavailable - polling fallback`; backend push channel recorded | | |
| 5.2 | Queued command wakes the device | Delivered by FCM wake-up, pending queue, or polling | | |
| 5.3 | Fallback when push does not arrive | HTTP polling still delivers command | | |
| 5.4 | Push pending queue inspected if delayed | `/api/v1/push/pending` shows wake-up | | |

## 6. Live Logs & Audit Trail

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 6.1 | Live Logs tab shows log entries | Status snapshots, command events | | |
| 6.2 | Task Health badges shown | All show "OK" | | |
| 6.3 | Audit Trail shows agent_started event | Event with version number | | |
| 6.4 | Audit Trail shows command execution events | command_completed/failed events | | |
| 6.5 | Live Logs poll every 2s | New entries appear without refresh | | |

## 7. Device Health & Monitoring

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 7.1 | Device Details shows Agent Uptime | Formatted (e.g., "1h 23m") | | |
| 7.2 | Device Details shows Agent Restarts | Number (0 on fresh start) | | |
| 7.3 | Device Details shows Last Offline Reason | Populated or "N/A" | | |
| 7.4 | Telemetry charts show CPU/memory/disk | Charts populated | | |
| 7.5 | CPU, memory, disk, and uptime values are realistic | CPU is not stuck at 0, disk is not stuck at 100 from the read-only system root, uptime increases after boot | | |
| 7.6 | Health check passes | Metrics returned | | |

## 8. Offline, Background & Resilience

Capture each scenario with `tools/android-device-evidence.py --phase resilience`
and record the evidence directory and command in the Notes column. See
`docs/android-device-validation.md` section 8 for the setup steps.

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 8.1 | Disconnect network → device shows offline after ~2.5 min | Dashboard shows offline; timing recorded | | |
| 8.2 | Reconnect network → device shows online and queued payloads flush | Dashboard shows online; no duplicate commands | | |
| 8.3 | Offline escalation alert created after 5 min | Warning alert in Alerts page | | |
| 8.4 | Wi-Fi to mobile-data handoff | At most one missed heartbeat/poll; automatic recovery | | |
| 8.5 | Screen off / device sleeps → wakes → reconnects | Heartbeat resumes; record FCM/network wake marker and HTTP reset recovery | | |
| 8.6 | Battery optimisation / Doze observed | Document effect on heartbeat and polling | | |
| 8.7 | App in background | Heartbeat continues or document background restriction | | |
| 8.8 | Ordinary process kill → service restarts | `START_STICKY`/service recreation returns runtime and heartbeat; Application Events records unclean-shutdown recovery | | |
| 8.9 | Force-stop app | Stopped state documented; no automatic restart or FCM/network wake until user launch; offline after threshold; UI launch events visible after relaunch | | |
| 8.10 | Hung runtime | Watchdog force-stops and restarts; Application Events records restart reason; or record JVM test coverage if not device-testable | | |
| 8.11 | Reboot/unlock without opening app | Service and agent return online after first unlock; locked interval not counted; record OEM restriction and confirm direct boot is not claimed | | |
| 8.12 | App update/package replacement | Enabled agent restarts via `MY_PACKAGE_REPLACED` without opening app; credentials persist; disabled agent stays stopped | | |
| 8.13 | Server unavailable, device network up | Logs Local Agent strip shows Healthy while Backend Unreachable; Application Events/notification distinguish local health from backend; queue flushes on recovery | | |
| 8.14 | Interrupted command or device reboot | Terminal state or documented fire-and-forget; no duplicate execution | | |
| 8.15 | Intentional stop/cleanup while connected | Final OFFLINE heartbeat sent; Dashboard flips offline immediately; cleanup completes within bounded timeout | | |

## 9. Storage & Logs (Android-specific)

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 9.1 | Record where logs are written on device | App-private storage (record path) | | |
| 9.2 | Record where credentials are stored | Capacitor Preferences (SharedPreferences, `homepot_api_key`) | | |
| 9.3 | No Windows paths or service helper attempted | No `%PROGRAMDATA%`, `homepot-ctl`, or service registration | | |
| 9.4 | Logs survive app restart or rotation | Record behaviour | | |

## 10. Packaging & Updates

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 10.1 | Confirm installation/update mechanism | APK install, store, or partner distribution | | |
| 10.2 | Version displayed matches installed build | Device Details shows installed version | | |
| 10.3 | App restarts cleanly after update or reinstall | Enrollment retained or re-enrollment documented | | |

---

## Platform-specific notes

### Android
- `root_access` is not available without device-owner/DPC privileges; root-gated
  commands are expected to be denied cleanly.
- Push status is shown on the Dashboard Device Details **Push** row
  (`FCM ready`, `FCM token pending`, or `Unavailable - polling fallback`). The
  `fcm_android` provider is implemented, but native delivery requires
  server-side FCM credentials and a build with `google-services.json`;
  pending-queue and HTTP polling delivery are valid fallbacks when credentials
  are absent.
- The Capacitor Android shell (`user_app/android/`, app id `com.homepot.agent`)
  provides the UI, enrollment, and credential-proxy flows. The APK embeds the
  staged Python agent runtime and `HomepotAgent` foreground service/plugin; the
  React UI starts it after provisioning. Home and Settings match desktop UI
  parity and do not render an in-app Agent Runtime card; runtime status
  (heartbeat, uptime, restarts, push) is verified on the Dashboard Device
  Details page and battery optimization in Android system settings.
- Credential storage uses the Keystore-backed `AgentConfigStore` (AES-GCM key in
  Android Keystore, values in the shared `CapacitorStorage` namespace) so
  credentials survive app restarts; verify legacy plaintext migration on an
  upgrade install.
- Capacitor serves the bundled UI from `https://localhost`; backend
  `CORS_ORIGINS` must include that origin.
- Android 13 is past its listed EOL date (2026-08-01); Android 14 is supported
  until 2027-08-01.
- SetupWizard and ClaimDevice derive `Android <version>` from the user agent
  when the Electron bridge is absent.

---

## Test result summary

| Section | Total | Pass | Fail | Blocked |
|---------|-------|------|------|---------|
| 1. Registration & Identity | 8 | | | |
| 2. Permissions & Capabilities | 6 | | | |
| 3. Setup & UI | 8 | | | |
| 4. Compose Commands | 22 | | | |
| 5. Push & Delivery | 4 | | | |
| 6. Live Logs & Audit | 5 | | | |
| 7. Device Health | 5 | | | |
| 8. Offline & Resilience | 15 | | | |
| 9. Storage & Logs | 4 | | | |
| 10. Packaging & Updates | 3 | | | |
| **Total** | **80** | | | |
