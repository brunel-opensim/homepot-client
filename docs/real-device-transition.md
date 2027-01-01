# Transitioning to Real Device Monitoring

## Overview

HOMEPOT Client began as a simulation-first platform to validate the dashboard and analytics capabilities without requiring physical hardware. As the system matures, we are transitioning from pure simulation to real-time monitoring of physical devices (POS terminals, servers, IoT devices).

This document outlines the architecture of this transition, the tools involved, and the roadmap for full production readiness.

## The "Simulation-First" Architecture

Initially, HOMEPOT relied entirely on mock data to drive the user interface.

### 1. Agent Simulator (`backend/src/homepot/agents.py`)
*   **Role:** Maintains the state of fake devices in memory.
*   **Behavior:** Randomly generates uptime, simulates configuration downloads, and mimics device failures.
*   **Limitation:** Data is ephemeral and randomized; it does not reflect reality.

### 2. Traffic Generator (`backend/utils/generate_traffic.py`)
*   **Role:** A development utility to populate the database with "User Activity" and "Application Errors."
*   **Usage:** Essential for demos and verifying the analytics pipeline.
*   **Status:** Will remain useful for load testing and development but is not part of the production ingestion pipeline.

## The "Hybrid" Architecture (Current State)

We have introduced the capability to monitor real devices alongside simulated ones. This allows developers to use their own machines (e.g., WSL2 instances) as live assets in the HOMEPOT system.

### 1. Real Device Agent (`backend/utils/real_device_agent.py`)
*   **Role:** A lightweight Python script that runs on a physical device or server.
*   **Function:**
    *   **Registration:** Automatically registers the device with the backend (e.g., `wsl-device-workstation`).
    *   **Telemetry:** Uses `psutil` to collect real CPU, Memory, Disk, and Network metrics.
    *   **Ingestion:** Pushes data to `POST /api/v1/analytics/device-metrics`.
*   **Usage:**
    ```bash
    source .venv/bin/activate
    python backend/utils/real_device_agent.py
    ```

### 2. Backend Support
*   **Endpoint:** `POST /api/v1/analytics/device-metrics` accepts telemetry from both simulated and real agents.
*   **Data Model:** The `DeviceMetrics` table stores performance data regardless of its source.

## Roadmap to Production

### Phase 1: Hybrid (Completed)
*   Create `real_device_agent.py` for Linux/WSL.
*   Enable backend to accept external metrics.
*   Visualize real data on the dashboard alongside simulated data.

### Phase 2: Device Authentication (Completed)
*   **API Key Generation:** When a device is registered via `POST /api/v1/devices/sites/{site_id}/devices`, the backend generates a secure, unique API Key.
*   **Secure Storage:** The API Key is returned *once* upon creation. The backend stores only a hash of the key.
*   **Authentication Headers:** Real devices must authenticate requests using:
    *   `X-Device-ID`: The device's unique identifier.
    *   `X-API-Key`: The secret key provided at registration.

### Phase 3: Remote Command Execution (In Progress)
*   **Command Queuing:** Admins or automated systems can queue commands (e.g., `REBOOT`, `UPDATE_CONFIG`) for specific devices via `POST /api/v1/devices/{device_id}/commands`.
*   **Command Retrieval:** Devices periodically poll `GET /api/v1/devices/pending` to fetch queued commands.
*   **Status Updates:** Devices report command execution results (Success/Failure) back to the server (Coming Soon).

## Implementation Details

### Device Registration
To register a new real device:
1.  **Endpoint:** `POST /api/v1/devices/sites/{site_id}/devices`
2.  **Payload:**
    ```json
    {
      "device_id": "pos-terminal-001",
      "name": "Main Checkout POS",
      "device_type": "pos_terminal",
      "ip_address": "192.168.1.100"
    }
    ```
3.  **Response:** Returns the `api_key`. **Save this immediately.**

### Polling for Commands
The device agent should run a loop (e.g., every 60 seconds):
1.  **Endpoint:** `GET /api/v1/devices/pending`
2.  **Headers:**
    *   `X-Device-ID`: `pos-terminal-001`
    *   `X-API-Key`: `your_secret_api_key`
3.  **Action:** If a command is received, execute it and report status.

### Device Recovery After a Host Restart (Start at Login)

A disconnected device is only as reliable as its ability to come back. Whether a
host is rebooted manually, loses power, or is restarted by a command issued from
the Dashboard (e.g. `restart`), the device should re-register without an operator
opening the app. On desktop, packaged builds pair a boot-time agent service (when
Manage is granted) with an OS launch-at-login entry for the tray UI. On Android,
a provisioned and enabled agent starts from the boot receiver.

Packaged desktop builds of the User App register an OS launch-at-login entry
(`user_app/electron/main.ts`):

*   **macOS LaunchAgent and LaunchDaemon.** Packaged macOS builds write a
    per-user LaunchAgent at `~/Library/LaunchAgents/com.homepot.agent.plist`
    with `RunAtLoad=true` and `KeepAlive` (`SuccessfulExit=false`) so launchd
    starts the app hidden at login (`--hidden`) and relaunches it after
    abnormal exits/crashes while still allowing a normal Quit. The app owns the
    hidden behavior (`show: false`) so a login launch stays in the tray until
    the operator opens it. The LaunchAgent is refreshed on startup if the
    executable path changes. Existing installs that registered the old
    Electron login item are migrated to the LaunchAgent on startup and the
    legacy login item is removed; toggling Start at login clears any stale
    legacy entry too. When the owner grants Manage device, packaged
    builds also install a root LaunchDaemon
    (`/Library/LaunchDaemons/com.homepot.agent.service.plist`) through the
    elevation helper. It runs the bundled agent with `--service-supervisor`
    before login, relaunches on crash/hang, and lets the app attach in service
    mode over IPC when it starts. Removing Manage or unpairing removes the
    LaunchDaemon first.
*   **Linux XDG autostart and systemd.** Packaged Linux builds write
    `~/.config/autostart/homepot-agent.desktop` (honoring `XDG_CONFIG_HOME`)
    with `Exec="<AppImage or installed executable>" --hidden`. AppImage runs
    use `process.env.APPIMAGE` so the entry points at the persistent image;
    the entry is refreshed on startup after an AppImage self-update changes
    the filename. The `--hidden` flag keeps the window in the tray on login.
    If a desktop environment disables the entry (`Hidden=true` or
    `X-GNOME-Autostart-enabled=false`), the startup default leaves that
    opt-out in place instead of overwriting it, while still refreshing the
    `Exec` target so re-enabling it after an AppImage update uses the current
    image path.
    When Manage is granted, packaged builds also install the root systemd unit
    `/etc/systemd/system/com.homepot.agent.service` via the elevation helper:
    it copies the frozen agent to `/usr/local/homepot/agent-bin` and runs it
    with `--service-supervisor` at boot before login, with the app attaching
    in service mode over IPC after login. Revoking Manage updates backend
    consent only and keeps the unit and copied agent installed so the device
    stays connected; unpair or explicit teardown removes them.
*   **Enabled by default.** Packaged installs enable the entry during
    `app.whenReady` when no explicit preference exists, so new installs and
    upgrades resume after every reboot without operator action. Toggling Start
    at login off in Settings persists an explicit opt-out; the startup default
    then leaves it disabled. Windows startup entries pass `--hidden` so the app
    starts in the tray like macOS and Linux.
*   **Android boot start.** On Android, `BootReceiver` starts the foreground
    `:agent` service on `BOOT_COMPLETED` and `MY_PACKAGE_REPLACED` when the
    device is provisioned and the stored agent-enabled flag is true.
    SetupWizard sets that flag by starting the agent after provisioning;
    stopping the agent or unpairing clears it. Android does not render the
    desktop Launch Settings toggle because `window.electronAPI` is absent.
    The receiver is not direct-boot aware (it runs after the first unlock), and
    OEM battery restrictions can still block a background start; failures are
    logged in the app event log.
*   **Source/dev checkouts are exempt.** Launch-at-login is only registered
    when `app.isPackaged` is true, so a development run never binds the raw
    `electron` binary as a startup entry.
*   **Operator control.** Device Info → **Launch Settings → Start at login**
    (desktop only) shows a toggle backed by the real OS state (macOS
    LaunchAgent, Windows login item, or the Linux autostart entry), not a
    locally cached flag. The subtitle describes the app's sign-in launch
    state; the boot-time agent service may still keep the device online after
    a reboot when app launch is disabled. Turning the toggle off removes the
    sign-in entry and returns the tray UI to manual launch after sign-in.
    Disabling from a launchd-managed macOS session removes the plist without
    booting out the currently running app.

**Recovery sequence after a reboot:**

1. On macOS or Linux with Manage granted, launchd/systemd starts the root
   agent service (`com.homepot.agent.service`) before login so the agent
   reconnects without a GUI session. After login launchd loads the LaunchAgent,
   or Linux starts the XDG autostart entry with `--hidden` → the User App
   starts hidden in the tray. If the app exits abnormally on macOS, launchd
   relaunches it with `ThrottleInterval=10`. The app attaches to the running
   root service agent over IPC instead of spawning a second agent.
2. `startDeviceAgentIfProvisioned` (`main.ts`) finds the stored device credentials
   under the user home directory (`~/.homepot/credentials`) and starts the agent.
3. The agent re-registers / authenticates with the stored API key and resumes its
   heartbeat loop.
4. Within one heartbeat interval (≤30 s) the Dashboard flips the device back to
   `ONLINE`.

**What the Dashboard shows meanwhile:** connectivity is computed from
`last_heartbeat_at` vs. a 300-second threshold, so after a reboot the device only
reports `OFFLINE` after about 5 minutes of silence — and returns `ONLINE` within
one heartbeat of the app relaunching. Any in-flight command whose result PUT lost
the race against the shutdown is auto-expired by the backend after 5 minutes
(`expire_stale_commands`).
*   **Secure Registration:** Devices now register once and receive a unique, high-entropy API Key.
*   **Token Storage:** The agent securely stores the key locally (e.g., `.device_api_key`).
*   **Authenticated Requests:** All telemetry and heartbeat requests must include `X-API-Key` and `X-Device-ID` headers.
*   **Backend Verification:** The backend verifies the hash of the API key against the database before accepting metrics.

### Phase 3: Smart Management (Next Steps)
*   **Command Queue:** Implement MQTT or Redis-based command queue so the backend can send commands (e.g., "Restart") to real devices.
*   **Smart Switching:** The system automatically detects if a device is "Real" or "Simulated" and adjusts the UI accordingly.
*   **OTA Updates:** Implement real file transfer for configuration updates to physical devices.

## Security Architecture

With the completion of Phase 2, the communication between the Real Device Agent and the Backend is secured via a custom API Key mechanism.

1.  **Registration:**
    *   Agent sends `POST /devices/sites/{site_id}/devices` with device details.
    *   Backend generates a 32-byte secure token, hashes it (bcrypt), stores the hash, and returns the **plaintext key** to the agent.
    *   **Crucial:** The plaintext key is shown *only once*.

2.  **Storage:**
    *   The agent saves the key to a local file (default: `.device_api_key`).
    *   On subsequent restarts, the agent reads this file instead of re-registering.

3.  **Authentication:**
    *   Every request to protected endpoints (e.g., `/analytics/device-metrics`) requires:
        *   `X-Device-ID`: The public identifier of the device.
        *   `X-API-Key`: The secret token.
    *   The backend looks up the device by ID and verifies the provided key against the stored hash.

## Summary

| Feature | Simulation Mode | Real Device Mode |
| :--- | :--- | :--- |
| **Source** | `agents.py` (Random) | `real_device_agent.py` (psutil) |
| **Identity** | Seeded in DB | Auto-registered via API |
| **Connectivity** | In-Memory | HTTP / REST |
| **Use Case** | Demos, UI Dev | Production Monitoring |


