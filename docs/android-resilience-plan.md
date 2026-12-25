# Android Resilience — Review & Implementation Plan

This document applies the lessons from the Windows User App resilience work
(`docs/device-offline-resilience.md`,
`docs/device-resilience-implementation-plan.md`,
`docs/device-boot-resilience-service.md`,
`docs/device-boot-resilience-review.md`, and the Windows device test reports)
to the Android User App, the embedded Python agent, and the shared Python
runtime.

The goal is that an enrolled Android device stays healthy through network loss,
Doze/background restrictions, process crashes, hung runtimes, reboots, app
updates, server outages, and interrupted commands, and that each behavior is
verified with the evidence collector before it is claimed as done.

**Related docs:** `docs/android-embedded-agent.md`,
`docs/android-device-validation.md`, `docs/android-device-setup.md`,
`docs/android-fcm-setup.md`, `docs/test-results/android-device-template.md`.

## 1. Windows resilience baseline

The Windows User App resilience record has two parts:

### Offline and interruption checks

The Windows device reports (`docs/test-results/windows11-brunel-2026-11-02.md`
and `windows10-getfudo-2026-11-02.md`, section 8) recorded 5/5 passes for:

1. Disconnect network → Dashboard offline after about 2.5 minutes
2. Reconnect network → device returns online
3. Offline escalation alert after 5 minutes
4. Sleep/resume → heartbeat resumes
5. Force-kill agent → watchdog restarts it and uptime resets

### Boot-resilience 8-point plan

`docs/device-boot-resilience-service.md` defines the plan:

1. Boot at lock screen without logging in → device reports online
2. Crash recovery → service restarts the agent
3. Hung-agent recovery → hung process is restarted
4. No double agent → app does not spawn a second agent when the service runs
5. `update_app` / `rollback_app`
6. `notify_user`
7. Remote unpair → service stops and credentials are cleaned
8. Source-checkout fallback → child-process model still works

The consortium report records the plan as executed on Brunel Device 003 for
boot at lock screen, crash recovery, no double agent, notify, lock, and
start/stop program; hung-agent, update/rollback, and remote unpair remain
tracked as partial. The older review document still marks several items
unverified, so treat the device reports as the evidence record.

### Windows mechanisms worth reusing

- **Lifetime ownership:** a SYSTEM service starts at boot before login, with
  SCM restart-on-failure; the app detects the service and never spawns a second
  agent.
- **Command routing:** app-dependent actions (`update_app`, `rollback_app`,
  `notify_user`) route over IPC; the service-owned agent handles OS commands.
- **Supervision:** crash backoff, a rolling crash budget, a 10-minute cooldown
  retry after the budget is exhausted, independent liveness heartbeat, and an
  intentional-stop path for unpair/re-enrol/quit.
- **Shutdown integrity:** the supervisor grace period exceeds the agent's
  30-second shutdown timeout so the final OFFLINE heartbeat can land.
- **Offline delivery:** persistent identity, file-backed retry queue,
  permanent/transient error classification, `423 Locked` suspension pause and
  resume, server-authoritative heartbeat time, fail-closed permission checks.
- **Testing:** automated tests cover the pure decision logic, while the real
  resilience claims come from recorded real-device interruption tests.

## 2. Current Android baseline

These pieces already exist and should be preserved.

| Mechanism | Where | Current behavior |
|---|---|---|
| Separate agent process | `HomepotAgentService`, `AgentRuntimeManager`, `AgentControlProvider` | `:agent` owns Python/Chaquopy; the UI process talks through non-exported providers and package-scoped broadcasts |
| Foreground service | `HomepotAgentService` | `specialUse` foreground service, non-exported, `START_STICKY` for process recreation |
| Crash/hang supervisor | `AgentSupervisor`, `PythonRuntimeHost` | Backoff `2s/5s/15s/30s`, 4 restarts / 5 minutes, stable-online reset, 90-second hang timeout with 5-second watchdog, intentional stop/unpair handling, typed lifecycle results |
| Boot start | `BootReceiver` | Starts on `BOOT_COMPLETED` only when provisioned and `homepot_agent_enabled=true`; logs OEM foreground-start failures |
| Credentials and identity | `AgentConfigStore`, Keystore AES-GCM | Encrypted managed keys, stable `agent_identity`, survives restarts and normal updates |
| Shared Python agent | `real_device_agent.py`, `command_poller.py`, `retry_queue.py` | Error classification (`401/403/404/409` permanent, `423` pause/resume), persistent retry queue, fail-closed permissions, server-authoritative heartbeat, final offline heartbeat on graceful stop |
| Push delivery | `HomepotFirebaseMessagingService`, `AgentPushTokens`, `push_listener.py` | FCM token persistence/refresh, data-only wake-ups, polling fallback when FCM is absent |
| APK updates | `ApkUpdateManager`, `ApkInstallReceiver`, `ApkResultOutbox` | Persisted session state, PackageInstaller confirmation flow, durable result outbox with JobScheduler retry and permanent-failure classification |
| Local visibility | `AppEventLog`, `AgentStatus`, logs page | Native application events and status snapshots; Dashboard shows heartbeat/uptime/restarts/push |
| Validation tooling | `tools/android-device-evidence.py`, `docs/android-device-validation.md` | Read-only evidence snapshots for baseline, reboot, Doze, FCM, and update phases |

Android already inherits the shared Python agent's graceful-offline, error
classification, suspension, and server-time behavior. The gaps below are the
remaining differences from the Windows resilience model.

## 3. Failure classes and target behavior

| Failure | Current Android behavior | Target behavior |
|---|---|---|
| Network loss | Heartbeats fail; retry queue accumulates; backend marks offline after the stale threshold | Stay responsive, bound and deduplicate queue, reconnect without stale-connection errors, return online automatically |
| Network reconnect / Wi-Fi to mobile handoff | First request may fail on stale keep-alive; no network callback triggers immediate retry | Reset/resume HTTP connections and heartbeat immediately on network change |
| Screen off / Doze | Foreground service keeps runtime alive, but network/CPU may be deferred; FCM wake helps only while runtime is running | Record and document actual Doze behavior; FCM wakes active runtime, polling resumes after Doze; test on target OEM |
| Runtime crash | `AgentSupervisor` restarts with bounded backoff | Same, plus recover after the crash-loop limit via a cooldown retry rather than staying in `ERROR` |
| Hung runtime | Independent `runtime_alive` watchdog force-stops and restarts | Preserve; add device evidence for hung-runtime recovery where testable |
| Process/service kill | `START_STICKY` recreates the foreground service unless user force-stops or OEM blocks it | Recover after ordinary process kill; document force-stop as terminal until user launch |
| App update / package replacement | Update flow installs new APK; no `MY_PACKAGE_REPLACED` receiver | Restart the agent/service after a successful update or package replacement without waiting for a manual launch |
| Device reboot | `BOOT_COMPLETED` starts after first unlock when enabled | Record unlock/OEM behavior; decide whether direct-boot support is needed for the fleet |
| Remote unpair / revoke | Python exits `unpaired`; service stops and credentials are cleaned | Preserve; verify stale-credential loops stop promptly and no queued work resurrects the service |
| Command interrupted mid-flight | ACK before execution can strand a command in `SENT`; reboot can race the result POST | Durable executed-command journal / at-most-once semantics; fire-and-forget reboot/restart once initiated |
| Server outage | Agent keeps running locally but Dashboard only sees missing heartbeat; no clear three-way local state | Distinguish online / server-unreachable-but-agent-up / agent-down in local status and logs |
| OEM battery restriction | Operator guidance only; status reports `batteryOptimizationIgnored` | Record restriction state and recovery behavior; keep explicit operator guidance |

## 4. Prioritised implementation sequence

Work in this order. Each item should be a small, independently reviewable PR.
Status values are plain words; do not mark an item Done until the stated
acceptance evidence exists.

### R1 — Android resilience test baseline and evidence matrix

**Status:** Done (Android 17 emulator baseline recorded; physical Pixel 9 OEM
pass still pending)

**Evidence:** `docs/test-results/android-brunel-2026-12-23.md` and the
`0.3.64` follow-up pass in
`docs/test-results/android-brunel-2026-12-24.md`

**Why first:** the Windows claims were trustworthy because they were tested on
real devices with recorded results. Android has the evidence collector and
validation phases, but no recorded resilience pass yet.

**Changes:**

- Extend the Android validation runbook and device test template with explicit
  scenarios for:
  - network loss → offline → reconnect → online
  - offline escalation alert
  - Wi-Fi to mobile-data handoff
  - screen off / Doze / wake and command delivery
  - force-stop, ordinary process kill, and hung runtime
  - reboot/unlock without opening the app
  - app background and foreground transitions
  - failed or interrupted update/package replacement
  - server-unavailable local behavior
- Add a `resilience` evidence phase to `tools/android-device-evidence.py`
  covering network state alongside the existing device/runtime/power/boot
  evidence.
- Run the baseline pass on the Pixel 9 (or the target test device) using
  `tools/android-device-evidence.py` and record the results in a new
  `docs/test-results/android-<org>-<date>.md` report.

**Files:** `docs/android-device-validation.md`,
`docs/test-results/android-device-template.md`,
`tools/android-device-evidence.py` and its tests, plus the recorded test
report.

**Acceptance criteria:**

- Every scenario has an evidence directory and an explicit Pass/Fail/Blocked
  note.
- Offline and reconnect timings are recorded against the Dashboard and backend
  logs.
- Doze, reboot, and update behavior are recorded with OEM-specific notes.
- No credentials, tokens, or screenshots containing secrets are committed.

**R1 outcome:** the baseline pass is recorded in
`docs/test-results/android-brunel-2026-12-23.md` on the connected Android 17
emulator reporting as `DEVICE-6FYU-9U2U-6Q6N`. It found a new false-positive
hang/restart issue after long screen-off idle and left offline escalation,
update/package replacement, and server-unavailable checks as Blocked for a
follow-up window/staging test. Physical Pixel 9 validation remains pending.
The `0.3.64` follow-up report records emulator passes for network
loss/reconnect, ordinary process kill, force-stop/relaunch, screen-off/Doze,
and reboot/unlock without the earlier false-positive hang restart.

### R2 — Command delivery durability and reboot/restart semantics

**Status:** Done

**Evidence:** `backend/src/homepot/agent/utils/command_journal.py`,
`backend/tests/test_command_durability.py`,
`backend/tests/test_android_bridge.py` (journal path), and the backend
ACK-terminal guard test in `backend/tests/test_device_commands.py`.

**Why:** this is the open W3 item in the shared Python agent and affects
Android commands, especially destructive or reboot actions.

**Changes:**

- Fix the ACK-before-execute strand: an ACK failure must not skip execution
  permanently, and re-polling must not double-execute a destructive command.
- Persist a bounded durable "recently executed command" journal and the result
  before reporting, following the at-most-once design in `ADR-0001`.
- Treat `restart` / `shutdown` as fire-and-forget once initiated, so a device
  reboot cannot leave a command stuck in `SENT`. Verify Android's
  `DevicePolicyManager.reboot()` path reports consistently.
- Keep Android's native update/rollback durable outbox behavior unchanged.

**Files:** `backend/src/homepot/agent/real_device_agent.py`,
`backend/src/homepot/agent/utils/command_poller.py`, new durable journal
helper, tests.

**Acceptance criteria:**

- Simulated ACK failure cannot lead to a `SENT` command that never executed.
- Re-polling after a simulated crash never executes the same `command_id`
  twice.
- Reboot/restart completes or fails cleanly without a permanently `SENT`
  command.
- Android bridge tests cover the journal path through the embedded entry point.

**R2 outcome:** the agent now executes locally before ACK, persists the result
to a bounded atomic journal (`.agent_command_journal.json` in the identity or
Android files directory), retries only result delivery, and flushes unreported
results after restart/reboot. A delayed ACK can no longer regress a terminal
command on the backend. Android update/rollback keeps its native durable
outbox path.

### R3 — Bounded, durable retry queue

**Status:** Done

**Evidence:** `backend/src/homepot/agent/utils/retry_queue.py` and
`backend/tests/test_agent_retry_queue.py`.

**Why:** Android has more frequent intermittent connectivity and process
death; the current queue is unbounded, rewritten in full, non-atomic, and lacks
jitter/dedupe.

**Changes:**

- Cap queue size and add per-item TTL.
- Deduplicate by endpoint/key (for example heartbeat and telemetry superseded
  samples).
- Add jitter to exponential backoff so recovering devices do not thundering
  herd.
- Prioritise command ACK/result traffic over stale telemetry/heartbeat payloads.
- Write the queue atomically (temporary file plus rename) and preserve or
  isolate corrupted files rather than silently starting empty.
- Reuse the durable-outbox patterns already used by `ApkResultOutbox` where
  useful.

**Files:** `backend/src/homepot/agent/utils/retry_queue.py`,
`backend/src/homepot/agent/real_device_agent.py`, tests.

**Acceptance criteria:**

- A long outage cannot grow the queue without bound.
- Queue writes survive simulated process termination without corruption.
- Reconnect order prioritises command traffic.
- Unit tests verify caps, TTL, dedupe, jitter bounds, and atomic writes.

**R3 outcome:** `RetryQueue` now enforces a default maximum of 500 entries and
a 7-day per-item TTL (overridable through `retry_queue_max_entries` and
`retry_queue_ttl_seconds`), deduplicates heartbeat/telemetry/device-DNA
snapshots to the latest payload, preserves command ACK/result entries by URL,
delivers command traffic before alerts/logs/heartbeat/telemetry, applies
0.8-1.2x jitter to backoff, preserves item `method` metadata, writes atomically,
and quarantines corrupt queue files instead of silently overwriting them.

### R4 — Shutdown and final-OFFLINE integrity

**Status:** Partial (implementation complete; on-device stop/cleanup
verification pending the next installable APK)

**Why:** Android currently waits 10-15 seconds for cleanup while the Python
shutdown timeout defaults to 30 seconds, and service destruction does not wait
for the final OFFLINE heartbeat.

**Changes:**

- Align Android cleanup/service stop timeouts with the agent's
  `shutdown_timeout_seconds` (or reduce the agent shutdown budget deliberately
  and document it).
- Let `AgentSupervisor.stop()` / service stop wait for the Python runtime to
  finish its graceful final heartbeat when the process remains alive.
- Keep force-stop/user-kill behavior explicit: no false claim that Android can
  post OFFLINE after an abrupt process kill; the backend offline sweep remains
  the backstop.

**Files:** `user_app/android/app/src/main/java/com/homepot/agent/AgentRuntimeManager.java`,
`AgentSupervisor.java`, `HomepotAgentService.java`, `PythonRuntimeHost.java`,
`AgentControlProvider.java`.

**Acceptance criteria:**

- Intentional stop/cleanup on a connected device flips the Dashboard OFFLINE
  immediately (no 2.5-5 minute wait).
- Force-stop and abrupt kill are recorded as expected timeout-dependent
  recovery, not as graceful offline.
- Cleanup still succeeds within the timeout on a stuck runtime.

**R4 outcome:** Android now reads `shutdown_timeout_seconds` from the agent
config overlay (default 30s), waits the configured timeout plus a 5s grace
window for the Python agent to finish its final OFFLINE heartbeat, and keeps
the foreground service alive during that window. Cleanup waits the same budget,
force-interrupts on timeout, then clears credentials and local state within a
bounded total timeout; provider/plugin waits are derived from that budget
instead of a fixed 15s. Force-stop and abrupt kill remain backend offline-sweep
cases. Existing `AgentSupervisorTest` passes including the new `stopAndWait`
test; on-device stop/cleanup verification remains pending because the connected
emulator's installed APK was signed with a different debug key than the local
build.

### R5 — Crash-loop cooldown recovery

**Status:** Done

**Evidence:** `AgentSupervisorTest.crashLoopCooldownRetriesAndResetsBudget`,
`AgentSupervisorTest.intentionalStopCancelsCrashLoopCooldown`, and the existing
restart-request/unpair supervisor tests.

**Why:** after 4 restarts in 5 minutes, the Android supervisor enters
`STATE_ERROR` and stops scheduling restarts; Windows retries after a cooldown.

**Changes:**

- Add a cooldown timer after the crash-loop limit (for example 10 minutes)
  that resets the budget and retries once, matching Windows behavior.
- Keep intentional stop, unpair, and `restart_requested` excluded from the
  crash budget.
- Surface `ERROR`/reconnecting state in status without losing the service.

**Files:** `user_app/android/app/src/main/java/com/homepot/agent/AgentSupervisor.java`,
`AgentRuntimeManager.java`, `HomepotAgentService.java`, JVM tests.

**Acceptance criteria:**

- JVM tests verify cooldown retry, budget reset, and no retry after
  intentional stop/unpair.
- A simulated persistent runtime failure recovers after cooldown without
  requiring app launch or reboot.

**R5 outcome:** after the crash-loop limit, `AgentSupervisor` enters `ERROR`
(visible in status with the error message) and schedules a 10-minute cooldown
retry that clears the crash budget and restarts the runtime through the same
supervisor path. Intentional stop, unpair, and manual start cancel or bypass
the pending cooldown; `restart_requested` continues to bypass the crash
budget. The foreground service remains alive while in `ERROR` so recovery does
not require app launch or reboot.

### R6 — Network-change and Doze reconnection hook

**Status:** Partial (implementation and automated tests complete; emulator
Doze/FCM wake evidence passed on `0.3.64` in
`docs/test-results/android-brunel-2026-12-24.md`; Wi-Fi/mobile handoff and
physical Pixel 9 OEM evidence pending)

**Evidence:** `test_agent_network_resilience.py` covers the resettable client
swap/retirement/shutdown, wake callback ordering, pending/thread-safe wake
behavior, immediate heartbeat and retry-flush wakes, and Android entry wake.
`docs/test-results/android-brunel-2026-12-24.md` records the emulator network
loss/reconnect and screen-off/Doze/FCM pass on `0.3.64`.

**Why:** Android has no `ConnectivityManager.NetworkCallback` and no
`pool_pre_ping`/HTTP client reset; Wi-Fi/mobile handoff and Doze exit can hit
stale keep-alives and wait out retry backoff.

**Changes:**

- Register a network callback in `:agent` (or forward from the main process)
  and trigger an immediate heartbeat/command poll on connectivity regain.
- Reset/recreate or pre-ping the shared HTTP client on network change and
  resume; evaluate `httpx` connection pool settings.
- Document whether FCM wake only covers an active runtime; verify service
  recreation path separately and avoid promising wake from a force-stopped app.
- Evaluate whether a short `WakeLock` is justified for critical network sends
  or whether foreground-service plus FCM behavior is sufficient on target
  devices.

**Files:** Android native agent host/manager, Python agent client
configuration, validation runbook, tests.

**Acceptance criteria:**

- Wi-Fi to mobile handoff produces at most one missed heartbeat/poll and
  recovers without waiting for full backoff.
- Screen-off/Doze test records FCM wake behavior and polling recovery.
- No regression in battery usage or foreground-service notification behavior.

**R6 outcome:** `AgentNetworkMonitor` registers a default-network callback in
`:agent` only while the runtime is started and stops it on intentional stop,
cleanup, unpair, or service destruction. Validated connectivity regain (and
FCM/manual wake) invokes a Python wake callback that swaps
`ResettableAsyncClient` to a fresh `httpx.AsyncClient` pool before setting
heartbeat, command-poll, and retry-flush wake events, retiring the old
transport after a grace delay so in-flight requests finish. Internal log
markers for device evidence are `HomepotAgentManager` "Default network
available; waking agent runtime" and Python connectivity events. FCM wake is
documented as active-runtime only; force-stopped packages require a user
launch, and ordinary process kill recovery uses `START_STICKY`. No persistent
`WakeLock` was added; a bounded one-shot lock is deferred unless Doze
evidence shows deferred sends. The `0.3.64` emulator pass recorded FCM wake delivery and command completion
during forced deep idle plus stable PIDs/restart count through screen-off/wake,
and network restore with stale-heartbeat/queue recovery. On-device
Wi-Fi-to-mobile handoff, a longer Doze soak, battery/notification comparison,
and physical Pixel 9 OEM evidence remain pending.

### R7 — Boot and package-replacement recovery

**Status:** Partial (implementation and automated/manifest tests complete;
package-replacement on-device evidence and physical OEM lock-screen validation
pending the next installable signed APK; reboot after unlock already Pass on
the Android 17 emulator in `docs/test-results/android-brunel-2026-12-23.md` and
`docs/test-results/android-brunel-2026-12-24.md`)

**Evidence:** `AgentLifecycleTest` manifest assertions cover
`BOOT_COMPLETED`/`MY_PACKAGE_REPLACED` filters and non-direct-boot declaration;
`packageReplacementStartsEnabledAgent` covers enabled start, event logging, and
disabled no-start. R1 device reports sections 8.11 record the emulator reboot
after unlock; the `0.3.64` report confirms `BOOT_COMPLETED` startup, credential
and push-token persistence, and heartbeat recovery without opening the app.

**Why:** Android currently handles only `BOOT_COMPLETED` after first unlock and
has no `MY_PACKAGE_REPLACED` receiver; an update can leave the agent down until
the app is launched or the device reboots.

**Changes:**

- Add package-replacement handling so a successful APK update restarts the
  agent/service when the persisted enabled flag is still true.
- Test and document boot at lock screen / first unlock and OEM foreground-start
  restrictions.
- Decide explicitly whether Android direct-boot support is required; do not
  claim pre-unlock startup unless credentials/Keystore and Android components
  are configured for it and tested.

**Files:** `AndroidManifest.xml`, `BootReceiver.java`, update/install receiver
or service start path, validation runbook, device test report.

**Acceptance criteria:**

- Reboot without opening the app returns the device online after unlock when
  enabled and not force-stopped.
- A successful app update returns the device online without a manual app
  launch.
- Locked-boot/direct-boot behavior is explicitly documented for the fleet.

**R7 outcome:** `BootReceiver` now handles both `BOOT_COMPLETED` and
`MY_PACKAGE_REPLACED` under the existing `RECEIVE_BOOT_COMPLETED` protection.
Both paths require provisioned credentials and `homepot_agent_enabled=true`;
package replacement logs category `app_update` with "Package replacement start
requested agent service" or a warning on OEM/Android launch failure. Explicit
stop, cleanup, and unpair remain stopped, and a signing-key mismatch still
requires uninstall/reinstall with fresh enrolment. The app explicitly does not
claim direct-boot support: no `LOCKED_BOOT_COMPLETED` receiver,
`directBootAware=false`, and Keystore/SharedPreferences remain
credential-protected, so fleet startup is after first unlock. Remaining
evidence: a signed update/package replacement on device without opening the app
and a physical OEM lock-screen/reboot pass.

### R8 — Local health and observability

**Status:** Partial (implementation and automated tests complete; on-device
backend-unreachable validation pending the next installable APK)

**Evidence:** `AgentSupervisorTest` separates runtime and backend errors;
`AgentStatusTest` covers local/backend state serialization and credential
redaction; `logs.test.tsx` covers Android Application Events rendering without
the removed Local Agent section;
`test_android_bridge.py` covers restart context in lifecycle, audit, and log
events. `docs/test-results/android-brunel-2026-12-24.md` records emulator
process-kill/force-stop/reboot recovery and server audit evidence on `0.3.64`.

**Why:** Windows gap W8 remains: during a server outage, missing heartbeats
cannot distinguish "agent crashed" from "agent healthy, server unreachable".
Android has richer local status primitives but hides the runtime card.

**Changes:**

- Maintain a local health signal/status path that distinguishes online,
  server-unreachable-but-agent-running, and agent-down/error states.
- Surface the essential state in the User App Logs/status or a compact status
  indication without reintroducing the removed Agent Runtime card.
- Report actionable offline/restart reasons to backend logs/events where
  possible.

**Files:** `AgentStatus.java`, `AgentRuntimeManager.java`,
`HomepotAgentService.java`, frontend status/log components, tests.

**Acceptance criteria:**

- With the backend unreachable, app status/logs distinguish local agent health
  from backend reachability.
- Force-stop/kill/restart/hang events are visible in the app event log and
  test evidence.
- No credentials or tokens are exposed in status payloads.

**R8 outcome:** `AgentSupervisor` now keeps `lastBackendError` separate from
`lastRuntimeError`, and `AgentStatus` exposes `localHealth` (`healthy`,
`starting`, `restarting`, `error`, `stopped`) and `backendReachability`
(`online`, `unreachable`, `unknown`) plus `lastRuntimeError`, with bounded
redaction of common secret/token patterns. The foreground notification shows
local health and backend unreachable separately. The Android Logs page renders
the same layout as every other User App platform; the previous Local Agent
status strip was removed, while local health and backend reachability remain in
`AgentStatus`, the notification, and Application Events.
`AppEventLog` records backend/local-health transitions, supervisor crash/hang
reasons, and unclean-shutdown recovery after process kill. Native restart
reasons are passed to Python startup config and emitted in lifecycle bridge
events, `agent_started` audit metadata, and a backend `lifecycle` log event when
reachable. Remaining evidence: on-device backend-unreachable run showing
Application Events/notification evidence and physical device evidence for
kill/restart/hang event-log entries.

## 5. Android resilience test matrix

Use the read-only evidence collector for every run and keep raw snapshots in
the git-ignored `soak-runs/android-evidence/` directory.

| Scenario | Suggested setup | Expected evidence |
|---|---|---|
| Network loss | Disable Wi-Fi/mobile data or use airplane mode on the test device | No crash loop; Dashboard offline after threshold; queue grows within bounds |
| Reconnect | Restore network | Device returns online; queued traffic flushes in priority order; no duplicate command execution |
| Wi-Fi to mobile handoff | Disable Wi-Fi while mobile data stays on | At most one missed poll/heartbeat; automatic recovery |
| Screen off / Doze | `KEYCODE_SLEEP`, restricted standby bucket, `dumpsys deviceidle force-idle`; restore afterwards | FCM wake and/or polling recovery recorded; heartbeat resumes after wake |
| App background | Home button/recents while service stays foreground | Heartbeat and command polling continue; no OEM kill |
| Force-stop | `adb shell am force-stop com.homepot.agent` | Documented terminal behavior: no automatic restart until user launch; backend offline sweep marks offline |
| Ordinary process kill | Kill app/`:agent` process via `adb shell am kill` or test tooling | `START_STICKY`/service recovery returns runtime and heartbeat |
| Hung runtime | Debug/test hook or documented debugger method; JVM test coverage | Watchdog force-stops and restarts; uptime/restarts update |
| Reboot | `adb reboot`, wait for device, unlock without opening the app | BootReceiver/service starts; device online; comparison shows boot count up and uptime reset |
| App update | Push signed update/rollback through Dashboard or Settings | Install result reported once; agent returns online; credentials persist |
| Server outage | Use test/staging backend or block the test endpoint while leaving local network up | App local status shows agent healthy but backend unreachable; queued payloads flush on recovery |
| Command interruption | Queue a command while toggling network or rebooting the device | Command reaches terminal state or is fire-and-forget by design; no duplicate execution |

Record results with `docs/test-results/android-device-template.md` and use
`docs/android-device-validation.md` as the operational guide.

## 6. Non-goals and guardrails

- No Android `root_access`; root-gated commands stay denied/Not Supported.
- No Termux or on-device Python installation requirement.
- No service-account keys or credentials in the APK, logs, or status payloads.
- Do not claim boot-before-unlock or force-stop recovery unless tested on the
  target OEM and documented.
- Keep all resilience behavior compatible with the existing trust model:
  `device_permissions` is fetched from the backend and privileged commands stay
  fail-closed when permissions cannot be confirmed.
