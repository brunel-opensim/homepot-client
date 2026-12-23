# Android Device Validation Runbook

This runbook closes the remaining on-device validation for the Android User App
and embedded Python agent. It pairs the read-only evidence collector
`tools/android-device-evidence.py` with the manual test phases for reboot,
Doze/background restrictions, FCM delivery, and signed APK updates.

The emulator jobs in CI cover debug, arm64-v8a translation, and release R8
behaviour with a test certificate. They do not prove OEM firmware behaviour,
production signing, or real FCM delivery. Record those results with
`docs/test-results/android-device-template.md`. Raw snapshots stay under the
git-ignored `soak-runs/android-evidence/` directory; put only reviewed
summaries and findings in the committed test report.

## 1. What the collector does

`tools/android-device-evidence.py` collects:

- device properties (`getprop`), including model, Android release, SDK, build
  fingerprint, build type, and ABI;
- package state for `com.homepot.agent`, including versionName, versionCode,
  install/update times, flags, and component entries;
- process and service state, including the main process, `:agent`, and the
  foreground service;
- notification records, Doze state, device-idle whitelist, standby bucket,
  power, battery, boot count, uptime, and device date;
- filtered logcat for Homepot, Chaquopy, Python runtime, supervisor, updater,
  Firebase/FCM, and crash markers;
- optional capture of the currently displayed UI hierarchy, UI text, and
  screenshot (`--with-ui`); the collector never opens or foregrounds the app;
- optional installed APK certificate (`--verify-signature`) and candidate APK
  hash/certificate (`--apk`).

The collector is read-only. It does not start or stop the agent, launch the app,
change Doze settings, install APKs, or call the backend. Open the target screen
manually before using `--with-ui`. Logcat and UI text are passed through a
redaction pass for common token, API-key, and credential shapes, but review
screenshots and captured files before sharing them.

## 2. Prerequisites

- `adb` installed and a physical Android device connected with USB debugging
  authorized; `adb devices` lists it as `device`.
- The User App APK installed (`com.homepot.agent`), enrolled, and showing
  online in the Dashboard. Engineer install and enrolment steps are in
  `docs/android-engineer-quickstart.md`.
- Access to the Dashboard for the site and device under test.
- For the update phase, the production signing environment described in
  `docs/user-app-releases.md` is activated and a previous release-signed build
  is installed.
- For the FCM phase, backend FCM credentials and a Firebase project matching
  the installed `google-services.json` are configured as described in
  `docs/android-fcm-setup.md`.

Use `--serial <serial>` when more than one device is connected, and `--adb` or
`$ADB` when `adb` is not on `PATH`.

## 3. Quick start

Open the app to the screen to capture (for example Device Info), then capture a
baseline snapshot with UI and installed-APK evidence:

```bash
python tools/android-device-evidence.py \
  --phase baseline \
  --label pixel8 \
  --with-ui \
  --verify-signature
```

Each run creates a timestamped directory under
`soak-runs/android-evidence/` (override with `--out`), for example:

```text
soak-runs/android-evidence/baseline-20261220T220000Z/
  summary.md
  summary.json
  metadata.txt
  device-properties.txt
  app-package.txt
  app-components.txt
  processes.txt
  services.txt
  notifications.txt
  deviceidle.txt
  standby-bucket.txt
  power.txt
  boot.txt
  logcat-filtered.txt
  logcat-crash.txt
  ui-hierarchy.xml
  ui-text.txt
  screenshot.png
  installed-apk-signature.txt
```

`summary.md` contains the captured values, an evidence file index, and the
checklist for the selected phase. Use `--no-screenshot` when screenshots are not
appropriate for the test site.

Compare a later snapshot with an earlier one:

```bash
python tools/android-device-evidence.py \
  --phase reboot \
  --label pixel8 \
  --previous soak-runs/android-evidence/baseline-20261220T220000Z
```

This writes `comparison.md` with changed fields such as boot count, uptime,
PID, version, and service state.

## 4. Phase baseline: identity and runtime

1. Open the app to Device Info (or the target screen), then capture a baseline
   snapshot with `--with-ui --verify-signature`.
2. Fill the registration, permission, and setup sections of
   `docs/test-results/android-device-template.md`.
3. Confirm the snapshot and Dashboard agree:
   - `app.version_name` and `app.version_code` match the installed artifact;
   - `os_details` starts with `Android` and `os_family` is `android`;
   - `root_access` is unsupported; `manage_access` and the other four
     capabilities are enabled;
   - the Dashboard Device Details **Push** row shows `FCM ready`,
     `FCM token pending`, or `Unavailable - polling fallback` (record which);
   - the Dashboard shows a recent **Heartbeat**, advancing **Agent Uptime**,
     and the expected **Agent Restarts** count;
   - `runtime.agent_process_present` and `runtime.service_running` are `yes`;
   - the foreground notification is present in `notifications.txt`;
   - `power.level` matches the device and the Android battery-optimization
     state is recorded from system settings/evidence (Home and Settings do not
     show an Agent Runtime card);
   - Dashboard telemetry cards show live CPU, memory, disk, and uptime values
     (CPU is not stuck at 0, disk reflects the data partition rather than the
     read-only system root, and uptime matches the device boot time).
4. Record the baseline `standby_bucket` and `deviceidle.state` values for later
   phases. Restore the bucket to this value after the Doze test.

## 5. Phase reboot: boot start without opening the app

Android delivers `BOOT_COMPLETED` to non-direct-boot apps after the user
unlocks the device. Record whether the device has a secure lock screen and
whether the agent returns before or after the first unlock; do not count the
locked interval before first unlock as a failed boot start.

1. Capture a pre-reboot snapshot (the baseline snapshot can be reused if it is
   recent):

   ```bash
   python tools/android-device-evidence.py --phase baseline --label pixel8
   ```

2. Reboot without launching the app:

   ```bash
   adb -s <serial> reboot
   adb -s <serial> wait-for-device
   ```

3. Unlock the device if it has a secure lock screen. Do not open the app.
4. Wait for the configured heartbeat/polling interval, then capture the
   post-reboot snapshot and compare it with the baseline:

   ```bash
   python tools/android-device-evidence.py \
     --phase reboot \
     --label pixel8 \
     --previous soak-runs/android-evidence/baseline-<timestamp>
   ```

5. Confirm in `comparison.md`:
   - `boot.boot_count` increased and `boot.uptime_seconds` reset;
   - `runtime.agent_process_present` and `runtime.service_running` are `yes`;
   - the :agent process is present in `processes.txt`;
   - `logcat-filtered.txt` contains `BootReceiver`/service start activity and
     no crash loop or repeated supervisor backoff;
   - the Dashboard shows a heartbeat or telemetry update shortly after unlock.

Record the lock-screen/unlock observation and any OEM foreground-service
restriction in the device test report.

## 6. Phase doze: background and Doze behaviour

Doze tests change device state. Use a test device, keep it unplugged, and
restore the standby bucket and idle state afterwards.

1. Capture the pre-test snapshot and note `standby_bucket` and
   `deviceidle.state`.
2. Put the device to sleep and restrict the app bucket:

   ```bash
   adb -s <serial> shell input keyevent KEYCODE_SLEEP
   adb -s <serial> shell am set-standby-bucket com.homepot.agent restricted
   ```

3. Force Doze if the image permits it:

   ```bash
   adb -s <serial> shell dumpsys deviceidle force-idle
   adb -s <serial> shell dumpsys deviceidle get deep
   ```

   Some OEM builds reject `force-idle` from the shell user. If so, record the
   error, leave the device idle by normal screen-off time, and continue.

4. Wait at least two configured heartbeat/poll intervals, then capture:

   ```bash
   python tools/android-device-evidence.py --phase doze --label pixel8
   ```

5. While idle, queue a harmless command from the Dashboard and confirm it is
   delivered by FCM wake-up or by faster HTTP polling when Doze ends. Record
   whether the command is deferred until maintenance or delivered while idle.
6. Restore the device:

   ```bash
   adb -s <serial> shell dumpsys deviceidle unforce
   adb -s <serial> shell am set-standby-bucket com.homepot.agent <baseline-bucket>
   adb -s <serial> shell input keyevent KEYCODE_WAKEUP
   ```

   The numeric bucket values captured by `am get-standby-bucket` map to
   `10=active`, `20=working_set`, `30=frequent`, `40=rare`, `45=restricted`.
   Restore the baseline value, not a default assumption.

7. Capture a post-test snapshot and confirm `deviceidle.state`,
   `standby_bucket`, the foreground notification, and the Dashboard heartbeat
   return to the baseline values.

Record the device's battery-optimization guidance and whether the app was
exempted by the operator.

## 7. Phase FCM: push delivery and polling fallback

1. Confirm backend FCM credentials are configured and the Dashboard Device
   Details **Push** row shows `FCM ready` or `FCM token pending` /
   `Unavailable - polling fallback` (record which; do not expect an in-app
   Agent Runtime card).
2. Open the app to Device Info or the status screen, then capture a baseline
   snapshot with `--with-ui`.
3. Queue a visible/test notification or command from the Dashboard and keep
   `adb logcat` available while it is delivered.
4. Capture the FCM snapshot:

   ```bash
   python tools/android-device-evidence.py --phase fcm --label pixel8
   ```

5. Confirm in `logcat-filtered.txt` that the `HomepotFcmService` tag emits the
   credential-free `FCM push payload received` marker and that the command
   reaches a terminal status. Record the visible notification evidence.
6. Disable push delivery only, keeping backend HTTP access available. On the
   test/staging backend, unset `FCM_SERVICE_ACCOUNT_PATH` and `FCM_PROJECT_ID`
   (or the nested `PUSH__FCM_SERVICE_ACCOUNT_PATH` / `PUSH__FCM_PROJECT_ID`
   settings) and restart the API. Do not disable device Wi-Fi or mobile data:
   that also blocks HTTP polling and only tests reconnection. Keep the device
   online, queue a fresh command rather than reusing the earlier one, and
   confirm it reaches a terminal status without the `HomepotFcmService`
   `FCM push payload received` marker or a visible push notification. Record the
   delivery time, capture the snapshot with `--phase fcm`, and restore the
   backend FCM credentials afterwards.
7. Review all captured evidence for token or credential values before sharing.
   The collector redacts common secret shapes, but the review remains required.

## 8. Phase update: production-signed update and rollback boundaries

Activate production signing first, following `docs/user-app-releases.md`.
Never use the CI debug fallback or the ephemeral test certificate for this
phase.

1. Install the previous release-signed build on the device and enroll it.
2. Open the app to Device Info, then capture a baseline snapshot with
   `--verify-signature --with-ui`; record the installed `certificate_sha256` and
   `version_code`.
3. Record the candidate artifact without installing it:

   ```bash
   python tools/android-device-evidence.py \
     --phase update \
     --label pixel8 \
     --apk /path/to/homepot-agent-<version>-android.apk
   ```

   Confirm the candidate `version_code` is higher than the installed version.
   The full certificate output is saved as `candidate-apk-signature.txt` and
   `summary.json`.
4. Confirm the candidate and installed certificate SHA-256 digests match.
   A mismatch means the device has a differently signed build; reinstall the
   previous release-signed build before testing the update.
5. In the app's Permissions page enable **Monitor** and **Manage** so the
   device owner grants `manage_access` and confirm **Install unknown apps** is
   allowed for HOMEPOT Agent. Queue `update_app` from the Dashboard (or use
   Settings -> Update app). Do not install the candidate with `adb install`.
6. Observe the system install confirmation (foreground) or notification
   (background), approve it, and wait for the new version to start.
7. Open the app to Device Info again, then capture the post-update snapshot
   with `--verify-signature --previous`:

   ```bash
   python tools/android-device-evidence.py \
     --phase update \
     --label pixel8 \
     --verify-signature \
     --with-ui \
     --previous soak-runs/android-evidence/update-<timestamp>
   ```

8. Confirm:
   - `app.version_name`, `app.version_code`, and `app.last_update_time`
     changed to the candidate values;
   - `app.first_install_time` is unchanged and credentials persist across the
     restart;
   - the certificate digest is unchanged;
   - the `update_app` command reaches `completed`;
   - the agent restarts and reports a heartbeat after the update;
   - `logcat-filtered.txt` shows the installer receiver and no crash loop.
9. On a release build, queue `rollback_app` and confirm it is rejected because
   release builds reject lower-versionCode rollbacks. Validate the debuggable
   rollback flow separately, as described in `docs/android-review-guide.md`.

## 9. Assembling the device test report

1. Copy `docs/test-results/android-device-template.md` to
   `docs/test-results/android-<org>-<YYYY-MM-DD>.md`.
2. Fill each section with pass/fail and notes, linking the evidence
   directories used for each phase.
3. Attach or summarize `summary.md` and `comparison.md`; do not paste raw
   logcat, screenshots, or APK hashes into public reports without review.
4. Only after real-device heartbeat/telemetry evidence is recorded should the
   remaining Android shell guidance be removed following
   `docs/android-embedded-agent.md` section 10.

## 10. Related documentation

- `docs/test-results/android-device-template.md` — report template to fill
- `docs/android-review-guide.md` — blind-review and emulator preparation
- `docs/android-embedded-agent.md` — as-built runtime and remaining work
- `docs/android-device-setup.md` — installation and enrollment
- `docs/android-resilience-plan.md` — Android resilience review, failure classes,
  implementation sequence, and test matrix
- `docs/user-app-releases.md` — production signing activation and release flow
