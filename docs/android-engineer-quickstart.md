# Android Engineer Quickstart: Install, Enrol, and Manage

This is the hand-off checklist for industry test engineers installing the
HOMEPOT Android User App on a real device. Follow it end to end: the goal is a
device that is enrolled, shows **online** on the HOMEPOT Dashboard, and accepts
commands from the Dashboard.

For Android resilience expectations and the interruption test matrix see
`docs/android-resilience-plan.md`.

For deeper on-device validation (reboot, Doze, FCM, signed updates) use
`docs/android-device-validation.md` and the report template in
`docs/test-results/android-device-template.md`.

## 1. What you need

- Dashboard URL: `https://homepot.cabera.com`
- A Dashboard account that can see the target site. Technician accounts log in
  through the **Client** tab; admin accounts can use either tab.
- The site's **Site ID** and **Bootstrap Key** (Dashboard -> **Sites** -> select
  the site -> **Bootstrap Key**). Treat the bootstrap key as a secret: anyone
  holding it can enrol devices into that site.
- A physical Android device meeting:
  - Android 8.0 (API 26) or newer;
  - 64-bit ARM CPU (`arm64-v8a`). The shipped APK contains native Python
    libraries for `arm64-v8a` and `x86_64` only, so 32-bit ARM devices cannot
    install it.
- A network connection that can reach `https://homepot.cabera.com`.
- Optional for desk testing: `adb` installed on a computer and USB debugging
  enabled on the device.

The current Android APK is a **test build signed with the CI debug key**, not a
production-signed or Play Store build. Builds **v0.3.58 and earlier do not
include the embedded agent runtime** and will enrol a device that never sends
heartbeats. Use **v0.3.59 or newer** from the Dashboard Downloads page.

## 2. Download and verify the APK

1. Sign in to the Dashboard and open **Downloads**.
2. In the **Android** card, download the APK. The published filename is
   `homepot-agent-<version>-android.apk`, for example
   `homepot-agent-0.3.59-android.apk`.
3. Copy the **SHA-256** shown on the Downloads page and verify the downloaded
   file before installing it.

On Windows:

```powershell
certutil -hashfile "$env:USERPROFILE\Downloads\homepot-agent-<version>-android.apk" SHA256
```

On macOS or Linux:

```bash
shasum -a 256 ~/Downloads/homepot-agent-<version>-android.apk
# or
sha256sum ~/Downloads/homepot-agent-<version>-android.apk
```

The printed digest must match the Downloads page exactly. If it does not,
delete the file, download it again, and report the mismatch instead of
installing it.

The manifest at `https://homepot.cabera.com/downloads/checksums.json` carries
the same digests if the page is unavailable.

## 3. Install the APK

### Option A: install directly on the device

1. Copy the APK to the device (for example by downloading it in the device
   browser or transferring the file).
2. Open the APK from the device's Files or Downloads app.
3. When Android asks, allow **Install unknown apps** for the browser or Files
   app that is opening the APK. This grants sideloading for that app only.
4. Confirm the install and open **HOMEPOT Agent**.

### Option B: install with adb

```bash
adb install -r homepot-agent-<version>-android.apk
```

If installation fails with `INSTALL_FAILED_UPDATE_INCOMPATIBLE`, an older build
signed with a different debug key is installed. Remove it and install again:

```bash
adb uninstall com.homepot.agent
adb install homepot-agent-<version>-android.apk
```

An uninstall clears local app data and enrollment. Re-enrol the device with
the steps below.

### Enable installs for HOMEPOT Agent updates

Android grants **Install unknown apps** per app. Allowing your browser or Files
app only lets you sideload the APK; it does not let HOMEPOT Agent install its
own updates. After installing, open the device settings and allow **Install
unknown apps** for **HOMEPOT Agent**:

- **Settings -> Apps -> HOMEPOT Agent -> Install unknown apps**, or
- **Settings -> Special app access -> Install unknown apps -> HOMEPOT Agent**
  on Android versions that group the toggle there.

Without this grant, Dashboard **Update User App** and **Roll Back User App**
fail with `Allow Install unknown apps for HOMEPOT Agent before updating` (or
the rollback equivalent).

## 4. Enrol the device

1. Open **HOMEPOT Agent** and complete the Setup Wizard.
2. On the first page enter:
   - **Site ID**: the site the device belongs to.
   - **Bootstrap Key**: the site bootstrap key. Wait for
     `Site credentials verified`.
   - **Device Name**: a unique, recognisable name such as `Store-12-POS-01`.
     The wizard checks whether the name is already taken in the site.
   - **Device Role**: choose the role offered for Android (for example POS
     Terminal, Tablet, or Phone). The list is filtered by the detected or
     selected operating system and requires an explicit choice.
   - **Operating System**: leave **Auto-detect**; the wizard detects `Android`
     (not `Linux`).
3. Select **Next**.
4. On **Setup Method** choose **Set up a real device**. Do not choose the
   desktop simulated-device option.
5. On **Review Settings** confirm the site, name, device role, and Android OS,
   then select **Complete Setup**. The app provisions the device, stores the
   credentials in Android Keystore-backed storage, and starts the embedded
   agent.
6. Approve the Android permission prompts:
   - allow **Notifications** so the foreground service notification and alerts
     can be shown;
   - allow any other prompt the wizard raises.
7. Confirm **Install unknown apps** is allowed for HOMEPOT Agent (see §3) so
   Dashboard-driven updates and rollbacks can install.
8. On the Home screen confirm the app shows its normal status and telemetry
   gauges. The app matches the desktop UI and does not show an Android-only
   **Agent Runtime** card; confirm the embedded runtime is healthy from the
   Dashboard Device Details page in §5 (recent **Heartbeat**, **Agent Uptime**,
   **Agent Restarts**, and **Push** status).
   Battery optimization is adjusted in Android system settings: open
   **Settings -> Apps -> HOMEPOT Agent -> Battery -> Unrestricted** (or
   **Settings -> Battery optimization -> All apps -> HOMEPOT Agent**).
   On some manufacturers' firmware also disable app auto-start or background
   power-saving restrictions for HOMEPOT Agent. These settings are required for
   the agent to stay online reliably.

## 5. Verify the device on the Dashboard

1. Open the Dashboard and select the device's **Site**.
2. Confirm the device appears with the exact **Device Name** used during
   enrolment and shows **Online** after its first heartbeat. Heartbeats are sent
   shortly after the agent starts; allow up to a minute.
3. Open the device detail page and confirm:
   - **OS**: starts with `Android` (for example `Android 14`), not `Linux`;
   - `os_family = android` and `management_mode = agent`;
   - `root_access` is unsupported; `manage_access` and the other four
     capabilities are supported;
   - **Heartbeat** is recent, **Agent Uptime** is advancing, and
     **Agent Restarts** is shown in Device Info;
   - health and telemetry panels update with recent values.
4. In Device Info, confirm the **Push** row. It shows `FCM ready` when a token
   is registered, `FCM token pending` when Firebase is not configured in the
   test APK (built without `google-services.json`), or
   `Unavailable - polling fallback`; commands still arrive over HTTP polling.
5. Confirm the device is still listed when you refresh the Dashboard page.

If the device is enrolled but stays offline, see §8 before removing it.

## 6. Manage the device from the Dashboard

On the device detail page:

- **Request Status** sends a status request and records the result in the
  command history.
- **Compose Command** opens the payload preview and lets you queue supported
  commands. Use **Health Check** first to confirm command delivery and terminal
  result reporting. **Notify User** tests the native notification path.
  On Android, the non-root Manage grant (`manage_access`, no root or OS
  elevation) enables supported controls: **Update/Roll Back User App**,
  **Apply Configuration** (volume/brightness), **Set Screen Lock Policy**,
  **Set App Policy**, **Start/Stop Program** (app package), **Restart Agent**,
  and **Reboot System**. Update/rollback need the HOMEPOT Agent **Install
  unknown apps** grant from §3 and open Android's installer confirmation;
  rollback is only available on debuggable/test builds. Reboot, app policy,
  app launch/suspend, brightness, and password policy need HOMEPOT Agent to be
  device owner; lock screen and screen-lock timeout need device admin. In the
  app's Permissions page, enable **Monitor** first and then **Manage** to grant
  `manage_access`.
- **Restart Agent** restarts the embedded runtime through its supervisor using
  the Manage grant, so the Dashboard can queue it without root. If the runtime
  is not running, reopen the HOMEPOT Agent app.
- **Suspend Device** / **Resume Device** change lifecycle state.
- **Unpair Device** revokes the device API key, hides the device from the
  active Dashboard, and keeps its history. The device app cleans up credentials
  on the next unpair wake-up; uninstall the app as well if the device is being
  returned or reimaged.
- Commands require the matching device permissions. Android does not support
  `root_access`, so commands with no standard Android API (including Shut Down,
  Run Command, Run Script, Scan Filesystem, OS service controls, Wi-Fi policy,
  winget installs, and full filesystem scans) are denied cleanly rather than
  downgraded. The backend and Dashboard map the supported Android Manage-tier
  commands to `manage_access` and show unsupported root-gated commands as
  Not Supported.

Every command shows a terminal result (success, failure, or denied) in the
command history. Never treat a queued command as successful until the result
is reported.

## 7. Capture evidence for your test report

Install `adb` on a computer, connect the device with USB debugging authorised,
and confirm `adb devices` lists it as `device`. From the repository root:

```bash
python tools/android-device-evidence.py \
  --phase baseline \
  --label <device-label> \
  --with-ui \
  --verify-signature
```

This writes a timestamped snapshot under `soak-runs/android-evidence/` (git
ignored) with `summary.md`, filtered logcat, package/service state, and UI
capture. Copy `docs/test-results/android-device-template.md` to
`docs/test-results/android-<org>-<YYYY-MM-DD>.md` and record the results. Raw
screenshots and snapshots can contain site data; review them before sharing.

## 8. Troubleshooting

| Symptom | Checks |
| --- | --- |
| APK will not install (`INSTALL_FAILED_NO_MATCHING_ABIS`) | Device is not 64-bit ARM (`arm64-v8a`). Use a supported 64-bit Android 8.0+ device. |
| APK will not install (`INSTALL_FAILED_UPDATE_INCOMPATIBLE`) | Existing build uses a different debug signing key. Uninstall `com.homepot.agent`, then install again. |
| `App not installed` / install blocked | Allow **Install unknown apps** for the app opening the APK. |
| `Site ID or bootstrap key is incorrect` | Re-copy both values from the site's Bootstrap Key dialog. A regenerated key invalidates the old one; do not regenerate it while devices are being enrolled. |
| Device name is taken | Choose a unique name per site. |
| Device appears but stays offline | Check the Dashboard Device Details **Heartbeat** and **Agent Uptime**, allow unrestricted battery use for HOMEPOT Agent in Android system settings, confirm the device can reach `https://homepot.cabera.com`, and reopen the app or restart the device if the embedded runtime is stopped. |
| OS shows `Linux` instead of `Android` | The APK is an old build or the browser (not the app) was used. Install v0.3.59 or newer and enrol from the app. |
| Dashboard **Push** row shows `FCM token pending` or `Unavailable - polling fallback` | Expected for the current test APK without Firebase configuration. Commands still arrive over HTTP polling; see `docs/android-fcm-setup.md` to enable FCM. |
| `Restart Agent` shows Request Access on the Dashboard | Expected on Android: restart stays root-gated and Android cannot grant `root_access`. Reopen the HOMEPOT Agent app or restart the device if agent recovery is needed. |
| App updates fail or report a signing mismatch | Confirm the Manage toggle (Monitor then Manage) is enabled in the app to grant `manage_access`, **Install unknown apps** is allowed for **HOMEPOT Agent** (not just the browser or Files app), and notification permission is granted. The debug-signed build cannot install over a build signed with a different key; uninstall and reinstall the target APK. |
| Device was unpaired or needs a fresh start | Unpair is permanent for that API key. Uninstall/reinstall the app if needed and enrol again with the same site credentials. |

## 9. What to send back to the project team

For each enrolled device, report:

- device manufacturer, model, Android version/build, and ABI (`adb shell getprop ro.product.cpu.abilist`);
- app version from Dashboard Device Details;
- device name, site ID, and Dashboard device ID (never the bootstrap key, API
  key, or push token);
- baseline snapshot directory name and the completed test report path;
- any failed command with its command ID, expected result, actual result, and
  filtered logcat.

Escalate blockers that prevent enrolment or Dashboard management with the
device model, exact error text, app version, and a baseline snapshot.
