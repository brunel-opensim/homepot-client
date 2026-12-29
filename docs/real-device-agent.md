# Real Device Agent

The `homepot.agent` module is the backend-facing runtime for a real device
(GetFudo POS terminal). The agent registers with the backend, streams telemetry,
reports heartbeats, polls and executes approved commands, and retries failed
submissions.

## Registration and authentication

- `POST /api/v1/agent/register` performs a pre-authorized registration check.
  The `/register` endpoint validates `device_id` against an existing `Device`
  record, `api_key` against the stored `Device.api_key_hash`, and `site_id`
  against the site already associated with that device.
- Subsequent authenticated requests use credentials from the agent configuration.
- `homepot.agent.utils.device_dna` gathers host identity data used during
  registration and reporting.

## Runtime loops

`real_device_agent.py` (`run_agent`) runs several concurrent loops:

| Loop | Purpose |
| --- | --- |
| `telemetry_loop` | Sends device metrics to `POST /api/v1/agent/telemetry` on `telemetry_interval_seconds` (default 30 s) |
| `heartbeat_loop` | Reports agent liveness |
| `pending_commands_loop` | Polls for pending commands and acknowledges each one (`sent_at`) |
| `command_result_loop` | Reports terminal command results (`executed_at`) |
| `retry_flush_loop` | Flushes failed submissions with exponential backoff |
| `_watchdog_loop` | Local watchdog supervision |
| `security_loop` | Collects antivirus status, definitions age, and active threats every 15 min, and the firewall, OS security-update age, agent file digest, disk encryption, Secure Boot state,
  pending reboot, pending update count, app/service health, clock skew, network quality,
  and SMART disk/thermal state every fourth cycle (60 min), then caches them for telemetry and posts a posture snapshot to `POST /api/v1/agent/posture` each cycle (shown on the Device Detail Posture tab). The backend derives the integrity verdict from the digest against a per-device baseline. See [Anomaly Detection](anomaly-detection.md#security-checks). |

### Telemetry payload

The telemetry loop sends:

```json
{
  "device_id": "android-pos-001",
  "site_id": "site-1234",
  "cpu_usage": 20.1,
  "memory_usage": 55.4,
  "disk_usage": 44.8,
  "uptime_seconds": 86400,
  "network_latency_ms": 8.4,
  "collection_interval_seconds": 30,
  "timestamp": "2026-04-13T12:00:30Z"
}
```

- `network_latency_ms` comes from `measure_network_latency_ms` and backs the
  PF-LAT KPI.
- `uptime_seconds` and `collection_interval_seconds` support PF-04 and EQ-02.
- On Android, the embedded runtime prefers the native `get_system_metrics`
  action for `cpu_usage`, `memory_usage`, `disk_usage` (app data partition),
  and `uptime_seconds`; psutil remains the fallback for platforms or values
  the native bridge does not provide.
- A `pos` block is included only when `pos_signals_source` is configured; it is
  gated so unverified POS signals cannot be presented as pilot evidence.

## Agent timeouts

The agent's OS-command and HTTP timeouts are set in the `timeouts` block of
`agent-config.json` (`backend/src/homepot/agent/agent-config.json`, or the file
named by `HOMEPOT_AGENT_CONFIG`). The code defaults live in
`backend/src/homepot/agent/utils/timeouts.py` and match the shipped file, so
nothing changes unless the file is edited. All values are in seconds.

| Key | Default | What it covers |
| --- | --- | --- |
| `command_seconds` | 10 | Quick OS queries (netsh, systemctl, reg, ...) and the default for `network_test` |
| `powershell_seconds` | 15 | PowerShell scripts that load modules |
| `command_medium_seconds` | 30 | Default for `run_command` / `run_script` / unprivileged commands when the request sets no `timeout_seconds` |
| `command_long_seconds` | 60 | Package queries, service restarts |
| `command_very_long_seconds` | 120 | App updates, winget installs |
| `install_seconds` | 300 | Default for winget install/upgrade and `bootstrap_winget` when the request sets no `timeout_seconds` |
| `max_command_seconds` | 300 | Upper cap on any `timeout_seconds` sent in a command request |
| `process_exit_seconds` | 5 | Wait for a stopped process to exit |
| `http_quick_seconds` | 5 | Permissions poll, public IP lookup |
| `http_seconds` | 10 | Heartbeat-style calls and event reports |
| `http_long_seconds` | 30 | Claim and device DNA upload |
| `http_upload_seconds` | 120 | Support bundle upload |

Rules:

- Unknown keys, non-numbers, values of 0 or less, and values above 3600 are
  ignored with a warning in the agent log; the key keeps its default.
- A `timeout_seconds` sent with a command still wins over the default, but is
  capped by `max_command_seconds` (and by 60 for `network_test`).
- The block is applied when the agent loads its config
  (`load_agent_config()`). Code that runs outside the agent process, such as
  the elevation helper, always uses the code defaults.

## External WAN IP dependency

`device_dna.py` currently uses public IP discovery services to determine WAN IP
information, trying these providers in order:

- `https://api.ipify.org`
- `https://ifconfig.me/ip`
- `https://icanhazip.com`

This is a best-effort external dependency for metadata collection, not a hard
requirement for agent registration.

## Evidence recording

Telemetry and events produced by the agent are recorded with provenance
snapshotted at write time (`real`, `controlled`, or `simulated`). See
[Evidence Recording](provenance-and-outcomes.md) for the derivation rules and
the command/configuration outcome fields.
## Dashboard tabs and what they show

The Device Details page in the Dashboard has several tabs. Understanding
what each one tracks helps technicians diagnose issues.

### Push History
Shows **individual commands** sent to this device (via `DeviceCommand` records).
Each entry includes the command type, payload, status (pending → sent →
completed/failed), result (stdout/stderr/verification), and timestamps.

**Source**: Agent polls `GET /api/v1/devices/pending`, executes, and reports
via `PUT /api/v1/devices/{id}/commands/{cid}/status`.

### Job History
Shows **orchestrated operations** (via `Job` records). A Job is a site-level
or device-targeted operation created by the orchestrator when a technician
triggers an action on a site or device.

**What counts as a Job today:**
- POS payment config updates (site-wide or device-targeted)

**What does NOT create a Job:**
- Individual device commands (restart, update_config, install_program, etc.)
  — these are tracked in Push History, not Job History
- Background maintenance tasks — these were previously faked by the agent
  but have been removed; real devices no longer create synthetic job records

**Source**: Orchestrator creates jobs via `POST /api/v1/agent/jobs` when
processing site-level operations. The agent does NOT create jobs on its own.

### Live Logs
Shows real-time device log lines (via `ErrorLog` records). The agent posts
status snapshots every 30s (deduplicated) and structured events (command
execution, connectivity issues, security findings) as they occur.

Status report lines include (when available):
- Battery: `bat X% (charging)` or `bat X%`
- Network: `net wifi (SSID)`, `net wifi`, or `net ethernet`, plus
  `down X/s up X/s`
- Wi-Fi: `wifi -XdBm` signal strength
- Connections: `N conns`
- Temperature: `cpu X C`, `sys X C`, `gpu X C`
- CPU speed: `X.XGHz`

On Android, the embedded runtime supplies battery, network connection type
(`ConnectivityManager`), and download/upload throughput (`TrafficStats`)
natively. SSID/RSSI, temperatures, CPU speed, and active connection counts
remain omitted when the app sandbox cannot expose them instead of showing
misleading zeros.

On macOS, the connection type is derived from the default-route interface
mapped through `networksetup` hardware ports, and Wi-Fi RSSI, link rate, band,
and channel come from `system_profiler SPAirPortDataType -json`. macOS may
redact the SSID unless the agent has Location Services authorization; when it
does, the line shows `net wifi` without an SSID. CPU speed comes from
`powermetrics` when the packaged LaunchDaemon service runs as root. Battery
health uses `AppleRawMaxCapacity / DesignCapacity` from `ioreg`
AppleSmartBattery (Apple Silicon reports top-level `MaxCapacity` as a
percentage, not mAh). Built-in CPU temperature sensors have no usable
non-interactive CLI on Apple Silicon, so `cpu X C` is omitted there rather than
reported as a misleading zero.

Device detail metrics (uptime, CPU %, memory %, disk %, IP, OS, hostname) are
shown separately on the device details page and are excluded from the live log
to reduce noise. Threshold alerts for CPU, memory, and disk are raised by the
Alerts system rather than repeated as Live Logs lines.

**Source**: Agent posts to `POST /api/v1/agent/logs`.

### Audit Trail
Shows audit events (via `AuditLog` records): agent lifecycle (start/stop),
permission changes, and other significant events.

**Source**: Agent posts to `POST /api/v1/agent/audit`.

### Key distinction: Job vs. DeviceCommand

| | Job | DeviceCommand |
|--|-----|---------------|
| **Scope** | Site-wide (may target multiple devices) | Single device |
| **Created by** | Orchestrator (technician triggers site action) | Agent or technician (individual command) |
| **Tracks** | Overall operation status across devices | Single command execution |
| **Shown in** | Job History tab | Push History tab |

### Why Job History may show "No jobs"

For real devices, Job History only shows orchestrator-created jobs (site-wide
operations like POS config updates). If no such operations have targeted the
device, the tab correctly shows "No jobs". Individual commands are tracked in
Push History, not Job History.

Simulators and emulators may still generate synthetic job records for demo
visibility.
