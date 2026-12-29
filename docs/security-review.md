# Security Review — HOMEPOT Client Platform

A review of the security features already in place in the HOMEPOT Client platform,
the gaps identified, and recommended next steps. Covers authentication,
authorization, device enrollment, command execution, data protection, network
security, IPC, agent integrity, frontend security, denial-of-service
protection, and CI/CD security.

**Last reviewed:** 2026-12-26

## 1. Authentication & Authorization

### What's in place
- **JWT via HttpOnly cookies** — access token in an HttpOnly cookie (anti-XSS).
  `COOKIE_NAME = "access_token"`, `COOKIE_SECURE` defaults to `false` (must be
  `true` in production), `COOKIE_SAMESITE` defaults to `lax`.
- **Bcrypt password hashing** — `CryptContext(schemes=["bcrypt"])` for user
  passwords and bootstrap keys.
- **Google OAuth SSO** — supported alongside local password auth.
- **Role hierarchy**: admin (4) > manager (3) > installer (2) > viewer (1).
  Admins bypass site checks. Guest/reviewer role added (PR #1257) — `is_guest`
  on User model, `require_user()` rejects guests, `require_guest_or_above()`
  allows guest + regular access to KPI export only.
- **Site-level access**: `verify_device_belongs_to_user` with
  `unified_fleet_access` (technicians see all sites).
- **Device-level permissions**: `device_permissions` on the Device model,
  checked via `_check_permission` + `REQUIRED_PERMISSION` before any command is
  ACKed, routed, or executed.
- **API key for devices**: devices authenticate with `X-API-Key` header
  (hashed in DB).

### Gaps
- `COOKIE_SECURE` defaults to `false` — must be `true` in production. No
  startup validation enforces this.
- No MFA/2FA.
- No session revocation (JWTs are stateless; logout clears the cookie but the
  token remains valid until expiry).
- Token expiry is 87600 hours (~10 years) for access tokens — extremely long.
  `ACCESS_TOKEN_EXPIRE_HOURS` defaults to 87600. This should be much shorter
  (e.g., 8-24 hours) with refresh tokens.
- `REFRESH_TOKEN_EXPIRE_DAYS` defaults to 3650 (10 years).
- Login is IP rate-limited (5/minute) but has no per-account lockout or backoff
  beyond the shared limiter.

## 2. Device Enrollment Security

### What's in place
- **Bootstrap keys**: site-level bootstrap keys stored as bcrypt hashes
  (`Site.bootstrap_key_hash`). The User App verifies the key against the hash
  before enrolling.
- **Credential storage**: agent credentials (API key, device ID) stored in
  `%PROGRAMDATA%\Homepot\agent\` (machine-wide, ACL-locked).
- **Enrollment intent tracking**: `enrolment_intents` table for tracking
  enrollment attempts.
- **Permission consent**: `permission_consent_mode` in agent config. The agent
  fetches `device_permissions` from the backend before executing any command.
- **Provenance tracking**: `device_source` (physical/emulator/simulation) and
  `is_simulated` flag. Provenance is snapshotted at write time for
  `device_metrics`, `device_state_history`, etc.

### Gaps
- Bootstrap keys are long-lived. No rotation mechanism.
- No device attestation (TPM, Secure Boot verification during enrollment).
- The default provenance fallback returns `REAL` for any device without an
  explicit `device_source` — this means a device missing the field is treated
  as real. (Documented in `real-device-dataset-report.md`.)

## 3. Command Execution Security

### What's in place
- **Permission gate**: `_check_permission` runs against `device_permissions`
  before any command is ACKed, routed, or executed.
- **REQUIRED_PERMISSION mapping**: every command type maps to a permission key.
  Ungranted commands are refused with an error.
- **Elevation layer**: `homepot-ctl.ps1` provides scoped OS elevation
  (allowlist: restart, shutdown, exec). The allowlist is provisioned on
  `root_access` grant and retained after a revoke (`sync_os_elevation`), while
  the backend permission gate refuses Manage commands until access is granted
  again.
- **Windows service**: agent runs as SYSTEM (boot-time) but only executes
  commands the owner has granted. The app-side executor (IPC) handles
  `update_app`, `rollback_app`, `notify_user`, `lock_screen`,
  `start_program`, `stop_program`, and `run_command_unprivileged` so the
  unprivileged shell runs as the logged-in device user rather than SYSTEM.
- **Command timeouts**: `MAX_COMMAND_TIMEOUT = 300` seconds. Agent config
  supports per-command-type timeouts.
- **Output truncation**: `MAX_COMMAND_OUTPUT = 64 KB`.
- **Script execution**: multi-line scripts piped via stdin (no argv flattening).

### Gaps
- The elevation allowlist only has 3 ops (restart, shutdown, exec). `exec`
  is a free-form PowerShell entrypoint — powerful but scoped to the
  allowlist. No per-command allowlist for `exec`.
- No command audit trail for the actual OS command executed (the `command_executed`
  field in the result helps, but it's not tamper-proof).
- `run_command_unprivileged` runs without elevation but still executes
  arbitrary commands. Mitigated by Manage-gating it on desktop and Android,
  revalidating the current grant immediately before execution, and failing
  closed when the agent cannot confirm Manage. In service mode the privileged
  agent routes it to the User App over IPC, and refuses it locally if it would
  run as root/SYSTEM. On Android it is the app-sandbox shell (`/system/bin/sh`
  as the HOMEPOT app UID); Monitor alone does not enable Direct Connect.

## 4. Data Protection

### What's in place
- **Secrets in env only**: API keys, SECRET_KEY, database passwords come from
  environment variables or secret manager. No commercial LLM API keys in git.
- **Secret scanning CI**: TruffleHog/GitHub secret scanning on every PR.
- **Credential storage**: agent credentials in `%PROGRAMDATA%\Homepot\agent\`
  with ACL lockdown.
- **File permissions**: agent config files use `0o600` (owner-only).
- **KPI export anonymisation**: `anonymize=true` redacts device IDs, hostnames,
  and free-text fields. Share-token access always forces anonymization.
- **Database retention**: api_request_logs (7d), error_logs (3d), device_metrics
  (30d), anomaly_scans (30d), ai_plans (90d soft-archive).
- **No PII in exports**: KPI export does not include user emails, API keys,
  or tokens.

### Gaps
- `COOKIE_SECURE` defaults to `false` — must be `true` in production.
- No encryption at rest for the database (relies on OS-level encryption).
- No field-level encryption for sensitive columns (e.g., `api_key_hash`).
- `SECRET_KEY` is a single shared secret — no key rotation mechanism.
- The `.env` file on the server contains the database password in plaintext.
- No data masking in logs (error messages might contain sensitive data).

## 5. Network Security

### What's in place
- **TLS 1.3**: documented in security architecture. Apache reverse proxy
  handles TLS termination.
- **API key header**: devices authenticate with `X-API-Key`.
- **JWT tokens**: HttpOnly cookies for browser sessions.
- **CORS**: configured via `CORS_ORIGINS` env var.
- **Rate limiting**: slowapi is wired into the API and covers auth, bootstrap,
  command, AI query, simulator, support-bundle, and legacy metrics endpoints
  (IP-keyed, in-memory per process; see section 9).
- **Request limits**: ASGI middleware rejects oversized HTTP bodies with
  HTTP 413 (1 MiB default, 25 MiB support bundles).
- **IPC token**: per-run bearer token for localhost IPC (127.0.0.1:8765).
- **Provenance tracking**: `device_source` and `is_simulated` flags on devices
  and metrics.

### Gaps
- No certificate pinning in the agent (relies on system CA store).
- No mutual TLS (mTLS) for device authentication (uses API key + JWT).
- `COOKIE_SECURE` defaults to `false`.
- No HSTS header configuration documented.
- No IP allowlisting for the API.

## 6. Agent Integrity & Tamper Detection

### What's in place
- **File integrity baseline**: agent computes a digest of its own files and
  reports it. Server compares against per-device baseline. Mismatch → critical
  anomaly (Level 3).
- **Frozen binary**: agent and service are PyInstaller-frozen (no Python
  runtime needed on device).
- **Crash-loop protection**: `__HOMEPOT_AGENT_ALIVE__` heartbeat, SIGKILL
  on hang, crash-loop supervisor with crash budget.
- **Reserved exit codes**: 42 (restart), 43 (unpair) for clean distinction.
- **Watchdog**: agent-side task health monitoring, service-side hang-watcher.

### Gaps
- No code signing verification of the frozen binary at runtime (relies on
  Windows code signing via SignPath, but the agent doesn't verify its own
  signature).
- No TPM/Secure Boot attestation.
- The integrity baseline is per-device but there's no fleet-wide baseline
  comparison.

## 7. Frontend Security

### What's in place
- **No XSS vectors**: no `dangerouslySetInnerHTML` or `innerHTML` usage.
- **No emoji/status markers**: enforced by CI and pre-commit hook.
- **HttpOnly cookies**: JWT in HttpOnly cookie (anti-XSS).
- **Input validation**: Pydantic schemas on the backend reject malformed packets.
- **Lifecycle cleanup tests**: Vitest suites verify timers, listeners, streams,
  and subscriptions are released on unmount (see `docs/memory-guardrails.md`).

### Gaps
- No Content Security Policy (CSP) headers; the frontend currently relies on
  default browser behavior.
- No CSRF protection (relies on SameSite cookie).
- `COOKIE_SECURE` defaults to `false`.

## 8. CI/CD Security

### What's in place
- **Secret scanning**: TruffleHog scans the PR commit range on pull requests,
  recent commits on `main` pushes, and performs a full repository scan on the
  weekly schedule/manual dispatch.
- **Security vulnerability audit**: Bandit, pip-audit, and CodeQL are configured
  on pushes to `main`, the weekly schedule, and manual dispatch. Frontend PRs no
  longer run the removed `dependency-audit` / `Security Audit` jobs.
- **Signed artifacts**: SignPath Foundation code signing for Windows.
- **Compliance**: consortium compliance checks and secret scanning remain on
  pull requests.
- **No secrets in git**: enforced by secret scanning CI.

### Gaps
- The security vulnerability audit workflow is diagnostic rather than a gate:
  Bandit, pip-audit, and CodeQL steps use `continue-on-error: true`, and the
  comprehensive dependency check ends with `|| echo`.
- Dependency Review is disabled/commented out, and there is no automatic
  `npm audit` on pull requests.
- No DAST (Dynamic Application Security Testing).
- No container image scanning (Docker builds).
- No SBOM (Software Bill of Materials) generation.

## 9. Denial of Service (DoS) protection

### What DoS means for HOMEPOT

HOMEPOT manages POS terminals, kiosks, and IoT devices. Availability threats
include API/telemetry flooding, expensive AI queries draining CPU or provider
budget, database/pool exhaustion, SSE stream accumulation, unbounded request or
upload sizes, and runaway background processes on the host.

### Implemented protections

| Area | Protection |
|---|---|
| Dangerous debug endpoints | `POST /api/v1/health/stress-test` requires Admin auth, is disabled when `ENABLE_AGENT_SIMULATION=false`, and caps duration (1-60s), memory (0-1024 MB), and CPU cores. |
| Testing simulator | `/api/v1/testing/simulate/*` requires Admin auth and returns `404` when simulation is disabled. Legacy `/api/v1/simulator/device-metrics` is rate-limited and hidden when simulation is disabled. |
| Client/health control | `/api/v1/client/*` requires authentication; `connect`/`disconnect` require Admin. Device health and legacy device metrics reporting require authentication (device API credentials for metrics). |
| Request body sizes | ASGI middleware rejects oversized bodies with HTTP 413 using `API__MAX_REQUEST_BODY_BYTES` (default 1 MiB); support-bundle paths use `API__MAX_SUPPORT_BUNDLE_BYTES` (default 25 MiB). |
| Support bundles | Uploaded in bounded 1 MiB chunks, rejected with 413 if oversized, partial files removed on failure, and old bundles pruned after `API__SUPPORT_BUNDLE_RETENTION_DAYS` (default 30 days). |
| Rate limiting | IP-keyed, per-process `slowapi` limits: login/signup 5/min, Google OAuth 10/min, bootstrap verify/provision 10/min, check-name 30/min, command queue 30/min, AI query 20/min, support-bundle upload 5/min and download 30/min, simulator 10/min, legacy metrics 60/min. |
| Request validation | AI query 4000 chars, context 16000 chars, history up to 50 messages at 4000 chars each; pagination clamped to 50 default / 200 max; command timeout capped. |
| AI concurrency | Per-provider gate caps concurrent generations, bounds queue wait with HTTP 503 + `Retry-After: 5`, cancels queued/discarded work, and tracks in-flight queries in a bounded registry. |
| SSE streams | Process-wide cap `API__MAX_SSE_CONNECTIONS` (default 20) returns HTTP 503 + `Retry-After: 5`; streams have finite lifetimes (action plans 5 min, commands 5.5 min) and per-run buffers/subscriber queues are bounded. |
| Database/background work | Bounded DB pools with timeout/recycle/pre-ping; analytics write semaphore (16) drops samples under backpressure; high-frequency telemetry/dashboard reads skip request-log writes; retention jobs delete/archive in bounded batches; auto-execution capped at 2. |
| Device agent | Retry queue capped at 500 entries with 7-day TTL, jittered exponential backoff (max 1 hour), permanent `4xx` errors are not retried, and command output is truncated. |
| Reverse proxy/host | Apache `mod_reqtimeout` is enabled (slow header/body protection); `MaxRequestWorkers 150`; backend/Ollama bind only to `127.0.0.1`. The updated `deploy/homepot-api.service` template includes `MemoryHigh`, `MemoryMax`, and `TasksMax` limits. |

### Residual gaps and operator actions

- `slowapi` uses in-memory per-process storage and IP-based keys. It resets on
  restart, is not shared across workers, and depends on Apache forwarding the
  client IP (`X-Forwarded-For` / Uvicorn trusted proxy handling). Use a shared
  store and user/device-aware keys if running multiple workers.
- Device-facing heartbeat/telemetry/log/pending endpoints still rely mainly on
  authentication, bounded payloads, retention, and per-device credentials
  rather than dedicated per-device rate limits. Adding per-device ingest limits
  and a pending-command queue-depth cap remains recommended.
- Production Apache config should also set `LimitRequestBody` as an outer edge
  cap, for example 30 MiB to accommodate the 25 MiB support-bundle allowance
  while the app enforces the tighter 1 MiB default for other routes.
- Production systemd limits must be applied with `systemctl daemon-reload` and a
  service restart (update the live unit from `deploy/homepot-api.service` or a
  drop-in). Verify with `systemctl show homepot-api -p MemoryHigh -p MemoryMax -p TasksMax`;
  Ollama should receive its own memory/CPU limits as well.
- Full distributed DoS protection (edge rate limiting/WAF, connection limits
  per IP) is infrastructure-level and not provided by the application alone.
- The lightweight memory/bundle guardrails (lifecycle cleanup tests and gzip
  bundle budgets) are documented in `docs/memory-guardrails.md`; AI queue and
  cancellation behavior is documented in `docs/ai-concurrency.md`.

## 10. Summary of gaps (prioritized)

### Critical (fix before production)
1. **Token expiry too long** (87600 hours access, 3650 days refresh) — reduce
   to 8-24 hours access with refresh token rotation.
2. **`COOKIE_SECURE` defaults to `false`** — must be `true` in production.
   Add startup validation.
3. **No MFA** — add TOTP or WebAuthn for admin accounts.
4. **No session revocation** — implement token blocklist or short-lived tokens.

### High (fix before scaling)
5. **Login rate limit is IP-only** — add per-account lockout/backoff and a
   shared limiter store for multi-worker deployments.
6. **No CSP headers** — XSS mitigation.
7. **No code signing verification at runtime** — agent should verify its own
   signature.
8. **No TPM/Secure Boot attestation** during enrollment.
9. **`exec` allowlist is free-form** — consider per-command allowlisting.
10. **Device-facing ingest limits** — add per-device heartbeat/telemetry/log
    rate limits and a pending-command queue-depth cap.

### Medium (improve over time)
11. **Shared rate-limit store** — move slowapi from in-memory/IP keys to a
    shared store with user/device-aware keys for multi-worker deployments.
12. **Edge and host limits** — apply Apache `LimitRequestBody` and systemd
    memory/task limits (including Ollama) on the production host.
13. **Security audit is non-gating** — make Bandit/pip-audit/CodeQL fail the
    workflow when findings are actionable.
14. **No encryption at rest** for database.
15. **No field-level encryption** for sensitive columns.
16. **No secret rotation mechanism** for SECRET_KEY.
17. **No SBOM generation** in CI.
18. **Anomaly scan orphaned records** — cascade delete on device removal.
19. **AI action-plan polling bug** — 86k requests for a single plan.

### Low (nice to have)
20. **No DAST** in CI.
21. **No container image scanning**.
22. **No IP allowlisting** for the API.
23. **No HSTS header** configuration documented.

## 11. What's already strong

- Permission-gated command execution (`_check_permission` + `REQUIRED_PERMISSION`).
- Scoped OS elevation (allowlist provisioned/revoked on `root_access`).
- Bcrypt password hashing.
- HttpOnly JWT cookies (anti-XSS).
- Secret scanning in CI (no secrets in git).
- Signed Windows artifacts (SignPath).
- Agent file integrity (digest-based tamper detection).
- Crash-loop protection and hang recovery.
- Data retention policies (auto-trim).
- Provenance tracking on all telemetry.
- Anonymised data export for consortium sharing.
- DoS/resource-exhaustion guardrails: gated debug/simulator/client endpoints,
  request-body and upload limits, support-bundle retention, endpoint rate
  limits, AI concurrency gate, SSE connection cap, bounded background jobs,
  and bounded agent retry queues.
- Memory/resource guardrails: lifecycle cleanup tests for timers/listeners/SSE
  and gzip bundle-size budgets.

