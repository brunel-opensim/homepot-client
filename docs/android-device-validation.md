# Android Device Validation Runbook

This runbook closes the remaining on-device validation for the Android User App
and embedded Python agent. It pairs the read-only evidence collector
`tools/android-device-evidence.py` with the manual test phases for reboot,
Doze/background restrictions, offline/process/network resilience, FCM delivery,
and signed APK updates.

The emulator jobs in CI cover debug, arm64-v8a translation, and release R8
behaviour with a test certificate. They do not prove OEM firmware behaviour,
production signing, or real FCM delivery. Record those results with
`docs/test-results/android-device-template.md`. Raw snapshots stay under the
git-ignored `soak-runs/android-evidence/` directory; put only reviewed
summaries and findings in the committed test report. Completed resilience
examples: `docs/test-results/android-brunel-2026-12-23.md` and
`docs/test-results/android-brunel-2026-12-24.md` (with reproducible commands).

When no physical device is available, the Android review guide's
[in-app update rehearsal on an Android Virtual Device](android-review-guide.md#in-app-update-rehearsal-on-an-android-virtual-device)
can pre-validate the native download, confirmation, package-replacement restart,
and credential-persistence path. It does not replace the physical-device
evidence required by this runbook.

## 1. What the collector does

`tools/android-device-evidence.py` collects:

- device properties (`getprop`), including model, Android release, SDK, build
  fingerprint, build type, and ABI;
- package state for `com.homepot.agent`, including versionName, versionCode,
  install/update times, flags, and component entries;
- process and service state, including the main process, `:agent`, and the
  foreground service;
- notification records, Doze state, device-idle whitelist, standby bucket,
  power, battery, network state, boot count, uptime, and device date;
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
  network.txt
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
   Record whether the boot broadcast arrived only after first unlock. The app
   is not direct-boot aware and does not register `LOCKED_BOOT_COMPLETED`, so
   startup before unlock is not expected or claimed.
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
   - application events or logcat show `Boot start requested agent service`
     (or the logged warning when an OEM blocks foreground-service start);
   - the Dashboard shows a heartbeat or telemetry update shortly after unlock.

Record the lock-screen/unlock observation, whether Android delivered the boot
broadcast after first unlock, and any OEM foreground-service restriction in the
device test report.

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
   In `logcat-filtered.txt`, record whether FCM wake or the network callback
   logs `HomepotAgentManager` "Default network available; waking agent runtime"
   and whether heartbeat/command/retry loops recover without waiting out the
   full interval or supervisor restarts. Do not expect FCM wake when the app is
   force-stopped or the service is not running.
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

## 8. Phase resilience: offline, process, and network interruption

Use a test device and restore all changed settings afterwards. Capture a
baseline snapshot before starting and use `--phase resilience` for each
observation. Record the results in section 8 of
`docs/test-results/android-device-template.md`; this phase complements the
reboot, Doze, FCM, and update phases.

### 8.1 Network loss and reconnect

1. Capture a baseline while the device is online:

   ```bash
   python tools/android-device-evidence.py --phase baseline --label pixel9
   ```

2. Remove connectivity using a method that matches the test environment, for
   example:

   ```bash
   adb -s <serial> shell svc wifi disable
   adb -s <serial> shell svc data disable
   ```

   Airplane mode from the device UI is also valid; record the method used.
3. Wait at least 2.5 minutes (the default offline threshold) and capture:

   ```bash
   python tools/android-device-evidence.py --phase resilience --label pixel9
   ```

   Record when the Dashboard marks the device offline, the last heartbeat, and
   whether an offline escalation alert appears after 5 minutes.
4. Restore connectivity, wait for a heartbeat and poll interval, and queue a
   harmless `health_check` from the Dashboard. Capture again with
   `--previous` against the baseline:

   ```bash
   python tools/android-device-evidence.py \
     --phase resilience \
     --label pixel9 \
     --previous soak-runs/android-evidence/baseline-<timestamp>
   ```

5. Confirm `network.txt` and `comparison.md` show the expected network fields
   changing, the device returns online, queued payloads flush without duplicate
   execution, and `logcat-filtered.txt` has no crash loop or repeated
   supervisor restarts.

### 8.2 Wi-Fi to mobile-data handoff

1. With Wi-Fi connected and mobile data available, capture a baseline.
2. Disable Wi-Fi only so mobile data remains the active transport, wait two
   heartbeat/poll intervals, and queue a `health_check`.
3. Capture `--phase resilience` and confirm at most one missed heartbeat or
   poll and automatic recovery without waiting for full retry backoff. Check
   `logcat-filtered.txt` for the `HomepotAgentManager` "Default network
   available; waking agent runtime" marker or the Python connectivity recovery
   log, and confirm the foreground notification is unchanged. Restore Wi-Fi
   and capture a post-recovery snapshot.

### 8.3 Background, force-stop, and process kill

1. Send the app to the background and turn the screen off; wait the configured
   interval and capture `--phase resilience`. Confirm heartbeat and command
   polling continue or record the OEM background restriction.
2. Force-stop the app with `adb -s <serial> shell am force-stop
   com.homepot.agent` and capture. Record that Android's stopped state blocks
   automatic restart and FCM/network wake until the user opens the app, and
   that the Dashboard marks the device offline after the stale threshold; do
   not expect a final OFFLINE heartbeat from force-stop. Note that
   Application Events cannot be written while the process is force-stopped;
   after relaunch confirm the UI start/service events appear.
3. Exercise an ordinary process kill (for example `adb shell am kill
   com.homepot.agent` or the test tooling/Android Studio) and capture. Where
   the foreground service survives `am kill`, record that observation; where
   the process is killed, confirm `START_STICKY`/service recreation returns
   the process, heartbeat, and a fresh uptime/restart count. Check
   Application Events for `Previous agent runtime ended unexpectedly;
   recovered with restart count ...`.
4. Verify the hung-runtime watchdog path with the JVM tests or a documented
   debug/test hook. If tested on-device, record the restart and evidence path;
   confirm Application Events contains the supervisor restart reason (for
   example `Agent runtime hung: no activity ...`).
5. Reopen the app or restore the normal state and capture a post-recovery
   snapshot.

### 8.4 Intentional stop, cleanup, and final-OFFLINE check

1. With the device online and the Dashboard showing recent heartbeats, use the
   User App stop control or local cleanup flow.
2. Confirm the foreground service remains briefly during graceful shutdown and
   the Python log shows `Final offline heartbeat sent`.
3. Confirm the Dashboard flips to OFFLINE immediately rather than waiting for
   the 2.5-5 minute stale-device window.
4. For cleanup, confirm credentials and local state are cleared and cleanup
   returns within the configured shutdown timeout (plus bounded forced-interrupt
   allowance) even if the runtime is stuck.

### 8.5 Server-unavailable behavior and interrupted commands

1. On a test/staging backend only, make the API unreachable while the device
   stays networked. Capture `--phase resilience`, open the User App Logs page
   and confirm it shows the shared cross-platform layout without a Local Agent
   section. Confirm Application Events shows
   `Backend unreachable; local agent healthy` and the foreground notification
   distinguishes running from backend unreachable. Confirm the retry queue
   persists. Restore the backend, confirm
   `Backend reachable; local agent healthy` appears, and confirm queued
   payloads flush.
2. Queue a harmless command while toggling network or rebooting the device.
   Record whether it reaches a terminal state or is fire-and-forget by design
   for `restart`/`shutdown`, and confirm no duplicate execution.
3. Record evidence paths, timings, and OEM-specific notes in the Android test
   report.

### 8.6 Direct Connect Android app-sandbox shell

1. Confirm Monitor-only access disables the Dashboard **Direct Connect**
   button; grant Manage and confirm it becomes enabled.
2. Open Direct Connect and confirm the prompt is `app@<device>$`, the banner
   names the Android app shell (Manage access), and `help` describes
   `/system/bin/sh` and the HOMEPOT app UID.
3. Queue harmless commands such as `id`, `uname -a`,
   `getprop ro.build.version.release`, and app-private `ls`/`cat` commands.
   Confirm multi-line entries stay `run_command_unprivileged` and retain their
   newlines. Confirm the Dashboard Push History records the full command and
   result while User App Logs shows the limited history view.
4. Revoke Manage in the User App and confirm new queue attempts are rejected
   and the agent's immediate pre-execution permission revalidation fails closed
   with an audit event (`command_permission_denied`) if a shell command was
   already queued. Reinstate Manage and confirm shell access returns.
5. Confirm output is capped with a `truncated` flag and timeout is enforced by
   the agent (300-second hard cap). Confirm `run_command`/`run_script` remain
   unsupported and root-gated commands stay denied on Android.
6. Record findings and screenshots in the Android device report and note any
   `/system/bin/sh` OEM-specific behavior.

## 9. Phase update: production-signed update and rollback boundaries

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
   (background), approve it, and wait for the new version to start. Do not
   open the app after approving the install.
7. Confirm package-replacement recovery before opening the app: in
   `logcat-filtered.txt` or Application Events look for
   `Package replacement start requested agent service`, and confirm the
   `:agent` process and foreground service returned and the device reports a
   heartbeat. If the agent was explicitly stopped before the update
   (`homepot_agent_enabled=false`), confirm it stays stopped until the operator
   starts it. Record any OEM background-start restriction warning.
8. Open the app to Device Info again, then capture the post-update snapshot
   with `--verify-signature --previous`:

   ```bash
   python tools/android-device-evidence.py \
     --phase update \
     --label pixel8 \
     --verify-signature \
     --with-ui \
     --previous soak-runs/android-evidence/update-<timestamp>
   ```

9. Confirm:
   - `app.version_name`, `app.version_code`, and `app.last_update_time`
     changed to the candidate values;
   - `app.first_install_time` is unchanged and credentials persist across the
     restart;
   - the certificate digest is unchanged;
   - the `update_app` command reaches `completed`;
   - the agent restarts via `MY_PACKAGE_REPLACED` and reports a heartbeat after
     the update without opening the app;
   - `logcat-filtered.txt` shows the installer receiver, the package-replacement
     start event, and no crash loop.
10. On a release build, queue `rollback_app` and confirm it is rejected because
    release builds reject lower-versionCode rollbacks. Validate the debuggable
    rollback flow separately, as described in `docs/android-review-guide.md`.

## 10. Assembling the device test report

1. Copy `docs/test-results/android-device-template.md` to
   `docs/test-results/android-<org>-<YYYY-MM-DD>.md`.
2. Fill each section with pass/fail and notes, linking the evidence
   directories used for each phase.
3. Attach or summarize `summary.md` and `comparison.md`; do not paste raw
   logcat, screenshots, or APK hashes into public reports without review.
4. Only after real-device heartbeat/telemetry evidence is recorded should the
   remaining Android shell guidance be removed following
   `docs/android-embedded-agent.md` section 10.

## 11. Related documentation

- `docs/test-results/android-device-template.md` — report template to fill
- `docs/android-review-guide.md` — blind-review and emulator preparation
- `docs/android-embedded-agent.md` — as-built runtime and remaining work
- `docs/android-device-setup.md` — installation and enrollment
- `docs/android-resilience-plan.md` — Android resilience review, failure classes,
  implementation sequence, and test matrix
- `docs/user-app-releases.md` — production signing activation and release flow
