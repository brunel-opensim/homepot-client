# Android Device Testing — Brunel Device 013 (Resilience Follow-up)

Focused resilience pass for `docs/android-resilience-plan.md` on app/agent
`0.3.64`. This is the follow-up to the `0.3.63` baseline report in
`docs/test-results/android-brunel-2026-12-23.md`. The full device template
`docs/test-results/android-device-template.md` remains the checklist for
non-resilience sections.

## Test environment

| Field | Value |
|-------|-------|
| Device ID | `DEVICE-YXSK-5TZB-HKP9` |
| Device Name | Brunel Device 013 |
| Site | Test Site (`SITE-W545-2BK3`) |
| OS | Android 17 (SDK 37) |
| Device Model | `sdk_gphone64_arm64` (Android 17 emulator, serial `emulator-5554`) |
| Android App Version | 0.3.64 (versionCode 364, debuggable) |
| Agent Version | 0.3.64 |
| Push | `fcm`, token registered |
| Delivery Method | Local debug-signed Android 17 emulator |
| Tester | Automated resilience evidence pass |
| Date | 2026-12-24 |
| Dashboard URL | https://homepot.cabera.com |
| Repository commit | `2c1ae491` (main after version bump to 0.3.64) |
| Server deployment | `https://homepot.cabera.com` at `2c1ae491`, version `0.3.64` |

Permissions before the pass: Monitor and Manage both granted
(`command_execution`, `process_monitoring`, `filesystem_access`,
`network_monitoring`, `manage_access`); `root_access` remains unsupported on
Android.

Note: the physical Pixel 9 was not connected to `adb` during this pass; the
connected device was the Android 17 emulator reported above. Results cover the
runtime and server behavior, not Pixel 9 OEM firmware or OEM Doze behavior.

Raw evidence snapshots are under the git-ignored
`soak-runs/android-evidence/` directory. Only reviewed findings are recorded
here; no credentials, tokens, or screenshots containing secrets are committed.

## Section 8: Offline, Background and Resilience

| # | Test | Expected | Pass/Fail | Notes |
|---|------|----------|-----------|-------|
| 8.1 | Disconnect network → device shows offline after threshold | Dashboard offline after stale threshold | Pass | Airplane mode enabled at 14:42:18 UTC with `Active default network: none`. Last heartbeat was 14:42:01; final outage snapshot at 14:48:04 showed heartbeat age 6m04s, past the 300s threshold. Main process and `:agent` process stayed alive. Evidence: `resilience-20261224T144223Z`, `resilience-20261224T144804Z`. |
| 8.2 | Reconnect network → online and queued payloads flush | Online; queued commands complete without duplicates | Pass | `health_check` `0ae4f0fb-2d9d-422c-a750-503d934cec08` queued while offline at 14:42:27 (`pending`); airplane mode disabled at 14:48:09; command acknowledged at 14:48:13.313 and completed at 14:48:13.644; only one command row existed; heartbeat recovered at 14:48:23 with the same `:agent` PID 6017. Evidence: `resilience-20261224T144804Z`, `resilience-20261224T144825Z`. |
| 8.3 | Offline escalation alert created after 5 min | Warning alert in Alerts | Blocked | No connectivity escalation alert was observed during the 6-minute outage window. The escalation loop polls every 300s and did not land a pass between the 5-minute threshold and reconnect. Needs a longer outage window or a test-environment shorter interval. |
| 8.4 | Wi-Fi to mobile-data handoff | At most one missed heartbeat/poll; automatic recovery | Not run | Wi-Fi/mobile handoff was not exercised in this pass. |
| 8.5 | Screen off / device sleeps → wakes → reconnects | Heartbeat resumes; record FCM/network wake marker and HTTP reset recovery | Pass | Screen off, restricted bucket 45, forced deep idle; `health_check` `18cc91d3-3da1-441b-8994-bd4af527967c` was acknowledged at 14:50:14.641 and completed at 14:50:14.953 after `HomepotFcmService: FCM push payload received` at 14:50:12.195. After ~5 minutes screen-off, wake/restore returned to bucket 10 and `ACTIVE` with the same main PID 16331 and `:agent` PID 16362, no supervisor hung-runtime restart, and `agent_restart_count` stayed 3. Evidence: `doze-20261224T144958Z`, `doze-20261224T145006Z`, `doze-20261224T145521Z`, `doze-20261224T145530Z`. |
| 8.6 | Battery optimisation / Doze observed | Document effect on heartbeat and polling | Pass | Device entered `mState=IDLE`, `mLightState=OVERRIDE`, `mScreenOn=false`, standby bucket 45. FCM wake delivered the queued command while idle; heartbeat/task health remained healthy and restored to `ACTIVE`/bucket 10 after wake. Evidence: `doze-20261224T145006Z`, `doze-20261224T145521Z`, `doze-20261224T145530Z`. |
| 8.7 | App in background | Heartbeat continues or document background restriction | Pass | During ~5 minutes screen-off/deep idle the foreground service and `:agent` process stayed present, PIDs were unchanged, and no false-positive hang restart occurred on `0.3.64`. Evidence: `doze-20261224T145521Z`, `doze-20261224T145530Z`. |
| 8.8 | Ordinary process kill → service restarts | `START_STICKY`/service recreation returns runtime and heartbeat; Application Events records unclean-shutdown recovery | Pass | Killed `com.homepot.agent:agent` PID 6017 with `run-as ... kill -9` at 14:48:41 UTC. ActivityManager scheduled restart in 1362ms and started PID 15717; foreground service restored; logcat showed `Previous session ended unexpectedly (unclean shutdown detected)`; heartbeat returned at 14:48:53; `agent_restart_count` changed 1 to 2 and task health stayed true. Evidence: `resilience-20261224T144856Z`. |
| 8.9 | Force-stop app | Stopped state documented; no automatic restart or FCM/network wake until user launch; offline after threshold; UI launch events visible after relaunch | Pass | `am force-stop com.homepot.agent` at 14:49:15 removed main and `:agent` processes and the service; no process/service remained. Relaunching `MainActivity` at 14:49:28 restored main PID 16331 and `:agent` PID 16362, foreground service, heartbeat at 14:49:44, and `agent_restart_count` 2 to 3. Evidence: `resilience-20261224T144917Z`, `resilience-20261224T144934Z`. |
| 8.10 | Hung runtime | Watchdog force-stops and restarts; Application Events records restart reason; or record JVM test coverage if not device-testable | Partial | JVM `AgentSupervisorTest` coverage remains the direct hung-runtime test. The `0.3.64` on-device screen-off/Doze pass did not trigger a false-positive hang restart; deliberate forced hang via a debug hook was not run in this pass. |
| 8.11 | Reboot/unlock without opening app | Service and agent return online after first unlock; locked interval not counted; record OEM restriction and confirm direct boot is not claimed | Pass | Rebooted emulator at 14:59:32 UTC; `sys.boot_completed=1` at 14:59:41; without opening the app, main PID 3231 and `:agent` PID 3318 returned at 14:59:45 with foreground service and `code:BOOT_COMPLETED` start. Boot count changed 1 to 2, uptime reset, heartbeat/telemetry returned at 15:00:03, push token and credentials persisted, `agent_restart_count` 3 to 4. Evidence: `reboot-20261224T150001Z`. |
| 8.12 | App update/package replacement | Enabled agent restarts via `MY_PACKAGE_REPLACED` without opening app; credentials persist; disabled agent stays stopped | Blocked | No newer signed candidate APK matching the installed signing key was installed during this pass; validate in the separate update phase with a newer production-signed candidate. |
| 8.13 | Server unavailable, device network up | Logs Local Agent strip shows Healthy while Backend Unreachable; Application Events/notification distinguish local health from backend; queue flushes on recovery | Blocked | Production backend was not disrupted; requires a staging/test backend or controlled host block. |
| 8.14 | Interrupted command or device reboot | Terminal state or documented fire-and-forget; no duplicate execution | Pass | Offline `health_check` stayed pending and completed once after reconnect (14:48:13), with one command row; Doze `health_check` also completed once (14:50:14). Evidence: `resilience-20261224T144804Z`, `resilience-20261224T144825Z`, `doze-20261224T145521Z`. |

## Evidence index

| Snapshot / artifact | Purpose |
|---|---|
| `soak-runs/android-evidence/baseline-20261224T144140Z` | Online baseline with app/runtime/APK signature evidence |
| `soak-runs/android-evidence/resilience-20261224T144223Z` | Airplane mode enabled, active default network none |
| `soak-runs/android-evidence/resilience-20261224T144804Z` | Final outage snapshot after 6m04s without heartbeat |
| `soak-runs/android-evidence/resilience-20261224T144825Z` | Recovered after network restore; command completed once |
| `soak-runs/android-evidence/resilience-20261224T144856Z` | After ordinary `:agent` process kill and service restart |
| `soak-runs/android-evidence/resilience-20261224T144917Z` | Force-stopped: no main/agent process or service |
| `soak-runs/android-evidence/resilience-20261224T144934Z` | Relaunched `MainActivity`; service and agent restored |
| `soak-runs/android-evidence/doze-20261224T144958Z` | Pre-Doze baseline (ACTIVE, bucket 10) |
| `soak-runs/android-evidence/doze-20261224T145006Z` | Screen off, restricted bucket 45, forced deep IDLE |
| `soak-runs/android-evidence/doze-20261224T145521Z` | Final idle snapshot after ~5 minutes |
| `soak-runs/android-evidence/doze-20261224T145530Z` | Restored: ACTIVE, bucket 10, screen on |
| `soak-runs/android-evidence/reboot-20261224T150001Z` | Reboot/unlock recovery without opening the app |

## Reproducibility commands

Run the device commands from a workstation with `adb`; run server commands
through `ssh demouser@homepot.cabera.com` from the deployed checkout
`/var/www/homepot.cabera.com`.

### 1. Baseline evidence

```bash
adb devices -l
python3 tools/android-device-evidence.py \
  --phase baseline \
  --label brunel-013 \
  --with-ui \
  --verify-signature
```

Server check (no secrets printed):

```bash
cd /var/www/homepot.cabera.com
./scripts/query-db.sh sql "
SELECT device_id, name, lifecycle_state, status, health_state,
       device_permissions, capabilities, last_seen, last_heartbeat_at,
       agent_uptime_seconds, agent_restart_count,
       config->>'agent_version' AS agent_version,
       config->'task_health' AS task_health
FROM devices
WHERE device_id = 'DEVICE-YXSK-5TZB-HKP9';"
./scripts/query-db.sh sql "
SELECT timestamp, cpu_percent, memory_percent, disk_percent, provenance
FROM device_metrics
WHERE device_id = 71
ORDER BY timestamp DESC
LIMIT 3;"
```

### 2. Queue a harmless test command through the production API

This uses the server-only gitignored `scripts/seed-users.env`; the password is
never printed or committed. Example queues a `health_check` and prints its ID:

```bash
cd /var/www/homepot.cabera.com
set -euo pipefail
source scripts/seed-users.env
entry="${HOMEPOT_SEED_USERS[0]}"
email="$(printf "%s" "$entry" | cut -d: -f2)"
password="$(printf "%s" "$entry" | cut -d: -f3)"
payload="$(python3 -c "import json,sys; print(json.dumps({\"email\": sys.argv[1], \"password\": sys.argv[2]}))" "$email" "$password")"
login="$(curl -fsS -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H "Content-Type: application/json" -d "$payload")"
token="$(printf "%s" "$login" | python3 -c "import json,sys; print(json.load(sys.stdin)[\"data\"][\"access_token\"])")"
curl -fsS -X POST \
  http://127.0.0.1:8000/api/v1/devices/DEVICE-YXSK-5TZB-HKP9/commands \
  -H "Authorization: Bearer $token" \
  -H "Content-Type: application/json" \
  -d '{"command_type":"health_check","payload":{}}'
```

### 3. Network loss and reconnect

```bash
# Enable airplane mode and confirm no active network
adb -s emulator-5554 shell cmd connectivity airplane-mode enable
sleep 5
adb -s emulator-5554 shell settings get global airplane_mode_on
adb -s emulator-5554 shell dumpsys connectivity | grep -m 1 "Active default network"

python3 tools/android-device-evidence.py \
  --phase resilience --label brunel-013-outage-start

# Queue health_check while offline (see helper above):
# command_id 0ae4f0fb-2d9d-422c-a750-503d934cec08
sleep 330

python3 tools/android-device-evidence.py \
  --phase resilience --label brunel-013-outage-final

# Verify stale heartbeat and pending command
./scripts/query-db.sh sql "
SELECT last_heartbeat_at, now() - last_heartbeat_at AS heartbeat_age
FROM devices WHERE device_id = 'DEVICE-YXSK-5TZB-HKP9';"
./scripts/query-db.sh sql "
SELECT command_id, status, created_at, sent_at, executed_at
FROM device_commands
WHERE command_id = '0ae4f0fb-2d9d-422c-a750-503d934cec08';"

# Restore network
adb -s emulator-5554 shell cmd connectivity airplane-mode disable
sleep 5
adb -s emulator-5554 shell settings get global airplane_mode_on
adb -s emulator-5554 shell dumpsys connectivity | grep -m 1 "Active default network"
```

Poll the command until terminal, then verify one row/one completion:

```bash
for i in $(seq 1 18); do
  ./scripts/query-db.sh sql "
    SELECT status, sent_at, executed_at
    FROM device_commands
    WHERE command_id = '0ae4f0fb-2d9d-422c-a750-503d934cec08';"
  sleep 5
done
python3 tools/android-device-evidence.py \
  --phase resilience \
  --label brunel-013-recovered \
  --previous soak-runs/android-evidence/baseline-20261224T144140Z
```

### 4. Ordinary process kill

```bash
pre_pid=$(adb -s emulator-5554 shell pidof com.homepot.agent:agent | tr -d '\r')
adb -s emulator-5554 shell run-as com.homepot.agent kill -9 "$pre_pid"
sleep 2
adb -s emulator-5554 shell pidof com.homepot.agent
adb -s emulator-5554 shell pidof com.homepot.agent:agent
adb -s emulator-5554 shell ps -A | grep -E "com.homepot.agent(:agent)?$"
adb -s emulator-5554 shell dumpsys activity services com.homepot.agent \
  | grep -E "HomepotAgentService|isForeground|app=ProcessRecord"
adb -s emulator-5554 shell logcat -d -t 800 \
  | grep -iE "unclean|Previous session|HomepotAgentService|AgentRuntime|restart"
python3 tools/android-device-evidence.py \
  --phase resilience \
  --label brunel-013-process-kill \
  --previous soak-runs/android-evidence/resilience-20261224T144825Z
```

### 5. Force-stop and relaunch

```bash
adb -s emulator-5554 shell am force-stop com.homepot.agent
sleep 2
adb -s emulator-5554 shell pidof com.homepot.agent
adb -s emulator-5554 shell pidof com.homepot.agent:agent
python3 tools/android-device-evidence.py \
  --phase resilience --label brunel-013-force-stopped

adb -s emulator-5554 shell am start -n com.homepot.agent/.MainActivity
sleep 5
adb -s emulator-5554 shell pidof com.homepot.agent
adb -s emulator-5554 shell pidof com.homepot.agent:agent
python3 tools/android-device-evidence.py \
  --phase resilience \
  --label brunel-013-relaunched \
  --previous soak-runs/android-evidence/baseline-20261224T144140Z
```

### 6. Screen-off and Doze

```bash
adb -s emulator-5554 shell dumpsys deviceidle | grep -E "mState=|mLightState="
adb -s emulator-5554 shell am get-standby-bucket com.homepot.agent
python3 tools/android-device-evidence.py \
  --phase doze --label brunel-013-pre-doze

adb -s emulator-5554 shell input keyevent KEYCODE_SLEEP
sleep 2
adb -s emulator-5554 shell am set-standby-bucket com.homepot.agent restricted
adb -s emulator-5554 shell dumpsys deviceidle force-idle
sleep 5
adb -s emulator-5554 shell dumpsys deviceidle \
  | grep -E "mState=|mLightState=|mScreenOn=|mNetworkConnected="
adb -s emulator-5554 shell am get-standby-bucket com.homepot.agent
python3 tools/android-device-evidence.py \
  --phase doze --label brunel-013-doze-start

# Queue health_check while idle (see helper above):
# command_id 18cc91d3-3da1-441b-8994-bd4af527967c
sleep 300

python3 tools/android-device-evidence.py \
  --phase doze --label brunel-013-doze-final

# Restore device state
adb -s emulator-5554 shell input keyevent KEYCODE_WAKEUP
adb -s emulator-5554 shell am set-standby-bucket com.homepot.agent active
adb -s emulator-5554 shell dumpsys deviceidle unforce
sleep 5
adb -s emulator-5554 shell am get-standby-bucket com.homepot.agent
adb -s emulator-5554 shell dumpsys deviceidle \
  | grep -E "mState=|mLightState=|mScreenOn=|mNetworkConnected="
python3 tools/android-device-evidence.py \
  --phase doze \
  --label brunel-013-doze-restored \
  --previous soak-runs/android-evidence/doze-20261224T144958Z
```

### 7. Reboot/unlock recovery

```bash
adb -s emulator-5554 reboot
adb -s emulator-5554 wait-for-device
# Wait until: adb shell getprop sys.boot_completed == 1
adb -s emulator-5554 shell getprop sys.boot_completed
adb -s emulator-5554 shell settings get global boot_count
adb -s emulator-5554 shell pidof com.homepot.agent
adb -s emulator-5554 shell pidof com.homepot.agent:agent
adb -s emulator-5554 shell ps -A | grep -E "com.homepot.agent(:agent)?$"
adb -s emulator-5554 shell dumpsys activity services com.homepot.agent \
  | grep -E "HomepotAgentService|isForeground|app=ProcessRecord"
python3 tools/android-device-evidence.py \
  --phase reboot \
  --label brunel-013-reboot \
  --previous soak-runs/android-evidence/doze-20261224T145530Z
```

### 8. Total restoration/server verification

```bash
adb -s emulator-5554 shell settings get global airplane_mode_on
adb -s emulator-5554 shell am get-standby-bucket com.homepot.agent
./scripts/query-db.sh sql "
SELECT device_id, name, lifecycle_state, status, health_state,
       last_heartbeat_at, now() - last_heartbeat_at AS heartbeat_age,
       agent_uptime_seconds, agent_restart_count,
       config->>'agent_version' AS agent_version,
       config->'task_health' AS task_health
FROM devices
WHERE device_id = 'DEVICE-YXSK-5TZB-HKP9';"
./scripts/query-db.sh sql "
SELECT created_at, event_type, description
FROM audit_logs
WHERE device_id = 71
ORDER BY created_at DESC
LIMIT 8;"
./scripts/query-db.sh sql "
SELECT timestamp, severity, status, category, title
FROM alerts
WHERE device_id = 'DEVICE-YXSK-5TZB-HKP9'
ORDER BY timestamp DESC
LIMIT 5;"
```

## Findings and follow-ups

1. **Doze false-positive hang restart did not reproduce on 0.3.64:** the
   previous `0.3.63` report observed false hung-runtime restarts after long
   screen-off idle (596s/135s). This `0.3.64` pass kept the same main PID 16331
   and `:agent` PID 16362 through ~5 minutes of forced deep idle and wake, with
   `agent_restart_count` unchanged at 3 and task health true. A longer idle
   soak remains useful to match the earlier 10-minute window.
2. **Offline escalation alert still not observed:** the 6-minute outage crossed
   the 300s offline threshold but the 300s escalation loop did not land an
   alert before reconnect. Needs a longer outage window or a shorter test
   interval.
3. **Wi-Fi to mobile-data handoff was not run:** run it separately with
   `svc wifi disable` while mobile data is active and capture the network
   transition snapshots.
4. **Update/package replacement remains blocked:** needs a newer signed APK
   matching the installed signing key and the `MY_PACKAGE_REPLACED` path.
5. **Server-unavailable behavior remains blocked:** needs a staging backend or a
   controlled host block; production was not disrupted.
6. **Physical Pixel 9 OEM validation still pending:** this report covers the
   Android 17 emulator (`emulator-5554`) only. Repeat Doze, reboot/lock-screen,
   and FCM behavior on the physical Pixel 9 when connected to `adb`.
