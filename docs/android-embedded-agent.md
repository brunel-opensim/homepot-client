# Embedded Python Agent for Android (Design and Delivery Plan)

- **Status:** Proposed design. No embedded runtime ships in the app yet.
- **Goal:** move from the Android POS emulator rehearsals to a packaged
  on-device agent that needs no Termux, Python installation, or repository
  checkout on the device.
- **Companions:** `docs/android-device-setup.md`,
  `docs/android-review-guide.md`, `docs/user-app-trust-and-elevation.md`,
  `docs/device-boot-resilience-service.md`.

## 1. Scope

The Capacitor Android app (`com.homepot.agent`) currently provides onboarding,
device provisioning, dashboard UI, and app-private credential storage. It does
not run an agent, send heartbeats or telemetry, or register an FCM wake-up
token. A provisioned device therefore stays offline until the Android POS
emulator or a Termux-hosted Python agent connects.

This design embeds CPython and the HOMEPOT agent runtime in the APK, adds an
app-owned foreground service and native bridge, and reuses the existing agent
loops (registration, heartbeat, telemetry, command polling, results, and retry
queue). It applies these lessons from the Windows frozen-agent and service work:

- one owner for the agent lifetime, with an intentional-stop signal distinct
  from crashes;
- one owner for configuration, identity, and credentials;
- an explicit permission gate before command dispatch;
- no stdout markers or child-process assumptions for app actions.

### Planned first slice

The first implementable PR adds a debug-buildable Android app that:

1. embeds the Python runtime and the minimal `homepot.agent` runtime modules;
2. starts the runtime from a foreground service when provisioned;
3. exposes a native Capacitor plugin for start, stop, status, and cleanup;
4. sends heartbeat, telemetry, and command-poll traffic to the backend using
   the existing device credentials and `Android <version>` identity;
5. keeps HTTP polling as the delivery baseline.

FCM wake-ups, native OS actions, in-app APK updates, Keystore-backed
credentials, boot start, and a separate `:agent` process follow in later focused
PRs. The embedded runtime is not implemented in the same PR as this document.

### Non-goals

- Do not remove the `root_access` denial for Android; the agent is unprivileged.
- Do not depend on Termux, a user-installed Python, or a repository checkout on
  the device.
- Do not add release keystore signing, Play Store publishing, arm64 emulator
  coverage, or Termux/on-device Python test automation in this phase.
- Do not remove the current Android shell copy until the runtime actually sends
  heartbeats and telemetry and the tests prove it.

## 2. Current constraints

| Constraint | Current state |
|---|---|
| Android build | Capacitor 9; AGP 9.4.1; Gradle 9.8.2; JDK 21 in CI; `minSdk` 26; `compileSdk`/`targetSdk` 37 |
| CI coverage | API 37 x86_64 emulator instrumented launch/WebView tests; debug-signed APK checks; no release signing |
| Manifest | Declares only `INTERNET` (plus AndroidX's app-scoped dynamic receiver permission) |
| CI APK check | Fails if the APK permission set differs from the current two-permission allowlist |
| Native entry | `MainActivity` is a bare `BridgeActivity`; no Capacitor plugin exists |
| Web origin | Capacitor serves the bundled UI from `https://localhost`; backend `CORS_ORIGINS` must include it |
| Credentials | `AndroidPreferencesStorage` uses Capacitor Preferences (SharedPreferences, app-private, not encrypted); Keystore is a placeholder |
| Identity | Native UI detects Android from the WebView user agent; Python `platform.system()` reports `Linux` on Android |
| Backend Android rules | `os_family=android`, `root_access=false`, diagnostic capabilities true, push channel `fcm` |
| Push | Backend has an `fcm_android` provider with pending-queue fallback; no Android Firebase Messaging service or token registration exists |
| Agent packaging | PyInstaller builds a desktop binary; APK assets cannot be executed as a packaged binary on Android |

### Embedding candidate: Chaquopy 17.2

Chaquopy is the leading candidate. Its current release advertises AGP 9.0-9.5,
minimum Android API 24, Python 3.10-3.15, and an MIT license, and runs Python
inside the app process rather than through a separate executable. The following
must be proven in a build proof-of-concept before the runtime PR depends on it:

- AGP 9.4.1 with Gradle 9.8.2 and JDK 21 resolves the Chaquopy plugin and
  Maven artifacts on the CI runner;
- `httpx` and its dependencies, `psutil`, and `platformdirs` have Android
  wheels for the chosen Python version and both `x86_64` (CI emulator) and
  `arm64-v8a` (real devices);
- APK size and CI build time remain acceptable;
- Chaquopy initializes from a foreground service and can run an asyncio loop on
  a background thread while the WebView stays responsive.

## 3. Options considered

| Option | Pros | Cons | Decision |
|---|---|---|---|
| Chaquopy-embedded CPython in the Capacitor APK | Single installable APK; reuses agent code; no device Python; Gradle integration; MIT license | Adds Python native libraries and wheels to APK; limited Android package availability; same-process runtime needs care | Recommended, subject to build proof-of-concept |
| PyInstaller-style frozen binary in APK | Matches desktop packaging | Android does not execute packaged APK assets as native binaries; app-private executable storage is restricted for modern target SDKs | Rejected |
| Termux or side-loaded Python | Already proved backend identity helper | Requires a second app and manual setup; not packaged; lifecycle and credentials outside the User App | Baseline escape hatch only, not the product path |
| Native Kotlin rewrite of the agent | Smallest APK; best Android lifecycle friendliness | Duplicates registration, heartbeat, telemetry, permission, retry, and command semantics; forks behavior from desktop/backend | Rejected for now |
| WebView-only JavaScript agent | No Python packaging | Cannot provide the required background execution, FCM service, and native OS bridge; language fork | Rejected |

### Pros and cons of the chosen embedding model

Pros:

- The device installs one APK; no Python, Termux, or repository path exists on
  the device.
- The Python runtime stays the same implementation used by the desktop agent,
  so heartbeat, telemetry, permission, and retry behavior do not drift.
- Kotlin owns Android-only concerns (foreground service, notifications, FCM,
  BatteryManager, PackageInstaller) behind a narrow bridge.
- A single native store owns identity and credentials, avoiding a second copy
  under a Linux-style home directory.

Cons:

- APK size grows by the CPython runtime and native Python wheels; only the
  runtime kernel modules should be staged, not the full backend.
- Chaquopy package availability is not identical to PyPI; dependency upgrades
  require wheel validation in CI.
- Python runs in the app process (unless a separate process is added later), so
  a native extension crash can take down the UI process. Kotlin supervision and
  sticky service restart mitigate but do not eliminate this.
- Android background execution rules still apply; a foreground service is not
  a guarantee against OEM task killers or Doze restrictions.

## 4. Architecture

```
React UI in Capacitor WebView (https://localhost)
        |
        | Capacitor plugin: HomepotAgent (start/stop/status/cleanup + events)
        v
MainActivity / application process
        |
        v
HomepotAgentService (foreground service, START_STICKY)
  |-- AgentSupervisor (Kotlin): backoff, crash budget, intentional stop, hang check
  |-- PythonRuntimeHost (Chaquopy): staged homepot.agent runtime on background thread
  |     |-- registration, heartbeat, telemetry, live logs, alerts
  |     |-- command polling, permission re-check, result submission, retry queue
  |     `-- native bridge adapter (events, wake-up, config, credential access)
  |-- NativeActionExecutor: notification/toast, battery, later APK update
  `-- AgentConfigStore: app-private identity + credentials
        ^
        |
HomepotFirebaseMessagingService (phase 2): data wake-up -> wake runtime poller
```

### Process model

The first slice runs the service and Python in the existing app process. This
keeps Chaquopy startup and the Capacitor plugin bridge simple and testable on
the API 37 emulator. The service still owns the runtime lifetime: the UI only
starts, stops, and observes it through the plugin.

A later hardening step can move the service and Python into a `:agent`
process, matching the Windows service split where the UI process can die
without stopping the agent. Chaquopy supports separate processes only with
extra manifest and IPC work; that is deliberately not in the first slice.

### Why not local FastAPI IPC

The desktop agent exposes a localhost FastAPI server (`127.0.0.1:8765`) mainly
for the Electron renderer and for routing app-dependent commands. On Android:

- the UI and service share one app; a typed Capacitor plugin and in-process
  bridge are simpler and do not open a TCP port;
- a loopback port can collide with other apps and requires token-file
  management;
- FastAPI, uvicorn, and pydantic add wheel and size risk for no benefit.

The Android entry point should therefore make the existing local IPC optional
and transport-neutral. If a diagnostic loopback endpoint is ever needed, it
must bind `127.0.0.1`, require the random `X-Agent-Token`, and be disabled by
default.

## 5. Packaging the runtime

### Python staging

- Add a Gradle task or Chaquopy source configuration that stages only:
  - `homepot/__init__.py` version metadata;
  - `homepot/agent/real_device_agent.py` and the runtime modules it imports
    from `homepot/agent/utils/`;
  - a thin Android entry module (for example
    `homepot/agent/android_entry.py`).
- Do not stage the FastAPI backend routers, SQLAlchemy models, migrations,
  CLI, or developer/test packages. Keep `homepot.agent.__init__` lazy imports
  intact so the backend API stack is not pulled in.
- Add a single Android runtime requirements list for Chaquopy. The expected
  runtime surface is `httpx` (and its transitive pure-Python dependencies),
  `psutil`, and `platformdirs`; `keyring`, `winrt`, `winreg`, and `systemd`
  imports must stay guarded or excluded. If FastAPI/uvicorn are not packaged,
  the local IPC import in `real_device_agent.py` must become conditional.
- Pin the selected Python version (3.13 is the candidate) and verify wheels in
  CI. Any Python source package without an Android wheel is either replaced,
  built in CI, or not included.

### Runtime seams

Small, backend-testable seams make the existing runtime hostable on Android:

1. **Credential storage:** implement an Android-backed `CredentialStorage`
   that reads and writes through the native `AgentConfigStore`. Do not fall
   into the existing POSIX branch that tries `keyring` or `LinuxFileStorage`.
2. **Identity:** use the same native device identity as the UI/provisioning
   flow. Persist it in app-private storage and make `get_or_create_device_id`
   consume it rather than probing `/var/lib/homepot` or `/etc/machine-id`.
3. **Configuration:** accept native-provided config/path and overlay values
   from the native store. Never rely on files created from a repo checkout.
4. **Lifecycle result:** return a typed result from the Android entry point
   (`restart_requested`, `unpaired`, `stopped`) instead of calling `sys.exit`
   with reserved desktop exit codes. Kotlin maps those results to restart,
   cleanup, or stop.
5. **Events:** replace stdout markers (`__HOMEPOT_*__`) with bridge callbacks:
   app update requested, rollback requested, notify user, status changed, and
   token refresh needed.
6. **OS details:** on Android always report `Android <Build.VERSION.RELEASE>`
   (via the existing `os_identity` helper plus native data), never `Linux`.
7. **Wake-up:** expose a thread-safe wake method on the runtime so native FCM
   or a manual "check now" action can set the command-poller event.

### APK and CI updates

- Include `x86_64` for the API 37 CI emulator and `arm64-v8a` for real
  devices; drop unused ABIs to control size.
- Update the `android` CI job's expected permission allowlist, APK content
  assertions, and build checks when the runtime and service permissions land.
- Keep `android` and `android-tests` job names; keep API 37 x86_64 emulator
  coverage only until a separate arm64 decision.
- Keep the Dashboard download name `homepot-agent-<version>-android.apk`
  (v0.3.58 legacy filename unchanged) and keep the debug-signed CI caveat:
  uninstall `com.homepot.agent` when the signing key changes.
- Do not bump `user_app/package.json` version for infrastructure-only changes;
  coordinate version bumps with the usual release process.

## 6. Configuration, credentials, and identity

The native app is the single source of truth:

- `AgentConfigStore` wraps app-private storage. During the first slice it can
  read/write the same SharedPreferences keys used by Capacitor Preferences so
  existing onboarding credentials remain visible without migration.
- The store holds device ID, API key, site ID, backend URL, device name/type,
  and OS details. It also holds a separate stable agent identity if the UI and
  agent identities differ; keep one canonical value if possible.
- Python reads credentials through the native adapter, not through
  files under `~/.homepot` or `/var/lib/homepot`. Logs must redact the API key
  and push token.
- FCM token handling is native: request the token, persist it, pass it to the
  runtime for `POST /api/v1/agent/device-dna` (`device_token`), and re-register
  on token refresh. The backend already stores `push_token` and derives
  `push_channel=fcm` for Android.
- Keystore-backed encryption remains a separate security gap. The bridge
  abstraction should allow swapping the storage implementation later without
  changing the Python runtime contract.

## 7. Foreground service, permissions, and supervision

### Service type

Android 14+ requires a foreground service type. Target SDK 37 adds stricter
background and battery behavior.

| Type | Fit | Problem |
|---|---|---|
| `dataSync` | Initial fit for network sync | Android 15+ caps `dataSync` at 6 hours per 24 hours and blocks launch from `BOOT_COMPLETED`; breaks an always-on agent |
| `connectedDevice` | POS peripherals | Requires device-connection prerequisites/justification; agent's primary work is management traffic, not a connected external device |
| `remoteMessaging` | Text messaging continuity | Not a general device agent |
| `specialUse` | Long-running device management runtime not covered by the types above | Requires the `specialUse` subtype explanation and Play policy review if ever published to Play; currently a sideloaded enterprise APK |

Recommendation: declare `FOREGROUND_SERVICE` and
`FOREGROUND_SERVICE_SPECIAL_USE`, add the `<property>` subtype explanation to
the service manifest entry, and call `startForeground()` with
`FOREGROUND_SERVICE_TYPE_SPECIAL_USE`. Keep the service non-exported. Validate
on the API 37 emulator and record any OEM-specific behavior on real devices.

Additional manifest/runtime needs:

- `POST_NOTIFICATIONS`: request at runtime on Android 13+ before showing the
  persistent notification; the foreground service notification uses a low
  importance channel and reports agent state (running, reconnecting, error).
- `RECEIVE_BOOT_COMPLETED` and `WAKE_LOCK` only if boot start and long network
  operations are implemented; both are deferred past the first slice.
- No `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` capture on install. If the user
  needs battery-optimization exemption for reliable background operation,
  explain it and send them to system settings; record the state in status.

### Start and stop rules

- Start the service only when the device is provisioned and not unpaired, from
  a user-visible flow (onboarding completion or an explicit Dashboard/Device
  Info action) while the app is in the foreground.
- Stop and clean up on local unpair/clear credentials and on remote unpair
  (the runtime returns the unpaired lifecycle result); intentional stop must
  not be counted as a crash or auto-restarted.
- `START_STICKY` lets Android recreate the service after process death; do not
  promise guaranteed resurrection under Doze or OEM killers. The status UI
  must distinguish "stopped", "starting", "running", "reconnecting", and
  "error".
- Boot start is deferred: Android 15+ blocks some foreground-service starts
  from `BOOT_COMPLETED`, and a boot receiver should only start an already
  provisioned, user-enabled agent after validating API 37 behavior.

### Supervision

`AgentSupervisor` in Kotlin (or Java if Chaquopy/Gradle needs it) mirrors the
desktop crash-loop and intentional-stop rules:

- restart a crashed runtime with bounded exponential backoff (for example 2 s,
  5 s, 15 s, 30 s, then surface an error);
- cap restarts in a rolling window and reset the budget after a stable online
  period, matching the existing supervisor policy;
- catch Python exceptions returned from the host thread and convert them to
  agent status; Python `sys.exit` is not an Android process-control mechanism;
- detect a hung runtime if heartbeats/status callbacks stop arriving for longer
  than the configured watchdog window, stop the old runtime thread, and start
  a fresh one;
- preserve an intentional-stop flag across restarts so unpair never loops back
  into a running agent;
- record crash/restart counts in the plugin status for the UI and test results.

## 8. Bridge, commands, and Android capabilities

The Capacitor plugin is the UI boundary. Proposed methods:

- `start()`: read native credentials, write no secrets to logs, start/foreground
  the service, return typed status;
- `stop()`: intentional stop without clearing credentials (only when the UI
  exposes it; unpair uses cleanup);
- `status()`: running/stopped state, runtime version, OS details, last
  heartbeat time, last backend error, restart count, push token presence, and
  battery-optimization state;
- `cleanup()`: stop runtime, clear stored credentials and local agent state,
  matching local unpair;
- event listener: status/heartbeat/error/app-action changes.

Commands keep the existing backend permission gate as the authority. The agent
re-fetches `device_permissions` and refuses ungranted commands before ACKing or
executing. `root_access` remains unsupported on Android, so the Monitor/Manage
UI must not promise Windows elevation or service installation.

Command execution is split the same way as the Windows service model:

- diagnostic commands (`health_check`, `list_processes`, `list_connections`,
  `list_drives`, `get_system_info`, `get_battery_status`, `network_test`,
  `collect_support_bundle`, and similar) execute in the Python runtime where
  the library actually works on Android;
- Android-specific or UI actions (`notify_user`, battery/notification actions,
  `update_app`, `rollback_app`, and later APK installation) route over the
  native bridge to `NativeActionExecutor`;
- unsupported or unavailable Android actions must return an explicit
  permission/unsupported error result, never a false success. Validate psutil
  visibility (process/network data may be restricted on modern Android) and
  record each allowed command's result in the device test template;
- Windows/POSIX elevation helpers and service commands are never invoked on
  Android.

`update_app` and `rollback_app` will need a native Android installer flow
(download APK, verify metadata/checksum, `PackageInstaller` session or intent,
user confirmation when required, reinstall handling for debug signing). That
is deliberately a later slice; until then those commands must be reported as
unsupported on Android rather than reported as completed.

## 9. Push wake-ups (FCM)

The backend already has `backend/src/homepot/push_notifications/fcm_android.py`
and derives `fcm` for Android devices. The Android app needs:

1. Firebase Messaging dependency and a `HomepotFirebaseMessagingService`
   (non-exported) that handles data-only high-priority `onMessageReceived`
   wake-ups by calling the runtime wake bridge; visible notification payloads
   are shown as native notifications.
2. `FirebaseMessaging.getToken()` plus `onNewToken` refresh, persisted natively
   and supplied to the runtime for device-DNA registration (`device_token`).
3. Graceful behavior when Firebase configuration is absent:
   - the debug APK still builds and runs with HTTP polling and the pending-push
     queue as the fallback;
   - the status UI reports push channel as unavailable rather than faking a
     token.
4. No service-account private keys in the app or repository; only the
   client-side Firebase configuration is needed, and any project-specific
   `google-services.json` must be supplied at build time without checking in
   credentials. Do not add service-account keys to git.
5. API 37 emulator tests use a fake wake-up intent/event because AOSP emulators
   may lack Google Play services. Real FCM delivery remains a device test that
   requires Play services and backend FCM credentials.

When FCM is unavailable, polling remains the delivery baseline and the device
should still come online and process queued commands.

## 10. UI and factual copy

Once the runtime is implemented and verified:

- the SetupWizard can start the agent after provisioning and show the actual
  start state;
- the Dashboard/Device Info surface runtime state, last heartbeat, backend
  reachability, restart count, push availability, and any battery-optimization
  warning;
- the existing shell note (`ANDROID_SHELL_NO_AGENT_NOTE` and related copy) is
  removed only after tests show heartbeats and telemetry arriving. Until then
  keep the current factual note and the desktop-only simulator label;
- use plain words for statuses (Running, Starting, Reconnecting, Stopped,
  Error); no emoji or glyph status markers.

## 11. Security and trust

- The agent remains unprivileged; `root_access` is false and no Android
  elevation/helper path is introduced.
- The service is non-exported and bound only in-app; no contributor can
  accidentally expose an unprotected local endpoint.
- The native store is app-private with `allowBackup=false` already set.
  Keystore/EncryptedSharedPreferences migration is tracked as a separate
  security fix; the first slice must not make the plaintext gap worse or add a
  second credential copy.
- Never log API keys, FCM tokens, or full device-DNA secrets. Status payloads
  sent to the WebView include only booleans and non-sensitive identifiers.
- Validate network TLS behavior: the deployed backend is HTTPS; cleartext is
  only acceptable for local development and must be explicitly scoped, not
  enabled globally for production.
- Treat the debug-signed APK as a development artifact. Release keystore
  signing, update authenticity, and side-loaded install policy remain deferred
  and documented.

## 12. Verification plan

### Build proof-of-concept (before the runtime slice)

- Add Chaquopy to a disposable/branch build; verify Gradle resolves under AGP
  9.4.1, Gradle 9.8.2, and JDK 21.
- Build a minimal Android entry that starts Python and calls
  `sys.version`, imports `httpx`, `psutil`, and `platformdirs`, and reports
  values back through a Capacitor plugin or logcat.
- Measure debug APK size and CI build time with `x86_64` and `arm64-v8a` ABIs.
- Confirm the API 37 x86_64 emulator can run the app and Python entry.

### First runtime slice tests

- Python unit tests (run on the normal backend test suite, no Android needed)
  for the Android credential adapter, config loading, lifecycle result codes,
  and bridge event serialization.
- Android JVM unit tests for the supervisor backoff/crash budget/intentional
  stop, service start guard (provisioned only), and status serialization.
- Instrumented tests on the API 37 emulator: launch, provision with test
  credentials, start service, assert foreground notification and plugin status,
  stop/cleanup, and force-stop behavior.
- Backend integration with a test backend: registration, heartbeat, telemetry,
  pending-command permission denial, allowed diagnostic command, result
  submission, and retry queue behavior.
- Verify the device record shows `Android <version>`, `os_family=android`,
  `root_access=false`, and `push_channel=fcm` when a token exists.

### Lifecycle and real-device tests to record

- Sleep/Doze and screen off: heartbeat resumes according to platform limits;
  record gaps rather than assuming continuous connectivity.
- Service/process kill, crash-loop budget, hang restart, task swipe, battery
  optimization state, and notification permission denial.
- Credential persistence across app restart and unpair cleanup.
- FCM wake-up with backend credentials and Play services on a real device;
  polling fallback without those.
- No double agent: UI restart must not start a second runtime heartbeat stream.

### CI gates

All repository gates in `AGENTS.md` still apply. In addition, update the
Android workflow when the implementation lands:

- expected APK permissions and resource/content assertions;
- Python staging/library presence assertions (no full backend models or
  secrets in the APK);
- Gradle lint/unit/instrumented tests;
- keep release keystore signing, Termux agent tests, and arm64 emulator
  coverage deferred.

## 13. Delivery slices

| Slice | Contents | Exit criteria |
|---|---|---|
| 0 (this document) | Design, risks, constraints, staged plan | Reviewed design; no runtime code |
| 1 (proof) | Chaquopy build integration, minimal Python entry, wheel/size/build-time measurements | CI builds debug APK with embedded Python and probes imports on API 37 emulator |
| 2 (first runtime PR) | Foreground service, Kotlin supervisor, Capacitor plugin, native config/credential adapter, heartbeat/telemetry/command-poll runtime, polling delivery baseline | Device online on emulator; stop/cleanup/backoff and permission-denial tests pass |
| 3 | FCM messaging service, token registration/refresh, wake-up bridge, pending-queue fallback status | FCM wake-up works on a real device or fallback is clearly reported |
| 4 | Native action bridge, Android APK update/rollback, Keystore-backed storage, boot/battery hardening, optional separate `:agent` process | Security and lifecycle hardening completed in focused PRs |

Each slice is a separate focused PR; do not merge a PR until explicitly
instructed.

## 14. Open risks and questions

1. **Wheel availability:** `psutil` and any compiled transitive dependency must
   have compatible Android wheels for the chosen Python version and ABIs; if
   not, the runtime slice may need a reduced Android command set or a build-time
   wheel job.
2. **APK growth:** CPython plus native wheels may materially increase download
   size; measure before committing to all ABIs and consider a size budget.
3. **Foreground-service policy:** `specialUse` is appropriate for a sideloaded
   enterprise agent but requires justification if Play distribution is ever
   considered; confirm policy acceptance for the intended delivery channel.
4. **OEM and Doze behavior:** real POS devices may still stop or throttle
   background work; the product must report connectivity honestly and offer
   battery-optimization guidance rather than promise always-on execution.
5. **Process isolation:** same-process Python is simpler for the first slice;
   moving to `:agent` later affects the plugin bridge and store access and
   should be decided after emulator evidence.
6. **FCM availability:** AOSP emulators may lack Google Play services and the
   client config file is not currently in the repository; the runtime must work
   with polling alone and make FCM absence visible.
7. **Update flow:** `PackageInstaller`/unknown-sources confirmation and debug
   signing changes require a separate Android update design; do not claim
   `update_app` works until that slice is tested.
8. **Android identity on real devices:** confirm `Build.VERSION.RELEASE`
   (`Android 14`, `Android 15`, etc.) flows through native config and the
   Python `os_identity` helper so the backend never derives `Linux` or grants
   root capabilities.
