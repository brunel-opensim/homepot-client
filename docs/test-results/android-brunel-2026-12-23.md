# Android Device Testing — Brunel Device 012 (Resilience R1)

Focused resilience baseline pass for R1 of
`docs/android-resilience-plan.md`. The full device template
`docs/test-results/android-device-template.md` remains the checklist for
non-resilience sections (registration, permissions, setup, commands, push,
logs, health, storage, packaging).

## Test environment

| Field | Value |
|-------|-------|
| Device ID | `DEVICE-6FYU-9U2U-6Q6N` |
| Device Name | Brunel Device 012 |
| Site | Test Site (`SITE-W545-2BK3`) |
| OS | Android 17 (SDK 37) |
| Device Model | `sdk_gphone64_arm64` (Android 17 emulator, serial `emulator-5554`) |
| Android App Version | 0.3.63 (versionCode 363, debuggable) |
| Agent Version | 0.3.63 |
| Push | `fcm`, token registered |
| Delivery Method | Local debug-signed Android 17 emulator |
| Tester | Automated R1 evidence pass |
| Date | 2026-12-23 |
| Dashboard URL | https://homepot.cabera.com |
| Repository commit | `43e60760` (collector `resilience` phase) |

Note: the physical Pixel 9 was not connected to `adb` during this pass; the
connected device was the Android 17 emulator reported above. Results cover the
runtime and server behavior, not Pixel 9 OEM firmware or Doze behavior.

Raw evidence snapshots are under the git-ignored
`soak-runs/android-evidence/` directory. Only reviewed findings are recorded
here.

## Section 8: Offline, Background and Resilience

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 8.1 | Disconnect network → device shows offline after threshold | Dashboard offline after stale threshold | Pass | Airplane mode enabled 16:15:36 UTC; last heartbeat was 16:14:47; offline-final snapshot at 16:20:55 (6m08s stale, past the 300s threshold). Runtime and foreground service stayed alive with `active_default_network: none`. Evidence: `resilience-20261223T161641Z`, `resilience-20261223T162055Z`. |
| 8.2 | Reconnect network → online and queued payloads flush | Online; queued commands complete without duplicates | Pass | `health_check` queued while offline at 16:16:45 (`pending`); airplane mode disabled 16:20:58; command acknowledged 16:21:02 and completed 16:21:03; only one command row existed. Evidence: `resilience-20261223T162055Z`, `resilience-20261223T162138Z`. |
| 8.3 | Offline escalation alert created after 5 min | Warning alert in Alerts | Blocked | No connectivity escalation alert observed during the 6-minute outage window. The escalation loop polls every 300s and did not land a pass between the 5-minute threshold and reconnect. Needs a longer outage window (or test-env shorter interval) to verify. |
| 8.4 | Wi-Fi to mobile-data handoff | At most one missed heartbeat/poll; automatic recovery | Pass | Active default network changed from Wi-Fi (`106`) to cellular (`104`) after `svc wifi disable`, then back after `svc wifi enable`; process, foreground service, and heartbeat continued. Evidence: `resilience-20261223T162211Z`, `resilience-20261223T162247Z`, `resilience-20261223T162323Z`. |
| 8.5 | Screen off / device sleeps → wakes → reconnects | Heartbeat resumes | Fail | Short forced Doze delivered a queued command by FCM and recovered, but a longer screen-off idle window stopped bridge activity for 596s; on wake `AgentSupervisor` treated the runtime as hung and restarted it (`no activity for 596188ms`). A second restart followed after 135s. Evidence: `doze-20261223T162458Z`, `resilience-20261223T164041Z`. |
| 8.6 | Battery optimisation / Doze observed | Document effect on heartbeat and polling | Pass | Device forced into deep idle (`mState=IDLE`, screen off, standby bucket 45). A `health_check` queued at 16:23:52 was acknowledged at 16:23:57 and completed at 16:23:57. `HomepotFcmService: FCM push payload received` appeared in logcat. Restored to bucket 10 and `ACTIVE`. Evidence: `doze-20261223T162458Z`, `resilience-20261223T162536Z`. |
| 8.7 | App in background | Heartbeat continues or document background restriction | Fail | The process and foreground service remained present, but during a long background/screen-off idle period the runtime stopped emitting heartbeats and was restarted by the hang watchdog; the restart shutdown sent a final offline heartbeat and made the device transiently offline until the new runtime registered. Evidence: `resilience-20261223T164041Z` and `resilience-20261223T164150Z`. |
| 8.8 | Ordinary process kill → service restarts | `START_STICKY`/service recreation returns runtime and heartbeat | Pass | Killed `com.homepot.agent:agent` PID 5393 with `run-as ... kill -9`. ActivityManager scheduled restart and started the service in a new `:agent` PID 31221; runtime log reported `Previous session ended unexpectedly (unclean shutdown detected)` and recovered. Evidence: `resilience-20261223T162547Z`, `resilience-20261223T162623Z`. |
| 8.9 | Force-stop app | Stopped state documented; no automatic restart until user launch | Pass | After `am force-stop com.homepot.agent`, no process or service remained. Relaunching `MainActivity` started the main process, `:agent` process, and foreground service again. Evidence: `resilience-20261223T162637Z`, `resilience-20261223T162650Z`. |
| 8.10 | Hung runtime | Watchdog force-stops and restarts | Pass | JVM `AgentSupervisorTest` (including `hungRuntimeIsForceStoppedAndRestarted`) passed. On device, the watchdog did force-stop and restart the runtime, but the triggers during the long idle window were false-positive hangs (see 8.5/8.7); root cause is a follow-up under R4/R5/R6. Evidence: `resilience-20261223T164041Z`; JVM test command `ANDROID_HOME="$HOME/Library/Android/sdk" ./gradlew :app:testDebugUnitTest --tests 'com.homepot.agent.AgentSupervisorTest' --no-daemon`. |
| 8.11 | Reboot/unlock without opening app | Service and agent return online after unlock | Pass | Rebooted emulator; without launching the UI, boot completed and `BootReceiver` started the foreground service (`Background started FGS ... code:BOOT_COMPLETED`). Boot count changed 1→2, uptime reset, main and `:agent` processes present, service foreground. Evidence: `reboot-20261223T162742Z`; comparison against `baseline-20261223T161513Z`. |
| 8.12 | App update/package replacement | Agent returns online and credentials persist | Blocked | No newer signed candidate APK was available during R1; validate in the separate update phase with a production-signed candidate and matching signing key. |
| 8.13 | Server unavailable, device network up | Local logs show agent running while backend unreachable; queue flushes on recovery | Blocked | Production backend was not disrupted for R1; requires a staging/test backend or controlled host block. |
| 8.14 | Interrupted command or device reboot | Terminal state or documented fire-and-forget; no duplicate execution | Pass | The `health_check` queued during network loss stayed pending and completed once after reconnect; no duplicate row. Reboot/restart fire-and-forget race remains tracked as R2. Evidence: `resilience-20261223T162055Z`, `resilience-20261223T162138Z`. |

## Evidence index

| Snapshot / artifact | Purpose |
|---|---|
| `soak-runs/android-evidence/baseline-20261223T161513Z` | Online baseline with installed APK signature |
| `soak-runs/android-evidence/resilience-20261223T161641Z` | Airplane mode mid-outage |
| `soak-runs/android-evidence/resilience-20261223T162055Z` | Airplane mode final outage snapshot |
| `soak-runs/android-evidence/resilience-20261223T162138Z` | Reconnected after airplane mode |
| `soak-runs/android-evidence/resilience-20261223T162211Z` | Pre Wi-Fi/mobile handoff |
| `soak-runs/android-evidence/resilience-20261223T162247Z` | Wi-Fi disabled, mobile default |
| `soak-runs/android-evidence/resilience-20261223T162323Z` | Wi-Fi restored |
| `soak-runs/android-evidence/doze-20261223T162458Z` | Screen off, deep idle, restricted bucket |
| `soak-runs/android-evidence/resilience-20261223T162536Z` | Doze restored |
| `soak-runs/android-evidence/resilience-20261223T162547Z` | Immediately after `:agent` process kill |
| `soak-runs/android-evidence/resilience-20261223T162623Z` | After service recreation |
| `soak-runs/android-evidence/resilience-20261223T162637Z` | After force-stop |
| `soak-runs/android-evidence/resilience-20261223T162650Z` | After app relaunch |
| `soak-runs/android-evidence/reboot-20261223T162742Z` | After reboot without opening app |
| `soak-runs/android-evidence/resilience-20261223T164041Z` | Long idle/background hang observation |
| `soak-runs/android-evidence/resilience-20261223T164150Z` | Post-recovery heartbeat restored |

## Findings and follow-ups

1. **False-positive hung-runtime restart after idle (new finding):** the
   supervisor restarted the runtime after 596s and 135s of no bridge activity
   when the device was sitting with the screen off/background. This produced a
   final offline heartbeat and a transient offline state. Investigate under
   R4/R5/R6: determine whether CPU suspend without a `WakeLock`, bridge-event
   delivery, or the 90s hang timer caused the false positive; consider a wake
   lock or a liveness check that does not misclassify idle suspension.
2. **Offline escalation alert needs a longer outage window:** R1 outage was
   six minutes; the escalation loop interval is 300s, so the next poll did not
   run before reconnect. Verify with a 10+ minute window or a staging interval.
3. **Wi-Fi/mobile handoff recovered:** there were transient POST failures
   around the earlier reconnect boundary, but the device recovered and stayed
   online. Keep the R6 network callback/reset recommendation for faster
   recovery.
4. **Process kill recovery works:** `START_STICKY` restored the foreground
   service and `:agent` process; logcat showed the expected unclean-session
   detection.
5. **Force-stop recovery works after user launch:** Android force-stop
   correctly blocks automatic restart; launching the app restored the service.
6. **Reboot recovery works:** `BOOT_COMPLETED` started the service without
   opening the app, and boot count/uptime comparison matched expectations.
7. **Pixel 9 OEM pass still pending:** rerun this section on physical Pixel 9
   when connected via `adb` to capture OEM Doze, boot, and screen-off behavior.

## Test result summary (R1 section 8)

| Result | Count |
|---|---|
| Pass | 9 |
| Fail | 2 |
| Blocked | 3 |
| Total | 14 |
