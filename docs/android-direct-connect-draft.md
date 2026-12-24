# Android Direct Connect (Remote Shell) — Draft

**Status:** Draft for review, revised after the security, UI, and history
decisions on 2026-12-24. Implementation changes will follow after agreement.

**Related docs:** `docs/agent-permissions-trust-model.md`,
`docs/android-manage-capabilities.md`, `docs/android-embedded-agent.md`,
`docs/pos-management.md`, `docs/windows-device-management.md`,
`docs/macos-device-management.md`, `docs/security-review.md`.

## 1. Summary

On Android, **Direct Connect** is a command-pipeline terminal backed by the
HOMEPOT app-sandbox shell. It is not an interactive SSH session and it does not
provide root or elevated privileges.

Proposed description:

> On Android, Direct Connect opens the HOMEPOT app-sandbox shell through
> `run_command_unprivileged`. Each entry runs in a fresh `/system/bin/sh`
> process as the HOMEPOT Agent app UID, without root, elevation, or
> system-service privileges. Direct Connect requires the owner's Manage grant
> (`manage_access` on Android; `root_access` on desktop/server). Monitor access
> alone keeps Direct Connect disabled. Manage access is a persistent owner
> grant and encompasses shell access; no extra shell button is added.

## 2. Permission model

The review identified an important mismatch: Monitor device is described as
read-only, but an unrestricted shell can modify app-private files and local
state. The agreed model fixes this by moving unrestricted shell access under
the existing Manage grant instead of adding another permission key or button.

### 2.1 Owner grants

| Access | Android permission state | Direct Connect |
|---|---|---|
| No grants | All false | Disabled |
| Monitor only | Monitor keys true; `manage_access` false | Disabled; Monitor applies only to diagnostics and monitoring |
| Manage granted | `manage_access` true (owner UI requires Monitor on) | Enabled as app-sandbox shell via `/system/bin/sh` |
| Manage revoked | `manage_access` false | Disabled immediately for subsequent entries; owner can reinstate Manage at any time |

Native desktop/server equivalents use `root_access` as the Manage key.

Key constraints:

- `root_access` is never exposed on Android, so the elevated Direct Connect path
  (`run_command` / `run_script`) remains unavailable there.
- `manage_access` already authorises Android Manage-tier commands such as app
  policy, screen lock, and agent restart. Under this model it also covers the
  app-sandbox shell on Android.
- On desktop, `run_command_unprivileged` moves out of the Monitor tier and is
  gated on the Manage key (`root_access`), matching the existing elevated
  `run_command` / `run_script` Manage boundary.
- `run_command` and `run_script` remain unsupported on Android and are rejected
  by both the queue endpoint and the device agent OS gate.
- There is no new permission key and no new User App button. Manage is the
  explicit owner consent boundary for shell access.

### 2.2 Persistence and backward compatibility

- The owner grants Manage once; the grant is stored in `device_permissions`
  and survives app updates, agent restarts, device reboots, and network
  interruptions.
- The agent remembers the last confirmed grant across its runtime and keeps the
  desktop OS elevation helper in step; Android's `manage_access` is stored in
  backend device permissions and persists with the device record.
- Toggling Manage off revokes shell access; toggling it back on reinstates it
  without re-provisioning the device.
- No migration or re-consent is needed for devices that already have Manage
  granted. Devices with Monitor-only access lose Direct Connect after this
  security change until the owner grants Manage.

## 3. Security impact assessment

### 3.1 Android app-sandbox shell is not read-only

The reviewer's concern is valid. An unrestricted shell launched by the app
keeps the HOMEPOT Agent app UID and can access files and interfaces the app can
access, including:

- App-private files such as `app_policy.json`, `screen_lock_policy.json`,
  `battery_alert_policy.json`, `wifi_policy.json` where present, logs, command
  journal, retry queue, and runtime state.
- The app's SharedPreferences/Capacitor storage files. Credential values are
  encrypted with an Android Keystore AES-GCM key, but the shell can still
  delete, corrupt, or tamper with non-credential values, trigger re-provisioning
  or local state loss, and modify the stable plaintext `agent_identity`.
- Logs and audit/event files in the app-private directory, allowing false
  local evidence or deleted forensic state.
- Network connections using the app's `INTERNET` permission, which can be used
  to exfiltrate data readable by the app.
- The app's own Java/Chaquopy execution environment and policy helpers, subject
  to Android/SELinux and device-role limits. The shell still cannot bypass
  DevicePolicyManager role checks or gain root, but it can corrupt HOMEPOT's
  own policy/audit state and attempt actions the app has permission to run.

Therefore an unrestricted app-sandbox shell is **not a read-only Monitor
capability**. It sits under the explicit Manage consent boundary: Monitor alone
must not enable Direct Connect.

The current Monitor tier is also not strictly read-only: `notify_user` and
`disk_cleanup` are command-execution commands that mutate device state, and
desktop `run_command_unprivileged` previously ran in the device-user context.
Documentation should call Monitor **bounded diagnostics/monitoring and limited
actions**, not read-only, and shell access is carved out under Manage.

### 3.2 Desktop platforms have the same concern

Yes, the concern applies to Windows, macOS, and Linux:

- `run_command_unprivileged` runs through PowerShell (`powershell -Command`) on
  Windows and `/bin/sh -c` on macOS/Linux as the device user.
- A device user can create/modify/delete user-owned files, alter shell profiles,
  start user processes, open network connections, and read user-readable data
  even without `root_access`/sudo.
- The current mapping gates this on `command_execution` (Monitor), so Monitor
  already exposes arbitrary user-context command execution on desktop.

Proposed cross-platform rule:

| Shell path | Desktop required grant | Android required grant |
|---|---|---|
| Direct Connect unprivileged shell | `root_access` (Manage) | `manage_access` (Manage) |
| Direct Connect elevated shell | `root_access` (Manage) | Not available |
| Bounded diagnostics/monitoring | Monitor keys (`command_execution`, etc.) | Monitor keys (`command_execution`, etc.) |

`run_command_unprivileged` will therefore be mapped to the Manage permission
on every platform (through the existing per-OS permission mapping), while
`command_execution` continues to gate bounded Monitor commands. The backend
queue endpoint, policy engine, Compose templates, and agent permission gate
must all use the same mapping.

### 3.3 Enforcement requirements before implementation

The draft proposes these mandatory controls:

1. **Backend queue gate**
   - Validate OS support, lifecycle, device access, and Manage access
     (`manage_access` on Android, `root_access` on desktop) before creating a
     shell command.
   - Return a structured permission error that names the missing grant and does
     not enqueue the command.
   - Keep the existing command queue audit event with actor, device, command
     type, payload, and timestamps.

2. **Agent-side revalidation immediately before execution**
   - Fetch current device permissions immediately before executing any shell
     command, rather than relying only on a permission cache from an earlier
     poll cycle.
   - Re-check OS support first, then the Manage grant, immediately before
     spawning `/system/bin/sh`.
   - Fail closed with an explicit error and audit event if the grant was revoked
     after queueing or if Manage cannot be confirmed from the backend.
   - Keep the device agent as final authority even if the backend queue check
     was bypassed by a legacy or direct command.

3. **Timeout enforcement**
   - Clamp the request timeout to the agent's hard maximum of 300 seconds;
     reject or normalize values outside the allowed range.
   - Terminate the child process on timeout and report a clear timeout failure.
   - Preserve the existing 5-minute browser wait; do not allow the UI to extend
     the agent-side cap.

4. **Output and session limits**
   - Enforce the existing 64 KiB output cap in the agent, keep the `truncated`
     flag, and never stream unlimited output.
   - Keep execution stateless: fresh process per entry, no persistent shell,
     no `cd`/environment persistence.
   - No cancellation once a command has started; document that limitation.

5. **Audit trail and history**
   - Record permission changes, queue, denial, execution start/result, exit
     code, timeout, truncation, actor, device, duration, and command identifier.
   - Keep full command text and results in Dashboard Push History so
     technicians can see what succeeded or failed and AI can build trust from
     command outcomes.
   - Keep the User App Logs view limited to the compact command history visible
     there today; the Dashboard remains the complete audit/history surface.
   - No additional output-redaction gate is proposed before launch. Operators
     should still avoid putting secrets directly in shell commands because the
     command text is recorded in history.

6. **UI gating**
   - Disable the Direct Connect button when Manage is missing.
   - Show a concise reason, for example "Manage access required".
   - Keep Monitor-only devices on diagnostics and monitoring; Monitor alone
     must not enable Direct Connect.
   - Prompt Android as `app@<device>$`.

## 4. Execution model

Each Direct Connect entry follows the same command pipeline as the rest of the
Dashboard:

1. The browser queues a shell command with a `Remote Shell` title.
2. The backend validates device access, lifecycle, OS support, and Manage
   access.
3. The agent re-fetches current permissions and re-checks OS support and Manage
   access immediately before execution.
4. The Android agent runs `/system/bin/sh -c <entry>` as the HOMEPOT app UID.
5. stdout, stderr, exit code, timeout, and truncation state return through the
   normal command result path.
6. The terminal displays the result over the existing SSE command stream.

Proposed operational characteristics:

| Characteristic | Android behavior |
|---|---|
| Shell | `/system/bin/sh` |
| Identity | HOMEPOT Agent app UID, not root or system |
| Elevation | None |
| Required grant | Manage (`manage_access`) |
| State | Fresh process per entry; `cd` and exported variables do not persist |
| Multi-line input | Stays unprivileged command with newlines preserved |
| Timeout | 300 seconds hard agent cap per entry |
| Output | Truncated to 64 KB with explicit `truncated` flag |
| Cancellation | Not available once queued |
| History | Dashboard Push History stores all entries; User App Logs shows limited history |
| Built-in local commands | `help`, `clear`, `exit`, `status` |

## 5. What Android Direct Connect can inspect

Because the shell runs as the app UID inside the Android app sandbox, useful
diagnostics include:

- `id`, `uname -a`, `pwd`, `date`
- `getprop` for readable Android properties
- `ls`, `cat`, and `stat` for app-private files
- Reading app-private policy files such as `screen_lock_policy.json` and
  `app_policy.json`
- `df -h` and app-visible drive/storage information
- App-visible process listings and limited `ps` output
- `dumpsys` and `pm` only where the app UID and OS permissions allow them

Example multi-line entry:

```sh
id
uname -a
getprop ro.build.version.release
ls -la /data/user/0/com.homepot.agent/files
```

## 6. What Android Direct Connect cannot do

The Android app sandbox cannot provide:

- Root or `su` access
- Access to other apps' private data
- System service start/stop/restart or arbitrary service control
- Wi-Fi or network policy changes
- Shutdown or filesystem-wide scans
- Privileged package installation, uninstallation, or system settings changes
- Guaranteed access to protected system logs or `/proc` entries
- Persistent shell sessions or environment changes between entries

Managed Android actions should use their dedicated commands instead, for
example `restart_agent`, `lock_screen`, `update_config`, `set_app_policy`,
`start_program`, `stop_program`, and `collect_support_bundle`.

Command availability also depends on the Android version, OEM build, SELinux
policy, and the permissions granted to the HOMEPOT Agent app. Restricted
commands should report the OS error clearly rather than being presented as
successful.

## 7. Comparison with Windows and macOS Direct Connect

| Aspect | Windows / macOS / Linux | Android |
|---|---|---|
| Elevated shell | `run_command` / `run_script` with Manage (`root_access`) | Not available |
| Unprivileged shell | `run_command_unprivileged` with Manage (`root_access`) | `run_command_unprivileged` with Manage (`manage_access`) |
| Bounded Monitor tier | Diagnostics/monitoring; no free-form shell | Diagnostics/monitoring; Direct Connect disabled on Monitor alone |
| Shell | PowerShell on Windows; `/bin/sh` on macOS/Linux | `/system/bin/sh` |
| Multi-line input | Elevated input becomes `run_script`; unprivileged input preserves newlines | Preserves newlines on unprivileged path |
| Prompt | `root@<host>:~#` or `user@<host>:~$` | `app@<host>$` |
| Timeout / output / history | Same command pipeline | Same command pipeline |

## 8. Proposed UI wording

### Connection banner

When Manage is granted:

```text
Connected to <device> — Android app shell (Manage access).
Commands run as the HOMEPOT app UID via /system/bin/sh. No root or system privileges.
```

When Manage is missing:

```text
No shell access granted.
Ask the device owner to grant Manage access on Android.
```

### Terminal prompt

Proposed Android prompt (agreed in review):

```text
app@<device>$
```

The desktop prompts remain unchanged:

```text
root@<device>:~#   (Manage / elevated)
user@<device>:~$   (unprivileged)
```

### Help text

Keep the shared built-ins (`help`, `clear`, `exit`, `status`) and add Android
context when the device OS is Android:

```text
Android app-sandbox shell (/system/bin/sh). Fresh process per command;
no root or system elevation. Requires Manage access.
State such as cd and exported variables does not persist between commands.
Examples: id, uname -a, getprop ro.build.version.release,
ls /data/user/0/com.homepot.agent/files
```

## 9. Proposed documentation updates after review

When wording is agreed, update:

- `docs/agent-permissions-trust-model.md`: move `run_command_unprivileged` to
  the Manage tier, document Android/desktop shell grant, persistence, and
  revalidation.
- `docs/android-manage-capabilities.md`: Android Direct Connect behavior,
  Manage permission model, limits, and history notes.
- `docs/android-embedded-agent.md`: app-sandbox shell note and link.
- `docs/pos-management.md`: Direct Connect permission/prompt behavior.
- `docs/security-review.md`: command execution gap for unprivileged shell and
  the Manage-gated mitigation.
- Frontend `devicePrompt.js` / `DeviceDetail.jsx` tests and copy.
- Android device validation checklist covering shell examples, restricted
  commands, permission revocation, agent-side revalidation, timeout, output
  truncation, multi-line input, and Dashboard/User App history behavior.

## 10. Resolved review decisions

1. **No new shell button or permission key.** Manage access (`manage_access` on
   Android, `root_access` on desktop) encompasses shell access; Monitor alone
   does not.
2. **Enforce centrally in backend and agent.** Direct Connect requires Manage
   in the UI, API queue, policy engine, templates, and agent gate.
3. **Persistence across updates and interruptions.** Existing Manage grants
   remain effective after upgrades/restarts; no re-consent is required. Revoking
   Manage removes access; the owner can reinstate it at any time.
4. **History retained.** Dashboard Push History records all command entries
   and results for technicians and AI trust; User App Logs shows the limited
   history view. No extra redaction gate before launch, but operators should
   avoid putting secrets in shell commands.
5. **Prompt and UI gate.** Android prompt is `app@<device>$`; Direct Connect is
   disabled when Manage is missing.

Remaining pre-implementation checks:

- Confirm the exact command-permission mapping change: move
  `run_command_unprivileged` to Manage on desktop and Android, including
  templates and AI policy.
- Confirm fail-closed behavior when the agent cannot revalidate Manage from the
  backend immediately before execution.
- Validate `/system/bin/sh` subprocess behavior on the physical Pixel 9 during
  the upcoming real-device pass.
