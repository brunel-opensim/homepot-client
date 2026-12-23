# Adding Android Devices

This guide explains how to add and validate Android devices in HOMEPOT. It covers
the emulator path used for backend development and the User App path used for
onboarding tests, then the steps needed to move from emulation to a real Android
device.

**Installing and enrolling a real Android device for test engineers:** follow
`docs/android-engineer-quickstart.md`. It is the authoritative step-by-step
procedure for downloading the APK, verifying its checksum, enrolling the device,
confirming it is online in the Dashboard, and managing it from the Dashboard.

## Prerequisites

- A site ID and bootstrap key from the Dashboard (`Sites` -> site -> Bootstrap Key).
- Backend `CORS_ORIGINS` includes `https://localhost` when the User App Android
  shell is used.
- For published APK installs, a release that includes
  `homepot-agent-<version>-android.apk` and `latest-android.yml`. Use
  **v0.3.59 or newer**; v0.3.58 used the legacy
  `homepot-agent-0.3.58-android-debug.apk` name and predates the embedded agent
  runtime.

## Backend classification

Android is a first-class OS family. The backend derives these values from
`os_details` beginning with `Android`:

- `os_family`: `android`
- `root_access`: not supported
- `manage_access`: supported (Android non-root Manage tier for app
  update/rollback, supported configuration, screen-lock/app policy, app
  launch/suspend, agent restart, and device-owner reboot). See
  `docs/android-manage-capabilities.md` for command details, role requirements,
  and known limitations.
- `command_execution`, `process_monitoring`, `filesystem_access`, and
  `network_monitoring`: supported
- push channel: `fcm` when Firebase is configured and the device registers a
  token; otherwise the app reports `pollingFallback=true` and commands arrive
  over HTTP polling

A Python agent running under Termux must report `Android <version>`, not
`Linux`. The helper in `backend/src/homepot/agent/utils/os_identity.py` handles
this detection.

## Option 1: Android POS emulator (backend and device testing)

Use this when testing backend behaviour, heartbeats, telemetry, permissions,
and commands without Android hardware.

```bash
cd /Users/maziarghorbani/Workspace/homepot-client
export BOOTSTRAP_KEY='<site bootstrap key>'
.venv/bin/python emulators/android_pos_emulator.py \
  --backend-url https://homepot.cabera.com \
  --site-id <site id> \
  --bootstrap-key "$BOOTSTRAP_KEY" \
  --device-name <unique device name> \
  --os-details "Android 14" \
  --device-type pos_terminal \
  --permission-consent-mode fixed \
  --command-failure-rate 0
```

The emulator provisions a device, registers Android DNA, syncs permissions,
sends heartbeats and telemetry, and polls commands and push wake-ups.

Stop it with `Ctrl+C` or `kill -TERM <pid>`. It sends a final offline
heartbeat. Remove `~/.homepot/emulators/<device name>.json` after testing if
the device is no longer needed.

## Option 2: Android User App with embedded agent (real devices)

Use this for real Android devices and for testing the Capacitor Android app,
setup wizard, credential persistence, embedded runtime, and Dashboard
connectivity. The full engineer procedure is in
`docs/android-engineer-quickstart.md`.

1. Build or download the APK:
   - CI artifact: `release-android`
   - Published release: Dashboard Downloads page
     (`homepot-agent-<version>-android.apk`; v0.3.58 used the legacy
     `homepot-agent-0.3.58-android-debug.apk` name)
   - CI publishes a release-signed APK when the `ANDROID_KEYSTORE_BASE64`,
     `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, and
     `ANDROID_KEY_PASSWORD` secrets are configured in the protected
     `android-release-signing` environment; otherwise it publishes the
     debug-signed fallback
2. Install on an Android device or emulator:

```bash
adb install -r homepot-agent-<version>-android.apk
```

The fallback APK is debug-signed with the runner's ephemeral Android debug
keystore. If an already-installed build was signed with a different key,
`adb install -r` fails with `INSTALL_FAILED_UPDATE_INCOMPATIBLE`; remove the old
app and install again:

```bash
adb uninstall com.homepot.agent
adb install homepot-agent-<version>-android.apk
```

The `android` CI job also runs Android lint and validates the APK package name,
version name/code, launchable activity, debug fallback signature, and release
signing configuration before staging it.

The APK embeds CPython (Chaquopy), packages `httpx`, `psutil`, and
`platformdirs`, and includes the on-device agent runtime, foreground service,
supervisor, `HomepotAgent` Capacitor plugin, FCM wake-up service, native action
bridge, Keystore-encrypted credential store, and gated boot receiver. The React
UI starts the agent after provisioning and matches the desktop UI (no in-app
Agent Runtime card); runtime status is reported to the backend and shown on the
Dashboard Device Details page (heartbeat, uptime, restarts, push channel), while
battery optimization is adjusted in Android system settings. Local Android
builds need Python 3.13 on `PATH` (`python3.13`, or `python3` when it is 3.13)
because Chaquopy runs `pip` on the build machine; CI installs 3.13 with
`actions/setup-python`.

The launcher icon and splash screen are generated from
`user_app/resources/icon.png`: the Android 8+ adaptive icon uses the blue tile
gradient behind the HOMEPOT shield, and all portrait/landscape splash PNGs show
the HOMEPOT icon on white instead of the stock Capacitor mark.

3. Open the app and complete the SetupWizard with the site ID and bootstrap key,
   then confirm the device shows online in the Dashboard and Device Details
   reports a recent heartbeat, advancing uptime, and push status. Allow
   **Install unknown apps** for **HOMEPOT Agent** itself if Dashboard-driven
   updates or rollbacks will be tested; the browser/Files grant only covers
   sideloading.

For local development, run the User App in preview mode:

```bash
cd user_app
VITE_API_BASE_URL=https://homepot.cabera.com/api/v1 npm run electron:preview
```

Then choose the simulated-device path (desktop app only) and select the
`Android POS` profile.

The Android shell provides onboarding, device provisioning, Keystore-backed
credential storage, and the packaged embedded runtime described in
`docs/android-embedded-agent.md`: a foreground service owns the staged Python
runtime, and the `HomepotAgent` plugin exposes start, stop, status, cleanup,
native actions, FCM wake-ups, boot gating, and battery-settings help. The React
UI starts the agent after provisioning. Home and Settings match the desktop UI
and do not render an in-app Agent Runtime card; runtime status is visible on
the Dashboard Device Details page, and battery optimization is adjusted in
Android system settings. The setup wizard and dashboard still show runtime
guidance until real-device heartbeat/telemetry evidence is recorded:

- The desktop-only option is labelled **Launch simulated device (desktop app)**
  and is blocked outside the Electron app.
- The setup method/review steps explain that the embedded runtime is included
  and point the operator to Dashboard Device Details and Android battery
  settings.
- The dashboard repeats that guidance while the Android device is connecting or
  offline, so `First heartbeat — waiting` is not mistaken for a transient
  network issue.

### Lock Screen and Reboot (device admin and device owner)

Android only lets an app lock or reboot the device through
`DevicePolicyManager`, so these two commands need extra roles. Every other
command works without them.

| Command | Needs | How to enable |
|---|---|---|
| Lock Screen | HOMEPOT Agent as an active **device admin** | Send Lock Screen once: the device shows a "Allow HOMEPOT to lock the screen" notification. Tap it and choose **Activate**, then send Lock Screen again. Or, for testing: `adb shell dpm set-active-admin com.homepot.agent/.HomepotDeviceAdminReceiver` |
| Reboot System | HOMEPOT Agent as the **device owner**, plus the Manage grant | Only on a freshly reset device with no accounts: `adb shell dpm set-device-owner com.homepot.agent/.HomepotDeviceAdminReceiver` |

Without the role, the command fails with a message that says what is missing;
it never reports a false success. Reboot waits about 5 seconds so the result
reaches the Dashboard before the device restarts.

Notes:

- An active device admin must be deactivated before the app can be
  uninstalled: **Settings > Security > Device admin apps > HOMEPOT Agent >
  Deactivate**, or `adb shell dpm remove-active-admin
  com.homepot.agent/.HomepotDeviceAdminReceiver`.
- Device owner is meant for dedicated POS or kiosk devices. On a debug build it
  can usually be removed only by a factory reset (or by wiping the emulator),
  so do not provision a personal phone as device owner.
- Shutdown and other root-gated commands stay unsupported on Android.

## Option 3: Termux Python agent (fallback and manual testing)

Use this only when the embedded Android app runtime cannot be used and a manual
Python agent is needed for backend testing.

1. Install Termux on the Android device.
2. Install Python and the required packages.
3. Run the agent with Android identity detection enabled.
4. Confirm `os_details` begins with `Android`, not `Linux`.

The helper in `backend/src/homepot/agent/utils/os_identity.py` detects Android
from `platform.system()`, environment variables, and `/system/build.prop`.

## Transition from emulator to real device

1. Confirm the emulator device shows the expected Android classification and
   capabilities.
2. Install and open the Android User App (v0.3.59 or newer) on the real device.
3. Enrol the device using the site ID and bootstrap key; see
   `docs/android-engineer-quickstart.md`.
4. Verify the device row in the Dashboard:
   - `os_details` begins with `Android`
   - `os_family` is `android`
   - `management_mode` is `agent` when the embedded agent is connected
   - `root_access` is unsupported
   - `manage_access` is supported
   - HOMEPOT Agent is an active device admin for lock screen and screen-lock
     timeout; provisioning it as device owner additionally enables reboot,
     app hide/suspend policies, app launch, brightness, and password policy.
     Commands with no Android API (root shell, shutdown, OS services, winget
     installs, Wi-Fi policy, full filesystem scan) stay root-gated and show
     Not Supported.
5. On the Dashboard Device Details page, check the **Push** row: it shows
   `FCM ready` when a token is registered, `FCM token pending` on builds
   without `google-services.json`, or `Unavailable - polling fallback`.
6. If the device remains offline, check the Dashboard **Heartbeat** and
   **Agent Uptime**, confirm the app is running and not battery-restricted in
   Android system settings, and review the app logs. The embedded Python runtime
   sends heartbeats and telemetry after provisioning; FCM push is optional and
   falls back to HTTP polling.
7. For FCM push delivery, configure matching client and server Firebase
   credentials:
   - Create an Android app for package `com.homepot.agent` in the Firebase
     project and download `google-services.json`. Place it at
     `user_app/android/app/google-services.json` for a local build (it is
     git-ignored), or add its base64 encoding as the GitHub Actions secret
     `GOOGLE_SERVICES_JSON_BASE64` for release builds.
   - On the server, set `FCM_SERVICE_ACCOUNT_PATH` and `FCM_PROJECT_ID` (or
     nested `PUSH__FCM_SERVICE_ACCOUNT_PATH` / `PUSH__FCM_PROJECT_ID`) in
     `backend/.env` or `backend/.env.local` and restart `homepot-api`.
   - Rebuild and install the APK, then re-check Device Details. A build with
     the client config registers an FCM token and reports the `fcm` channel;
     without it the device stays on HTTP polling fallback.

## Troubleshooting

- **Device stays offline:** Confirm the embedded Android Agent Runtime is
  running (or that a Python agent/emulator is running) and sending heartbeats.
  Check battery optimization and backend connectivity; FCM may be unavailable
  while HTTP polling still works. Telemetry alone does not mark a device online
  unless the backend has been updated to refresh `last_seen` on telemetry.
  Review the local log at
  `/data/user/0/com.homepot.agent/files/logs/agent.log`; on a debuggable build
  inspect it with `adb shell run-as com.homepot.agent tail -n 200
  files/logs/agent.log`. Storage paths and the Windows-to-Android mapping are
  documented in
  [On-device storage layout](android-embedded-agent.md#on-device-storage-layout).
- **Wrong OS classification (`Linux` instead of `Android`):** Check Android
  identity detection and environment variables.
- **CORS errors in the User App:** Add `https://localhost` to
  `CORS_ORIGINS`.
- **No push channel / polling fallback:** Expected on builds without
  `google-services.json` while the polling fallback is active; check the
  Dashboard Device Details **Push** row and configure the Firebase client and
  server credentials described in the transition checklist above.
- **Update or rollback fails:** Allow **Install unknown apps** for
  **HOMEPOT Agent** itself (not just the browser or Files app), allow
  notifications, and confirm the app has the Manage grant (`manage_access`).
- **Restart Agent shows Request Access on the Dashboard:** Expected on Android;
  restart stays root-gated. Reopen the HOMEPOT Agent app or restart the device
  if the embedded runtime needs recovery.
- **Stale test device:** Unpair the device from the Dashboard (this revokes its
  API key and hides it from active views) and uninstall `com.homepot.agent` if
  the device is reimaged.
- **`INSTALL_FAILED_UPDATE_INCOMPATIBLE`:** The installed APK was signed with a
  different debug key. Run `adb uninstall com.homepot.agent` and reinstall.

## Related documentation

- `docs/android-engineer-quickstart.md` (install, enrol, verify, and manage)
- `docs/android-embedded-agent.md` (as-built architecture for packaging the agent inside the
  Android User App)
- `docs/android-device-validation.md`
- `docs/android-review-guide.md`
- `docs/test-results/android-device-template.md`
- `user_app/README.md`
- `docs/user-app-releases.md`
