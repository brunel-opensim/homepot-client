# Configuration Inventory

This page records the result of a repository-wide sweep for hardcoded values
that should be consolidated into visible configuration. It is a living
reference: when a value moves into a config file, mark it done here and point
to the owning file.

The goal is not a single mega-file. Configuration is split into three owners by
process boundary, so a device agent never has to load server-only settings:

| Owner | File | Scope |
|---|---|---|
| Server / AI | `ai/config.yaml` | LLM, memory, docs, code access, anomaly thresholds and weights, validation gates, agent loop |
| Server / API | `backend/src/homepot/config.py` + `.env` / `.env.local` | database, auth, redis, push, device, websocket, CORS, logging, retention, background-loop cadences |
| Device agent | `backend/src/homepot/agent/agent-config.json` | per-device cadence, alert thresholds, security cadence, log rotation, watchdog, IPC |
| Web frontend | `frontend/.env.*` + `frontend/src/config/` | API base, poll cadences, status maps, limits, timeouts |
| User app | `user_app/.env.*` + `user_app/src/config/` | backend base URL, poll cadences, emulator profiles, permission maps, update feed |

Secrets never belong in any of these files; they come from environment
variables or the secret manager.

## Inventory summary

Approximate candidate counts from the initial sweep:

| Area | Candidates |
|---|---|
| User app (Electron/React) | ~113 |
| Web frontend | ~114 |
| AI package | ~64 |
| Backend API + deploy | ~50 |

Most of these are low-value (one-off styling, protocol constants, algorithm
math) and should remain in code. The actionable set is listed below.

## Existing configuration mechanisms

- `ai/config.yaml` + `ai/config.py` (`load_ai_config()`). Note: `ai/llm.py`,
  `ai/api.py`, `ai/event_store.py`, and `ai/inspect_chroma.py` still open the
  YAML themselves instead of using the loader.
- `backend/src/homepot/config.py` (Pydantic `BaseSettings`, nested
  `__` delimiter, loads `.env` then `.env.local`).
- `backend/src/homepot/agent/agent-config.json` (device-side defaults).
- Web frontend Vite env (`VITE_API_BASE_URL`, `VITE_APP_VERSION`) and
  `frontend/src/utils/aiTimeouts.js`.
- User app Vite env (`VITE_API_BASE_URL`) and generated
  `~/.homepot/agent/agent-config.json`.

## Highest-priority findings

1. **Backend URL defined five different ways, in two shapes.** Copies live in
   `user_app/src/config/api.ts`, `user_app/electron/main.ts`,
   `user_app/src/views/SetupWizard.tsx`, `agent-config.json`, and the web
   frontend `api.js` plus five hardcoded `/api/v1` literals (SSE, analytics,
   device detail, proposals list). Shape differs (`.../api/v1` vs bare host)
   and env names differ (`VITE_API_BASE_URL` vs `HOMEPOT_BACKEND_URL`).

2. **Config fallbacks silently diverge from `ai/config.yaml`.** The code keeps
   its own default when a key is missing, and several of those defaults disagree
   with the YAML:

   | File | Fallback | YAML value |
   |---|---|---|
   | `ai/llm_providers.py` | `num_ctx` 4096 | `context_window` 8192 |
   | `ai/llm_providers.py` | `gpt-4o-mini` | `external.openai.model` gpt-4o |
   | `ai/llm_providers.py` | `num_predict` 160 | 1024 (external) / 120 (local) |
   | `ai/device_memory.py` | `max_distance` None, `retention_days` None | 0.9 / 90 |
   | `ai/doc_retriever.py` | `n_results` 4, `chunk_size` 800, `max_chunks_per_doc` 60 | 3 / 600 / 40 |
   | `ai/agent.py` | loop constants 5/60/30/60/1500 | same keys in `agent.*` |
   | `backend/.../AIEndpoint.py` | `max_messages` 5 | `history.max_messages` 4 |

3. **Anomaly, failure-predictor, and job-scheduler weights are not in config.**
   `ai/anomaly_detection.py` (score weights), `ai/failure_predictor.py`
   (blend and risk bands), and `ai/job_scheduler.py` (factor weights and
   confidence thresholds) are all hardcoded. Resolved: all three read
   `ai/config.yaml`; the remaining inline sensitivity numbers (clock skew,
   pending updates, Level 3 / `is_anomaly` cut-offs, analytics "critical
   device" rule and health-score caps, job-scheduler health bands, autonomy
   gates, plan blast radius) moved there too. See "Where sensitivity is
   configured" in `docs/anomaly-detection.md`.

4. **Agent cadence drift.** The user app wrote
   `command_poll_interval_seconds: 15` (`user_app/electron/main.ts`) while the
   backend default is `60` (`real_device_agent.py`, `agent-config.json`).
   Resolved: the Electron app now omits cadence fields and inherits the agent
   `setdefault` defaults.

5. **Offline-threshold semantic drift.** The web frontend badges OFFLINE at
   ~90s (`HomeDashboard.tsx`) while the backend marks offline at `300s`
   (`config.py` `device_offline_threshold`).

6. **Emulator profiles duplicated three times** with identical MAC and OS
   strings: `user_app/electron/main.ts`, `user_app/src/views/SetupWizard.tsx`,
   and `emulators/pos_engine.py`.

7. **Alert thresholds duplicated** between
   `backend/src/homepot/agent/utils/alerts.py` and `agent-config.json`
   (`90/80/200/500/160`). Resolved: `alert_thresholds` in `agent-config.json`
   is the device-side source and is applied at config load
   (`configure_alert_thresholds`); the `health_check` command and the
   network-quality status read it too. `DEFAULT_ALERT_THRESHOLDS` is a
   documented fallback, and a test asserts it matches the shipped file.

8. **Dead frontend config.** `VITE_WS_URL`, `VITE_ENABLE_WEBSOCKET`,
   `VITE_ENABLE_PUSH_NOTIFICATIONS`, `VITE_ENABLE_DEBUG_LOGS` were declared in
   `.env.*` but never read. Resolved: removed from `.env.example`,
   `.env.production`, and the setup docs.

9. **Offline-escalation tiers hardcoded** in `backend/src/homepot/database.py`
   (`5` / `60` / `1440` minutes) with no config surface. Resolved: moved to
   `BackgroundJobsSettings` and `database.py` now accepts the tiers.

10. **AI timeout disagrees three ways** — env `VITE_AI_QUERY_TIMEOUT=180000`,
    `aiTimeouts.js` fallback `600000`, and docs split between the two.
    Decided: 600 s (client `600000`, Apache `ProxyTimeout 600`), matched on
    purpose because a cold query can take over 5 minutes. The 180 in
    `docs/server-deployment.md` was the stale value and is corrected.

## Detailed candidate tables

### AI package (`ai/`)

| Area | Candidates | Notes |
|---|---|---|
| Agent loop / orchestration | 7 | `agent.py` constants duplicate YAML; result preview `200`, retry `range(3)` |
| LLM / inference / concurrency | 13 | provider fallbacks diverge from YAML; `max_messages` 5 vs 4 |
| Memory / docs / context building | 14 | `device_memory.py`/`doc_retriever.py` fallbacks weaken guardrails; ~18 scattered block `limit` defaults |
| Anomaly detection | 3 | score weights absent from config |
| Analytics / failure prediction / scheduling | 13 | weights and thresholds fully hardcoded |
| Validation gates | 4 | in-code `DEFAULT_*` fallbacks mirror YAML (intended, but must stay in sync) |
| Tools / repo / event store / knowledge / flags | 10 | routing flags env-only; log rotation hardcoded |

### Backend API (`backend/src/homepot/`)

| Area | Candidates | Notes |
|---|---|---|
| Maintenance / retention intervals | 4 | moved to `DatabaseSettings` (retention interval fields) |
| Background-loop cadences | 5 | moved to `BackgroundJobsSettings` (command TTL + poll intervals) |
| Offline escalation tiers | 1 | moved to `BackgroundJobsSettings`; `database.py` accepts tiers |
| Agent cadence defaults | ~10 | `real_device_agent.py` `setdefault`; `command_poller.py` `check_interval` 5 |
| Alert thresholds | 1 | `alerts.py` duplicated in `agent-config.json` |
| Push TTL / payload / keepalive | 6 | `web_push.py` 4096/300/28d, `mqtt_push.py` 60/30/256KB, `wns_push.py` 25d |
| AI ops | 6 | `anomaly_scan.py` 300/60/3/50/3, `reconcile.py` 10, `retry.py` env-overridable |

### Web frontend (`frontend/src/`)

| Area | Candidates | Notes |
|---|---|---|
| API base / origin / build | ~18 | `/api/v1` hardcoded in 5 places; `VITE_APP_VERSION` |
| Polling / refresh cadence | ~20 | Partial: `src/config/polling.js` (`VITE_*_MS`); left: PushReview lifecycle check, DeviceDetail 5 min command wait |
| Timeouts / retries / delays | ~16 | analytics uses its own `VITE_ANALYTICS_TIMEOUT_MS` (2 s), not `VITE_API_TIMEOUT` |
| Pagination / limits | ~14 | 50/100 defaults scattered, overridden ad hoc |
| Status / severity / label maps | ~18 | command, lifecycle, AI-status enums duplicated |
| Date/time/format | ~10 | `toLocaleString()` ~20 call sites; two `formatBytes` |
| Notification / runtime defaults | ~9 | `sw.js` vs `pushNotifications.js` duplication |
| Hardcoded URLs/artifacts | ~7 | demo firmware URL, simulator config host, OS icon CDN |

### User app (`user_app/`)

| Area | Candidates | Notes |
|---|---|---|
| Backend URLs / hosts / ports | 8 | three localhost copies, two shapes |
| Renderer polling cadence | 13 | Partial: `src/config/polling.ts` (`VITE_*_MS`); left: HomeDashboard start-up back-off (status/metrics/history) |
| Agent & emulator intervals | 12 | command-poll 15 vs 60 drift |
| Timeouts / retries / backoff | 15 | fetch 15s vs web 30s |
| Heartbeat / stale / crash-loop | 4 | 90s vs 300s offline drift |
| Auto-update cadence | 5 | feed URL, channels, check interval |
| Logging & retention | 7 | mirror backend `agent-config.json` |
| Pagination / limits | 8 | 50/100/60 scattered |
| Window / notifications / packaging | 9 | app name, tray icon, build targets |
| Status / severity / permission maps | 10 | `PERMISSION_DEFS` duplicated |
| Emulator profiles & OS detection | 7 | three copies of MAC/OS strings |
| Feature flags & dev defaults | 9 | dev bootstrap keys, mock token prefix |
| Filesystem locations | 6 | `~/.homepot`, `C:\ProgramData` |

## Migration order

One focused PR per step, smallest and highest-value first:

1. **Fix the AI fallback divergence** — reconcile or remove hardcoded fallbacks
   in `llm_providers.py`, `device_memory.py`, `doc_retriever.py`, `agent.py`
   so code and YAML cannot disagree.
2. **Add anomaly / failure-predictor / job-scheduler weights to `ai/config.yaml`**
   and read them.
3. **Consolidate the API base** in the frontend and user app (one helper per
   app), fixing the SSE/analytics cross-origin bug.
4. **Centralize agent cadence** so the user app reads defaults from one place
   (fixes the 15-vs-60 command-poll drift).
5. **Single status/severity/permission registries** per language.
6. **Move backend operational constants** into `config.py`.
7. **Deduplicate emulator profiles, OS detection, and notification defaults.**
8. **Remove dead `VITE_*` flags** or wire them up.
9. **Sensitivity checks in one place** (server and device side).
10. **Wire or remove ignored settings.**
11. **One polling module per app** (`frontend/src/config/polling.js`,
    `user_app/src/config/polling.ts`), set through `VITE_*` build-time
    variables.

## Status

| Step | Status |
|---|---|
| 1. AI fallback divergence | Done (fallback defaults aligned with `ai/config.yaml`) |
| 2. Weights into `ai/config.yaml` | Done (`anomaly_detection.score_weights`, `failure_prediction`, `job_scheduler`) |
| 3. API base consolidation | Done (frontend `src/config/api.js`, user app `backendBaseUrl`) |
| 4. Agent cadence consolidation | Done (Electron omits cadence fields; `real_device_agent.py` `setdefault` is the source) |
| 5. Status/severity/permission registries | Partial (command-status meta deduped; lifecycle/permission maps differ semantically and remain) |
| 6. Backend operational constants | Done (retention intervals, background-loop cadences, offline tiers into `config.py`) |
| 7. Emulator/OS/notification dedup | Partial (OS detection + device-type formatting deduped; emulator profiles and notification defaults need cross-process/build approaches) |
| 8. Dead VITE flags | Done (removed `VITE_WS_URL`, `VITE_ENABLE_WEBSOCKET`, `VITE_ENABLE_PUSH_NOTIFICATIONS`, `VITE_ENABLE_DEBUG_LOGS`) |
| 9. Sensitivity checks in one place | Done (server: `anomaly_detection` in `ai/config.yaml` incl. a `levels` block, plus `analytics`, `job_scheduler` bands and `agent.autonomy`; device: `alert_thresholds` drives alerts, `health_check` and network quality) |
| 10. Ignored or dead settings | Done (`scan_interval_minutes` now read; `LOGGING__LEVEL` applied to the backend and uvicorn; DB URL no longer copied into `ai/config.yaml`; uvicorn host/port from settings; `backend/.env.example` names fixed, unapplied ones marked; dead `auth.access_token_expire_minutes` removed) |
| 11. Polling in one module per app | Partial (`frontend/src/config/polling.js` and `user_app/src/config/polling.ts`; see the Web frontend and User app rows for what is left) |
