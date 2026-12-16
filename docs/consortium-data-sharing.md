# Consortium Data Sharing

This document describes how to share anonymized device data with HOMEPOT consortium
partners. The sharing is built on the versioned KPI export endpoint
(`GET /api/v1/kpi/export`) and requires no partner login when a share token is
used.

## 1. Overview

Consortium partners (Dealdio, Getfudo, etc.) need access to real device data for
deliverables. The KPI export endpoint provides:

- **KPI summary**: 7 computed KPIs (command completion rate, round-trip time,
  config success, verified improvement, rollback effectiveness, network
  latency, provenance coverage).
- **Raw evidence**: telemetry and event rows from 8 tables.
- **Versioned manifest**: calculation version, git commit, timezone, filters,
  generation timestamp — so every value is reproducible.
- **Anonymization**: device IDs, hostnames, and free-text fields are redacted.

## 2. Sharing a link with a partner

### 2.1 Generate a share token (one-time setup)

On the server, add a secret token to `backend/.env`:

```bash
# Generate a token
python3 -c "import secrets; print(secrets.token_urlsafe(32))"

# Add to /var/www/homepot.cabera.com/backend/.env
KPI_SHARE_TOKEN=<generated-token>

# Restart the API
sudo systemctl restart homepot-api
```

### 2.2 Build the share URL

```
https://homepot.cabera.com/api/v1/kpi/export?share_token=<token>&anonymize=true&start=<START>&end=<END>&format=json
```

Parameters:
- `share_token` — the secret token (grants anonymous read-only access).
- `anonymize=true` — always forced for anonymous access (redacts device IDs,
  hostnames, IP addresses, and free-text fields).
- `start` / `end` — ISO-8601 UTC time window (required).
- `format` — `json` (full bundle) or `csv` (KPI summary table).
- `site_id` — restrict to a specific site.
- `device_id` — restrict to a specific device.
- `device_type` — restrict to a device type (e.g., `pos_terminal`).
- `provenance` — `real`, `controlled`, or `simulated`.

### 2.3 Example: share 7 days of real-device telemetry

```bash
curl -o kpi-export.json \
  "https://homepot.cabera.com/api/v1/kpi/export?\
share_token=vZdWauGd75VV2lfzk8TnlJ9RgivVH_N8eob8S2xjyUk&\
anonymize=true&\
start=2026-12-09T00:00:00Z&\
end=2026-12-16T23:59:59Z&\
provenance=real&\
format=json"
```

### 2.4 Example: share as CSV (KPI summary only)

```bash
curl -o kpi-summary.csv \
  "https://homepot.cabera.com/api/v1/kpi/export?\
share_token=<token>&anonymize=true&\
start=2026-12-09T00:00:00Z&\
end=2026-12-16T23:59:59Z&\
provenance=real&\
format=csv"
```

## 3. What the export contains

### KPI summary (7 KPIs)

| KPI | Description |
|---|---|
| EQ-01 | Provenance coverage (% rows with valid provenance) |
| MW-01 | Command completion rate (%) |
| MW-02 | Command round-trip time (p50/p95/max seconds) |
| MW-03 | Configuration-change success (%) |
| MW-04 | Verified improvement rate (%) |
| MW-05 | Rollback effectiveness (%) |
| PF-LAT | Device-reported network latency (p50/p95/max ms) |

### Raw evidence (8 tables)

| Table | Description |
|---|---|
| `device_metrics` | CPU, memory, disk, network latency, collection interval, provenance |
| `device_state_history` | State transitions (previous → new) |
| `configuration_history` | Config changes (parameter, value, success, rollback) |
| `device_commands` | Command lifecycle (type, status, created/sent/executed timestamps) |
| `error_logs` | Categorized errors (category, severity, message, endpoint) |
| `anomaly_scans` | Anomaly detection results (score, level, severity) |
| `alerts` | System alerts (title, severity, category, status) |
| `device_posture_events` | Security posture snapshots (AV, firewall, encryption, etc.) |

### Manifest

Every export includes a machine-readable manifest with:
- `calculation_version` and `git_commit` (pin to a specific code revision)
- `timezone` and `window` (start/end)
- `filters` applied
- `generation_timestamp`
- `provenance_scopes` (all, real, controlled, simulated)

## 4. Anonymisation

When `anonymize=true` (forced for anonymous access):

- **Device IDs** (integer PKs and string IDs) → `device_1`, `device_2`, etc.
- **Free-text fields** (error messages, command payloads, config values, alert
  titles/descriptions, posture summaries) → `[redacted]`
- **Device IDs in KPI dimensions** → anonymized labels
- **Filters** → device_id replaced with anonymized label

**Not included in the export** (no redaction needed):
- API keys, passwords, tokens
- User email addresses (not in raw evidence)
- IP addresses (not in raw evidence tables)
- Hostnames (not in raw evidence tables)

## 5. Access control

| Method | Auth | Anonymised | Use case |
|---|---|---|---|
| `require_user()` (login) | Yes | Optional (`anonymize=true`) | Internal technicians |
| `require_guest_or_above()` (login) | Yes | Optional | Consortium partners with accounts |
| `share_token` (anonymous) | No | Always | External data sharing (no login needed) |

Guest users (`is_guest=True` on the User model) can log in but only access the
KPI export endpoint. All other endpoints return 403.

## 6. Retention and data freshness

- `device_metrics`: 30 days (configurable via `DEVICE_METRICS_RETENTION_DAYS`)
- `error_logs`: 3 days (configurable via `ERROR_LOG_RETENTION_DAYS`)
- `api_request_logs`: 7 days (configurable via `API_REQUEST_LOG_RETENTION_DAYS`)
- `anomaly_scans`: 30 days (configurable via `ANOMALY_SCAN_RETENTION_DAYS`)
- `device_posture_events`: no retention (small, valuable for security history)
- AI action plans: 90 days (soft-archive)

Retention loops run every 6 hours and trim in bounded batches.

## 7. Revoking access

To revoke a partner's access:
1. Remove or rotate the `KPI_SHARE_TOKEN` in `backend/.env` and restart the API.
2. All existing share URLs with the old token immediately return 403.
3. Guest user accounts can be deactivated (`is_active=False`) or deleted.

## 8. CLI alternative

For server-side exports (no HTTP), use the CLI:

```bash
cd /var/www/homepot.cabera.com
.venv/bin/python -m homepot.cli kpi_export \
    --start 2026-12-09T00:00:00Z \
    --end 2026-12-16T23:59:59Z \
    --provenance real \
    --out-dir /tmp/kpi-evidence
```

This writes `kpi-export.json` and `kpi-summary.csv` to the output directory.
PYEOF
echo "written"