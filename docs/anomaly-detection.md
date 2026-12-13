# Anomaly Detection System

## Overview
The Anomaly Detection system in HomePot is designed to identify devices that are unstable, broken, or at risk of failure. Unlike traditional monitoring that alerts on every CPU spike, this system prioritizes **Stability** over **Resource Usage**.

The goal is to act as an "AI Technician" that filters out noise and highlights devices that actually need attention.

## Detection Strategy
The system calculates an **Anomaly Score** (0.0 to 1.0) for each monitored device based on a weighted set of heuristics.

*   **Score 0.0 - 0.5**: Normal operation.
*   **Score 0.5 - 0.8**: Warning (Degraded performance).
*   **Score > 0.8**: **CRITICAL** (Device is broken or breaking).

## Scoring Logic

The score is cumulative, capped at 1.0.

### 1. Stability Checks (High Impact)
These metrics indicate that a device is failing to perform its function.

| Metric | Threshold | Score Impact | Description |
| :--- | :--- | :--- | :--- |
| **Consecutive Failures** | >= 3 | **+0.8** | The device has failed its last 3 health checks (pings/HTTP checks). |
| **Flapping** | > 5 / hr | **+0.6** | The device state changed (e.g., Online -> Offline -> Online) more than 5 times in the last hour. |
| **Error Rate** | > 5% | **+0.5** | More than 5% of operations/requests are returning errors. |
| **Network Latency** | > 500ms | **+0.4** | Network response time is critically slow. |
| **Device Offline** | no recent heartbeat | **+0.4** | Active device has no recent heartbeat (offline). |
| **No Telemetry** | no metric row | **+0.3** | Device has no recent metric readings. |
| **Stale Telemetry** | last metric > 10 min | **+0.3** | Latest metric is older than 10 minutes. |

### 2. Resource Usage (Low Impact)
High resource usage is often normal (e.g., during updates), so it carries less weight unless combined with stability issues.

| Metric | Threshold | Score Impact | Description |
| :--- | :--- | :--- | :--- |
| **CPU Usage** | > 90% | **+0.2** | Processor is under heavy load. |
| **Memory Usage** | > 90% | **+0.2** | RAM is near capacity. |
| **Disk Usage** | > 90% | **+0.2** | Storage is critically low. |

## Reliability & Alert Persistence

### Is it "Real" AI?
Currently, the system uses a **Rule-Based Heuristic Engine**, not a black-box machine learning model. This ensures **High Reliability**.
*   It is **Deterministic**: If CPU > 90%, it alerts. Every time.
*   It is **Transparent**: You always know *why* an alert triggered (the math is clear).
*   It eliminates "Hallucinations": The system will not invent an alert based on a guess.

### Alert Visibility: Dashboard vs. Device Page
There is a distinction in how alerts are displayed across the application:

1.  **Dashboard (Real-Time + Persistent)**:
    *   Shows anomalies detected **right now** in memory (e.g., a sudden 5-second CPU spike) via the `ActiveAlertsTicker`.
    *   Shows persistent alerts stored in the database.
    *   *Purpose*: Immediate operational awareness.

2.  **Device Detail Page (Merged DB + AI Anomalies)**:
    *   Under the "Alerts" tab, this view merges formally logged database alerts with the live AI anomaly scan (`GET /api/v1/ai/anomalies`), tagging AI-sourced rows with an **AI Analysis** source badge and de-duplicating against the DB alerts by reason.
    *   The anomaly list is fetched on load and re-polled every few seconds so it stays live.
    *   *Purpose*: A single, current view of both committed and detected issues for that device.

## Triggering a scan

`GET /api/v1/ai/anomalies` is **pull-based**: it runs the rule-based scan on demand across active devices, and the Dashboard calls it on a polling cycle for near-real-time visibility. Note that calling it also syncs each device's `online`/`offline` status based on consecutive health-check failures.

**Response**:
```json
{
  "count": 1,
  "anomalies": [
    {
      "device_id": "DEVICE-8TKX-MVVG-U4EH",
      "device_name": "Web Dashboard 1-4",
      "score": 1.0,
      "reasons": ["High CPU: 92.5%", "High Memory: 88.0%"],
      "severity": "critical",
      "metrics": {
        "flapping_count": 12,
        "consecutive_failures": 5,
        "cpu_percent": 92.5,
        "memory_percent": 88.0
      },
      "timestamp": "2026-07-17T10:00:00Z"
    }
  ]
}
```

The response is limited to the top 5 anomalies by score.

## Configuration
Thresholds are defined in `ai/config.yaml` under the `anomaly_detection` section.
The excerpt below shows the keys; `ai/config.yaml` is the source of truth for
the full list and the comments.

```yaml
anomaly_detection:
  sensitivity: 0.8
  window_size: 50                    # recent health checks used to count flapping
  scan_interval_minutes: 5           # how often the scheduled scan runs
  persistence_window_minutes: 60
  persistent_breach_count: 3
  ignore_graceful_offline: true
  thresholds:
    network_latency_ms: 200          # ms; above this flags "High Latency"
    cpu_percent: 90.0                # %; above this flags "High CPU"
    memory_percent: 90.0             # %; above this flags "High Memory"
    disk_percent: 90.0               # %; above this flags "High Disk Usage"
    error_rate: 0.05                 # ratio (5%); above this flags "High Error Rate"
    max_flapping_count: 5            # state changes per hour; above this flags "High Instability"
    consecutive_failures: 3          # failures in a row; at/above this flags "System Failure"
    av_definitions_max_age_days: 30  # days; older signatures flag "Stale Virus Definitions"
    os_security_update_max_age_days: 30
    clock_skew_seconds: 300          # seconds; beyond this flags "Clock Skew"
    pending_update_count: 0          # more pending OS updates than this flags "Pending OS Updates"
    # ... battery, temperature, throttle and Wi-Fi thresholds
  levels:
    critical_score: 0.8              # score at/above this -> Level 3
    anomaly_score_threshold: 0.5     # score above this -> is_anomaly in /analyze
    offline_after_failures: 3        # failures in a row that mark a device offline
  score_weights:
    # ... one weight per signal, see the table below
```

`sensitivity` scales the final anomaly score (`score * sensitivity`, capped at `1.0`); it changes the reported score but not which thresholds fire. Because the raw score is at most `1.0`, the final score can never exceed `sensitivity`: with `0.8`, a `critical_score` above `0.8` or an `anomaly_score_threshold` of `0.8` or more can never fire, and the detector logs a warning at startup when that is configured. `window_size` is the number of recent health checks the scheduled scan uses to count flapping, and `scan_interval_minutes` sets how often that scan runs.

Active threats and agent file-integrity mismatches always force Level 3 whatever the score. That rule is fixed in code on purpose (PR #1142) and has no config switch.

### Where sensitivity is configured

All sensitivity checks read their numbers from one place per process:

| Where the check runs | File | Section |
|---|---|---|
| Server (anomaly score, levels, security signals) | `ai/config.yaml` | `anomaly_detection` (`thresholds`, `score_weights`, `sensitivity`, `levels`) |
| Server (fleet analytics, health score) | `ai/config.yaml` | `analytics`, `failure_prediction`, `job_scheduler` |
| Server (AI action safety) | `ai/config.yaml` | `agent.autonomy`, `agent.max_devices_per_plan` |
| Device agent (alerts, `health_check` command, network quality) | `backend/src/homepot/agent/agent-config.json` | `alert_thresholds` |

The agent runs on the device and cannot read `ai/config.yaml`, which is why it
has its own block. `DEFAULT_ALERT_THRESHOLDS` in
`backend/src/homepot/agent/utils/alerts.py` is a fallback only, used for keys
`agent-config.json` leaves out. In every block each number is listed once; the
code keeps a fallback copy of the same value for when a key is missing, and a
test checks that the fallbacks match the shipped files.

The per-signal score contributions (the `+0.x` values in the table below) are
also configurable, under `anomaly_detection.score_weights`. Each key maps to
the contribution added to the raw score when its threshold fires; the raw score
is summed, capped at `1.0`, then scaled by `sensitivity`.

## Security Checks

Device security posture is collected by an agent background task
(`security_loop`) and surfaced through the anomaly detector as individual
signals — the same mechanism as the device-health signals (battery,
temperature, Wi-Fi). Five groups are now implemented: antivirus status,
definitions age, and active threats; the firewall; the OS security-update age;
agent file integrity; disk encryption plus Secure Boot; pending reboot /
pending update count; app/service health; clock skew; network quality; and
SMART disk health + thermal throttling. Fast checks run every
15 minutes; the firewall, OS update age, file digest, disk encryption, Secure
Boot, reboot/update counts, and the slow collectors run every 60 minutes
(every fourth cycle). See
[Real Device Agent](real-device-agent.md) for the collector/cadence side.

### Signals

| Signal | Field | Value model | Trigger | Score |
|---|---|---|---|---|
| Antivirus disabled | `av_status` | `yes` / `no` / `none` / `unknown` | `no` | +0.4 |
| No antivirus installed | `av_status` | (as above) | `none` | +0.2 |
| Real-time protection off | `av_real_time_protection` | `yes` / `no` / `unknown` | `no` | +0.4 |
| Stale virus definitions | `av_definitions_age_days` | integer (days) | `> threshold` (default 30) | +0.3 |
| Active threats detected | `active_threat_count` | integer (count) | `> 0` | +0.6 |
| Firewall disabled | `firewall_status` | `yes` / `no` / `unknown` | `no` | +0.3 |
| Disk encryption disabled | `disk_encryption_status` | `yes` / `no` / `partial` / `unknown` | `no` | +0.5 |
| Disk encryption partial | `disk_encryption_status` | (as above) | `partial` | +0.3 |
| Secure Boot disabled | `secure_boot_status` | `yes` / `no` / `unknown` | `no` | +0.2 |
| Pending reboot required | `pending_reboot` | `yes` / `no` / `unknown` | `yes` | +0.3 |
| Pending OS updates | `pending_update_count` | integer (count) | `> 0` | +0.2 |
| Monitored service stopped | `app_service_status` | `running` / `stopped` / `unknown` | `stopped` | +0.4 |
| Clock skew | `clock_skew_seconds` | integer (seconds) | `abs > 300` | +0.3 |
| SMART disk warning | `smart_disk_status` | `healthy` / `warning` / `failing` / `unknown` | `warning` | +0.3 |
| SMART disk failing | `smart_disk_status` | (as above) | `failing` | +0.6 |
| Thermal throttling | `thermal_throttling` | `yes` / `no` / `unknown` | `yes` | +0.3 |
| Poor network quality | `network_quality_status` | `good` / `fair` / `poor` / `unknown` | `poor` | +0.3 |
| Agent file integrity mismatch | `agent_file_integrity` | `match` / `mismatch` / `unknown` | `mismatch` | +0.6 |
| Stale OS security updates | `os_security_update_age_days` | integer (days) | `> threshold` (default 30) | +0.2 |

A missing (`None`) field means `unknown` and never fires a signal.
`av_real_time_protection` only fires when it is explicitly `no`; when it cannot
be determined it stays `unknown`, including when `av_status` is `none` or `no`,
so an absent or disabled engine is not double-counted. Windows "active threats"
counts current threats from `Get-MpThreat`, not historical detections from
`Get-MpThreatDetection`. Windows firewall uses the Public profile as the primary
signal in v1; the Domain and Private profiles are not separately surfaced. Linux
firewall checks `ufw` and `firewalld` via `systemctl is-active`, reporting
`unknown` when neither backend is installed. Linux antivirus collectors
recognise five engines: ClamAV, Microsoft Defender for Endpoint, Sophos,
CrowdStrike, and SentinelOne. ClamAV and Defender report a verifiable state; the
others report `unknown` because their enablement cannot be checked without
engine-specific commands. Active-threat counts are Windows-only. macOS reports
XProtect as enabled and leaves definitions age and threat count `unknown`.

OS update age uses the newest installed update as a proxy: Windows reads
`Get-HotFix`/`Win32_QuickFixEngineering`, macOS reads the newest OS or security
entry in `system_profiler SPInstallHistoryDataType`, and Linux parses the
package-manager history (`apt`/`dpkg`, `pacman`, or `dnf`) and falls back to the
newest log modification time. All three degrade to `unknown` (`None`) when the
update history cannot be read. Because it is an approximation of "last OS
update" rather than a security-only feed, a routine package operation can reset
the age.

Agent file integrity uses a server-side, per-device baseline (trust on first
use). The agent hashes its own files — the `homepot-agent` executable in a
PyInstaller build, or the `homepot/agent` package files plus `agent-config.json`
when run from source — and reports the digest plus a scope. The backend stores
the first digest for a device, scope, and agent version as the baseline in the
device config, then reports `match` when it recurs, `mismatch` when it changes,
and `unknown` on the first observation or after a version change (which
reseeds the baseline). The digest is never trusted as a verdict; the backend
derives it. This detects tampering after enrolment without shipping a
build-time manifest, but the first observation is trusted, and an attacker who
can also change the reported agent version could force a reseed.

Disk encryption and Secure Boot collectors: Windows uses `Get-BitLockerVolume` (which requires elevation; the agent retries through the fixed elevated `posture` op when the task is provisioned, otherwise reports `unknown`) and reads the `UEFISecureBootEnabled` registry value; macOS uses `fdesetup status` and the iBridge `SPiBridgeDataType` profile; Linux uses `lsblk` and `mokutil --sb-state` (with an EFI-variable fallback). All degrade to `unknown` when the tool is missing or unreadable, including on hosts without UEFI.

Pending reboot and update count collectors: Windows checks the WindowsUpdate/Component Based Servicing reboot keys and `PendingFileRenameOperations`, and uses the Windows Update COM searcher for the pending count; macOS parses `softwareupdate --list`; Linux checks `/var/run/reboot-required`, `needs-restarting`, and the apt, pacman, or dnf package managers. All degrade to `unknown`/`None` when the tooling is unavailable.

App/service health collector: a configurable `monitored_service_name`
in the agent config is checked via the OS service manager (Windows
`Get-Service`, macOS `pgrep`, Linux `systemctl is-active`/`pgrep`). Unconfigured hosts report `unknown`.

Clock skew collector: compares the agent clock to the backend's `Date`
header (HTTP) and reports the difference in seconds. Degrades to `None`
when the backend is unreachable.

SMART disk and thermal collectors: Windows uses `Get-PhysicalDisk` and the
elevated posture query for thermal throttling (the passive-cooling limit is
only readable elevated); macOS uses `diskutil info /` and `pmset -g therm`;
Linux uses `smartctl` and `/sys/.../thermal_throttle/*`. All degrade to
`unknown` when the tooling is missing.

Network quality collector: Wi-Fi band/channel via netsh/system_profiler/iw,
interface errors via psutil, and packet loss via a short ping to the backend.
Degrades to `unknown` when the tooling or network is unavailable.

Active threats and an agent file-integrity mismatch bypass the
sensitivity-scaled score and force **Level 3 (critical)**. Without the override,
`0.6 x 0.8 = 0.48` would down-rank an active infection to Level 1. Both signals
also contribute their `+0.6` weight to the raw score.

### Design decisions (recorded)

- **Surfacing** — individual anomaly-detector signals, not a composite "posture
  score". Every `security_loop` cycle posts a posture snapshot to
  `POST /agent/posture`, stored as a `device_posture_events` row; the Device
  Detail **Posture** tab renders those checks as one pipe-separated sentence per
  row. Live Logs is operational only and no longer carries `security` lines.
  Active threats additionally emit a warning-level posture event on their next
  telemetry cycle. The integrity verdict is derived server-side, so the posture
  line shows the digest and scope rather than `match`/`mismatch`; the verdict
  appears in Alerts once scored.
- **Config location** — thresholds live in `ai/config.yaml`
  (`anomaly_detection.thresholds`, for example
  `av_definitions_max_age_days` and `os_security_update_max_age_days`);
  cadences and enable/disable live in the agent `agent-config.json`. This
  mirrors the existing split between `battery_low_percent` (server) and
  `telemetry_interval_seconds` (agent).
- **Persistence** — the agent caches collector results and attaches them to the
  normal telemetry payload, so the latest snapshot is available in
  `extra_metrics`. The per-check record is also persisted in the structured
  `device_posture_events` table (see "Posture tab and storage" below), with the
  compliance-critical signals promoted to scalar columns.
- **Integrity registry** — the backend keeps a per-device, per-scope,
  per-agent-version baseline in the device config
  (`agent_integrity_baselines`) and derives `agent_file_integrity` from the
  reported digest. The agent never reports the verdict itself, so a compromised
  agent cannot simply claim `match`; it can still lie about the digest, and the
  first observation is trusted (TOFU).
- **Value model** — lowercase string enums for the boolean-like signals
  (`yes`/`no`/`unknown`, plus `none` for antivirus), integer days/counts.
  Matches the existing `ConnectivityState` convention.
- **Elevation** — all collectors run non-elevated; permission failures degrade
  to `unknown`. On current macOS the legacy
  `/Library/Preferences/com.apple.alf.plist` no longer exists; use
  `socketfilterfw --getglobalstate` (read-only, works without elevation on
  current macOS) and fall back to `unknown` if it fails. Linux firewall uses
  `systemctl is-active ufw` (and `firewalld` when ufw is absent) rather than
  `sudo ufw status`.
- **Cadence** — AV/threats/definitions every 15 min; firewall/integrity/updates
  every 60 min (every 4th security-loop cycle).

### Posture tab and storage

The device security check was previously mixed into Live Logs as a
`security`-category line. It now has its own home: each `security_loop` cycle
posts a snapshot to `POST /api/v1/agent/posture`, which stores a
`device_posture_events` row. The table keeps the full posture dictionary in
`context` and promotes the compliance-critical signals — `av_status`,
`firewall_status`, `active_threat_count`, `av_definitions_age_days`,
`disk_encryption_status`, `secure_boot_status`, `pending_reboot`,
`os_security_update_age_days` and `network_quality_status` — to scalar columns
so the backend can filter, sort and alert over them without parsing JSON.

The Device Detail **Posture** tab (formerly "Compliance") is a single list of
timed checks:

- **History** — the `device_posture_events` rows (level, timestamp, one-line
  summary), served by `GET /api/v1/device/{device_id}/posture-events`. Each row
  renders the stored summary as a pipe-separated sentence, for example
  `antivirus enabled | real-time protection enabled | definitions 3d | threats 0
  | firewall enabled | secure boot disabled | reboot required | clock skew 2s`.
  The tab renders the most recent 10 rows (`MAX_POSTURE_ROWS`) and the header
  names the total (`LATEST 10 OF 27`) so a long-running device cannot push the
  newest check into a deep scroll area; the endpoint still serves up to 50 for
  callers that need the wider window. It refreshes once a minute
  (`POSTURE_POLL_INTERVAL_MS`), not on the 5 s telemetry poll, because snapshots
  arrive on the security cycle.

The tab used to repeat the newest snapshot above that list as a chip grid. Every
signal in the grid came from the same summary sentence, so the grid was removed:
it duplicated the first row and pushed the history out of view.

Signals that are not part of a timed check live in **Device Info** instead:
peripheral health with its error count, OS end-of-life status with its date, and
the device credential expiry.

Live Logs (`GET /api/v1/device/{device_id}/error-logs`) excludes
`category = security`, so operational and telemetry lines stay separate from
posture. The history only accumulates once a device runs an agent build that
posts `/agent/posture`; agents on older builds keep reporting to `/agent/logs`
and their security lines are filtered from Live Logs rather than moved.

### Backend-derived compliance signals

Some posture signals are derived on the backend rather than collected by
the agent. The device credential (API key) carries an `expires_at`
timestamp (default 365 days from issuance); the device detail page shows
`credential_expires_at` so operators can rotate credentials before they
lapse. Rotation issues a new credential with a fresh expiry.

### Implementation plan (multi-PR)

1. Antivirus enabled + definitions age + threats (Windows/Linux; macOS "always-on"/"unknown") — implemented.
2. Firewall (Windows/macOS/Linux; ufw/firewalld on Linux) — implemented.
3. OS security update age (Windows/macOS/Linux) — implemented.
4. Agent file integrity (server-side per-device baseline; trust on first use) — implemented.
5. Disk encryption + Secure Boot (BitLocker/FileVault/LUKS; UEFI Secure Boot) — implemented.
6. Pending reboot + pending update count (Windows/macOS/Linux) — implemented.
7. App/service health (configurable monitored service) — implemented.
8. Clock skew against the backend — implemented.
9. SMART disk health + thermal throttling — implemented.
10. Network quality (Wi-Fi band/channel, interface errors, packet loss) — implemented.
11. OS version support / EOL status (backend-derived) — implemented.

## Multi-level detection

The system is moving from a single-tier detector to a **leveled** model so only
devices with **regular and persistent** problems are brought forward ("Monitored
Resources"), reducing noise.

### Foundation (implemented)

The first step is shipped and running in the API:

- **Persistence** — a new `anomaly_scans` table stores one row per device per
  scan (`score`, `level`, `severity`, `reasons`).
- **Background scan** — `ai_ops/anomaly_scan.py` runs a scheduled scan (default
  every 5 minutes) of all active devices, appends scan rows, and syncs
  online/offline status. It starts on API boot (`homepot.app.main`).
- **Level classification** — `classify_anomaly_level()` maps score plus
  persistence signals onto the 0-3 levels below. `GET /api/v1/ai/anomalies`
  now reads the latest persisted scans (level >= 2) instead of recomputing on
  every poll, with a cold-start fallback.
- **Flapping window fix** — flapping is now counted over the last `window_size`
  (default 50) health checks, not the last 5 (which could never exceed a
  threshold of 5, so "High Instability" could never fire).

Remaining: promotion/de-escalation of `is_monitored`, additional signals, and
the monitoring-tier UI (see plan below).

### Levels

| Level | Name | Trigger | Surfaces on Dashboard? | AI context? |
| :--- | :--- | :--- | :--- | :--- |
| 0 | Normal | No anomalies | No | No |
| 1 | Transient | Single threshold breach | No (logged only) | Only if queried |
| 2 | Persistent | Repeated breaches within a window (e.g. 3+ in 1 hour) OR consecutive failures >= 3 OR flapping | Yes — promoted to "Monitored" | Yes |
| 3 | Critical | Score >= 0.8, or a critical security finding (active threats, agent file-integrity mismatch), or a persistent alert with severity critical/high | Yes — alert banner | Yes + AI insight |

### Promotion and de-escalation
- **Promotion:** a device is auto-promoted to `is_monitored = True` when it reaches Level 2, so it enters the "Monitored Resources" set and is scanned on subsequent passes.
- **De-escalation:** after N consecutive clean scans (e.g. 5, ~25 minutes), a device that was auto-promoted is demoted back to normal and `is_monitored` is cleared (manual monitoring grants are preserved).
- Devices an operator has manually marked monitored are never auto-demoted.

### Persistence
Tier 1 (rule-based) results are stored in the `anomaly_scans` table (one row per
device per scan). This lets the system count breaches over a window instead of
reacting to a single sample, and gives de-escalation a clean-scan history to
count against.

### Background scan
A scheduled background scan runs in-process (default every 5 minutes) via
`ai_ops/anomaly_scan.run_anomaly_scan_loop`, started by `homepot.app.main`. It
computes persistence and keeps the Dashboard current without an AI query; the
pull-based endpoint reads the persisted results.

### Offline triage (deliberate vs unexpected)

Not every offline device is monitor-worthy. The scan distinguishes a deliberate
"goodbye" from an unexpected outage using the signal the agent already sends:

- **Graceful shutdown** — on app quit / OS shutdown the agent posts a final
  offline heartbeat (`status=OFFLINE, online=false`), which sets
  `device.status = offline` and clears the heartbeat. The scan treats this as
  *deliberately off*: it is scored Level 0 (not an anomaly) and its status is
  left exactly as the agent set it.
- **Unexpected outage** — a crash or power loss leaves `status = online` with a
  stale heartbeat; `compute_connectivity` reports `offline`. The scan treats
  this as a genuine anomaly (`connectivity_offline` contributes +0.4).

This is controlled by `anomaly_detection.ignore_graceful_offline` (default
`true`). A hard power-off (`kill -9`, pulling the plug) cannot send a goodbye —
no software can — so those are (correctly) classified `power_loss` /
`agent_crash` on the next start and remain monitor-worthy.

Still open (future signals): suppressing offline during closed/maintenance
hours via `SiteOperatingSchedule`, and offline-duration as a second axis.

### Additional candidate signals (HOMEPOT-specific)
Beyond the current metric thresholds, the following are worth considering:
- Repeated command failures (device cannot execute commands).
- Push-notification delivery failures.
- Disk filling trend (rising disk usage over time).
- Memory leak trend (rising memory over time).
- Device offline for > X minutes (beyond the connectivity threshold).
- No telemetry for > X minutes (partially implemented as "stale telemetry").

### Implementation plan (multi-PR)
1. **Persistence + background scan** (foundation): done — `anomaly_scans`
   table, scheduled scan loop, level classification, and an endpoint that reads
   stored results.
2. **Promotion / de-escalation**: auto-promote on Level 2, auto-demote after N
   clean scans, preserve manual grants.
3. **Additional signals**: command/push failures, trends.
4. **UI**: surface monitoring tier (normal/watchlisted/monitored/critical) on
   the device page and Dashboard.

### Decisions (recorded)
- **Scan storage**: a dedicated `anomaly_scans` table (append-only), not `Alert`
  rows, so clean scans are retained for de-escalation without polluting the
  alerts view.
- **Level 2 = persistent**: `score >= 0.8` → Level 3; consecutive failures or
  flapping or `persistent_breach_count` breaches in the window → Level 2; any
  other non-zero score → Level 1.
- **Flapping window**: last `window_size` (50) health checks.
- **Scan cadence**: 5 minutes, in-process (mirrors the retention loops), read
  from config `anomaly_detection.scan_interval_minutes`.
- **Monitoring model (operator + algorithm)**: keep `Device.is_monitored` as the
  operator's manual pin and add `Device.monitor_dismissed_until` for operator
  override. Effective "on Dashboard" = `is_monitored OR (auto-monitored AND not
  dismissed)`, where auto-monitored = latest scan level >= 2. An operator's
  "Remove from Dashboard" clears the pin and sets the dismiss cooldown; "Add to
  Dashboard" clears the dismiss.

### Open decisions
- Auto-promotion vs. operator approval for Level 2.
- De-escalation threshold (N clean scans).