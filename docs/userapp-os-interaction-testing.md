# User App ↔ Host OS: Testing Runbook

How to exercise the end-to-end command loop (Dashboard → backend queue →
device → real execution → result) against the User App running on a real
desktop host (macOS, Linux, or Windows; Linux hardware validation is still
pending). Two paths:

1. **Emulator path** — quick UI sanity check; commands are *simulated* on the
   device and never touch the host OS.
2. **Real-agent path** — the bundled Python agent executes the nine command
   types *for real* against the host (diagnostics, process/connection listing,
   filesystem scan, brightness/config, reboot, shutdown).

Both assume the backend, Dashboard, and User App are running locally.

## Prerequisites

- Repo venv installed (`backend` + `emulators` deps).
- `frontend` and `user_app` node_modules installed.
- A Dashboard admin account and a site.

## Start the stack

```bash
# Backend (port 8000 by default)
cd backend
../.venv/bin/python -m uvicorn homepot.app.main:app --reload

# Dashboard (separate terminal)
./scripts/start-dashboard.sh

# User App — Electron shell (separate terminal)
cd user_app
npm run electron:dev
```

If the backend is not on `http://localhost:8000`, export it before launching
the User App (the agent config resolves `HOMEPOT_BACKEND_URL` → stored
`backend_url` → default):

```bash
export HOMEPOT_BACKEND_URL=http://<host>:<port>/api/v1
```

## Path 1 — Emulator (quick sanity)

1. User App → Setup → enter the site ID + bootstrap key from the Dashboard.
2. Pick **macOS POS emulator** in the device-type picker.
3. Dashboard → the device → **Compose Command** → **Health Check** → Queue.
4. Watch the emulator log; the command is polled, executed (simulated), and
   appears **completed** in the device's Push History.

This exercises Dashboard → backend queue → permission gate → delivery →
ack → result reporting, with the emulator standing in for the OS.

## Path 2 — Real agent (the new code)

In Setup, **do not** pick an emulator — choose **"Set up a real device"**
(self-enrolled). The wizard auto-detects the host and shows the detected OS
(for example macOS 27.3.1). The **Device Role** list is filtered to roles valid
for that OS family and requires an explicit choice (for example Laptop or
Desktop on macOS; POS Terminal, Laptop, or Desktop on Windows; POS Terminal,
Tablet, or Phone on Android). The app writes
`enrollment_method: 'self-enrolled'`, so the Electron main process spawns the
**real Python agent** (`python -m homepot.agent.real_device_agent`) instead of
an emulator.

### Verify each link

| Check | How |
|---|---|
| Agent process running | `ps aux \| grep real_device_agent` |
| Agent config written | `cat ~/.homepot/agent/agent-config.json` (your `backend_url`, `device_id`, `api_key`) |
| Registration + heartbeat | Dashboard device shows **online / active**; backend log shows registration + heartbeats |
| Permissions synced | User App → Permissions → toggle **Monitor** on; the device page **CAPABILITIES** shows Monitor granted |
| Monitor-tier command | Compose **Health Check** → Queue → polls ≤15 s → real `health_check` → Push History shows **completed** with real CPU/mem/disk |
| Real process list | Compose **List Processes** → result has real pids/names from the host |
| Real filesystem scan | Compose **Scan Filesystem** (path e.g. `/var/homepot`) → real `os.walk` entries |
| Real config action | Compose **Apply Configuration** with `brightness` → host brightness actually changes |
| Permission gating | With Monitor only, **Run Command** shows **Request Access**; grant **Manage** on the User App → **Queue Command** appears |
| Command wake-up | Only for push-capable OSes (Android FCM / Windows WNS); on macOS it is a no-op and delivery relies on polling |

### Testing the wake-up with the emulator

Set up an **Android** (or Windows) emulator — those register `push_channel`/`push_token`,
so queueing a command makes the backend persist a `command_wakeup` push that the emulator
picks up from `/push/pending` and reacts to by polling `/devices/pending` **immediately**
(instead of waiting out the poll interval). Watch the emulator log for:

```
[push] command wake-up received — polling pending commands now
[commands] N pending
```

On macOS (polling-only) there is no wake-up, so the command arrives on the next poll
interval — that is expected.

### Real-device readiness checklist

The code path for a real device is built, but "moving to real devices" has four
gates before the emulator stops being the primary validation target:

1. **Real-agent path proven on the Mac.** Run Path 2 above end-to-end once on the
   target Mac and confirm every link in the verify table — registration, heartbeat,
   permission sync, a Monitor-tier command, and a Manage-tier command.
2. **Electron packaging.** Closed — the packaged app ships frozen
   `homepot-agent` / `homepot-emulator` binaries (PyInstaller via
   `packaging/agent.spec` / `packaging/emulator.spec`) bundled as
   `resources/bin/<name>/<name>` and resolved by `packagedBinary()` in
   `user_app/electron/main.ts`; `main.ts` falls back to the repo's `.venv`
   only in dev / unpackaged runs. CI build-checks the binaries (boot smoke on
   `user-app-build.yml`) and asserts they are present in the packaged `.app` /
   unpacked build. Remaining packaging caveats: macOS builds are currently
   unsigned (ad-hoc) and **not notarized**, so Gatekeeper may require a manual
   "Right-click → Open" on first launch; CI also builds **only the runner arch**
   (`macos-latest` = arm64), not a universal binary.
3. **Host setup on the target desktop.** Manage-tier execution uses the scoped
   `homepot-ctl` helper installed by the User App's one-time admin prompt
   (`osascript` on macOS, `pkexec` on Linux, UAC on Windows). Linux/macOS
   `brightness`/`volume` config needs the helper CLIs installed
   (`brightnessctl`/`amixer` on Linux, `brightness`/`osascript` on macOS).
4. **APNs push (Phase 2).** macOS delivery works by polling; near-instant wake-up
   needs an Apple Developer ID + push entitlement + certificate.

Until gates 1–3 are green, treat the emulator as the reliable baseline and the
real-agent path as the thing to validate each change against.

### Granting Manage (root) — scoped elevation

Granting Manage in the User App installs the scoped `homepot-ctl` helper and a
NOPASSWD sudoers rule limited to that helper (not blanket sudo). The helper
allows only `restart`, `shutdown`, and `exec` (the free-form `run_command` /
`run_script` path); the agent invokes it via `sudo -n /usr/local/homepot/homepot-ctl`:

- `run_command` / `run_script` → `sudo -n /usr/local/homepot/homepot-ctl run exec` (stdin script)
- `restart` / `shutdown` → `sudo -n /usr/local/homepot/homepot-ctl run restart|shutdown`
- `scan_filesystem` → pure `os.walk`, no sudo
- `update_config` brightness/volume → `brightnessctl`/`amixer` on Linux, `brightness`/`osascript` on macOS, no sudo

Without the scoped elevation layer, `run_command`/`run_script` and
`restart`/`shutdown` report `failed` — expected. The Monitor-tier and
`scan_filesystem`/`brightness` paths work without elevation.

## What to expect at each command

| Command | Tier | Real host result |
|---|---|---|
| Health Check (`health_check`) | Monitor | per-test pass/fail + CPU/memory/disk values |
| List Processes | Monitor | sorted process snapshot |
| List Network Connections | Monitor | connections filtered by state |
| Run Command / Run Script | Manage | sudo execution, stdout/stderr/exit code |
| Scan Filesystem | Manage | bounded `os.walk` entries with sizes |
| Apply Configuration | Manage | brightness/volume OS action; unknown keys reported per key as unsupported |
| Reboot System / Shut Down System | Manage | scoped `homepot-ctl run restart\|shutdown` (actually reboots/shuts down!) |

## Modes: Simulation vs Emulation vs Real

These are **separate modes** and must not be conflated:

| Mode | What runs | Backend simulator drives |
|---|---|---|
| **Simulation** (`set-simulation-mode.sh on`) | in-process seed agents | **only** seed data (`is_simulated` / `device_source='simulation'`) |
| **Emulation** (`set-simulation-mode.sh off` + User App emulator) | emulator processes (`pos_engine`) | **never** — emulators are `device_source='emulator'` (CONTROLLED) |
| **Real** (`set-simulation-mode.sh off` + real agent) | bundled `real_device_agent` | **never** — real devices are REAL |

The backend simulator filters to seed devices only (`agents._discover_and_start_agents`),
so emulators/real devices are never double-simulated. For emulator or real-device testing,
ensure simulation is **off** — otherwise the backend fakes heartbeats/telemetry for all
devices and the device stays "online" even after you stop the User App.

## Troubleshooting

- **Device output on the desktop** — the emulator/agent stdout+stderr is appended to
  per-device files **`logs/emulator-<device>.log`** / **`logs/agent-<device>.log`**
  (timestamps + source tag), matching the standalone launcher convention, so you can
  `tail -f logs/emulator-demo-mac-1.log` for live telemetry, commands, and wake-ups.
  Packaged Linux/macOS builds write these under `~/Homepot/logs/` and the Python
  agent's rotating log at `~/Homepot/logs/agent.log`. This is separate from
  `logs/userapp.log` (the app launcher log).

- **Agent exits immediately** — check the User App console / app log
  (`~/Homepot/app-events.json` for packaged Linux/macOS, Electron userData in
  dev) and run the spawn manually:
  ```bash
  HOMEPOT_AGENT_CONFIG=~/.homepot/agent/agent-config.json \
  PYTHONPATH=backend/src .venv/bin/python -m homepot.agent.real_device_agent
  ```
- **Command stays queued** — confirm the device is online (heartbeat), the
  permission tier is granted, and the agent's poll interval elapsed.
- **`Permission denied` on a Manage command** — the owner has not granted
  Manage in the User App, or the scoped `homepot-ctl` elevation layer is not
  installed on the device.
- **Wake-up not firing** — macOS is polling-only; wake-ups only apply to
  push-capable OSes (FCM/WNS).