# Android Manage Access: Details and Limitations

- **Status:** Implemented for the non-root `manage_access` tier (PR #1330).
  Remaining gaps and follow-up areas are documented below for upcoming PRs.
- **Audience:** operators, Android DPC/EMM reviewers, and developers extending
  the Android Manage tier.
- **Related docs:** `docs/android-embedded-agent.md`,
  `docs/agent-permissions-trust-model.md`, `docs/android-device-setup.md`,
  `docs/android-engineer-quickstart.md`, `docs/android-review-guide.md`.

## 1. Authority model

Android does not expose `root_access` and HOMEPOT does not pretend that it
does. The Android Manage tier is an app-level owner consent (`manage_access`)
that authorises the agent to attempt a bounded set of non-root operations.
The operating system still decides whether each operation is allowed based on
the app's role:

| Role | How HOMEPOT obtains it | What it unlocks |
|---|---|---|
| Device admin | User activates HOMEPOT Agent in Android device-admin settings (the agent can post a notification with the activation intent when an operation needs it) | `lock_screen` (`DevicePolicyManager.lockNow`), screen-lock timeout (`setMaximumTimeToLock`) |
| Device owner | Provision on a freshly reset device with no accounts: `adb shell dpm set-device-owner com.homepot.agent/.HomepotDeviceAdminReceiver` | `restart` (reboot), `update_config` brightness through `setSystemSetting` (Android 9+), `set_screen_lock_policy` password policy, `set_app_policy` hide/unhide, `start_program` background app launch, `stop_program` package suspension |
| App-level only | Device owner enables **Monitor** then **Manage** in the User App (`manage_access`) | Permission gate for the supported Manage-tier commands and command history/log visibility |

Missing roles fail the command explicitly with an actionable message; the agent
does not report a false success or silently downgrade a root-gated command.
`manage_access` remains required in addition to the Android role.

Device owner provisioning requires an unprovisioned/factory-reset device on
most builds. Removing HOMEPOT Agent as device owner normally requires
unenrolment/factory reset. Device admin is the legacy Android administration
model and remains available for lock/timeout; device owner is the full managed
device plane.

## 2. Supported Manage-tier commands

All commands below require `manage_access` (the Android mapping in
`ANDROID_MANAGE_ACCESS_COMMANDS` and the Dashboard composer) unless noted.
Desktop/server keeps `root_access` for the same command types.

| Command / template | Android native mechanism | Required role | Behaviour and details |
|---|---|---|---|
| `update_app` / Update User App | `ApkUpdateManager` + `PackageInstaller` | App-level, plus **Install unknown apps** for HOMEPOT Agent and notification permission for background confirmation | Fetches `<backend>/downloads/latest-android.yml`, checks newer version, downloads APK with same-origin redirects, verifies size, SHA-512 (hex or Base64), package name/version, opens system install confirmation. Terminal results use the persisted `ApkResultOutbox`. Only one update/rollback session at a time. |
| `rollback_app` / Roll Back User App | `ApkUpdateManager` + `PackageInstaller` | Same as `update_app` | Fetches `previous-android.yml`, verifies older version, then follows the same install flow. Release builds reject lower-versionCode rollback unless debuggable; use a forward-versioned recovery APK for release rollback. |
| `restart` / Reboot System | `DevicePolicyManager.reboot(admin)` | Device owner | Schedules reboot 5 seconds after acknowledgement so the command result can be reported first. Note: the delayed call catches/logs OS failures (for example an ongoing call), so a device that cannot reboot may already have reported "reboot scheduled". |
| `restart_agent` / Restart Agent | `AgentLifecycleResult.RESTART_REQUESTED` + `AgentSupervisor` | App-level | Returns `restart initiated`; the Python runtime exits with the typed lifecycle result and the Java supervisor respawns it with the normal restart delay. Does not restart the entire Android app or device. |
| `update_config` / Apply Configuration, Update Firmware | `AudioManager`, `DevicePolicyManager.setSystemSetting` or `Settings.System`, shared firmware download/verify helper | Volume: none (normal `MODIFY_AUDIO_SETTINGS` permission). Brightness: device owner on Android 9+ or **Modify system settings** special access. Firmware verification: app-level | See [configuration details](#3-configuration-update_config-details). Keys without an Android action are returned as `unsupported` per key, not silently applied. |
| `set_screen_lock_policy` / Set Screen Lock Policy | `setMaximumTimeToLock` and `setRequiredPasswordComplexity` (Android 12+) or `setPasswordQuality` (older releases) | Timeout: device admin. `require_password`: device owner | See [screen-lock policy details](#4-screen-lock-policy-details). Persists `screen_lock_policy.json` in the app-private files directory. |
| `set_app_policy` / Set App Policy | `DevicePolicyManager.setApplicationHidden` | Device owner | See [app policy details](#5-app-policy-details). Persists `app_policy.json` and tracks packages hidden by HOMEPOT in `shared_prefs/homepot_device_policy.xml`. |
| `start_program` / Start Program | `PackageManager` launch intent (device-owner background launch exemption) | Device owner | Accepts `package` (or resolves a launcher app label/name); unsuspends a package first if HOMEPOT suspended it, then launches its launcher activity. Args are rejected; no `working_dir`/`wait` handling. |
| `stop_program` / Stop Program | `DevicePolicyManager.setPackagesSuspended` | Device owner | Suspends the app package so it cannot launch/run and hides its notifications; Start Program resumes it. Refuses to stop HOMEPOT Agent itself. `force`/`pid` are not used on Android; `package` is required. |
| `run_command_unprivileged` / Direct Connect shell | `/system/bin/sh` in the app sandbox | App-level | Fresh process per entry as the HOMEPOT app UID; no root or elevation; Manage grant required; agent revalidates Manage immediately before execution; 300-second timeout and 64 KiB output cap; full Dashboard Push History and limited User App history. |

The Dashboard composer maps these actions to `manage_access` on Android and
shows **Not Supported** for root-gated commands Android cannot perform.

## 3. Configuration (`update_config`) details

`update_config` is handled by `_apply_config_android` in
`backend/src/homepot/agent/utils/command_poller.py` and the native
`set_volume` / `set_brightness` actions in `NativeActionExecutor`.

| Key | Behaviour | Role / access | Limits |
|---|---|---|---|
| `volume` | Sets `AudioManager.STREAM_MUSIC` from a 0-100 percentage, maps to the stream's indexed steps, and reads back to verify | Normal `MODIFY_AUDIO_SETTINGS` permission (declared in the manifest); no device owner needed | Media stream only (not alarm/ringtone/call streams). Rounded to the device's step count. Read-back mismatch is reported as failed. |
| `brightness` | Sets manual brightness mode and a 1-255 brightness value from a 0-100 percentage, then reads back | Device owner on Android 9+ (`DevicePolicyManager.setSystemSetting`), otherwise `Settings.System.canWrite` special access | On Android 8 device owners need Modify system settings; otherwise the command fails explicitly. Read-back mismatch is reported as failed. Brightness 0 maps to the minimum supported level 1. |
| `url` + `checksum` + `version` (firmware template) | Downloads over http/https (max 100 MB), verifies optional `sha256:<hex>` checksum, reports downloaded/verified metadata, then discards bytes | App-level | Verification only: HOMEPOT never flashes/applies firmware on Android. |
| `hostname`, `log_level`, and other keys | Reported as `unsupported` per key with the platform name | None | No Android implementation yet. Unsupported keys do not fail the overall command if no supported key failed. |

## 4. Screen-lock policy details

`_run_set_screen_lock_policy` delegates Android payloads to the native
`set_screen_lock_policy` action.

- `timeout_minutes` (0-1440):
  - `DevicePolicyManager.setMaximumTimeToLock(admin, minutes * 60_000)`.
  - Requires active device admin with the `force-lock` policy. `0` removes
    the maximum timeout restriction.
  - Missing device admin prompts/returns the activation notification flow.
- `require_password`:
  - Requires device owner.
  - Android 12+ (API 31): `setRequiredPasswordComplexity(LOW)` for true and
    `NONE` for false.
  - Android 8-11: `setPasswordQuality(SOMETHING)` for true and
    `UNSPECIFIED` for false (device admin XML declares `limit-password`).
  - These APIs set minimum policy for future screen-lock changes; they do not
    immediately remove or replace an existing PIN/password/pattern. The UI
    should continue to say "configure screen-lock policy", not "set the
    user's password now".
- Both fields can be combined when the role requirements are met. Validation
  happens in Python and native before applying.

## 5. App policy details

`_run_set_app_policy` validates the mode and app list, normalises entries, and
sends `set_app_policy` to the native action.

- **Modes:** `blocklist` hides the requested packages; `allowlist` hides all
  launchable non-system user apps not on the list.
- **Package resolution:** an entry should use `package` (the default Android
  template now does). Entries without `package` are matched by exact package,
  launcher label, or `name`/`process` against launchable apps. Unresolved
  entries fail before any package is hidden, listing the unknown app names.
- **Hiding:** `DevicePolicyManager.setApplicationHidden(admin, package, true)`
  requires device owner. `false` restores packages HOMEPOT previously hid.
  Hiding removes an app from the launcher and makes it unavailable to the user
  while retaining data; unhiding restores it.
- **Allowlist scope:** system apps are intentionally skipped so the active
  launcher, Settings, System UI, and other system components are not hidden.
  This is app-visibility control, not full kiosk/lock-task mode. The package
  list is therefore "non-system user apps" rather than "everything except the
  allowlist".
- **Protected packages:** the agent refuses to hide HOMEPOT Agent itself, the
  active home/launcher package, and `com.android.systemui`. Other packages the
  OS refuses to hide are returned in `failed` and fail the command explicitly.
- **State:** the set of packages HOMEPOT hid is persisted in
  `shared_prefs/homepot_device_policy.xml` (`hidden_packages`) so later policy
  updates can unhide packages removed from the list, including across agent
  restarts. The policy shape is also persisted to `app_policy.json` in the
  app-private files directory.
- **Not supported:** app installation/uninstallation/update, granting/revoking
  individual runtime permissions, lock-task/kiosk enforcement, and per-app
  data clearing are not part of `set_app_policy` today.

## 6. Monitor-tier commands relevant to Manage workflows

These remain Monitor-tier (`command_execution`), not `manage_access`:

- `lock_screen`: `DevicePolicyManager.lockNow()`; needs active device admin
  with `force-lock`. If no lock type is configured, Android may only sleep the
  device rather than lock it.
- `list_installed_programs`: `PackageManager` query for launcher activities.
  Android 11+ package visibility is satisfied with a manifest `<queries>` entry
  for `MAIN`/`LAUNCHER` instead of `QUERY_ALL_PACKAGES`. Background services,
  libraries, and apps without a launcher icon are not listed. Package names
  from this listing are the intended input for `set_app_policy`,
  `start_program`, and `stop_program`.
- `run_command_unprivileged` / Direct Connect shell is **not** in this
  Monitor-tier list: it is Manage-gated on Android because free-form shell
  access can modify app-private state. See section 2 and
  `docs/android-direct-connect.md`.

## 7. Unsupported commands and why

These commands remain root-gated on Android and the Dashboard shows
**Not Supported** (no dead-end Request Access flow):

| Command(s) | Why Android cannot do it as a normal app | Current behaviour / workaround |
|---|---|---|
| `run_command`, `run_script` | No root/elevated execution and no SYSTEM service equivalent. App sandbox shell already exists as `run_command_unprivileged` | Permission denied (root_access). Do not map root shell commands to Manage; that would downgrade their meaning. |
| `scan_filesystem` | No root filesystem access; only the app sandbox is visible | Permission denied. Use app-private diagnostics or the Manage-gated app-sandbox shell (`run_command_unprivileged` / Direct Connect) for sandbox inspection. |
| `shutdown` | `DevicePolicyManager` exposes `reboot()`, not power-off; `PowerManager.shutdown` is not a public app API | Permission denied. Use `restart` with device owner. |
| `restart_service`, `set_service_state` | Android has no public API for third-party apps/DPC to control arbitrary OS services | Permission denied. Use `restart_agent` for the HOMEPOT foreground agent service, or OEM/EMM tooling for OS services. |
| `set_wifi_policy` | No standard device-owner API for SSID allow/block lists across OEM builds; Wi-Fi configuration is increasingly delegated to EMM/network suggestions | Permission denied and the handler returns an explicit Android-unsupported error. Use Android EMM/MDM for Wi-Fi policy. |
| `bootstrap_winget`, `install_program`, `uninstall_program`, `update_program`, `upgrade_all_programs` | winget is Windows-only; normal Android apps cannot silently install/uninstall/update arbitrary packages. PackageInstaller user confirmation or Play EMM/managed distribution is required | Permission denied. Self-update is `update_app`/`rollback_app`; app lifecycle is `set_app_policy`/`start_program`/`stop_program`. |
| `set_app_policy`/`start_program`/`stop_program` without device owner | DPC APIs require device owner | Explicit device-owner error; command is not reported as success. |

## 8. Current known limitations

1. **Role prerequisite is not shown as a first-class readiness indicator.**
   The agent returns explicit role errors, but runtime status does not yet
   expose `isDeviceAdmin` / `isDeviceOwner` readiness or guide provisioning in
   the Dashboard/User App.
2. **No kiosk/lock-task or full allowlist enforcement.** `set_app_policy`
   hides non-system apps but does not start lock task mode or restrict system
   UI/Settings. A true kiosk allowlist needs `setLockTaskPackages` /
   `setLockTaskFeatures` and an activity/DPC flow.
3. **No managed app installation or uninstallation.** `update_app` only
   updates HOMEPOT Agent itself. Installing/removing third-party apps needs
   PackageInstaller confirmation or Play EMM/managed configurations, which are
   not implemented in the agent yet.
4. **Stop Program is suspension, not force-stop.** Android protects the
   process-control APIs used for force-stop; `stop_program` suspends the
   package and `start_program` resumes it. Suspended apps remain installed.
5. **Service/process control is limited to HOMEPOT's own runtime.**
   `restart_agent` works, but generic OS service control and arbitrary process
   termination are not available without OEM/privileged APIs.
6. **Power control is reboot only.** There is no shutdown API. Reboot is
   acknowledged 5 seconds before the call, and an ongoing call can prevent the
   OS reboot after that acknowledgement.
7. **Configuration coverage is narrow.** Only media volume, brightness, and
   firmware verification are implemented. `hostname`, `log_level`, ringer/
   alarm streams, and other settings are reported `unsupported`.
8. **Brightness depends on Android version and access mode.** Android 9+
   device owner uses `DevicePolicyManager.setSystemSetting`; older device
   owners need Modify system settings, and non-owners always need that special
   access.
9. **Screen-lock password policy applies to future screen locks.** It does not
   immediately replace an existing PIN/password, and device admin password
   policy is legacy on newer Android releases (device owner is required here).
10. **Wi-Fi, certificates, VPN, and network policy are out of scope.** There
    is no standard cross-OEM DPC API for SSID allow/block lists; these remain
    EMM responsibilities.
11. **App launch depends on device-owner background launch exemption.**
    `start_program` requires device owner to reliably launch from the
    background; otherwise Android 10+ background activity launch restrictions
    can block it.
12. **Policy cleanup on unpair is incomplete.** Local unpair cleanup removes
    credentials/runtime state files and logs, but it does not currently unhide
    packages previously hidden by `set_app_policy` or delete
    `app_policy.json` / `screen_lock_policy.json`. Hidden-app state also
    persists at the OS level until a later policy update or manual/admin
    restoration. Dashboard history remains the audit source.
13. **Android support bundle slice is baseline parity.** `collect_support_bundle`
    now includes app-private logs and persisted policy files, native Android
    metrics, and a battery snapshot. Richer native role/permission snapshots
    can be added later if operators need them in the bundle.
14. **OEM/enterprise variations.** Some OEM builds restrict background
    activity, hide packages differently, or require EMM provisioning for
    policy features; failures are reported explicitly but may vary by device.

## 9. Follow-up areas for upcoming PRs

The next PRs can address the limitations above in focused slices:

1. **Role readiness and onboarding:** expose device-admin/device-owner state
   in agent status, User App/Device Details, and actionable remediation hints
   (including device-owner provisioning guidance).
2. **Kiosk/lock-task allowlist:** add dedicated device-owner policy support
   for `setLockTaskPackages` / `setLockTaskFeatures` rather than overloading
   app hiding, with explicit exit/recovery rules.
3. **Managed app distribution:** integrate PackageInstaller confirmation and/
   or Play EMM/managed configurations for install/uninstall/update workflows,
   keeping the existing self-update path separate.
4. **Policy breadth:** add user restrictions and DevicePolicyManager policies
   that Android supports in device-owner mode (for example app permission
   policy, keyguard/feature restrictions, certificate/CA or network policies
   where a standard API exists).
5. **Configuration breadth:** add supported Android settings (for example
   stream-specific volume, screen timeout) and document permanently
   unsupported desktop keys.
6. **Power/process hardening:** pre-check call state before reboot, improve
   delayed reboot reporting, and evaluate OEM/privileged approaches only where
   explicitly supported by the deployment.
7. **Android support bundle parity:** baseline bundle includes app-private
   logs/policies, native metrics, and battery status; add richer native
   permission/role snapshots if needed.
8. **Service/agent controls:** expand safe HOMEPOT-owned agent/service controls
   without claiming generic OS service management.
9. **Unpair/cleanup hardening:** define whether unpair restores hidden packages
   and clears policy artefacts, with explicit operator confirmation where
   restoring apps could conflict with device policy.

## 10. Verification

Automated coverage for the current implementation:

- `backend/tests/test_android_manage_commands.py`: native bridge payloads,
  failure propagation, policy persistence, Android audit descriptions.
- `backend/tests/test_android_permission_denial.py`,
  `tests/test_agent_command_polling.py`, `tests/test_device_commands.py`,
  `tests/test_ai_execution.py`: permission mapping, API queueing, AI policy.
- `frontend/src/pages/Device/PushReview.test.jsx`: composer Manage mapping
  and Not Supported states.
- Android CI: `lintDebug`, `testDebugUnitTest`, APK content/permission
  assertions, instrumented emulator tests, and release-variant smoke tests.

Real-device evidence still to capture on target hardware: device-owner reboot,
brightness/password/app-policy role failures on OEM firmware, background app
launch/suspension, and signed self-update on a production signing key.
