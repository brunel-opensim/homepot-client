# User App Trust Model & OS Elevation (Real Devices)

This document records the intended trust model for **real devices**, the
separation between consent and operating-system privilege, and what is
implemented today versus what is still missing. It complements
`agent-permissions-trust-model.md` (the consent model) and
`userapp-os-interaction-testing.md` (the OS interaction runbook).

## The model in one statement

Installing the User App is a one-time **owner approval**. It does **not** grant
the HOMEPOT platform any privileges. The Monitor/Manage trust model is a
separate, revocable layer that comes **after** installation: the device owner
decides, continuously, whether technicians may monitor or manage the device —
down to whether a command may run with root.

Root by inheritance is explicitly rejected: the app/agent must **not** run as
root or be granted blanket elevation at install time. Elevation must be
scoped to specific operations and tied to the consent lifecycle.

## Two separate layers

| Layer | What it is | Where it lives | Revocable? |
|---|---|---|---|
| **Consent (logical)** | `device_permissions` flags (`root_access` on desktop, `manage_access` on Android, monitor keys) that decide whether the platform may *attempt* an operation | Backend database | Yes — owner toggles it in the User App; operator `admin-override` is revoke-only |
| **Elevation (physical)** | The OS-level capability that actually lets a command run elevated (`sudo -n`, a privileged helper, an entitlement) | The device operating system | **Retained** — installed once by the User App under owner approval; revoking consent withdraws backend authority while the local layer stays ready for re-grant |

These two layers are deliberately decoupled **in the backend**, and the User App
installs the physical layer once when the owner first grants Manage:

```
Desktop Manage toggle ──▶ device_permissions.root_access = true     (consent; OS unaware)
                      └─> first grant installs scoped elevation under  (physical, remembered
                          a one-time admin prompt; later grants reuse   locally by the User App)
                          the installed helper and sudoers drop-in
actual root ──▶  sudo -n /usr/local/homepot/homepot-ctl run <op>      (scoped, at execution time)

Android Manage toggle ──▶ device_permissions.manage_access = true     (consent only; no elevation)
```

Granting consent therefore authorises the **attempt**; the backend permission
gate rejects Manage commands when the grant is absent, and the OS decides the
actual privilege based on its own installed configuration. Revoking Manage
updates backend consent only: the installed helper, sudoers drop-in and
boot-time agent service stay in place so the device remains enrolled and
connected, and a later grant reuses the remembered approval without another
admin prompt. Android has no root capability, so its Manage toggle grants only
the non-root `manage_access` consent (app update/rollback, supported
configuration, screen-lock/app policy, app launch/suspend, agent restart, and
device-owner reboot) and never calls OS elevation. Device-owner and device-admin
roles are still required for the operations Android gates on them, and
unsupported root-only commands remain denied.

## Permission toggles (owner-facing groups)

The User App exposes two toggles that map onto the capability keys:

- **Monitor** — a group: `command_execution`, `process_monitoring`,
  `filesystem_access`, `network_monitoring`. Bounded diagnostics and monitoring
  plus limited non-shell actions; no OS elevation and no free-form shell.
- **Manage** — `root_access` on desktop/server OSes (scoped elevation, elevated
  or host-modifying operations, and Direct Connect shell) or `manage_access` on
  Android (non-root DevicePolicyManager/AudioManager/Settings/PackageManager
  controls plus the app-sandbox Direct Connect shell). The Manage toggle stays
  disabled where the OS supports neither key.

Only the **device owner** can grant or revoke these. The Dashboard can only
**request** a grant; operators may revoke (never grant) via `admin-override`.

## What exists today

### Consent plane (implemented, verified)

- Device owner grants/revokes Monitor and Manage in the User App
  (`PATCH /devices/device/{id}/permissions`, device-credential auth). On
  Android the Manage toggle PATCHes `manage_access` directly with no OS
  elevation step; on desktop it PATCHes `root_access` and drives the scoped
  elevation lifecycle below.
- Toggling off is picked up on the agent's next permission poll (~15–30 s).
- Backend rejects commands whose required permission is not granted **before**
  queueing (`required_permissions_for_command` → 403 listing
  `missing_permissions`), and the agent re-checks **before** executing.
- Operators may revoke but never grant (`admin-override` is revoke-only).
- Permissions and command history are audited.

### Elevation plane (implemented, verified on a real Mac)

- The first time the owner grants **Manage**, the User App runs a one-time OS
  admin prompt and provisions scoped elevation:
  - `/usr/local/homepot/homepot-ctl` (0755, root:wheel) — a small helper the
    agent invokes via `sudo -n` for allowlisted operations;
  - `/etc/sudoers.d/homepot` (0440, root:wheel) — a NOPASSWD drop-in scoped
    **only** to `homepot-ctl`, never `ALL`.
- The User App remembers that approval locally under its data directory
  (`~/Homepot/elevation_installed.marker`; the existing installed marker on
  Windows). Later Manage grants verify the installed layer and reuse it without
  another admin prompt; if the layer is missing or broken, the installer runs
  again.
- The drop-in is verified narrow: `sudo -n cat /etc/sudoers.d/homepot` still
  prompts for a password, while `sudo -n homepot-ctl status` runs passwordless.
- `homepot-ctl status` reports `{"installed","provisioned","allowlist"}`; the
  elevation state is surfaced in agent logs.
- When the owner revokes **Manage**, the User App commits only the backend
  `root_access: false` change. The elevation helper, sudoers drop-in, allowlist,
  and boot-time agent service remain installed so the device stays enrolled and
  connected without a disconnect/reconnect or agent restart. The backend
  permission gate refuses Manage commands until the owner grants access again.

### Command plane (three enforcement layers)

1. **Dashboard request gate** — a push whose group is not granted renders as a
   "Request Access" button, not a Send.
2. **Backend queue-time permission gate** — required permission missing ⇒ 403
   before the command is ever queued.
3. **Agent resolution layer** — commands that do pass resolve against the host
   OS through the scoped helper only: free-form `run_command`/`run_script` run
   via `homepot-ctl run exec` (script piped on stdin, executed as root), power
   ops via `homepot-ctl run restart|shutdown`. Every command is audited and
   re-checked against the permission set fetched at execution time. The layer
   fails closed when the helper or its sudoers rule is absent.

### Operational exit strategy (cancel)

- A stuck/abandoned command (`pending`/`sent`) can be **cancelled** by an
  operator: `POST /api/v1/devices/{device_id}/commands/{command_id}/cancel`.
- Cancelling moves the command to a terminal `cancelled` state (with operator
  identity and timestamp), stored via the same status-update path as any other
  terminal state. Idempotent on terminal states.
- The Dashboard exposes a Cancel button (and styled confirmation dialog) on
  in-flight commands.

### Data plane (unconditional by design)

- Once installed/provisioned, the User App's agent pushes telemetry, logs,
  audit events and alerts on its own cadence (device credentials only).
- The Dashboard reads that data with site access. No consent is consulted in
  the data-plane path — data flows into the Dashboard simply because the User
  App is installed.
- Consent governs the **command plane** only: on-demand diagnostics
  (Monitor) and elevated/host-modifying operations (Manage).

## Verified end-to-end (real device, macOS "This Laptop")

Recorded evidence from a live run against `DEVICE-P9CQ-TTBX-NFPJ`:

1. **Monitor grant** → capabilities derived correctly once the backend's
   `os_family` recognised `os_details: "mac"`; command/permissions endpoints
   returned the granted set (`root_access: false`, monitor keys `true`).
2. **Manage grant** → one-time admin prompt; drop-in and helper installed with
   the exact scoped permissions above; `sudo -n homepot-ctl status` →
   `{"installed":"yes","provisioned":"yes","allowlist":"yes"}`.
3. **Scoped root execution** → a free-form `run_script` (`id`) ran as root via
   `homepot-ctl run exec` and the terminal result (status + stdout + exit code)
   landed in the Dashboard as `completed` (status reported via PUT — an earlier
   POST → 405 transport bug was fixed).
4. **Cancel** → the stuck `sent` command was cancelled end-to-end via the
   Dashboard dialog; history shows `cancelled` with operator + timestamp.
5. **Manage revoke** → backend `root_access: false` committed; the installed
   `/etc/sudoers.d/homepot` drop-in, helper, and boot-time service remain so
   the device stays connected. Manage commands are refused by the backend
   permission gate; a later Manage grant reuses the remembered approval
   without another admin prompt.
6. **Monitor revoke** → Dashboard flips to "Request Access"; backend rejects
   `list_processes` at queue time (`missing_permissions: ["process_monitoring"]`).
7. **Monitor re-grant** → `list_processes` queued, acked, executed and returned
   the live process table (863 processes on the test Mac) via `PUT /status 200`.

## What is missing (gaps)

| # | Gap | Today's behaviour | Required to close it |
|---|---|---|---|
| 1 | ~~OS elevation not provisioned by the app~~ | **Closed** — User App provisions scoped `homepot-ctl` + `/etc/sudoers.d/homepot` NOPASSWD drop-in on Manage grant (one-time owner admin prompt) | — |
| 2 | ~~Revoking Manage does not remove OS capability~~ | **Closed** — revoking Manage removes backend authority (the permission gate refuses Manage commands); the local elevation layer and boot-time service are retained so the device stays connected and a later grant reuses the remembered approval without another OS prompt | — |
| 3 | No long-lived privileged helper daemon | Privileged commands run through the scoped `homepot-ctl` binary via `sudo -n` (free-form `exec`, power ops) | Optionally introduce a small LaunchDaemon / `SMJobBless` helper exposed over IPC, keeping the agent itself unprivileged (preferred, audit-friendly) |
| 4 | Mobile platforms cannot honour `root_access` | Desktop/server elevation stays desktop-only. Android exposes the non-root Manage-tier `manage_access` key for app update/rollback and supported device-policy controls; iOS exposes no Manage capability | Keep elevation desktop/server-only; expose the Manage tier only through an OS-supported key (`root_access` or Android `manage_access`) |

## Recommended elevation design

- **Never install the app/agent as root.** The agent runs as the logged-in
  user (or a dedicated `homepot` system user).
- Prefer a **privileged helper** (a `launchd` LaunchDaemon or systemd-style
  helper binary that runs as root and exposes a tiny, authenticated command
  interface) over broad sudo. The current NOPASSWD drop-in already scopes sudo
  to the single helper, never `ALL`:
  ```
  <user> ALL=(ALL) NOPASSWD: /usr/local/homepot/homepot-ctl
  ```
- **Provision elevation on the first Manage grant**, under a fresh
  owner-elevation prompt, remember that approval locally, and **withdraw
  backend authority when Manage is revoked** while retaining the installed
  layer for connection continuity and prompt-free re-grant.
- Keep the two tiers intact: Monitor = bounded diagnostics/monitoring and
  limited actions (no elevation, no free-form shell), Manage = scoped elevation
  plus Direct Connect shell.
- **Consent is one-time, not per-command.** The owner's single `root_access`
  grant authorises operators using the Manage tier to run power ops and
  free-form shell commands until revoked. Fleet-scale management therefore
  needs no per-device approval on every command; safety comes from the backend
  permission/RBAC gate plus full command audit, and from the owner's
  instant, autonomous revoke — not from a second human prompt on each box.

## Why this is MDM-aligned

This is the standard least-privilege pattern used by MDM/fleet vendors:

- Owner approves **installation** (on Apple platforms this is the MDM
  User-Consent / profile approval).
- Privileged operations go through a **narrow, controlled elevation channel**
  (helper or scoped sudoers), not blanket root by inheritance.
- The agent runs unprivileged; a well-scoped helper holds the least privilege
  needed.
- Grants are **revocable** — taking the grant away stops the capability
  immediately at the backend permission gate, without requiring the device to
  tear down its elevation layer or drop its connection.