# HOMEPOT User App — Frontend Developer Guide

**Author:** Radhakrishnan (GetFudo)
**Date:** 2026-05-14
**Branch:** feature/user-app-frontend-scaffold (PR #149)

---

## 1. Overview

The HOMEPOT User App is a lightweight "Digital Security Badge" installed on employee endpoint devices. It gives employees real-time visibility of their device security status and gives them local control over what the Admin Dashboard can access.

This guide covers the frontend only — the React UI layer. The background Python daemon is built by the Dealdio team separately.

---

## 2. Tech Stack

| Technology | Version | Purpose |
|---|---|---|
| React | 19 | UI framework |
| TypeScript | 5.9 | Type safety |
| Vite (SWC) | 8 | Build tool and dev server |
| Tailwind CSS | 3.4 | Styling |
| Radix UI | Latest | Accessible UI primitives (toggles, progress) |
| PostCSS | 8.5 | CSS processing |
| ESLint | 9 | Code linting |

**Native wrappers:**
- Electron — wraps the React app into a desktop app (Windows / macOS / Linux)
- Capacitor 9 — wraps the React app into an Android app (`user_app/android/`)

**Not used (intentionally):**
- No React Router — single card layout, view switching via state
- No Redux / heavy state management — React Context only
- No charting libraries — Radix UI Progress primitives only (keeps bundle small)

---

## 3. Project Structure

```
user_app/
  src/
    views/
      SetupWizard.tsx       ← Page 1 (first run only)
      HomeDashboard.tsx     ← Page 2 (default view)
      Permissions.tsx       ← Page 3
      DeviceInfo.tsx        ← Page 4
    components/
      StatusRing.tsx        ← SECURE / OFFLINE status ring
      GaugeBar.tsx          ← CPU / Memory / Disk progress bars
      TabBar.tsx            ← bottom navigation (Home | Perms | Settings)
      Toggle.tsx            ← permission toggle switch
    context/
      AppContext.tsx         ← global state (auth token, device info, view)
    hooks/
      useProvision.ts       ← calls POST /api/v1/devices/provision
      useTelemetry.ts       ← calls GET /last-telemetry (local IPC)
      useHeartbeat.ts       ← calls POST /api/v1/agent/heartbeat
    App.tsx                 ← view switcher (no router)
    main.tsx                ← app entry point
    index.css               ← Tailwind directives
  index.html
  package.json
  vite.config.ts
  tailwind.config.js
  tsconfig.app.json
```

---

## 4. How to Run Locally

### Prerequisites

| Requirement | Version |
|---|---|
| Node.js | 20.19+ (v20 LTS recommended) |
| npm | 10+ |
| nvm | Any (for Node version switching) |

> **Important:** Node v16 will not work. Vite 8 requires Node 20.19+.

### First time setup

```bash
# 1. Switch to the correct Node version
nvm use 20.19.6

# If nvm is not loaded in your shell, run this first:
export NVM_DIR="$HOME/.nvm" && . "$NVM_DIR/nvm.sh"

# 2. Navigate to the user app directory
cd user_app

# 3. Install dependencies
npm install
```

### Start the dev server

```bash
npm run dev
```

Open **http://localhost:5173/** in your browser.

Press `Ctrl+C` to stop.

### Other commands

```bash
npm run build      # Production build → outputs to dist/
npm run preview    # Serve the production build locally
npm run lint       # Run ESLint checks
```

### Make Node 20 your default (optional)

```bash
nvm alias default 20.19.6
```

This avoids running `nvm use` every time you open a terminal.

---

## 4.5 Emulator mode (development)

The setup wizard has a **simulated-device mode** ("Launch simulated device
(desktop app)") that spawns one of the POS emulators from the **Electron** app
instead of a real device — useful for end-to-end testing without physical
hardware, and to validate the User App ↔ Dashboard flow on a Mac.

- Requires the **Electron** app (`window.electronAPI`). The browser-only dev
  server cannot spawn an emulator process.
- Pick an OS in `EmulatorConfigStep` — **macOS POS** is included alongside
  Linux/Android/Windows/iOS.
- The **Backend URL** field lets you point the spawned emulator at a LAN
  backend (e.g. `http://192.168.1.176:8000` when the backend runs on a
  Windows/WSL host and the User App runs on the Mac). It defaults to the
  configured `VITE_API_BASE_URL`.
- If the emulator fails to start (e.g. missing `httpx` in the venv, or the
  script can't be found), the **error is shown in the wizard** — stderr from
  the emulator process is captured and included, and the credential poll
  aborts as soon as the process exits instead of waiting 30s.

Run it in development:

```bash
npm run electron:dev      # Electron with the Vite dev server
```

## 4.6 Packaging & running on macOS (real-device-style testing)

To test the User App like a **real device** on a Mac (its emulator provisioning
against a remote backend):

**1. Configure the backend URL.** The Mac must reach the backend over the LAN,
not `localhost`:

```bash
# user_app/.env.local
VITE_API_BASE_URL=http://192.168.1.176:8000/api/v1
```

**2. Ensure the emulator venv is ready on the Mac.** The Electron app spawns
the emulator via the project venv (`.venv/bin/python3`), so it must exist with
`httpx` installed:

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install httpx
```

**3. Build the packaged app:**

```bash
cd user_app
npm install
npm run electron:build      # electron-builder → .app / .dmg (platform of the Mac)
```

Or, for a faster dev loop without packaging:

```bash
npm run electron:dev
```

**4. Run it on the Mac** and go through setup:
- Choose **Launch simulated device (desktop app)** → **macOS POS**.
- Set the **Backend URL** to `http://192.168.1.176:8000`.
- Enter the site ID + bootstrap key, review, and complete — the User App
  spawns `emulators/macos_pos_emulator.py`, which provisions the device and
  streams DNA/heartbeat/telemetry to the backend.

**5. Verify on the Dashboard** (host machine): the `macOS POS` device appears
online with the **EMU** badge, live telemetry, and an active command/history —
the same as running the emulator directly via `./scripts/start-emulator.sh`.

> The backend should be in **emulation mode** for this
> (`./scripts/start-dashboard.sh emulation`, simulator OFF) so the emulator is
> the sole data source for the device.

## 4.7 Runbook — User App + emulator on macOS (end-to-end)

A concise, repeatable sequence for running the User App on a Mac and having it
provision an emulator into the backend, with live telemetry on both sides.

### 1. Dashboard (technician) — prepare the site

1. Add a **Site** via the Dashboard (Sites → **Add Site**).
2. Copy the **Site ID**.
3. Generate a **Bootstrap Key** for that site.
4. Hand the **Site ID** and **Bootstrap Key** to the user.

### 2. Mac — configure and launch the User App

```bash
# Step 1 — stop any running instance
./scripts/stop-userapp.sh

# Step 2 — create the local env file (once)
cp .env.example .env.local

# Step 3 — point the app at the backend over the LAN (edit .env.local)
# VITE_API_BASE_URL=http://192.168.1.176:8000/api/v1

# Step 4 — launch fresh with the site details pre-filled
./scripts/start-userapp.sh --reset \
  --site-id <site-id> \
  --bootstrap-key '<bootstrap-key>' \
  --device-name demo-mac-1 \
  --device-type pos_terminal \
  --os-details mac
```

Then, in the wizard: **Launch simulated device (desktop app) → macOS POS**, confirm the
**Backend URL** (`http://192.168.1.176:8000`), and complete — the User App
spawns `emulators/macos_pos_emulator.py`, which provisions the device and
streams heartbeats/telemetry/logs to the backend.

> For development, the well-known dev bootstrap key `homepot-dev-emulator-key`
> is accepted for emulated devices (outside production). A generated key works
> the same way.

### Where the User App's telemetry comes from

The telemetry shown in the User App comes from the **backend (Dashboard)
database, in real time** — not from any local device database:

1. **Emulator** (the Python process on the Mac) pushes heartbeats, telemetry,
   and logs to the backend over the LAN (`POST /agent/heartbeat`,
   `/agent/telemetry`, `/agent/logs`), which stores them in PostgreSQL
   (`device_metrics`, `error_logs`, etc.).
2. **User App** (Electron renderer) pulls that data from the backend via the
   API:
   - `fetchDeviceMetrics` → `GET /agent/{deviceId}/metrics`
   - `fetchDeviceStatus` → `GET /agent/{deviceId}/status`
   - `fetchDevice` → `GET /devices/device/{deviceId}`
   - it polls every **15s** (`setInterval(fetchMetrics, 15000)` in
     `HomeDashboard`).

So the User App is a **client that mirrors the Dashboard** — it doesn't keep a
telemetry store of its own. The only local persistence on the Mac is the device
credentials (`~/.homepot/credentials`) and the emulator's config/credentials
(`~/.homepot/emulators/`), not telemetry.

## 4.8 Real-device transition — what the packaged app achieves

Packaging the User App moves it from a simulation-only shell toward managing a
**real device on site**. For a technician the practical outcome is:

- **No runtime prerequisites on the device.** The packaged app bundles the
  on-device agent (`homepot-agent`) and the emulator (`homepot-emulator`) as
  standalone PyInstaller binaries under `Contents/Resources/bin/`
  (`resources/bin` on Windows/Linux). The Electron shell spawns those frozen
  binaries directly — no Python install, virtualenv, or checked-out repo is
  needed on the target machine.
- **Same agent everywhere.** `homepot-agent` runs the exact
  `homepot.agent.real_device_agent` code used elsewhere, so a device behaves
  identically whether driven by the repo's Python or the packaged binary.
- **Bundled emulator for pilot sites.** `homepot-emulator` lets a device still
  provision in "Launch simulated device (desktop app)" mode from the packaged app, without the
  `emulators/` source tree on disk.
- **Auto-update via GitHub releases.** The CI `package` job builds mac+win+linux
  and the `publish` job uploads them to a GitHub release
  (`electron-updater` reads `latest-mac.yml` / `latest.yml`). `publish=true`
  promotes the release automatically; `publish=false` leaves a draft until a
  technician promotes it, so updates can roll out deliberately.
  See [`packaging/README.md`](https://github.com/brunel-opensim/homepot-client/blob/main/packaging/README.md)
  for the full build/flows.

Build order matters: the frontend `vite build` (inside `npm run electron:build`)
empties `user_app/dist`, so the PyInstaller binaries are built into
`user_app/pyinstaller-dist` (outside `dist/`) before packaging copies them into
the bundle. The PyInstaller specs + emulator entry live in the top-level
`packaging/` directory (sibling of `scripts/` and `deploy/`) so the User App
build stays independent of the Dashboard and its dependencies. See
`packaging/README.md`, `user_app/README.md` → *Building for distribution* and
`.github/workflows/user-app-build.yml`.

---

## 5. Page Working Flow

### Page 1 — Setup / Provisioning Wizard (First Run Only)

**When it shows:** Only on the very first launch, before the device is registered.

**What it does:**
1. User enters their **Site ID** (required) and an optional **Device Name**
2. User clicks **Login with SSO** to authenticate
3. On success, the app calls `POST /api/v1/devices/provision` with the site ID and user identity
4. Backend returns a device token
5. Token is saved securely on the device (localStorage in web / electron-store in Electron)
6. App transitions permanently to Page 2 (Home Dashboard)

**API called:** `POST /api/v1/devices/provision`

```json
{
  "site_id": "site-1234",
  "user_identity": "kasi@company.com",
  "device_name": "Kasi-Laptop"
}
```

---

### Page 2 — Home / Status Dashboard (Default View)

**When it shows:** Every time after provisioning is complete. This is the default landing page.

**What it does:**
- Displays a large **SECURE / ONLINE** (green) or **OFFLINE** (red) status ring
- Shows **Last sync** timestamp
- Shows 3 gauge bars: **CPU**, **Memory**, **Disk** usage percentages
- Shows **Heartbeat** timestamp — last time the agent checked in

**APIs called:**
- `GET /last-telemetry` — local IPC endpoint (Dealdio Python agent on localhost)
  - Returns CPU, Memory, Disk values
- `POST /api/v1/agent/heartbeat` — sent every N seconds to keep the device marked ONLINE
- `GET /api/v1/agent/{device_id}/status` — to determine ONLINE or OFFLINE badge

> **Note:** Until Dealdio's local IPC server is running, the gauge bars will show placeholder/mock data from `mock_telemetry.json`.

---

### Page 3 — Permissions & Access Control

**When it shows:** User taps the "Perms" tab from any page.

**What it does:**
- Shows 4 toggles the employee can turn ON or OFF:
  - Root / Full Access
  - Process Monitoring
  - File System Access
  - Network Monitoring
- Changes apply immediately when a toggle is switched
- Warning label shown to confirm this

**State persistence:** Toggle state is saved and synced to the backend (confirm with client — may also use localStorage as fallback).

---

### Page 4 — Device Info & Settings

**When it shows:** User taps the "Settings" tab from any page.

**What it does:**
- Displays the **Device DNA** table:
  - Hostname
  - Hardware (CPU cores, RAM, processor, arch)
  - MAC Address
  - Local IP
  - OS Details
  - Agent Version
- **Check for Updates** button — checks if a newer agent version is available
- **Disconnect & Unpair** button (red / danger):
  - Wipes the saved auth token from local storage
  - Resets the app back to Page 1 (Setup Wizard)
  - Used when an employee leaves the company or changes device

**API called:** `POST /api/v1/agent/device-dna` (to refresh device DNA info)

---

## 6. Navigation Flow

```
[First Launch]
      │
      ▼
┌─────────────┐     Provisioning complete
│  Page 1     │ ──────────────────────────►  ┌─────────────┐
│  Setup /    │                              │  Page 2     │
│  Wizard     │                              │  Home /     │◄── Default
└─────────────┘                              │  Dashboard  │
                                             └──────┬──────┘
                                                    │  Tab bar
                                        ┌───────────┼───────────┐
                                        ▼                       ▼
                                 ┌────────────┐         ┌────────────┐
                                 │  Page 3    │         │  Page 4    │
                                 │ Permissions│         │Device Info │
                                 └────────────┘         └────────────┘

[Disconnect & Unpair on Page 4] ──────────────────────► Back to Page 1
```

---

## 7. Backend API Reference

All backend endpoints are from PR #151 (`feature/user-app-preparations`).

| Endpoint | Method | Used By | Purpose |
|---|---|---|---|
| `/api/v1/devices/provision` | POST | Page 1 | Register device, get token |
| `/api/v1/agent/heartbeat` | POST | Page 2 | Keep device marked ONLINE |
| `/api/v1/agent/telemetry` | POST | Background | Send CPU/MEM/DISK metrics |
| `/api/v1/agent/{device_id}/status` | GET | Page 2 | Check ONLINE / OFFLINE |
| `/api/v1/agent/device-dna` | POST | Page 4 | Register/update device info |
| `localhost:{PORT}/last-telemetry` | GET | Page 2 | Local IPC — live telemetry |
| `localhost:{PORT}/status` | GET | Page 2 | Local IPC — agent status |
| `localhost:{PORT}/health` | GET | App init | Local IPC — health check |

> **Local IPC port:** Provided by Dealdio. Confirm port number before wiring.

---

## 8. Known Issues & Constraints

| Issue | Status |
|---|---|
| Node v16 not supported — use Node 20.19+ via nvm | Known, documented |
| Gauge bars show mock data until Dealdio IPC is running | Expected, Phase 3 |
| Permission toggle persistence not yet decided (localStorage vs backend) | Pending client confirmation |
| Android embedded agent runtime, foreground service, FCM wake-up, and Keystore storage are implemented; physical-device heartbeat/telemetry evidence is still pending | Real-device validation follow-up |
| Test setup exists under `user_app/src/test/` | Done |

---

## 9. Phase Roadmap

| Phase | Scope | Status |
|---|---|---|
| Phase 1 | React UI — 4 pages, backend API integration | In progress |
| Phase 2 | Electron (desktop) + Capacitor (Android) wrapping | Desktop done; Android debug APK build and emulator smoke tests done |
| Phase 3 | Wire to Dealdio Python IPC daemon (live telemetry) | Upcoming |
