# Android User App Review Without a Device

This guide prepares the first Android device test of the HOMEPOT User App. It
divides the work into what can be verified from a laptop before the device
arrives (blind review plus emulator rehearsal) and what must be recorded on the
real device using `docs/test-results/android-device-template.md`.

> **Status:** Draft for the first Android test.
> **Companion:** `docs/test-results/android-device-template.md`.
> **Validation runbook:** `docs/android-device-validation.md`.
> **Setup:** `docs/android-device-setup.md`.
> **Embedded runtime:** `docs/android-embedded-agent.md` (implemented slices
> 1-4K, including UI integration, native APK update/rollback, the separate
> `:agent` process with IPC, release instrumentation, and device validation
> tooling).

## 1. What can and cannot be reviewed without Android hardware

| Area | Without hardware | On the real Android device |
|---|---|---|
| Backend OS classification and capability map | Yes (unit tests and Android emulator) | Confirm reported `os_details` and derived fields |
| Device enrollment, heartbeat, telemetry, commands | Yes (Android POS emulator) | Yes |
| Permission gating (including `root_access` being unsupported) | Yes (emulator and unit tests) | Yes |
| User App SetupWizard Android detection and onboarding | Yes (Vitest and mobile browser UA) | Yes |
| Android native OS actions (volume, brightness, lock, battery, APK update/rollback) | Yes (native action bridge, battery, feed parsing, same-origin redirect, Base64 checksum, and durable outbox logic tests; install confirmation notification covered by manifest/instrumented checks where permission allows) | Yes |
| Android APK self-update/rollback | Partial (feed/checksum/version/redirect validation, command routing, UI Update/Roll back actions, outbox persistence, signed release-variant instrumentation, and an API 37 AVD rehearsal of a production-signed update; real-device signed update still required) | Yes |
| Separate `:agent` process and IPC | Yes (manifest/provider process assertions, instrumented lifecycle/status/cleanup and Python probes over ContentProvider IPC) | Yes, verify process isolation and boot-start behavior on OEM firmware |
| arm64-v8a build/runtime | Yes (arm64-only Gradle override + API 35 emulator ARM translation instrumented tests) | Yes, verify native arm64 performance and Python runtime on a physical arm64 device |
| Push delivery over FCM | No (simulated pending-queue wake-up; Firebase/Play probe tested) | Yes |
| Background execution, Doze, notifications | No | Yes |
| Credential storage (Keystore-backed native store) | Yes (storage and encryption instrumented tests) | Yes, verify persistence across app restart |
| Android Keystore encryption | Yes (AES-GCM key in Android Keystore; legacy migration tested) | Yes, verify app-upgrade migration on a real device |
| APK build | Yes (CI runs lint, unit tests, metadata/signature checks, and builds a debug-signed APK) | Yes |
| APK install, update, and packaging on device | Partial (API 37 AVD rehearsal passed for production-signed update and package-replacement restart; Play Protect, OEM, and real-device behavior unverified) | Yes |

## 2. Current Android path in the repository

- **Backend taxonomy:** Android is a first-class OS family (`android`). Roles
  `pos`, `self_service_kiosk`, `kitchen_display`, `tablet`, `phone`, `scanner`,
  and `other` are supported in `agent` mode on Android
  (`docs/device-taxonomy.md`).
- **Capabilities:** Android derives `root_access: false`, `manage_access: true`,
  and `command_execution`, `process_monitoring`, `filesystem_access`, and
  `network_monitoring: true` (`backend/src/homepot/app/schemas/os_capabilities.py`).
- **Push channel:** Android derives `fcm` as its push channel.
- **EOL data:** Android 13 is listed as end-of-life from 2026-08-01; Android 14
  from 2027-08-01 (`backend/src/homepot/app/utils/os_eol.py`).
- **Android POS emulator:** `emulators/android_pos_emulator.py` uses Android 14
  identity, reports no root access, registers a synthetic FCM token, and pulls
  pending push wake-ups and commands from the backend.
- **User App shell:** the repository ships both the Electron desktop shell and a
  Capacitor 9 Android shell. `user_app/capacitor.config.ts` wraps the same React
  UI with app id `com.homepot.agent`; the Gradle project is in `user_app/android/`.
  The React UI detects Android in `SetupWizard.tsx` and `ClaimDevice.tsx` using
  the native Electron bridge when present and otherwise the user agent (with the
  Android version parsed from `Android <version>`), filters the Device Role list
  to Android-valid roles such as POS Terminal, Tablet, and Phone, and includes
  an `Android POS` emulator profile.
- **Released-build CI coverage:** the `android-tests-release` job signs a
  release-variant APK with an ephemeral test certificate and runs black-box
  release smoke instrumentation (`-PhomepotTestBuildType=release`) on an API
  37 emulator with production R8 rules: WebView/Capacitor plugin loading,
  non-debuggable status, credential/control ContentProvider IPC, staged Python
  runtime info, foreground service start, and healthy agent status. Package-
  private lifecycle tests remain debug-only in `androidTestDebug`; the release
  test APK uses test-only harness keeps (`proguard-test-rules.pro`), and the
  release test build keeps only runner runtime dependency namespaces from the
  shared app classpath (`proguard-test-harness-rules.pro`). No application
  classes are kept, and shipping release builds do not apply the harness file.
- **arm64-v8a CI coverage:** the `android-tests-arm64` job builds the debug
  APK with `-PhomepotAbis=arm64-v8a` and runs the instrumented suite on an API
  35 Google APIs x86_64 emulator with ARM translation enabled, covering the
  shipped arm64 Python/runtime libraries without physical hardware.
- **APK delivery:** the `android` job in `.github/workflows/user-app-build.yml`
  runs Android lint, JVM unit tests, builds debug and release test-signed APKs,
  verifies package name, version name/code, launchable activity, and debug/test
  signatures, and validates the release signing configuration with an ephemeral
  certificate. Pull-request runs upload the debug-signed fallback as
  `release-android`. On trusted `main` refs a separate `android-release` job
  runs inside the protected `android-release-signing` GitHub Environment: when
  its four signing environment secrets are configured it builds and verifies the
  release-signed APK and stages it as `release-android`; otherwise it stages the
  debug-signed fallback from the `android` job. Published releases carry the APK
  as `homepot-agent-<version>-android.apk` together with `latest-android.yml`
  and its checksum entry, so it can be downloaded from the Dashboard Downloads
  page (for example
  `https://homepot.cabera.com/downloads/homepot-agent-<version>-android.apk`).
  The v0.3.58 release predates this naming alignment and retains the legacy
  `homepot-agent-0.3.58-android-debug.apk` filename. The fallback APK is signed
  with the runner's ephemeral debug keystore, so uninstall an older build
  (`adb uninstall com.homepot.agent`) if the signing key differs before
  reinstalling. The `android-tests` job runs the instrumented launch checks on
  an API 37 emulator. Local builds require JDK 21 and the Android SDK (API 37);
  the commands are in `user_app/README.md`.
- **Capacitor origin and CORS:** Android serves the bundled web app from
  `https://localhost`. The backend default CORS allowlist includes
  `https://localhost`; a deployed `.env` that sets `CORS_ORIGINS` must include
  it too.
- **Credential storage:** `user_app/src/services/credentialStorage.ts` selects
  `AndroidKeystoreStorage` on native Android. Values share the existing
  `CapacitorStorage` / `homepot_*` namespace and are encrypted at rest with an
  AES-GCM key in Android Keystore; the `HomepotAgent` plugin exposes secure
  get/set/remove/list methods and legacy plaintext values migrate on first
  access. `agent_identity` stays plaintext and unrelated preferences are left
  untouched.
- **Embedded Android runtime:** the APK embeds CPython/Chaquopy, the staged
  `homepot.agent` runtime, a foreground service (`HomepotAgentService`), Java
  supervisor, `HomepotAgent` Capacitor plugin, FCM messaging service, native
  action executor, encrypted `AgentConfigStore`, and a gated `BootReceiver`.
  The runtime supports start/stop/status/cleanup, heartbeat/telemetry/command
  polling, FCM wake-ups with polling fallback, native notifications/battery
  status, native CPU/memory/disk/uptime metrics for telemetry, and boot start
  when explicitly enabled. The React UI starts the agent after provisioning and
  handles the native remote-unpair event. Home and Settings match the desktop
  UI and do not render an in-app Agent Runtime card; runtime status is reported
  to the backend and shown on the Dashboard Device Details page (heartbeat,
  uptime, restarts, push channel), and battery optimization is adjusted in
  Android system settings. Runtime guidance remains visible until real-device
  heartbeat/telemetry evidence is recorded. The setup wizard labels the
  desktop-only path **Launch simulated device (desktop app)**.
- **FCM provider:** `backend/src/homepot/push_notifications/fcm_android.py`
  provides `FCMAndroidProvider`, registered as `fcm_android` by the factory.
  It reuses the FCM HTTP v1 transport and service-account authentication from
  the Linux provider, emits Android data-only high-priority wake-ups for silent
  command notifications, and adds a `notification` block for visible messages.
  Command wake-ups are persisted to the pending-push queue, and HTTP polling
  remains the delivery baseline. Configure the service account with
  `FCM_SERVICE_ACCOUNT_PATH` / `FCM_PROJECT_ID` (or the nested
  `PUSH__FCM_SERVICE_ACCOUNT_PATH` / `PUSH__FCM_PROJECT_ID` settings names);
  without credentials the wake-up still succeeds via the pending queue.

### 2.1 Build and install the APK

```bash
# CI (recommended): download the release-android artifact from the
# User App Build & Package workflow run, or the Android APK from the
# Dashboard Downloads page after a published release:
#   https://homepot.cabera.com/downloads/homepot-agent-<version>-android.apk
# (v0.3.58 still uses the legacy homepot-agent-0.3.58-android-debug.apk name.)
# Then on the Android device:
#   Settings -> enable "Install unknown apps" for the browser/file manager
#   (for sideloading) and for HOMEPOT Agent itself (for in-app updates)
adb install -r homepot-agent-<version>-android.apk

# If an older build used a different CI debug signing key:
adb uninstall com.homepot.agent
adb install homepot-agent-<version>-android.apk

# Local build (JDK 21 + Android SDK API 37):
cd user_app
npm run android:build:debug
# output: android/app/build/outputs/apk/debug/app-debug.apk
```

On the device, open the app, complete the SetupWizard with a site bootstrap key,
and allow network access. The deployed API URL is baked in at build time
(`https://homepot.cabera.com/api/v1` by default).

### 2.2 Python agent Android identity

Python on Android (including Termux) commonly reports
`platform.system() == "Linux"`. The shared helper
`backend/src/homepot/agent/utils/os_identity.py` detects Android from
`platform.system() == "Android"`, Android/Termux environment variables, and
`/system/build.prop`. It reads the version from `ANDROID_VERSION`, the
`ro.build.version.release` property, or `getprop`, falling back to `Android`.
Bootstrap, config loading, device DNA, system info, and firmware reporting use
it, so a Python agent on Android registers as `Android <version>` and receives
the Android capability map (`root_access: false`, `manage_access: true`)
rather than Linux defaults.

## 3. Blind review checklist (do before the device test)

### 3.1 Delivery method

- [x] The repository now builds linted, metadata-validated Capacitor Android
      APKs (`com.homepot.agent`) via the `android`/`android-release` jobs in
      `user-app-build.yml`, validates release signing (real environment-signed
      release on trusted `main`, ephemeral test-signed on PRs), and uploads the
      selected or fallback APK as the `release-android` artifact.
- [x] v0.3.59 is published and mirrored as
      `homepot-agent-0.3.59-android.apk` with the embedded Python runtime;
      v0.3.58 remains available under its legacy
      `homepot-agent-0.3.58-android-debug.apk` filename. Later releases use
      `homepot-agent-<version>-android.apk` on the Dashboard Downloads page.
- [ ] Confirm the tester will install the CI APK (release-signed when signing
      secrets are configured, otherwise the debug-signed fallback) or the
      mirrored Downloads-page APK and record the build/version/signing type in
      the test-results environment table (uninstalling a previous build if the
      signing key differs).
- [x] Backend `.env` `CORS_ORIGINS` includes `https://localhost` (verified).
- [ ] Confirm the launcher/task-switcher icon shows the HOMEPOT shield without
      a white ring, and the launch splash shows the HOMEPOT icon (not the
      Capacitor mark). Both are generated from `user_app/resources/icon.png`.

### 3.2 Identity and classification

- [ ] Verify the device reports `os_details` beginning with `Android` (for
      example `Android 14`). On Capacitor Android, the user agent supplies the
      version; if the backend receives a bare `Android`, check the record.
- [ ] If a Python agent runs under Termux or similar on Android, confirm the
      Android identity helper detects the host and still reports `Android <version>`
      (not `Linux`). A reported `Linux` name would classify the device as Linux
      and grant the Linux capability map (including `root_access: true`), so
      treat a `Linux` result as a high-risk regression.
- [ ] Verify `os_family = android` and `management_mode = agent` on the device
      record.

### 3.3 Permissions and capabilities

- [ ] Confirm `root_access` is `false` / not supported and `manage_access` is
      `true` / supported for the Android device.
- [ ] Confirm the Manage toggle is enabled and PATCHes `manage_access` (not
      `root_access`), and that Monitor and Manage do not attempt Windows
      elevation or service installation. In the Electron shell this is guarded
      by `window.electronAPI?.elevation`; in a Capacitor or browser shell there
      is no Electron bridge, so elevation calls are skipped.
- [ ] Confirm commands Android cannot perform fail cleanly with a
      permission-denied message rather than crashing or appearing successful:
      `shutdown`, `run_command`, `run_script`, `scan_filesystem`,
      `restart_service`, `set_service_state`, `set_wifi_policy`,
      `bootstrap_winget`, `install_program`, `uninstall_program`,
      `update_program`, and `upgrade_all_programs`. These remain root-gated
      and the Dashboard shows Not Supported on Android.
- [ ] Confirm Android Manage-tier commands are allowed with `manage_access`
      and denied when Manage is off: `update_app`, `rollback_app`, `restart`,
      `restart_agent`, `update_config`, `set_screen_lock_policy`,
      `set_app_policy`, `start_program`, `stop_program`, and
      `run_command_unprivileged`. Verify role errors are explicit when the app
      is not device admin/device owner.
- [ ] Confirm Direct Connect is disabled on Monitor-only Android devices and
      enabled with Manage; prompt shows `app@<device>$`; shell runs via
      `/system/bin/sh` as the HOMEPOT app UID with no root; agent revalidates
      Manage before execution and respects timeout/output limits.
- [ ] Confirm allowed Monitor commands work: `health_check`, `list_processes`,
      `list_connections`, `list_drives`, `get_system_info`, `get_battery_status`,
      `list_installed_programs`, `network_test`, `notify_user`, `lock_screen`,
      `tail_system_log`, `list_sessions`, `collect_support_bundle`,
      `disk_cleanup`, and `set_battery_alert`.

### 3.4 Push and delivery

- [ ] Confirm the device record has `push_channel = fcm` and a push token.
- [ ] Confirm the backend has FCM service-account credentials configured
      (`FCM_SERVICE_ACCOUNT_PATH` / `FCM_PROJECT_ID`). Without them, record
      delivery via HTTP polling or the pending wake-up queue rather than native
      FCM; with them, record whether the FCM wake-up arrives.
- [ ] Verify `GET /api/v1/push/pending` and the push log if commands appear
      delayed.

### 3.5 Storage and logs

- [ ] Verify credentials persist across app restarts. Native Capacitor Android
      uses `AndroidKeystoreStorage` backed by `AgentConfigStore`; managed values
      (`homepot_*`) are encrypted at rest with an Android Keystore AES-GCM key
      in the shared `CapacitorStorage` namespace. Verify legacy plaintext values
      migrate during an upgrade install and that `agent_identity` and unrelated
      preferences remain plaintext.
- [ ] Confirm the app-private sandbox is used, with no shared or external
      storage files:
      - Credentials/config/identity:
        `/data/user/0/com.homepot.agent/shared_prefs/CapacitorStorage.xml`
        through `AgentConfigStore` and Android Keystore.
      - Runtime state/logs: `/data/user/0/com.homepot.agent/files/`
        (`logs/agent.log`, `submissions.jsonl`, `.agent_retry_queue.json`,
        `.agent_restart_count`, `clean-shutdown.marker`).
      - Update downloads: `/data/user/0/com.homepot.agent/cache/updates/`
        (temporary APK files deleted after install).
      - Native update state/result outbox:
        `shared_prefs/homepot_apk_update_state.xml` and
        `shared_prefs/homepot_apk_result_outbox.xml`.
- [ ] On a debuggable build, inspect the sandbox with `adb shell run-as
      com.homepot.agent ls -la files shared_prefs` and
      `adb shell run-as com.homepot.agent ls -la files/logs`.
- [ ] Confirm no Windows paths (`%PROGRAMDATA%`, `homepot-ctl.ps1`, service
      registration) appear or are attempted on Android. See
      [On-device storage layout](android-embedded-agent.md#on-device-storage-layout)
      for the full layout and Windows-to-Android mapping.

### 3.6 Automated checks (pass locally, 2026-12-17)

```bash
# Backend OS capability, parity, and taxonomy tests: 59 passed
cd backend
../.venv/bin/python -m pytest \
  tests/test_pos_emulator_os_capabilities.py \
  tests/test_os_capabilities_parity.py \
  tests/test_os_family.py \
  -n 0 -p no:cacheprovider --no-cov -q

# Explicit Android capability and permission-denial tests
cd backend
../.venv/bin/python -m pytest tests/test_android_permission_denial.py \
  -n 0 -p no:cacheprovider --no-cov -q

# User App Android detection, claim, identity, and storage tests
cd user_app
npx vitest run \
  src/test/setupWizard.test.tsx \
  src/test/claimDevice.test.tsx \
  src/test/deviceIdentity.test.ts \
  src/test/credentialStorage.test.ts

# Backend CORS tests
cd backend
../.venv/bin/python -m pytest tests/test_cors_capacitor.py \
  -n 0 -p no:cacheprovider --no-cov -q

# Android FCM provider and command wake-up tests
cd backend
../.venv/bin/python -m pytest tests/test_fcm_android.py \
  tests/test_command_wakeup.py -n 0 -p no:cacheprovider --no-cov -q

# Android shell lint, JVM unit tests, debug and unsigned release APKs
# (JDK 21 + Android SDK API 37)
cd user_app/android
./gradlew lintDebug testDebugUnitTest assembleDebug assembleRelease --no-daemon

# Android instrumented launch and bundled WebView load tests
# (emulator/device; CI runs on API 37)
./gradlew connectedDebugAndroidTest --no-daemon
```

CI jobs in `.github/workflows/user-app-build.yml`:
- `android` (Android Build & APK Checks (debug-signed)): Android lint, unit
  tests, debug and unsigned release APK build, APK metadata/signature
  verification, APK content/resource/permission checks, and the
  `release-android` artifact.
- `android-tests` (Android Instrumented Tests (API 37 emulator)): instrumented
  launch and bundled WebView load tests on an emulator and the
  `android-instrumented-test-report` artifact.

Python agent Android OS identity tests:

```bash
cd backend
../.venv/bin/python -m pytest tests/test_os_identity.py \
  -n 0 -p no:cacheprovider --no-cov -q
```

## 4. Local rehearsal with the Android POS emulator

The Android POS emulator exercises the backend and dashboard side of the flow
without hardware. It does not replace the User App shell or Android OS APIs.

1. Ensure `ENABLE_AGENT_SIMULATION=false` in `backend/.env` so simulator data
   does not mix with the emulated device.
2. Start the backend and dashboard.
3. Create a test site and generate a bootstrap key in the Dashboard.
4. Launch the Android emulator:

```bash
./scripts/start-emulator.sh --emulator android \
  --site-id <SITE-ID> --bootstrap-key <BOOTSTRAP-KEY> \
  --device-name android-rehearsal-1
```

   Or run it directly:

```bash
.venv/bin/python emulators/android_pos_emulator.py \
  --site-id <SITE-ID> --bootstrap-key <BOOTSTRAP-KEY> \
  --device-name android-rehearsal-1
```

5. In the Dashboard, verify the device shows `Android 14`, endpoint family
   `android`, management mode `agent`, capabilities with `root_access` disabled
   and `manage_access` enabled, and push channel `fcm`.
6. Queue both an allowed command (`health_check`, `list_processes`) and a
   root-gated command (`restart`, `run_command`). The allowed commands should
   complete; root-gated commands should be denied with a permission message.
7. Confirm the emulator receives the pending push wake-up and polls commands.
8. Clean up the rehearsal device after the test.

Optional UI check on the laptop: run the User App dev server and use the
browser device toolbar with an Android user agent to confirm the SetupWizard
detects Android and offers the Android Device Role list (POS Terminal, Tablet,
Phone). This checks the same renderer that the Capacitor APK loads, but not the
native WebView or Android OS APIs.

### In-app update rehearsal on an Android Virtual Device

An Android Virtual Device (AVD) can exercise the real Capacitor APK, native
`ApkUpdateManager` download and verification, `PackageInstaller` session,
confirmation intent, `MY_PACKAGE_REPLACED` service restart, and credential
persistence without physical hardware. Treat it as a rehearsal, not a replacement
for the real-device evidence required by `docs/android-device-validation.md`.

Validated procedure (API 37 Android 17 `sdk_gphone64_arm64` AVD, consecutive
production-signed releases `0.3.71` to `0.3.77`):

1. Start the AVD and confirm `adb devices` lists it (for example
   `emulator-5554`). Install the older production-signed APK, enroll the device,
   and confirm it shows online.
2. Confirm the installed and candidate APKs share a signing certificate:
   ```bash
   adb shell pm path com.homepot.agent
   adb pull <path-from-previous-command> installed-base.apk
   apksigner verify --print-certs installed-base.apk
   apksigner verify --print-certs homepot-agent-<new>-android.apk
   ```
   A certificate mismatch makes Android reject the update; uninstall and
   reinstall the previous release-signed build instead.
3. Grant the per-app install permission on the emulator, either through the app's
   **Install unknown apps -> HOMEPOT Agent** settings screen or with adb:
   ```bash
   adb shell appops set com.homepot.agent REQUEST_INSTALL_PACKAGES allow
   adb shell cmd appops get com.homepot.agent REQUEST_INSTALL_PACKAGES
   ```
   The app cannot grant this itself; Android requires the device owner to enable
   it. Grant it once per installation: Android preserves the permission across
   in-app updates (confirmed after the `0.3.71` to `0.3.77` AVD update), but it
   must be granted again after an uninstall/reinstall, cleared app data, factory
   reset, or policy revocation. The adb command is an emulator/developer shortcut
   that shortens the rehearsal but skips the settings-toggle UX.
4. Open Device Info and tap **Update app** (or queue `update_app` from the
   Dashboard). The app checks `latest-android.yml`, downloads and verifies the
   APK, and opens the system installer confirmation.
5. Approve **Update this app?**. On AVDs with Google Play Store, Android 17 may
   then show Google Play Protect **App scan recommended**; choose **Install
   without scanning** to continue. Do not install the candidate with
   `adb install`; that bypasses the in-app download and confirmation flow.
6. Verify the replacement and recovery:
   ```bash
   adb shell dumpsys package com.homepot.agent | grep -E "versionName|versionCode|firstInstallTime|lastUpdateTime"
   adb shell dumpsys activity services com.homepot.agent | grep -E "HomepotAgentService|isForeground"
   adb shell pidof com.homepot.agent:agent
   ```
   Confirm `versionName`, `versionCode`, and `lastUpdateTime` changed,
   `firstInstallTime` stayed the same, the foreground service and `:agent`
   process are running, and Device Info shows the new version and **Up to date**.
   Application Events should record `Update started`, `Install confirmation
   requested`, `Package replacement start requested agent service`, `Update
   installed <version>`, and `Agent service started`.

Approach review:

| Approach | Pros | Cons |
|---|---|---|
| AVD + manual **Install unknown apps** toggle + installer confirmation | Closest to the user flow and exercises the real native installer path | Slow and UI coordinates vary across Android versions |
| AVD + `adb shell appops set ... REQUEST_INSTALL_PACKAGES allow` + installer confirmation | Repeatable, reversible, no app-code bypass, and exercises download, verification, `PackageInstaller`, and package replacement | Skips the settings-toggle UX and needs an adb connection |
| `adb install -r` | Fast baseline setup or recovery | Bypasses the in-app updater, feed checksum and version checks, and confirmation intent; not valid update validation |

No alternate FileProvider or installer-intent path is needed: `PackageInstaller`
already works on the AVD. The emulator still cannot verify OEM background-start
policies, Play Protect behavior on certified hardware, or production-device
signing distribution, so complete `docs/android-device-validation.md` on a real
device when hardware is available.

## 5. Device-side checks to record tomorrow

Record results in `docs/test-results/android-device-template.md`. The highest
value checks are:

1. Device Details shows `Android <version>` and the dashboard derives the
   Android capability map (`root_access` unsupported, `manage_access`
   supported).
2. SetupWizard detects Android and offers Android-valid Device Roles (POS
   Terminal, Tablet, Phone) for explicit selection.
3. Enrollment succeeds; the embedded agent starts and heartbeat, telemetry,
   and Live Logs are checked. Record whether the device becomes online and the
   Dashboard Device Details runtime fields (heartbeat, uptime, restarts, push
   status), plus the Android battery-optimization state if the device remains
   offline.
4. Allowed commands complete and root-gated commands are denied cleanly.
5. Offline/reconnect and background/Doze behaviour (heartbeat resumes after the
   screen is off).
6. Push delivery path: FCM wake-up or polling fallback.
7. Credential persistence across app restart.

### Verification query

```sql
SELECT device_id, name, os_details, os_family, management_mode,
       capabilities, device_permissions, push_channel
FROM devices
WHERE os_details ILIKE '%android%' OR name ILIKE '%android%'
ORDER BY id DESC
LIMIT 5;
```

Run it on the server with `./scripts/query-db.sh sql "<query>"`.

## 6. Known gaps to expect

| Gap | Impact | What to record |
|---|---|---|
| Embedded agent is not yet verified on physical Android hardware | Device may show offline/no telemetry if runtime startup, battery optimization, or FCM is restricted | Online/offline status, Dashboard heartbeat/uptime/restarts, Android battery-optimization state, and FCM/polling path |
| FCM service-account credentials may not be configured on the server | Native FCM wake-up is skipped; command arrives via polling or pending queue | Whether command arrives via polling or pending queue |
| Keystore migration edge cases (legacy plaintext values, key invalidation) | Encrypted values persist and legacy values migrate on access | Verify persistence across restart and legacy migration on a real device |
| Server `CORS_ORIGINS` must include `https://localhost` | App API calls fail CORS check if omitted | Browser/WebView network error in logs |
| Python `platform.system()` reports `Linux` on Android | Mitigated by the Android identity helper; verify `os_details` is still `Android <version>` when a Python agent runs under Termux | `os_details`, `os_family`, and capabilities in the device record |
| Android 13 is past its listed EOL date | Dashboard may show an EOL warning | Device Android version |
