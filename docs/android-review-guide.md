# Android User App Review Without a Device

This guide prepares the first Android device test of the HOMEPOT User App. It
divides the work into what can be verified from a laptop before the device
arrives (blind review plus emulator rehearsal) and what must be recorded on the
real device using `docs/test-results/android-device-template.md`.

> **Status:** Draft for the first Android test.
> **Companion:** `docs/test-results/android-device-template.md`.

## 1. What can and cannot be reviewed without Android hardware

| Area | Without hardware | On the real Android device |
|---|---|---|
| Backend OS classification and capability map | Yes (unit tests and Android emulator) | Confirm reported `os_details` and derived fields |
| Device enrollment, heartbeat, telemetry, commands | Yes (Android POS emulator) | Yes |
| Permission gating (including `root_access` being unsupported) | Yes (emulator and unit tests) | Yes |
| User App SetupWizard Android detection and onboarding | Yes (Vitest and mobile browser UA) | Yes |
| Android native OS actions (volume, brightness, lock, battery) | No | Yes |
| Push delivery over FCM | No (simulated pending-queue wake-up) | Yes |
| Background execution, Doze, notifications | No | Yes |
| Credential storage (Android Keystore) | No (placeholder falls back to simulation) | Yes, record actual behaviour |
| APK install, update, and packaging | No (no Android shell in this repo) | Yes |

## 2. Current Android path in the repository

- **Backend taxonomy:** Android is a first-class OS family (`android`). Roles
  `pos`, `self_service_kiosk`, `kitchen_display`, `tablet`, `scanner`, and
  `other` are supported in `agent` mode on Android (`docs/device-taxonomy.md`).
- **Capabilities:** Android derives `root_access: false` and
  `command_execution`, `process_monitoring`, `filesystem_access`, and
  `network_monitoring: true` (`backend/src/homepot/app/schemas/os_capabilities.py`).
- **Push channel:** Android derives `fcm` as its push channel.
- **EOL data:** Android 13 is listed as end-of-life from 2026-08-01; Android 14
  from 2027-08-01 (`backend/src/homepot/app/utils/os_eol.py`).
- **Android POS emulator:** `emulators/android_pos_emulator.py` uses Android 14
  identity, reports no root access, registers a synthetic FCM token, and pulls
  pending push wake-ups and commands from the backend.
- **User App shell:** the repository ships the Electron desktop shell. The React
  UI detects Android in `SetupWizard.tsx` (via `navigator.userAgentData` or the
  user-agent string), defaults the device type to a POS terminal for Android,
  and includes an `Android POS` emulator profile.
- **No native Android wrapper in this repository:** there is no Capacitor
  project or APK build pipeline under `user_app/`. `docs/user-app-frontend-guide.md`
  still lists Capacitor wrapping as upcoming. Confirm with the partner how the
  Android app is delivered and where its shell source lives.
- **Credential storage:** `user_app/src/services/credentialStorage.ts` treats
  `AndroidKeystore` as a placeholder and falls back to `SimulationStorage`.
- **FCM provider:** `backend/src/homepot/push_notifications/factory.py` attempts
  to register an `fcm_android` provider, but the module does not exist yet.
  Command wake-ups are still persisted to the pending-push queue, and HTTP
  polling is the delivery baseline.

## 3. Blind review checklist (do before the device test)

### 3.1 Delivery method

- [ ] Confirm whether the Android User App is an APK, a Capacitor shell, a
      partner-native app, or the React UI in a mobile browser.
- [ ] If an APK or shell exists, obtain the build pipeline and source location.
      This repository cannot review an Android shell it does not contain.
- [ ] Record the answer in the test-results environment table.

### 3.2 Identity and classification

- [ ] Verify the device reports `os_details` beginning with `Android` (for
      example `Android 14`).
- [ ] If a Python agent runs under Termux or similar on Android,
      `platform.system()` reports `Linux`, not `Android`. That would classify
      the device as Linux and grant the Linux capability map (including
      `root_access: true`). Treat this as a high-risk check.
- [ ] Verify `os_family = android` and `management_mode = agent` on the device
      record.

### 3.3 Permissions and capabilities

- [ ] Confirm `root_access` is `false` / not supported for the Android device.
- [ ] Confirm the Monitor and Manage toggles do not attempt Windows elevation
      or service installation. In the Electron shell this is guarded by
      `window.electronAPI?.elevation`; in a Capacitor or browser shell there is
      no Electron bridge, so elevation calls are skipped.
- [ ] Confirm root-gated commands fail cleanly with a permission-denied message
      rather than crashing or appearing successful:
      `restart`, `shutdown`, `run_command`, `run_script`, `update_config`,
      `scan_filesystem`, `install_program`, `uninstall_program`,
      `update_program`, `upgrade_all_programs`, `start_program`, `stop_program`,
      `restart_service`, `set_service_state`, `restart_agent`, `update_app`,
      `rollback_app`, and policy commands.
- [ ] Confirm allowed commands work: `health_check`, `list_processes`,
      `list_connections`, `list_drives`, `get_system_info`, `get_battery_status`,
      `list_installed_programs`, `network_test`, `run_command_unprivileged`,
      `notify_user`, `lock_screen`, `tail_system_log`, `list_sessions`,
      `collect_support_bundle`, `disk_cleanup`, `set_battery_alert`.

### 3.4 Push and delivery

- [ ] Confirm the device record has `push_channel = fcm` and a push token.
- [ ] Because `fcm_android` is not implemented, do not fail the test if a
      command is delivered by HTTP polling or a pending wake-up rather than a
      native FCM notification. Record whether FCM wake-up arrived.
- [ ] Verify `GET /api/v1/push/pending` and the push log if commands appear
      delayed.

### 3.5 Storage and logs

- [ ] Record whether credentials persist across app restarts and where they are
      stored. The current Android path falls back to `SimulationStorage`; this
      is a security review item.
- [ ] Confirm no Windows paths (`%PROGRAMDATA%`, `homepot-ctl.ps1`, service
      registration) appear or are attempted on Android.

### 3.6 Automated checks (pass locally, 2026-12-17)

```bash
# Backend OS capability, parity, and taxonomy tests: 59 passed
cd backend
../.venv/bin/python -m pytest \
  tests/test_pos_emulator_os_capabilities.py \
  tests/test_os_capabilities_parity.py \
  tests/test_os_family.py \
  -n 0 -p no:cacheprovider --no-cov -q

# User App Android detection and claim tests: 28 passed
cd user_app
npx vitest run src/test/setupWizard.test.tsx src/test/claimDevice.test.tsx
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
   `android`, management mode `agent`, capabilities with `root_access` disabled,
   and push channel `fcm`.
6. Queue both an allowed command (`health_check`, `list_processes`) and a
   root-gated command (`restart`, `run_command`). The allowed commands should
   complete; root-gated commands should be denied with a permission message.
7. Confirm the emulator receives the pending push wake-up and polls commands.
8. Clean up the rehearsal device after the test.

Optional UI check on the laptop: run the User App dev server and use the
browser device toolbar with an Android user agent to confirm the SetupWizard
pre-selects Android and the POS device type.

## 5. Device-side checks to record tomorrow

Record results in `docs/test-results/android-device-template.md`. The highest
value checks are:

1. Device Details shows `Android <version>` and the dashboard derives the
   Android capability map (`root_access` not granted).
2. SetupWizard detects Android and selects the POS device type.
3. Enrollment, heartbeat, telemetry, and Live Logs are populated.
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
| No Capacitor/Android shell in this repository | Shell cannot be reviewed here | Delivery method and source of the Android build |
| `fcm_android` provider not implemented | Native FCM wake-up may not fire | Whether command arrives via polling or pending queue |
| Android Keystore is a placeholder | Credentials fall back to simulation storage | Persistence and storage location across restarts |
| Python `platform.system()` reports `Linux` on Android | Device could be misclassified as Linux with `root_access` | `os_details`, `os_family`, and capabilities in the device record |
| Android 13 is past its listed EOL date | Dashboard may show an EOL warning | Device Android version |
