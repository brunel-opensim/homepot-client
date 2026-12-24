# Security Review — HOMEPOT Client Platform

A review of the security features already in place in the HOMEPOT Client platform,
the gaps identified, and recommended next steps. Covers authentication,
authorization, device enrollment, command execution, data protection, network
security, IPC, agent integrity, frontend security, and CI/CD security.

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
- No rate limiting on login endpoint (brute-force risk).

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
  `root_access` grant and torn down on revoke (`sync_os_elevation`).
- **Windows service**: agent runs as SYSTEM (boot-time) but only executes
  commands the owner has granted. The app-side executor (IPC) handles
  `update_app`, `rollback_app`, `notify_user`, `lock_screen`,
  `start_program`, `stop_program`.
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
  closed when the agent cannot confirm Manage. On Android it is the
  app-sandbox shell (`/system/bin/sh` as the HOMEPOT app UID); Monitor alone
  does not enable Direct Connect.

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
- **Rate limiting**: `limiter` in the API (slowapi).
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
- **CSP**: not explicitly configured (relies on default browser behavior).

### Gaps
- No Content Security Policy (CSP) headers.
- No CSRF protection (relies on SameSite cookie).
- `COOKIE_SECURE` defaults to `false`.

## 8. CI/CD Security

### What's in place
- **Secret scanning**: TruffleHog on every PR.
- **Security vulnerability audit**: pip-audit, npm audit.
- **CodeQL**: static analysis.
- **Dependency auditing**: npm audit, pip-audit.
- **Signed artifacts**: SignPath Foundation code signing for Windows.
- **No secrets in git**: enforced by secret scanning CI.

### Gaps
- No SAST (Static Application Security Testing) beyond CodeQL.
- No DAST (Dynamic Application Security Testing).
- No container image scanning (Docker builds).
- No SBOM (Software Bill of Materials) generation.

## 9. Denial of Service (DoS) protection

### What DoS means for HOMEPOT

HOMEPOT manages POS terminals, kiosks, and IoT devices. A DoS attack aims to:
make the Dashboard/API unavailable, overwhelm agents so devices stop reporting,
exhaust database resources, flood the AI endpoint (draining cloud LLM budget),
lock out legitimate users, or send commands that hang or consume device resources.

### Attack vectors and current state

| # | Vector | Current mitigation | Gap |
|---|---|---|---|
| 1 | API flooding (heartbeat, pending, telemetry) | Rate limiter on bootstrap (10/min) and registration (5/min) only | **No rate limit on device-facing endpoints** (heartbeat, pending, telemetry, logs) |
| 2 | Command flooding (queue thousands of commands) | Permission gate before ACK; commands require grants | **No per-device queue depth cap** |
| 3 | AI endpoint abuse (spam queries) | Concurrency semaphore; poll interval 30s | **No per-user rate limit on AI queries; no cost budget cap** |
| 4 | Database exhaustion (high-frequency telemetry/logs) | Retention loops (7d/3d/30d/30d); bounded batch deletes | **No per-device telemetry rate limit**; `device_metrics` at 30d grows fast with many devices |
| 5 | Agent-level DoS (hanging command) | 300s command timeout; watchdog kills hung agent; service restarts | 300s hang still blocks command queue for 5 min; no concurrent command execution |
| 6 | Log flooding (thousands of error logs) | 3-day retention, 6-hour trim interval | **No per-device log rate limit** (max 100/hour recommended) |
| 7 | Enrollment flooding (spam bootstrap keys) | Bootstrap key verification (bcrypt); 10/min on provision endpoint | **No per-site or per-IP enrollment rate limit** |
| 8 | Connection exhaustion | PostgreSQL pool (15 + 25 overflow) | **No connection limits per IP** |

### What is already strong
- Command timeouts prevent indefinite hangs (`MAX_COMMAND_TIMEOUT = 300`).
- Output truncation (`MAX_COMMAND_OUTPUT = 64 KB`) prevents memory exhaustion.
- Watchdog (10s interval) kills hung agents; service restarts them.
- Alert deduplication collapses bursts of repeated alerts.
- Telemetry caching reduces CPU/netsh load on devices.
- Database retention auto-trims high-volume tables.
- Permission gate prevents unauthorised command execution.
- Rate limiting exists on auth and bootstrap endpoints (slowapi, IP-based).

### Recommended protections (prioritized)

| Priority | Protection | Effort |
|---|---|---|
| Critical | Rate limit `/api/v1/agent/heartbeat` and `/api/v1/devices/pending` (per device API key) | Low |
| Critical | Per-device command queue depth cap (max 10 pending) | Low |
| High | Per-user AI query rate limit (e.g. 10/min) | Low |
| High | Per-device telemetry rate limit (reject if > 1 reading per 10s) | Medium |
| High | Per-device error log rate limit (max 100/hour) | Medium |
| Medium | Request size limits on command payloads | Low |
| Medium | Connection limits (max concurrent connections per IP) | Medium |
| Low | DDoS protection at the edge (Cloudflare, AWS Shield) | Infrastructure |

### Implementation notes
- The existing `limiter` in `app/utils/limiter.py` uses `get_remote_address` (IP-based). For device-facing endpoints, use the device API key or device ID as the key function instead.
- Rate limits should be configurable via `config.py` (following the retention policy pattern).
- Per-device queue depth can be enforced in `create_device_command` in `DatabaseService`.
- Telemetry rate limiting can be done in the ingest endpoint (reject if last reading < 10s ago).

---

## 10. Summary of gaps (prioritized)

### Critical (fix before production)
1. **Token expiry too long** (87600 hours access, 3650 days refresh) — reduce
   to 8-24 hours access with refresh token rotation.
2. **`COOKIE_SECURE` defaults to `false`** — must be `true` in production.
   Add startup validation.
3. **No MFA** — add TOTP or WebAuthn for admin accounts.
4. **No session revocation** — implement token blocklist or short-lived tokens.

### High (fix before scaling)
5. **No rate limiting on login** — brute-force risk.
6. **No CSP headers** — XSS mitigation.
7. **No code signing verification at runtime** — agent should verify its own
   signature.
8. **No TPM/Secure Boot attestation** during enrollment.
9. **`exec` allowlist is free-form** — consider per-command allowlisting.

### Medium (improve over time)
10. **No encryption at rest** for database.
11. **No field-level encryption** for sensitive columns.
12. **No secret rotation mechanism** for SECRET_KEY.
13. **No SBOM generation** in CI.
14. **Anomaly scan orphaned records** — cascade delete on device removal.
15. **AI action-plan polling bug** — 86k requests for a single plan.

### Low (nice to have)
16. **No DAST** in CI.
17. **No container image scanning**.
18. **No IP allowlisting** for the API.
19. **No HSTS header** configuration documented.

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

Would you like me to draft implementation plans for any of these gaps?

