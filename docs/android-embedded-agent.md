# Embedded Python Agent for Android

- **Status:** Implemented slices 1 through 4M. Keystore storage, native
  actions, FCM wake-ups, boot gating, battery settings help, UI integration,
  in-app APK update, the separate `:agent` process with IPC, and optional
  Android release signing support are in place. Rollback is initiated from the
  Dashboard only, not from User App Settings.
- **Goal:** run the HOMEPOT agent on an Android device inside the User App APK,
  without Termux, a user-installed Python, or a repository checkout.
- **Companions:** `docs/android-manage-capabilities.md`,
  `docs/android-device-setup.md`, `docs/android-review-guide.md`,
  `docs/android-resilience-plan.md`,
  `docs/user-app-trust-and-elevation.md`,
  `docs/device-boot-resilience-service.md`.

## 1. What is implemented

The debug-signed APK embeds CPython 3.13 through Chaquopy and stages only the
runtime kernel needed by `homepot.agent` (`httpx`, `psutil`, and
`platformdirs`). The full FastAPI backend, SQLAlchemy models, CLI, and test
packages are not packaged.

Implemented runtime features:

- a foreground service (`HomepotAgentService`, type `specialUse`) owned by a
  Java supervisor with crash backoff, hang detection, intentional-stop
  handling, and typed lifecycle results;
- a Capacitor plugin (`HomepotAgent`) for start, stop, status, cleanup, Python
  runtime verification, secure credential storage, and battery-settings help;
- registration, heartbeat, telemetry, live logs, alerts, pending-command
  polling, command results, and the file-backed retry queue using the same
  Python agent implementation as desktop;
- an Android identity that reports `Android <release>` rather than `Linux`,
  with `os_family=android`, `root_access=false`, and `manage_access=true` on
  the backend;
- FCM token acquisition/refresh, data-only wake-ups, visible push
  notifications, and explicit polling fallback status;
- a request-response native action bridge for notifications and battery
  status, used by commands, status snapshots, and telemetry;
- Keystore-backed AES-GCM encryption for managed credentials and configuration
  in the native store shared by the WebView and Python;
- opt-in boot start and a helper that opens the system battery-optimization
  settings list;
- native APK update/rollback: feed check (hex or Base64 SHA-512), same-origin
  redirect validation, size/checksum/package metadata verification,
  PackageInstaller confirmation (direct when visible, otherwise a notification),
  durable terminal command result delivery, and active-session busy tracking
  across process restarts (requires Android's "Install unknown apps"
  permission and notification permission for background confirmation).

The React UI is wired to the plugin on native Android: SetupWizard starts the
agent after provisioning, DeviceInfo offers the Update app action, and
AppProvider listens for the remote-unpair event. HomeDashboard and DeviceInfo
do not render an in-app Agent Runtime card, start/stop controls, or battery
settings button, keeping Android UI parity with desktop. Rollback is a managed
Dashboard action and is not offered in User App Settings. Runtime status (heartbeat, uptime, restart count, and
push channel) is reported to the backend and shown on the Dashboard Device
Details page; battery optimization is adjusted in Android system settings. The
old "no agent yet" note is replaced by factual runtime guidance and remains
visible until real-device heartbeat/telemetry evidence is recorded.

## 2. Architecture

```
Main process (WebView/UI)
  React UI in Capacitor WebView (https://localhost)
        |
        | Capacitor plugin: HomepotAgent
        v
  MainActivity / HomepotAgentPlugin
        |-- AgentRuntimeManager proxy (control provider IPC + event broadcasts)
        |-- AgentStoreProvider (Keystore-backed SharedPreferences host)
        |-- BootReceiver (BOOT_COMPLETED / MY_PACKAGE_REPLACED -> starts :agent service)
        `-- HomepotFirebaseMessagingService (FCM token/wake/notification)
                |
                | ContentProvider IPC / package-scoped broadcasts
                v
:agent process
  HomepotAgentService (foreground service, specialUse, START_STICKY)
        |-- AgentSupervisor (pure Java: backoff, crash budget, hang check)
        |-- PythonRuntimeHost (Chaquopy background thread)
        |     `-- staged homepot.agent runtime
        |           |-- registration, heartbeat, telemetry, alerts
        |           |-- command polling, permission re-check, retry queue
        |           `-- android_bridge events/actions
        |-- NativeActionExecutor (notifications, battery, APK update/rollback)
        |-- ApkUpdateManager / ApkInstallReceiver / ApkResultOutbox
        `-- AgentControlProvider (non-exported IPC surface for the main process)
```

The service, Python runtime, APK updater/result receivers, and `:agent`
control provider are declared with `android:process=":agent"`. The main
process owns the WebView, plugin, FCM service, boot receiver, and credential
storage provider. `AgentConfigStore` detects the `:agent` process and routes
reads/writes through the non-exported `AgentStoreProvider` so SharedPreferences
and Keystore access stay in one process. Status/event updates flow back to the
main process as package-scoped broadcasts; push wake-ups/tokens and control
calls flow to `:agent` through `AgentControlProvider`. Both directions use
unstable `ContentProviderClient` calls closed per request so a provider process
crash is reported explicitly instead of killing the caller process. Firebase
initialization and push availability probing stay in the main process; the
proxy stamps the main-process push capability onto agent status snapshots.
`:agent` queries the main-process provider for authoritative activity
visibility before showing an APK install confirmation, so a recreated agent
process sees the resumed activity correctly.

Trade-offs: the split isolates the WebView/UI process from Python/Chaquopy
memory and native crashes and keeps the service alive independently of the
activity. The cost is extra Binder/ContentProvider IPC for credentials and
control calls, a second app process, and small status/foreground-state
forwarding latency; the credential provider can bring up the main process when
the agent needs credentials at boot.

Key files:

| Area | Path |
|---|---|
| Plugin and service | `user_app/android/app/src/main/java/com/homepot/agent/HomepotAgentPlugin.java`, `HomepotAgentService.java` |
| Supervision/runtime host | `AgentSupervisor.java`, `PythonRuntimeHost.java`, `AgentRuntimeManager.java`, `AgentNetworkMonitor.java` |
| Native action bridge | `PythonBridgeCallback.java`, `NativeActionExecutor.java` |
| APK updater | `ApkUpdateFeed.java`, `ApkUpdateManager.java`, `ApkInstallReceiver.java`, `ApkResultOutbox.java`, `ApkResultRetryService.java` |
| Process IPC/storage | `AgentProcess.java`, `AgentControlProvider.java`, `AgentControlClient.java`, `AgentStoreProvider.java`, `AgentStatusJson.java`, `AgentPython.java` |
| Encrypted native store | `AgentConfigStore.java`; frontend adapter in `user_app/src/services/credentialStorage.ts` |
| FCM | `AgentPushTokens.java`, `HomepotFirebaseMessagingService.java` |
| Boot/battery | `BootReceiver.java`, `HomepotAgentPlugin.batteryOptimizationSettingsIntent()` |
| Python bridge/entry | `backend/src/homepot/agent/android_bridge.py`, `android_entry.py` |
| Python runtime/commands | `backend/src/homepot/agent/real_device_agent.py`, `utils/command_poller.py`, `utils/http_client.py`, `utils/push_listener.py` |
| Tests | `backend/tests/test_android_bridge.py`, `backend/tests/test_agent_network_resilience.py`, `AgentSupervisorTest.java`, `AgentStatusTest.java`, `AgentLifecycleTest.java`, `PythonRuntimeTest.java` |

## 3. Embedded runtime and lifecycle

- `MainActivity` registers `HomepotAgentPlugin` in the main UI process.
- `HomepotAgentPlugin.startAgent()` requires provisioned credentials, asks the
  service to start the foreground runtime in `:agent`, and persists the
  operator enabled flag. `stopAgent()` stops the runtime, clears the enabled
  flag, and reports a persistence failure to the caller after still stopping
  the service. Main-process calls use `AgentRuntimeManager`'s remote proxy,
  which talks to `AgentControlProvider` in `:agent`.
- `HomepotAgentService` runs in `:agent`, owns the foreground notification,
  and delegates start/stop to the process-local `AgentRuntimeManager`.
  `START_STICKY` lets Android recreate the service after process death;
  intentional stop and remote unpair stop it cleanly. Intentional stop sends
  an `ACTION_STOP` request and keeps the foreground service alive for the
  configured `shutdown_timeout_seconds` plus a 5-second grace window while
  the Python agent posts its final OFFLINE heartbeat. Cleanup uses the same
  bounded wait, force-interrupts a stuck runtime after the timeout, and clears
  credentials/local state within the outer provider/plugin timeout. Force-stop
  and abrupt process kills remain timeout-dependent backend offline-sweep
  cases, not graceful OFFLINE signals.
- `AgentSupervisor` starts the runtime on a managed thread. It restarts crashes
  with bounded backoff (2 s, 5 s, 15 s, 30 s), caps restarts in a rolling
  window, resets the budget after a stable online period, and treats an
  unsolicited `stopped` runtime result as a crash. After the crash-loop limit
  it enters `ERROR` (surfaced in status) and schedules a 10-minute cooldown
  retry that resets the budget and restarts the runtime, while the foreground
  service stays alive. Intentional stop, remote unpair, and manual start cancel
  or bypass the pending cooldown; `restart_requested` bypasses the crash
  budget.
- Hang detection uses dedicated `runtime_alive` bridge events emitted by the
  Python watchdog, independent of backend heartbeat success. If no activity
  arrives within the watchdog window, the supervisor forces the old runtime
  down and starts a fresh one.
- Local health is tracked separately from backend reachability in
  `AgentStatus`: `localHealth` is `healthy`, `starting`, `restarting`,
  `error`, or `stopped`, while `backendReachability` is `online`,
  `unreachable`, or `unknown`. `lastBackendError` describes connectivity
  failures; `lastRuntimeError` carries the last local crash, hang, cooldown, or
  restart reason. Error details are bounded and common secret/token patterns
  are redacted before status or event output.
- `AgentRuntimeManager` registers `AgentNetworkMonitor`
  (`ConnectivityManager.registerDefaultNetworkCallback`) while the local
  runtime is started and unregisters it on intentional stop, cleanup, remote
  unpair, and service destruction. When the default network regains validated
  internet capabilities after a Wi-Fi/mobile handoff or Doze wake, the
  `:agent` process wakes the Python runtime through the same native wake path
  used by FCM and manual refresh. The wake callback swaps the shared
  `ResettableAsyncClient` to a fresh `httpx.AsyncClient` connection pool
  before setting the heartbeat, command-poll, and retry-flush wake events, so
  stale keep-alive sockets are retired (closed after 15 seconds to let
  in-flight requests finish) and the next request runs without waiting out
  the heartbeat, poll, or retry interval. `httpx` has no `pool_pre_ping`
  option; its default 5-second keep-alive expiry plus this explicit reset
  cover idle and handoff sockets without custom pool limits.
- `PythonRuntimeHost` keeps ownership of the Python-owning thread separate from
  restart waiters, serializes startup with stop requests, joins/interrupts the
  previous owner before a new runtime starts, and latches early stop requests.

### Android Python entry

`android_entry.configure_for_java(store, filesDir, configJson, eventDelegate,
androidRelease)` runs inside `:agent` and adapts the remote `AgentConfigStore`
facade (backed by the main-process provider), JSON config overlay, event
callback, and native action callback into the process-wide Python bridge. It
also clears stale lifecycle flags from a previous embedded run. Python is only
loaded inside `:agent`; the main process exposes `pythonInfo` through the
control provider so verification does not start Chaquopy in the UI process.

`run_runtime()` returns one of:

- `restart_requested`: supervisor restarts after a short delay without
  consuming the crash budget;
- `unpaired`: credentials are cleaned up and the runtime does not restart;
- `stopped`: normal or intentional stop.

`request_stop()` sets a latch if a stop arrives before `run_runtime()` starts,
so startup/shutdown races cannot leave a runtime running after an explicit
stop. `wake()` sets the command-poller wake event from any thread.

### Bridge events and native actions

`backend/src/homepot/agent/android_bridge.py` defines JSON event envelopes.
Events are one-way notifications:

- `status_changed`: backend reachability/heartbeat status;
- `lifecycle_changed`: runtime running/started/stopped results;
- `runtime_alive`: Python watchdog liveness for hang detection;
- `token_refresh_needed`: native host should request a fresh FCM token;
- `notify_user`: operator notification event;
- `update_app_requested` / `rollback_app_requested`: app action events emitted
  after an update/rollback starts;
- `appUpdateStatus`: native updater progress (`downloading`, `installing`,
  `awaiting_confirmation`, `installed`, `error`) for UI listeners.

Native actions are request-response calls through
`PythonBridgeCallback.executeAction(action, payloadJson)`. The native side
returns `{"ok": true, "result": {...}}` or
`{"ok": false, "error": "..."}`. Python returns `None` when no handler is
configured and converts callback/JSON failures into explicit errors so commands
never claim false success.

`NativeActionExecutor` currently handles:

- `notify_user`: posts a native notification through `AgentNotifications` and
  reports disabled notifications/permission denial;
- `get_battery_status`: reads Android battery state, honoring
  `BatteryManager.EXTRA_PRESENT=false` so batteryless terminals return
  `has_battery=false` and null readings without a capacity fallback;
- `get_system_metrics`: supplies CPU usage from `/proc/stat` deltas when the
  app UID can read it (falling back to app-process CPU via
  `Process.getElapsedCpuTime()` when stock Android denies `/proc/stat`), memory
  usage from `ActivityManager.MemoryInfo`, storage usage from `StatFs` on the
  app data partition, uptime from `SystemClock.elapsedRealtime()`, network
  connection type/interface from `ConnectivityManager`, and receive/transmit
  throughput from `TrafficStats` for telemetry, status snapshots, and Live
  Logs;
- `update_app` / `rollback_app`: starts the native APK updater via
  `ApkUpdateManager` (requires the Install unknown apps permission and reports
  explicit errors when unavailable or busy).

## 4. Credentials, identity, and encryption

`AgentConfigStore` owns app-private `SharedPreferences` (`CapacitorStorage`)
using the existing `homepot_*` key namespace so the WebView, native plugin, and
Python runtime keep one credential copy.

- Managed values (`homepot_*` keys and known logical credential keys) are
  encrypted at rest with AES-GCM using a 256-bit Android Keystore key
  (`homepot_agent_store_key`). Values use an `enc:v1:` ciphertext envelope.
- A durable migration marker (`__homepot_keystore_version`) distinguishes
  legacy plaintext from encrypted data. Legacy values are encrypted on first
  access; values that legitimately start with `enc:v1:` are still migrated as
  plaintext before the marker is set.
- Decryption only applies to managed credential keys after migration is marked
  complete. `agent_identity` and unrelated preferences remain plaintext and are
  never decrypted.
- All writes/removals check `commit()` results and restore the previous
  in-memory snapshot before throwing on failure. Migration failures are stored
  as a failure state that blocks credential reads/writes until migration is
  durable; callers surface an error status or reject plugin calls.
- Unpair cleanup removes credential/config keys while preserving
  `agent_identity` and the migration marker.

The native config overlay returned to Python includes `app_version` from
`BuildConfig.VERSION_NAME`, so device-DNA registration reports `agent_version`
alongside desktop devices and the Dashboard can show `REAL v<version>` for
Android devices.
The frontend `AndroidKeystoreStorage` class uses the `HomepotAgent` plugin
methods `secureGet`, `secureSetMany`, `secureRemove`, and `secureKeys`.
Python uses the store's `readAllJson` / `writeAllJson` / `clear` JSON adapter.
Status payloads expose only booleans and non-sensitive identifiers; API keys,
push tokens, and full device-DNA secrets are never logged or returned.

Identity uses the stable native `agent_identity` key. Android OS identity is
reported as `Android <Build.VERSION.RELEASE>` through `os_identity`; Python
never probes `/etc/machine-id` or POSIX home paths on Android.

### On-device storage layout

Android has no shared `~/.homepot` or `ProgramData` equivalent. The main app
process and the `:agent` process share the package-private sandbox:

```text
/data/user/0/com.homepot.agent/
```

Secondary users use `/data/user/<user-id>/com.homepot.agent/`. Nothing is
written to shared or external storage, and `android:allowBackup="false"`
prevents ADB/cloud backup of the sandbox. The installed APK and its embedded
Chaquopy/Python runtime live under `/data/app/...` and are managed by Android
Package Manager and Chaquopy.

| Windows location | Android location | Purpose |
|---|---|---|
| `~/.homepot` | `shared_prefs/CapacitorStorage.xml` via `AgentConfigStore` | Credentials, configuration overlay, stable identity, push/TLS values |
| `C:\ProgramData\Homepot` | `files/` | Rotating agent log, submission log, retry queue, restart counter, shutdown marker |
| Installed binaries | `/data/app/...` (APK) | App and embedded Python runtime packaged in the APK |
| Update staging | `cache/updates/` | Temporary APK downloads deleted after install |

#### Credentials, configuration, and identity

`AgentConfigStore` owns:

```text
/data/user/0/com.homepot.agent/shared_prefs/CapacitorStorage.xml
```

- `homepot_*` keys and known managed logical keys are encrypted at rest as
  `enc:v1:...` with AES-GCM using the Android Keystore key
  `homepot_agent_store_key`.
- This includes credentials, `backend_url`, the `homepot_agent_config`
  overlay, push/FCM tokens, TLS material, and the agent enabled state.
- `agent_identity` remains plaintext because it is the stable
  pre-provisioning identity; `__homepot_keystore_version` is the migration
  marker.
- The `:agent` process reads and writes through the non-exported
  `AgentStoreProvider`; no second plaintext credential copy is written under
  `files/`.
- Copying `CapacitorStorage.xml` off the device does not reveal the credentials
  without the non-exportable Keystore key.
- Unpair clears credential/config keys while preserving `agent_identity` and
  the migration marker.

#### Runtime state, logs, and update artefacts

`PythonRuntimeHost` passes the app-private `files/` directory to Python:

```text
files/
  logs/
    agent.log
    agent.log.1 ... agent.log.5
    app-events.jsonl
    app-events.jsonl.1 ... app-events.jsonl.2
  submissions.jsonl
  .agent_submissions.jsonl       (legacy/fallback submission log)
  .agent_retry_queue.json
  .agent_command_journal.json    (bounded executed-command result journal)
  .agent_restart_count
  clean-shutdown.marker
```

- `logs/agent.log` is the rotating Python agent file log; rotation is 10 MiB
  per file with 5 backups.
- `logs/app-events.jsonl` is the bounded native application event log shown
  under **Application Events** on the User App Logs page. It records native
  lifecycle events such as service start/stop, FCM, updates, unpair, setup,
  permissions, and errors, plus local-health transitions (`Local agent
  healthy`, `Backend unreachable; local agent healthy`, `Backend reachable;
  local agent healthy`), crash/hang restart reasons from the supervisor, and
  `Previous agent runtime ended unexpectedly; recovered` after kill/power loss
  detected via the clean-shutdown marker. It rotates at 1 MiB with 2 backups.
  The Android Logs page does not render a separate Local Agent status section;
  all User App platforms share the same Logs layout. Local runtime health
  remains available through `AgentStatus`, the foreground notification, and
  the Application Events log.
- On Android, the previous native restart reason is passed into the next
  Python startup config as `last_restart_reason`. Python includes restart
  context in its `lifecycle_changed` bridge event and backend `agent_started`
  audit metadata, and posts a `lifecycle` log event after unexpected exits or
  restarts once the backend is reachable. A fresh install or post-cleanup first
  start has neither a clean-shutdown marker nor a prior restart counter and is
  treated as a clean first session rather than an unexpected exit. The backend
  continues to classify offline recovery reasons from heartbeat/restart data.
- `submissions.jsonl` is the active submission-attempt log; `.agent_retry_queue.json`
  is the bounded, atomic offline retry queue (max entries/TTL, snapshot
  deduplication, jittered backoff, and command-first reconnect ordering);
  `.agent_command_journal.json` is the bounded, atomic at-most-once journal of
  executed command results used to skip duplicate execution and flush
  unreported results after a crash or reboot.
- Local unpair/cleanup removes these state files and the `logs/` directory.
- APK updates download into `cache/updates/` and delete the APK after install.
- Native update state and the durable install-result outbox live in
  `shared_prefs/homepot_apk_update_state.xml` and
  `shared_prefs/homepot_apk_result_outbox.xml`.

#### Inspecting on a device

The sandbox is private to the app. On a debuggable build it can be inspected
with `run-as`:

```bash
adb shell run-as com.homepot.agent ls -la files
adb shell run-as com.homepot.agent ls -la files/logs
adb shell run-as com.homepot.agent ls -la shared_prefs
```

Release builds are not readable without root; use the Dashboard Device Details
and Live Logs pages for runtime visibility. Native logcat tags include
`HomepotAgentRuntime`, `HomepotAgentManager`, and `HomepotApkUpdate`.

## 5. FCM push wake-ups and token lifecycle

- `HomepotFirebaseMessagingService` is a non-exported
  `FirebaseMessagingService`.
- `AgentPushTokens` requests a token when the agent starts, persists it through
  `AgentConfigStore`, and forwards refreshes through the Python bridge.
- Availability requires a configured default Firebase app and Google Play
  services support. When unavailable (for example an AOSP emulator or a build
  without `google-services.json`), status reports `pushAvailable=false`,
  `pushChannel=unavailable`, and `pollingFallback=true`.
- Data-only high-priority messages call the runtime wake bridge
  (`AgentRuntimeManager.onPushWakeup` -> `AgentSupervisor.wake` -> Python
  `request_push_wake`) and emit a `pushWakeup` plugin event. The same Python
  wake path resets HTTP connections and wakes heartbeat, command-poll, and
  retry-flush loops. Visible payloads post a native user notification. Each
  received payload emits the credential-free `HomepotFcmService` log marker
  `FCM push payload received` so device validation can distinguish FCM
  delivery from HTTP polling.
- FCM wake-up only covers an active runtime. A high-priority data message can
  wake the running foreground `:agent` process (for example during Doze), but
  it cannot wake a force-stopped package, a stopped service, or an unpaired
  device; Android blocks delivery to force-stopped packages until the user
  opens the app. Ordinary process-kill recovery relies on the foreground
  `START_STICKY` service path, not on FCM.
- WakeLock trade-off: no persistent partial `WakeLock` is held. The foreground
  service plus high-priority FCM wake and network callbacks are sufficient to
  resume sends, and a continuous lock would regress battery and Doze behavior.
  A bounded one-shot `WakeLock` around critical network sends is only
  justified if on-device Doze evidence shows deferred sends after wake; record
  that evidence before adding one.
- Native token forwarding uses a single-thread executor and reads the latest
  persisted token at delivery time; Python deduplicates identical token
  updates.
- `real_device_agent.py` re-registers device DNA when a native token arrives.
  Registration calls share an asyncio lock; stale queued device-DNA retries are
  superseded/dropped, and retry flush checks the active token so an older
  request cannot overwrite a newer token.
- Only client-side Firebase configuration is used. No service-account private
  key is packaged in the APK or committed to git; a build-time
  `google-services.json` is optional and not checked in. CI materializes it
  from the optional `GOOGLE_SERVICES_JSON_BASE64` secret when present; without
  it, the APK reports polling fallback. Server-side FCM wake-ups require
  `FCM_SERVICE_ACCOUNT_PATH` and `FCM_PROJECT_ID` (or the `PUSH__FCM_*`
  aliases; legacy `FCM_CREDENTIALS_PATH` is also accepted). See
  [Android FCM Push Setup](android-fcm-setup.md) for the reproducible setup
  and verification runbook.

## 6. Commands and Android capabilities

The backend permission gate remains authoritative. The agent re-fetches
`device_permissions` and refuses ungranted commands before ACK or execution.
Android reports `root_access=false` and `manage_access=true`. Commands
implemented with non-root Android APIs use the `manage_access` Manage-tier
grant; commands Android cannot perform remain root-gated and are denied rather
than silently downgraded.

For the full Android Manage command details, device-admin vs device-owner
roles, known limitations, and follow-up areas, see
`docs/android-manage-capabilities.md`. The summary below covers the runtime
behaviour.

- Diagnostic commands (health check, process/network/listings, system info,
  battery, network test, support bundle, and similar) run in the Python runtime
  where libraries work on Android. Telemetry and status snapshots use the
  native `get_system_metrics` action for CPU, memory, data-partition disk usage,
  uptime, network type, and network throughput, plus the native battery read.
  Fields the sandbox cannot expose (for example SSID/RSSI, temperatures,
  CPU speed, and active connection count) are omitted from Live Logs or
  reported as unavailable instead of misleading zeros.
- Android Manage-tier commands map to `manage_access` and use native
  DevicePolicyManager/AudioManager/Settings/PackageManager actions:
  - `update_app` and `rollback_app` use `ApkUpdateManager` (see below).
  - `restart` uses `DevicePolicyManager.reboot()` (device owner required).
  - `restart_agent` stops the embedded runtime with
    `AgentLifecycleResult.RESTART_REQUESTED`; `AgentSupervisor` respawns it.
  - `update_config` applies `volume` with `AudioManager.setStreamVolume`,
    `brightness` with `DevicePolicyManager.setSystemSetting` (device owner)
    or `Settings.System` with Modify system settings access, and downloads +
    verifies firmware URLs through the shared Python helper. Keys without an
    Android action are reported as `unsupported` per key.
  - `set_screen_lock_policy` applies `timeout_minutes` with
    `DevicePolicyManager.setMaximumTimeToLock` (device admin) and
    `require_password` with `setRequiredPasswordComplexity` (Android 12+,
    device owner) or `setPasswordQuality` (older releases, device owner).
  - `set_app_policy` uses `DevicePolicyManager.setApplicationHidden` (device
    owner) to hide blocked packages or non-system user apps not on an allowlist,
    and unhides packages previously hidden by the agent. System packages are
    kept in allowlist mode to avoid hiding the launcher/settings/system UI.
  - `start_program` launches the app package with a PackageManager launch
    intent (device owner, so background activity launch is allowed) and
    resumes a suspended package first. `stop_program` suspends the app package
    with `setPackagesSuspended` (device owner). Both expect `package`.
  - `lock_screen` uses `DevicePolicyManager.lockNow()` (device admin).
  - `run_command_unprivileged` is the Direct Connect/app-sandbox shell:
    `/system/bin/sh` as the HOMEPOT app UID, Manage-gated, revalidated
    immediately before execution, with the shared 300-second timeout and
    64 KiB output cap.
- Commands with no standard Android non-root API remain root-gated and the
  Dashboard marks them Not Supported on Android: `run_command`, `run_script`,
  `scan_filesystem`, `shutdown`, `restart_service`, `set_service_state`,
  `set_wifi_policy`, `bootstrap_winget`, and
  `install_program`/`uninstall_program`/`update_program`/`upgrade_all_programs`.
- `notify_user` routes through the native notification path.
- `get_battery_status`, battery alert checks, status snapshots, and telemetry
  use the native Android battery read. Battery alert policy files live in the
  app-private files directory; a missing/failing native battery bridge makes
  `set_battery_alert` fail before persisting policy.
- `update_app` and `rollback_app` route through the native action bridge to
  `ApkUpdateManager`: it fetches `<backend>/downloads/latest-android.yml` or
  `previous-android.yml`, verifies version direction (update newer, rollback
  older), downloads the APK, checks size + SHA-512 (hex or Base64, matching the
  release workflow) + package name/version, copies it to a PackageInstaller
  session, and opens the system confirmation flow. Feed and APK requests follow
  only same-origin redirects. When the app activity is visible the receiver
  launches confirmation directly; otherwise it posts a notification with the
  confirmation PendingIntent, and fails explicitly with an abandon if
  confirmation cannot be surfaced. The app must have the operator's "Install
  unknown apps" permission for `com.homepot.agent`; failures (including
  debug-signing mismatches) are reported explicitly to the command log. On
  Android, update/rollback commands require the non-root Manage-tier
  `manage_access` owner grant rather than `root_access`; the Dashboard Compose
  Command page mirrors the Android Manage-tier mapping so supported commands
  can be queued without `root_access` while unsupported root-gated commands
  show Not Supported. The poller leaves
  the command in its acknowledged state and skips a status write while the
  native updater downloads/installs, so a fast native failure cannot be
  overwritten; `ApkInstallReceiver` is the only terminal result writer.
  Terminal reports go through a persisted outbox retried off the main thread
  (JobScheduler, surviving process replacement and temporary offline periods).
  The active installer session id is persisted so only one update/rollback can
  run at a time, including across process restarts, until a terminal callback
  or stale-session cleanup releases it. Retail release builds cannot downgrade
  to a lower versionCode without a managed-device mechanism, so rollback is
  rejected up front unless the build is debuggable; use a forward-versioned
  recovery APK for release rollback.
- Windows/POSIX elevation and service helpers are never invoked on Android.

## 7. Boot start and battery optimization

- `BootReceiver` listens for `BOOT_COMPLETED` and `MY_PACKAGE_REPLACED` and is
  protected by `RECEIVE_BOOT_COMPLETED` in the manifest.
- Boot and package-replacement start require both provisioned credentials and
  the persisted `homepot_agent_enabled=true` flag.
- After a successful app update/reinstall that preserves credentials (same
  signing key), Android sends `MY_PACKAGE_REPLACED`; the receiver restarts the
  service only when the enabled flag is still true. Explicitly stopped,
  unpaired, or credential-cleared builds remain stopped. Installing over a
  different signing key requires uninstall and reinstall, which clears stored
  credentials and requires enrolment before auto-start can apply.
- Explicit `startAgent()` sets the flag; explicit `stopAgent()`, cleanup,
  remote unpair, and the service stop action clear it. A failed stop persistence
  commit is reported to the explicit stop caller while the runtime is still
  stopped; cleanup and boot paths keep best-effort logging.
- Direct boot is intentionally not supported for the fleet. The app does not
  register `LOCKED_BOOT_COMPLETED` or set `directBootAware`; credentials use
  the credential-protected Keystore and SharedPreferences. Expect boot start
  only after the first unlock, and do not treat the locked interval before
  unlock as a failure. Supporting pre-unlock startup would require moving
  storage/components to device-protected storage and implementing a direct-boot
  credential flow, which is out of scope without a fleet requirement.
- Boot and package-replacement start catch Android/OEM foreground-service launch
  restrictions and log a warning event; they do not crash the process. The
  receiver is exported because the system broadcasts must reach it, and only
  validates the allow-listed actions and stored state before starting the
  non-exported service. Targeted OEMS can still delay or block background
  foreground-service starts; record OEM behavior in the device test report.
- `openBatteryOptimizationSettings()` opens the system settings list. The app
  does not request `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` on install; status
  reports the current `batteryOptimizationIgnored` boolean for native
  diagnostics. Operators adjust battery optimization in Android system settings
  (Settings -> Apps -> HOMEPOT Agent -> Battery -> Unrestricted).

## 8. Build, packaging, and CI

- Android build: Capacitor 9, AGP 9.4.1, Gradle 9.8.2, JDK 21; `minSdk` 26,
  `compileSdk`/`targetSdk` 37.
- Chaquopy packaging: Python 3.13, wheels `httpx`, `psutil`, `platformdirs`;
  ABIs `x86_64` (CI emulator) and `arm64-v8a` (real devices).
- Gradle stages only `homepot/__init__.py`, `homepot/agent` runtime modules,
  and `homepot/agent/utils/*.py`; CI asserts backend/CLI/test modules are absent
  and that the embedded Python probes import cleanly without FastAPI.
- APK metadata: package `com.homepot.agent`; debug/release build checks verify
  package name, version name/code, launchable activity, and signatures. Release
  artifacts keep the published name
  `homepot-agent-<version>-android.apk` (v0.3.58 legacy filename unchanged).
- Optional release signing: `app/build.gradle` reads
  `HOMEPOT_ANDROID_KEYSTORE_PATH`, `HOMEPOT_ANDROID_KEYSTORE_PASSWORD`,
  `HOMEPOT_ANDROID_KEY_ALIAS`, and `HOMEPOT_ANDROID_KEY_PASSWORD` (preserving
  password whitespace exactly). Pull-request CI validates signing only with an
  ephemeral test certificate and never receives production credentials. A
  separate `android-release` job runs only for trusted `main` refs through the
  protected GitHub Environment `android-release-signing`; its environment
  secrets `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`,
  `ANDROID_KEY_ALIAS`, and `ANDROID_KEY_PASSWORD` are decoded into a temporary
  keystore to build and publish the signed release APK when all four exist.
  Without those environment secrets it stages the debug-signed APK fallback,
  so updates across different CI debug keys still require uninstall/reinstall.
  Stable release signing continuity is required for real over-the-air APK
  updates; keep the environment restricted to `main` (optionally with required
  reviewers) and back up the key outside the repository. Published releases
  fail closed if only the debug-signed fallback is available. If Play Store
  distribution is ever considered, review the Play App Signing channel split
  in `docs/user-app-releases.md` before broad enrollment.
- Expected APK permissions are asserted exactly:
  `INTERNET`, `ACCESS_NETWORK_STATE`, `MODIFY_AUDIO_SETTINGS`,
  `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_SPECIAL_USE`,
  `POST_NOTIFICATIONS`, `RECEIVE_BOOT_COMPLETED`,
  `REQUEST_INSTALL_PACKAGES`, `WAKE_LOCK`,
  `com.google.android.c2dm.permission.RECEIVE`, and
  `com.homepot.agent.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION`.
- CI runs Android lint, JVM unit tests, debug/release APK builds, APK content
  checks, instrumented tests on an API 37 x86_64 emulator, arm64-v8a
  translation instrumented tests using an arm64-only build on an API 35
  Google APIs x86_64 emulator (`-PhomepotAbis=arm64-v8a`), and signed
  black-box release-variant instrumented smoke tests
  (`-PhomepotTestBuildType=release`) against production R8 rules (launch,
  Capacitor bridge, credential/control providers, staged Python runtime, and
  foreground service). R8 test-APK keeps are limited to the test harness
  (`proguard-test-rules.pro`); release test builds also keep only the runner
  runtime dependency namespaces from the shared app classpath
  (`proguard-test-harness-rules.pro`). Application classes remain governed by
  production R8 rules, and shipping release builds do not apply the harness
  keep file.
- `google-services.json` is optional and git-ignored; AOSP builds without it
  exercise polling fallback.

## 9. Verification coverage

- Python unit tests: bridge events/actions, credential key reconciliation and
  identity, config loading, command gating, battery native action errors,
  token refresh ordering/stale-retry supersession, lifecycle result codes,
  notification/permission failure behavior, network-wake HTTP client reset with
  immediate heartbeat/command/retry wake-ups, and restart-context reporting in
  lifecycle/audit/log events.
- JVM unit tests: supervisor backoff/crash budget/intentional stop/unpair/hang
  watchdog, separate local/backend error tracking, local-health and
  backend-reachability status serialization, credential redaction in error
  details, and status JSON without secrets.
- Instrumented API 37 emulator tests: manifest permissions/receiver/services/
  providers and process split, start/stop/cleanup lifecycle across `:agent`
  IPC, foreground notification, Keystore encryption and legacy plaintext
  migration, FCM fallback/token/wake-up notification, native action executor
  battery/notification behavior, boot gating, battery settings intent,
  embedded Python module/package probes through `:agent`, and bundled WebView
  launch.
- Real-device checks still to record: actual reboot on target OEM firmware,
  Doze/background restrictions, Play-services FCM delivery, operator
  battery-optimization guidance, and production-signed updates. Use
  `docs/android-device-validation.md` and
  `tools/android-device-evidence.py` to capture and compare read-only
  evidence under `soak-runs/android-evidence/` for each phase.

## 10. Remaining work and non-goals

- **APK self-update and rollback validation:** the native feed/download/
  verification/PackageInstaller flow and command reporting are implemented;
  validate the full install on a real device with a stable signing key (the
  debug-signed CI APK requires uninstall/reinstall when the key changes), and
  confirm the background notification path, durable result retry, and
  `MY_PACKAGE_REPLACED` automatic agent recovery without opening the app.
  Rollback is exercised from the Dashboard `rollback_app` command, not from
  User App Settings.
- **Real-device UI/telemetry evidence:** validate agent startup after
  provisioning, Dashboard runtime fields (heartbeat, uptime, restarts, push
  status), Android battery-optimization state, and remote unpair on a real
  device, then remove the remaining Android shell guidance after
  heartbeat/telemetry evidence; keep the desktop-only simulator label.
- **Release signing and distribution:** optional Gradle/CI release signing
  support is implemented, but provisioning the production release keystore and
  secrets, validating signed-release updates end-to-end on a real device, Play
  policy review for `specialUse`, and arm64 emulator automation remain
  deferred.
- **Non-goals:** no root/elevation on Android, no Termux dependency, no
  service-account keys in the APK or repository, and no direct push of secrets
  into logs or WebView status.

UI integration notes:

- SetupWizard starts the embedded agent immediately after successful
  provisioning and shows a `Continue to Dashboard` path if the persisted agent
  start fails.
- HomeDashboard and Settings do not display an Agent Runtime card: runtime
  state, heartbeat, restart count, uptime, and push status live on the
  Dashboard Device Details page, and battery optimization is managed from
  Android system settings.
- DeviceInfo does not query or render native runtime state.
- DeviceInfo does not render the desktop Launch Settings Start at login toggle
  because Android has no Electron bridge. Boot start is automatic for a
  provisioned agent while the stored enabled flag is true: SetupWizard starts
  the agent after provisioning, `BootReceiver` handles `BOOT_COMPLETED` and
  `MY_PACKAGE_REPLACED`, and stopping or unpairing clears the flag.
- DeviceInfo checks the Android update feed on open and renders the same
  available/up-to-date/error status card as desktop; Check again rechecks
  without starting an install. Update app starts the native Android updater and
  listens for `appUpdateStatus` progress. Rollback is not offered in User App
  Settings; it is initiated from the Dashboard `rollback_app` command. Release
  builds continue to reject lower-versionCode rollbacks.
- AppProvider listens for the native `deviceUnpaired` event, clears local
  credentials, and returns to Setup.
- The User App Logs page reads the bounded native `files/logs/app-events.jsonl`
  log through the `HomepotAgent.getRecentLogs` bridge on Android, matching the
  desktop Application Events section. Local application events refresh every
  `VITE_APP_EVENTS_POLL_MS` (default 2 s) while backend sections refresh every
  `VITE_LOGS_POLL_MS` (default 5 s); the page also refreshes immediately when
  the app becomes visible again. Native reads scan only the tail of the
  rotated log files instead of parsing the full history on each poll.

## 11. Delivery history

| Slice | Contents | Status |
|---|---|---|
| 0 | Design, risks, constraints, staged plan | Done |
| 1 | Chaquopy build integration, minimal Python entry, wheel/size proof | Done |
| 2A | Bridge seams, credential/config/identity adapter, runtime staging | Done |
| 2B | Foreground service, supervisor, plugin, polling baseline | Done |
| 3 | FCM messaging service, token registration/refresh, wake-up bridge, fallback status | Done |
| 4A | Native action bridge and native battery status | Done |
| 4B | Keystore-backed encrypted credential storage | Done |
| 4C | Boot-start gating and battery optimization settings helper | Done |
| 4D | React UI integration for start/stop/status/battery guidance | Done |
| 4E | Native APK update/rollback engine, command routing, Update app UI action | Done |
| 4F | Separate `:agent` process with control/store IPC, broadcasts, and `:agent` service/Python | Done |
| 4G | Optional Android release signing config and CI signed-release staging with debug fallback | Done |
| 4H | Dedicated Android rollback action in Device Info for debuggable builds | Done |
| 4I | arm64-v8a translated emulator automation and arm64-only Gradle ABI override | Done |
| 4J | Signed release-variant black-box instrumented smoke coverage under production R8 rules and production signing activation/update validation guide | Done |
| 4K | Read-only device validation evidence collector and runbook for baseline, reboot, Doze, FCM, and signed-update phases | Done |
| 4L | Android UI parity: removed in-app Agent Runtime card from Home and Settings; Dashboard Device Details surfaces heartbeat, uptime, restarts, and push status | Done |
| 4M | Android UI parity: removed the Roll back app action from User App Settings; rollback is Dashboard/MDM-only | Done |
