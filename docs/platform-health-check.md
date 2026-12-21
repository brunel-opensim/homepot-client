# Platform Health Check — UK Demo Readiness

A checklist of every service, component, and configuration needed to run the
HOMEPOT platform smoothly for the UK demonstrator (ITEA review).

## 1. Server-side

### 1.1 Backend API

```bash
# Check API health
curl -s https://homepot.cabera.com/api/v1/health
# Expected: {"status":"healthy","client_connected":true,"version":"0.3.58",...}

# Check API process
ps aux | grep uvicorn | grep -v grep
# Expected: homepot user running uvicorn on port 8000

# Check systemd service
sudo systemctl is-active homepot-api
# Expected: active
```

### 1.2 Frontend

```bash
# Check build info
curl -s https://homepot.cabera.com/build-info.json
# Expected: commit matches latest main, branch: main

# Check downloads. v0.3.58 uses the legacy setup name; the next release uses
# homepot-agent-<version>-windows-x64.exe.
curl -s -o /dev/null -w "%{http_code}" https://homepot.cabera.com/downloads/homepot-agent-setup-0.3.58.exe
# Expected: 200
```

### 1.3 Database

```bash
# DB size (should be < 400 MB after cleanup)
cd /var/www/homepot.cabera.com && ./scripts/query-db.sh sql "SELECT pg_size_pretty(pg_database_size(current_database())) AS db_size;"

# Table sizes
./scripts/query-db.sh sql "SELECT relname, pg_size_pretty(pg_total_relation_size(oid)) AS total, n_live_tup AS rows FROM pg_stat_user_tables JOIN pg_class ON relname = relname ORDER BY pg_total_relation_size(oid) DESC LIMIT 10;"

# Device count
./scripts/query-db.sh sql "SELECT count(*) FROM devices;"

# Active devices
./scripts/query-db.sh sql "SELECT id, name, lifecycle_state, management_mode FROM devices;"
```

### 1.4 Retention loops

Check backend logs for trim messages:
```bash
grep -i "Trimmed" /var/www/homepot.cabera.com/logs/backend.log | tail -5
```
Expected: recent trim messages for api_request_logs, error_logs, device_metrics, anomaly_scans.

## 2. Device-side (Windows)

### 2.1 User App

- [ ] User App installed (v0.3.58)
- [ ] Device enrolled (Site ID + Bootstrap Key)
- [ ] "Manage device" granted (elevation provisioned)
- [ ] Service registered: `sc.exe qc HomepotAgent` → AUTO_START
- [ ] Service running: `sc.exe query HomepotAgent` → RUNNING (STATE 4)
- [ ] Only one agent process: `Get-Process homepot-agent` → Session 0 only
- [ ] IPC port open: port 8765 reachable

### 2.2 Agent

- [ ] Agent config in service mode: `command_consumer: "app"`, `ipc_enabled: true`
- [ ] Agent binary exists: `C:\Users\...\resources\bin\homepot-agent\homepot-agent.exe`
- [ ] Service binary exists: `C:\Users\...\resources\bin\homepot-agent-service\homepot-agent-service.exe`
- [ ] homepot-ctl.ps1 exists: `C:\ProgramData\Homepot\homepot-ctl.ps1`
- [ ] agent-service.json written with correct binary path

### 2.3 Quick verification commands

```powershell
# Service
sc.exe qc HomepotAgent
sc.exe query HomepotAgent

# Agent process (should be Session 0 only)
Get-Process -Name 'homepot-agent' | Select-Object Id, SessionId

# IPC
$tcp = New-Object System.Net.Sockets.TcpClient; try { $tcp.Connect('127.0.0.1', 8765); Write-Output 'IPC OPEN'; $tcp.Close() } catch { Write-Output 'IPC CLOSED' }

# Config
Get-Content "$env:PROGRAMDATA\Homepot\agent\agent-config.json" | ConvertFrom-Json | Select-Object command_consumer, ipc_enabled
```

## 2.4 Android (User App)

- [ ] APK downloadable from the Downloads page: `https://homepot.cabera.com/downloads/homepot-agent-<version>-android.apk` (v0.3.58 uses the legacy `homepot-agent-0.3.58-android-debug.apk` name)
- [ ] Backend `CORS_ORIGINS` includes `https://localhost`
- [ ] Device enrolled and shows OS beginning with `Android`
- [ ] Capabilities show `root_access` unsupported, `manage_access` enabled, and the other four capabilities enabled
- [ ] Push channel shows `fcm`
- [ ] Credentials persist across an app restart

## 3. Functional checks

### 3.1 Device online
- [ ] Device shows ONLINE on Dashboard after boot (without login)
- [ ] Device shows ONLINE after user app starts

### 3.2 Commands (Compose)
- [ ] `health_check` — returns system info
- [ ] `list_processes` — returns process list
- [ ] `list_connections` — returns network connections
- [ ] `list_drives` — returns drive info
- [ ] `list_installed_programs` — returns program list (with name, version, location)
- [ ] `notify_user` — shows native toast
- [ ] `lock_screen` — locks the user's screen
- [ ] `start_program` (notepad) — program appears on desktop
- [ ] `stop_program` — program closes
- [ ] `run_command` (systeminfo) — returns system info
- [ ] `run_script` (multi-line) — executes without flattening
- [ ] `update_config` — applies settings
- [ ] `set_service_state` (Spooler start) — service starts
- [ ] `restart_service` (Spooler) — service restarts
- [ ] `collect_support_bundle` — returns bundle
- [ ] `scan_filesystem` — returns filesystem info
- [ ] `tail_system_log` — returns log entries
- [ ] `network_test` — returns connectivity result
- [ ] `get_system_info` — returns system details
- [ ] `get_battery_status` — returns battery info
- [ ] `restart_agent` — agent restarts via service
- [ ] `install_program` (Notepad++) — installs via winget
- [ ] `update_program` (Notepad++) — updates via winget
- [ ] `uninstall_program` (Notepad++) — uninstalls via winget

### 3.3 Boot resilience
- [ ] Boot at lock screen — device reports online before login
- [ ] Crash recovery — agent restarts after kill
- [ ] No double agent — only one agent process when app is running
- [ ] Service auto-starts on reboot

### 3.4 Data sharing
- [ ] KPI export endpoint works: `GET /api/v1/kpi/export?share_token=...&anonymize=true`
- [ ] Anonymized CSV files available at `/downloads/datasets/`
- [ ] Guest user can access KPI export but not other endpoints

## 4. Known issues

1. **Hung-agent recovery** in service mode — implemented (PR #1252) but not yet tested on device.
2. **Remote unpair in service mode** — implemented (PR #1250, #1251) but not yet tested.
3. **Update flow "cannot be closed"** — fixed (PR #1237) but needs testing.
4. **Database size** — reduced from 509 MB to 318 MB. Retention loops running.
5. **AI action-plan polling** — reduced from 5s to 30s. May still accumulate rows.

## 5. Quick health check (run on server)

```bash
cd /var/www/homepot.cabera.com
echo "=== Git ===" && git log --oneline -1
echo "=== API ===" && curl -s -m 10 localhost:8000/api/v1/health
echo "=== Frontend ===" && curl -s -m 10 https://homepot.cabera.com/build-info.json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["commitShort"], d["builtAt"])'
echo "=== DB ===" && ./scripts/query-db.sh sql "SELECT pg_size_pretty(pg_database_size(current_database())) AS db_size;" 2>&1 | tail -2
echo "=== Downloads ===" && ls frontend/dist/downloads/ | grep "0.3.58" | head -1
echo "=== Retention ===" && grep -i "Trimmed" logs/backend.log | tail -2
```

