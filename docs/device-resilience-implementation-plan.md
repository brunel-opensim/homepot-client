# Device Resilience — Review & Implementation Plan

This document records the outcome of the review of
[Device Offline Resilience & Failure Modes](device-offline-resilience.md) and the
first two ADRs
([ADR-0001](adr/0001-command-delivery-semantics.md),
[ADR-0002](adr/0002-agent-supervision-and-lifetime.md)), and turns the confirmed
gaps into a prioritised implementation backlog. It is the starting point for the
next implementation PR(s); work here should be split into small, independently
reviewable PRs rather than one large change.

## Review outcome

The analysis and both ADRs were reviewed line-by-line against the codebase.
**Verdict: accurate** — every technical claim was verified, and CI is green
(MkDocs `--strict`, code quality, and the full test matrix). Highlights of the
verification:

- Gap 1 (no supervision) — `user_app/electron/main.ts` `child.on('exit')` logs
  and clears the handle but never restarts; `watchdog_enabled: true` is a no-op
  on Windows (`_watchdog_loop` only calls `systemd.daemon.notify`).
- Gap 2 (ACK-then-execute strand) — confirmed in `pending_commands_loop`: a
  failed ACK enqueues the ACK and `continue`s (skips execution), so a later
  `retry_flush_loop` flips the command `PENDING → SENT` without it ever running.
- Gap 3 (shutdown race) — `killAgent()` SIGKILLs after **3 s** while the agent's
  `shutdown_timeout_seconds` is **30 s**.
- Gap 5 (clock skew) — `agent_service.update_heartbeat` persists
  `payload.timestamp` (device clock); `_compute_connectivity` compares it to
  server `datetime.now(utc)`.
- Gap 6 (permanent errors retried forever) — `post_json` treats every non-2xx
  identically and `RetryQueue` has no terminal state.
- Gap 7 (unbounded queue) — no size/TTL cap, full-file rewrite per `enqueue`,
  deterministic `30·2ⁿ` backoff with no jitter.
- Gap 8 (no local health) — the Electron-spawned agent runs `ipc_enabled: false`.
- Gap 9 (sleep/hibernate) — no `pool_pre_ping` anywhere in the agent client.
- The "What already survives" table and the recovery-path flows
  (`waitForOffline` 12 s cap, `unpair-<deviceId>` idempotency, "server
  revocation pending" fallback) all match their cited source.

## Review refinements (fold into the analysis/ADRs)

Four non-blocking, one-line refinements to apply to
`device-offline-resilience.md` / ADR-0001 before or alongside implementation:

1. **Cadence precision** — the stale-devices section says the agent "continues
   polling `…/pending` and POSTing heartbeats" on a "~60s" cadence. Live-log
   analysis shows a single reject per minute — that is the **command poll**
   (60 s standalone / 15 s Electron), *not* the 30 s heartbeat. Suggested
   wording: *"…visible in the live log as a device auth-rejecting on a fixed
   ~60s cadence — the command poll (30s heartbeat rejects would also appear if
   that loop were still active)."*

2. **Summary/ADR alignment** — "Recommended resilience layers" item 2 says
   "Exactly-once / at-most-once commands" but ADR-0001 settles on **at-most-once**
   (exactly-once deferred). Reword the summary to "at-most-once command delivery
   (durable executed-command journal)".

3. **`{command_id}` disambiguation** — ADR-0001 writes
   `PUT /api/v1/devices/{id}/status`; the path segment is the **command** id
   (`PUT /api/v1/devices/{command_id}/status`), and the ACK endpoint is
   `POST /api/v1/devices/{device_id}/commands/{command_id}/ack`.

4. **`main.py` disambiguation** — the stale-device/command-expiry loops live in
   `backend/src/homepot/main.py` (entrypoint), not the FastAPI app
   `backend/src/homepot/app/main.py`. Cite them as `homepot/main.py`.

## Implementation roadmap

Ordered by impact. Each item lists the gap it closes, the change, the files
touched, and acceptance criteria. Gaps are numbered as in
`device-offline-resilience.md`.

### W1 — Error classification: stop retrying permanent failures (gap 6) — **first PR**

A removed/unpaired device whose agent is still running currently retries
forever (this is the live `DEVICE-5XE4-28KV-3PGB` noise). This is the smallest,
highest-value change and the natural first PR.

- **Change:** classify request failures as *transient* vs *permanent* at the
  agent HTTP layer (`post_json`, `post_json_parsed`, `get_json`,
  `ack_command_backend`, `update_command_status`, `fetch_device_permissions`).
  - Permanent → HTTP `401`/`403` (revoked credentials), `404` (unpaired/removed),
    `409` (conflict). Do **not** enqueue for retry; log once, set a terminal
    "removed from backend" state, and stop the affected loop(s).
  - Transient → `5xx`, `429`, `408`, network errors, timeouts, SSL drops. Keep
    the existing enqueue + exponential-backoff behaviour.
- **Files:** `backend/src/homepot/agent/real_device_agent.py`,
  `backend/src/homepot/agent/utils/command_poller.py`,
  `backend/src/homepot/agent/utils/retry_queue.py` (only if a terminal-state
  flag is stored here), plus agent tests.
- **Acceptance criteria:**
  - A device unpaired/removed on the Dashboard stops producing auth-reject log
    lines within one poll cycle of the change (≤60 s standalone, ≤15 s Electron).
  - A transient outage (server down / 5xx / timeout) still enqueues and recovers
    unchanged.
  - Unit test coverage for each permanent code (`401/403/404/409`) and a
    transient case (`500`, timeout).

### W2 — Electron agent supervisor (gap 1, ADR-0002) — Done

- **Change:** Electron restarts the agent on *unexpected* exit with crash-loop
  backoff (3 restarts / 5 min, then a 10-minute cooldown retry), skips the
  restart when the stop was intentional (unpair / re-enrol / quit), and
  SIGKILLs a *hung* agent that stops emitting its
  `__HOMEPOT_AGENT_ALIVE__` heartbeat for 60 s. Implemented in
  `user_app/electron/main.ts` and `user_app/electron/agentSupervisor.ts`.

### W3 — Command delivery semantics (gap 2, ADR-0001)

- **Change:** adopt **at-most-once** with a durable "recently executed
  `command_id`" journal. Persist the result (or the executed `command_id`)
  *before* reporting, and skip any `command_id` already in the journal on
  re-poll. This fixes the ACK-fail strand and eliminates double-execution of
  destructive commands.
- **Files:** `backend/src/homepot/agent/real_device_agent.py`
  (`pending_commands_loop`, `command_result_loop`), a new durable journal helper,
  plus agent tests.
- **Acceptance criteria:** the "acknowledged but never executed" case can no
  longer strand a command in `SENT`; a `restart`/`shutdown`/`run_command` is
  never executed twice across crashes/re-polls.

### W4 — Shutdown integrity (gap 3)

- **Change:** align the Electron kill grace period with the agent's
  `shutdown_timeout_seconds` (30 s), or let the agent self-exit and have Electron
  *wait*, so the graceful final-OFFLINE heartbeat (`send_final_offline_heartbeat`)
  lands before SIGKILL.
- **Files:** `user_app/electron/main.ts` (`killAgent`), optionally the agent
  shutdown path.
- **Acceptance criteria:** app quit reliably flips the device OFFLINE immediately
  (no 300 s window) when the network is up.

### W5 — `restart`/`shutdown` fire-and-forget (gap 4)

- **Change:** acknowledge `restart`/`shutdown` as executed at *initiation*
  (`_system_control` already returns `"{type} initiated"`), and stop expecting a
  terminal result — so a host that dies mid-report no longer strands the command
  in `SENT`.
- **Files:** `backend/src/homepot/agent/utils/command_poller.py`
  (`_system_control`, `process_command`).
- **Acceptance criteria:** a reboot/power-off that races the report POST resolves
  to a non-stranded terminal state.

### W6 — Clock authority for `last_heartbeat_at` (gap 5)

- **Change:** set `last_heartbeat_at` to server receive time on the heartbeat
  endpoint (keep `payload.timestamp` for display), so connectivity cannot be
  corrupted by device clock drift. Optionally flag large client/server skew.
- **Files:** `backend/src/homepot/app/services/agent_service.py`,
  `backend/src/homepot/app/repositories/agent_repository.py`,
  `backend/src/homepot/app/api/API_v1/Endpoints/AgentHeartbeatEndpoint.py`.
- **Acceptance criteria:** a device with a skewing clock is reported online/
  offline by server time; emulator and real-device paths are consistent.

### W7 — Bounded, jittered, prioritised retry (gap 7)

- **Change:** cap queue length, add per-item TTL, dedupe by `(url, key)`, add
  random jitter to `30·2ⁿ` backoff, and prioritise command ACK/status over stale
  telemetry/heartbeat on reconnect (telemetry is superseded anyway).
- **Files:** `backend/src/homepot/agent/utils/retry_queue.py`,
  `backend/src/homepot/agent/real_device_agent.py` (`retry_flush_loop`).
- **Acceptance criteria:** bounded disk growth during long outages; no lockstep
  reconnect burst (jitter verified); stale telemetry does not delay command
  traffic.

### W8 — Local health signal (gap 8) — Done

- **Change:** Electron `agent:status` now includes local agent health
  (`localHealth`, `healthy`, `mode`, `lastHeartbeatAt`) from the supervised
  child heartbeat or owning OS service. HomeDashboard polls it and renders
  *online / server-unreachable-but-agent-healthy / agent-down* independently
  of the backend status poll.
- **Files:** `user_app/electron/agentRuntime.ts`,
  `user_app/electron/ipcHandlers.ts`, `user_app/electron/preloadTypes.ts`,
  `user_app/src/services/agentLocalHealth.ts`,
  `user_app/src/views/HomeDashboard.tsx`.
- **Acceptance criteria:** during a server outage the app distinguishes
  "agent healthy, server unreachable" from "agent crashed/stopped".

### W9 — Wake / network-change reconnection (gap 9) — Done

- **Change:** on `powerMonitor` resume/unlock and/or network-interface change,
  the Electron app sends `SIGUSR1` to the child agent. The agent's wake handler
  runs `ResettableAsyncClient.reset_connections` and immediately wakes
  heartbeat, command-poll, and retry-flush loops. `powerMonitor` suspend pauses
  the hang watchdog and resume resets its deadline so sleep is not treated as a
  hang. A network-interface fingerprint watcher catches Wi-Fi/Ethernet/VPN/DHCP
  changes. The agent watchdog also detects a wall-clock jump across host
  sleep/hibernate and triggers the same reset/wake without Electron, covering
  the macOS pre-login LaunchDaemon and standalone runs. Windows continues to
  use its service/push path.
- **Files:** `user_app/electron/main.ts`, `user_app/electron/agentRuntime.ts`,
  `user_app/electron/networkMonitor.ts`,
  `backend/src/homepot/agent/real_device_agent.py`.
- **Acceptance criteria:** resume from sleep or a network change wakes the agent
  without waiting out the heartbeat/command poll interval, resets stale HTTP
  keep-alive connections, and does not trigger a false hang restart after sleep.

## Suggested first PR — W1 detail

The single highest-value, lowest-risk change is **error classification (W1)**.
It directly eliminates the live stale-device log spam (a removed device polling
forever under dead credentials) and is a local agent-only change with no
schema/API surface.

Suggested shape:

1. Add a classification helper (e.g. `is_permanent_status(code: int) -> bool`
   returning `True` for `{401, 403, 404, 409}`).
2. Thread the classification through `post_json` / `post_json_parsed` / `get_json`
   so callers can distinguish *transient* (enqueue + backoff) from *permanent*
   (terminal state, no retry).
3. On a permanent failure, log once at ERROR, record a "removed from backend"
   terminal flag, and stop the loop(s) that depend on the dead credential.
4. Verify against the stale device `DEVICE-5XE4-28KV-3PGB` (if still running):
   after the new binary is on that device it must stop emitting auth-reject lines
   within one poll cycle.

Dependencies and note for sequencing: W2 (supervisor) and W3 (delivery
semantics) are the next largest items and are independent of W1; W4/W5 are small
and pair naturally with W2/W3 respectively.

---

## Boot-time agent as a Windows service (pre-login resilience)

The Electron model only comes back after a user logs in, because its
Start-at-Login setting is a **login item**, not a boot-time service. For the
Food Tech Windows fleet (POS/SSK/KDS, PIN-protected) the agent must be online at
the lock screen. The standalone agent already has this (`homepot_agent_service.py`
pywin32 service + `scripts/install-agent.ps1`, Automatic start + `sc failure`
restart-on-failure); the User App model does not.

### Design

- **D1 — Identity in ProgramData.** The agent identity (config with
  `device_id`/`api_key`/`backend_url`) moves to `%PROGRAMDATA%\Homepot\agent`
  on Windows so a service running as SYSTEM can read it. The agent's own
  `WindowsFileStorage` already defaults to `%PROGRAMDATA%\Homepot\credentials`
  (ACL-locked), so the machine-wide location already exists; the User App had
  been writing to `~/.homepot` instead. Stage 1 relocates the config and migrates
  the legacy file.
- **D2 — Service registration.** Register `HomepotAgent` via
  `homepot_agent_service.py` during the app's elevation step (the app already
  grants `homepot-ctl`), with `start= auto` and `sc failure` recovery. The
  service runs the agent with
  `HOMEPOT_AGENT_CONFIG=%PROGRAMDATA%\Homepot\agent\agent-config.json` and
  `ipc_enabled: true` (local IPC on `127.0.0.1:8765`).
- **D3 — No double agent.** The service is the single agent runtime. On start the
  app checks `Get-Service HomepotAgent`; if running it does **not** spawn its own
  child and instead talks to the agent over IPC. If the service is absent
  (source/dev checkout) the app falls back to the current child-process model,
  where the #1213 supervisor/hang-watcher still apply.
- **D4 — Command routing over IPC.** The stdout markers only work because
  Electron supervises the child. Under the service the agent runs as **SYSTEM**,
  so it executes OS commands itself; only the three app-dependent commands go to
  the app over the existing command IPC pending queue:

  | Command | Service mode (SYSTEM agent) |
  |---|---|
  | `run_command`, `run_script`, `health_check`, `restart`, `set_app_policy`, `collect_support_bundle`, ... | executed locally by the agent |
  | `update_app` / `rollback_app` | routed to the app (it self-updates and posts the result) |
  | `notify_user` | routed to the app (native toast) |
  | `restart_agent` | local: agent exits 42 → service exits non-zero → SCM restarts |
  | `unpair` | local: agent exits 43 → service exits cleanly → SCM does not restart |

  The mode is selected by `command_consumer` in the agent config: `"ipc"`
  (default, standalone non-root agent) keeps the existing routing, `"app"`
  (Windows service) routes only `update_app`/`rollback_app`/`notify_user` to IPC.
  The permission gate is unchanged: `_check_permission` runs against
  `device_permissions` **before** routing, so the app only receives owner-granted
  commands.

- **D5 — macOS / Linux.** macOS has the root `/Library/LaunchDaemons`
  equivalent (`com.homepot.agent.service`, Manage-gated through the existing
  elevation helper): the bundled frozen agent runs in `--service-supervisor`
  mode at boot, uses the same `command_consumer: "app"` IPC routing, and
  shares the app's service detection/executor. Linux now has the matching
  root systemd unit (`/etc/systemd/system/com.homepot.agent.service`) with the
  agent copied to `/usr/local/homepot/agent-bin`, the same supervisor/IPC
  routing, and helper-driven install/stop/wake/uninstall/deprovision.

### Risks (documented pros/cons)

- `notify_user` toasts and self-update become "only when the app is running" for
  a headless/kiosk device — a real semantic change.
- Identity moves to machine-wide `%PROGRAMDATA%` (broader visibility); mitigated
  by the existing `icacls` ACL lockdown and `0o600` file mode.
- Double-agent is a failure mode if app/service detection is wrong — must be
  fail-closed.
- The app's crash-loop supervisor is bypassed under the service; SCM recovery is
  the equivalent and must be verified.

### Staging

1. **Identity relocation + migration** — Electron writes the agent config
   machine-wide and migrates the legacy file. (Done.)
2. **Service wrapper + registration** — frozen `homepot-agent-service.exe`
   (PyInstaller + pywin32) and the `install-agent-service` /
   `uninstall-agent-service` elevation ops. (Done; SCM dispatch fixed and the
   binary now built/shipped.)
3. **Command routing in service mode** — `command_consumer: "app"` plus the
   `pending_commands_loop` routing so only `update_app`/`rollback_app`/
   `notify_user` go to the app. (Done.)
4. **App detection + command executor** — the app detects the running service
   (`sc query HomepotAgent`), skips its own child spawn, writes the service-mode
   config (`ipc_enabled: true`, `command_consumer: "app"`, stable `ipc_token`)
   and drains `GET /ipc/commands/pending`, executing `update_app` /
   `rollback_app` / `notify_user` and posting results back. (Done.)
5. **Packaging + service installation** — `homepot-agent-service.exe` is built
   by the Windows CI job, shipped in `resources/bin`, and installed by
   `ensureAgentService()` through the SYSTEM elevation helper at launch, removed
   on unpair and on "Manage device" revoked. (Done.)
6. **macOS LaunchDaemon** — `com.homepot.agent.service` plist rendered by
   `launchDaemon.ts`, installed/uninstalled through the POSIX `homepot-ctl`
   helper, supervised by the frozen agent's `--service-supervisor` mode, and
   wired into the same service detection and IPC app-command executor. (Done;
   requires the owner's Manage grant.)

### Service installation: pros and cons

The app now installs a **SYSTEM service with `start= auto`** on a packaged
Windows device, without a per-install UAC prompt, once the owner has granted
**Manage device** (which is what provisions the SYSTEM elevation task).

- Pros: the agent is online at the lock screen after any reboot, crash recovery
  is SCM-driven, and the device does not depend on a user logging in.
- Cons: the agent process runs as SYSTEM rather than as the logged-in user. The
  owner's toggles still gate every command (`device_permissions` +
  `_check_permission`), and `homepot-ctl` remains the only elevation surface, but
  a device-local admin sees a privileged service they did not install by hand.
- Guardrails: installation requires a packaged build, an enrolled device and a
  **provisioned managed elevation**; removal happens before the elevation task is
  unregistered (explicit teardown/unpair) and before agent files are deleted
  (unpair); the service name and the app's constant are pinned by a test.
- Rollback: revoke "Manage device" (withdraws backend consent, keeps the device
  connected and the elevation layer installed for prompt-free re-grant), or
  unpair (removes the service). If the service cannot be installed, the app
  logs the reason and keeps the child-process model.

### Upgrade note (IPC token)

The agent reads `ipc_token` / `ipc_enabled` / `command_consumer` **once, at
startup**. `ensureAgentService()` writes the service-mode config before starting
the service, so a fresh install is consistent. A service that is already running
with an older config (e.g. installed by a previous version without the token)
cannot pick up a rewritten config until it restarts: the app then logs a single
401 event with that instruction. On the next reboot the service starts with the
current config and the IPC queue works.
