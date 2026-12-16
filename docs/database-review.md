# Database Review — HOMEPOT (Dec 2026)

Review of the production PostgreSQL database (`homepot`, 509 MB total, 35 tables,
4 enrolled devices) to identify unnecessary data growth before onboarding more
demo devices.

## 1. Table sizes and row counts

| Table | Size | Rows | Date range | Retention |
|---|---|---|---|---|
| `api_request_logs` | 396 MB | 258,924 | Nov 16 – Dec 16 | 30 days (loop running) |
| `device_metrics` | 65 MB | 77,687 | Nov 16 – Dec 16 | 30 days (loop running) |
| `error_logs` | 20 MB | 20,842 | Dec 9 – Dec 16 | 7 days (loop running) |
| `anomaly_scans` | 6.5 MB | 19,681 | Nov 14 – Dec 16 | **None** |
| `user_activities` | 3.1 MB | 9,118 | Oct 14 – Dec 15 | **None** |
| `alerts` | 2.8 MB | 4,669 | — | **None** |
| `audit_logs` | 1.6 MB | 3,332 | — | **None** |
| `device_commands` | 1.0 MB | 460 | — | **None** |
| `device_posture_events` | 568 KB | 345 | Dec 12 – Dec 16 | **None** |
| `ai_action_step/plan/approval/outcome` | ~2 MB | 340 each | — | 90 days (soft-archive) |
| Empty tables (11) | — | 0 | — | — |

Total database: **509 MB**. Three tables account for 95% of the size.

## 2. Findings

### 2.1 `api_request_logs` — 396 MB (78% of DB)

- **What it stores**: One row per HTTP request to the backend (endpoint, method,
  status code, response time, user, IP, user agent). Excludes agent traffic.
- **Growth rate**: ~8,300 rows/day (258k / 31 days). Top endpoints are AI
  action-plan polling (`/api/v1/ai/action-plans/{id}` — 86k and 81k rows for
  two specific plans). The dashboard polls the same plan repeatedly.
- **Retention**: 30 days, loop runs every 6 hours, trimming ~400–21,000 rows
  per pass. Working but the table is still large because the trim hasn't caught
  up (data goes back 31 days).
- **Recommendation**: Reduce retention to **7 days** (matching error_logs). The
  analytics middleware writes one row per request and this dominates write load.
  Also investigate why the dashboard polls a single action plan 86k times —
  that's a polling bug, not a retention issue. Consider excluding high-frequency
  polling endpoints from logging entirely.

### 2.2 `device_metrics` — 65 MB (13% of DB)

- **What it stores**: Per-device telemetry (CPU, memory, disk, network latency,
  extra_metrics JSON) every 30 seconds.
- **Growth rate**: ~2,600 rows/day (77k / 30 days). Device 44 (Brunel Device 001)
  has 68,427 rows (Nov 16 – Dec 14 = 29 days). At 30s intervals, that's ~2,880/day.
- **Retention**: 30 days, loop running, trimming ~695 rows per 6-hour pass.
  Working but slow to catch up.
- **Recommendation**: Keep 30 days for active devices. Consider aggregating
  older rows (hourly/daily averages) instead of deleting, if historical trends
  are needed. The `extra_metrics` JSON column is the main size driver.

### 2.3 `error_logs` — 20 MB (4% of DB)

- **What it stores**: 20,842 rows. 20,095 are `status`/`info` (periodic status
  reports), 411 are `security`/`warning`, 255 are `connectivity`, 80 are `command`.
- **Growth rate**: ~2,600 rows/day (20.8k / 8 days).
- **Retention**: 7 days, loop running, trimming ~300–1,000 rows per pass.
- **Recommendation**: The 20k "status info" rows are high-volume and the User App
  only surfaces the latest few. Consider reducing retention to **3 days** or
  filtering out `status`/`info` rows from logging entirely (they're just
  periodic heartbeats). The security and command error logs are valuable and
  should be kept longer.

### 2.4 `anomaly_scans` — 6.5 MB, 19,681 rows, **no retention policy**

- **What it stores**: One row per active device per scan pass (every 5 minutes).
  12 scans/hour × 4 devices = 48 rows/hour = 1,152/day.
- **Growth**: Unbounded. No cleanup loop exists.
- **Orphaned records**: 5,297 rows (27%) reference devices that no longer exist
  (old test/removed devices). These are pure waste.
- **Recommendation**: Add a retention policy (e.g., 30 days) and an anomaly_scan
  retention loop in `maintenance.py`. Also delete orphaned rows immediately
  (devices not in the `devices` table). Consider reducing scan frequency from
  5 minutes to 15 minutes — the anomaly detector doesn't need sub-5-minute
  resolution.

### 2.5 `user_activities` — 3.1 MB, 9,118 rows, **no retention policy**

- **What it stores**: User interaction events (page views, actions). 6 users.
- **Growth**: ~75 rows/day. Slow but unbounded.
- **Recommendation**: Add a 90-day retention policy. Currently 60 days of data
  (Oct 14 – Dec 15). Not urgent but should be bounded.

### 2.6 `audit_logs` — 1.6 MB, 3,332 rows

- **What it stores**: Audit events (command queued/sent/completed, permission
  changes, etc.).
- **Growth**: ~100 rows/day. Slow.
- **Recommendation**: Keep as-is. 3.3k rows is small. Consider 90-day retention
  for consistency.

### 2.7 `device_posture_events` — 568 KB, 345 rows

- **What it stores**: Security posture snapshots (~every 15 minutes per device).
- **Growth**: ~23 rows/day. Very slow.
- **Recommendation**: Keep as-is. Small and valuable for security history.

### 2.8 Empty tables (11 tables, 0 rows)

`configuration_history`, `device_assignments`, `device_lifecycle_events`,
`enrolment_intents`, `health_checks`, `job_outcomes`, `jobs`,
`push_notification_logs`, `site_memberships`, `tenant_memberships`, `tenants`.

These are from features not yet used (multi-tenancy, jobs, push notifications,
health checks). They take negligible space (mostly 8–32 KB each from indexes).
**Recommendation**: Leave them. They'll be populated when those features are used.
No cleanup needed.

### 2.9 Orphaned records

- `anomaly_scans`: 5,297 orphaned rows (27% of total) from removed devices.
- `device_metrics`: 0 orphaned (FK enforced or cascade-deleted).
- `device_posture_events`: 0 orphaned.
- `device_commands`: 0 orphaned.

**Recommendation**: Delete the 5,297 orphaned anomaly_scans rows immediately.
Also check if the device removal flow should cascade-delete anomaly_scans.

### 2.10 AI action plans — all 340 non-archived

- **What it stores**: AI-created action plans (340 rows, ~2 MB total).
- **Retention**: 90 days soft-archive. None archived yet (all within window).
- **Recommendation**: Working as designed. No action needed.

## 3. Summary of recommendations

### Immediate (cleanup now)

| Action | Impact | Effort |
|---|---|---|
| Delete 5,297 orphaned anomaly_scans rows | -1.8 MB, -27% of anomaly_scans | SQL one-liner |
| Reduce `error_log_retention_days` from 7 to 3 | -~14 MB over time | Config change |
| Reduce `api_request_log_retention_days` from 30 to 7 | -~280 MB over time | Config change |

### Short-term (add retention policies)

| Action | Impact | Effort |
|---|---|---|
| Add anomaly_scans retention loop (30 days) | Prevents unbounded growth | New maintenance loop + config |
| Add user_activities retention loop (90 days) | Prevents unbounded growth | New maintenance loop + config |
| Add orphan cleanup to device removal flow | Prevents future orphaned rows | Code change in device deletion |

### Investigate (potential bugs)

| Issue | Detail |
|---|---|
| AI action-plan polling | `/api/v1/ai/action-plans/{id}` has 86k and 81k rows. The dashboard is polling a single plan 86,000 times. This is a frontend polling bug, not a retention issue. |
| `api_request_logs` volume | 8,300 rows/day. At 30-day retention, the steady state is ~250k rows. Reducing to 7 days brings it to ~58k. |
| error_logs "status info" | 20k rows of periodic status reports. These are the agent's heartbeat/status reports logged every 30s. Consider not logging them at all (they're in device_metrics too). |

### No action needed

- Empty tables (features not yet used) — negligible space.
- `device_metrics` at 30 days — reasonable for telemetry.
- `device_posture_events` — small, valuable.
- `audit_logs` — small, valuable.
- `device_commands` — small.
- AI tables — working as designed.

## 4. Estimated space savings

| Action | Immediate | Steady-state |
|---|---|---|
| Delete orphaned anomaly_scans | -1.8 MB | — |
| Reduce error_logs retention (7→3 days) | -~14 MB | -~14 MB |
| Reduce api_request_logs retention (30→7 days) | -~280 MB | -~280 MB |
| Add anomaly_scans retention (30 days) | — | -~4 MB |
| Fix AI action-plan polling bug | — | -~80 MB (prevents 86k rows) |
| **Total** | **~296 MB** | **~378 MB** |

Current DB: 509 MB → ~131 MB after cleanup (74% reduction).

## 5. Recommended immediate actions

1. Run the orphan cleanup SQL:
   ```sql
   DELETE FROM anomaly_scans WHERE device_id NOT IN (SELECT device_id FROM devices);
   ```
2. Reduce retention days in `backend/.env` or config:
   ```
   API_REQUEST_LOG_RETENTION_DAYS=7
   ERROR_LOG_RETENTION_DAYS=3
   ```
3. Investigate the AI action-plan polling (frontend is calling `/api/v1/ai/action-plans/{id}` in a tight loop).
4. Add anomaly_scans retention to `maintenance.py` (follow the pattern of the existing loops).
PYEOF
echo "written"