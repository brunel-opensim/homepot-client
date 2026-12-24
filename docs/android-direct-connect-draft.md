# Android Direct Connect (Remote Shell) — Draft

**Status:** Draft for review, revised after the security and UI review on
2026-12-24. This document describes the proposed Android Direct Connect
experience, permission model, security impact assessment, and wording.
Implementation changes will follow after review and agreement.

**Related docs:** `docs/agent-permissions-trust-model.md`,
`docs/android-manage-capabilities.md`, `docs/android-embedded-agent.md`,
`docs/pos-management.md`, `docs/windows-device-management.md`,
`docs/macos-device-management.md`, `docs/security-review.md`.

## 1. Summary

On Android, **Direct Connect** is a command-pipeline terminal backed by the
HOMEPOT app-sandbox shell. It is not an interactive SSH session and it does not
provide root or elevated privileges.

Proposed description:

> On Android, Direct Connect opens the HOMEPOT app-sandbox shell through the
> remote shell command path. Each entry runs in a fresh `/system/bin/sh`
> process as the HOMEPOT Agent app UID, without root, elevation, or
> system-service privileges. Direct Connect requires both the owner's Manage
> grant (`manage_access`) and an explicit Remote shell grant; Monitor access
> alone keeps Direct Connect disabled. Android managed actions continue to use
> their dedicated commands instead of the shell.

## 2. Permission and capability model

The review identified an important mismatch: Monitor device is described as
read-only, but an unrestricted shell can modify app-private files and local
state. The revised proposal therefore separates bounded monitoring from
arbitrary shell access.

### 2.1 Proposed owner grants

Direct Connect requires all of the following:

1. **Monitor device** (`command_execution`, plus the other Monitor keys) for
   base device visibility and command transport.
2. **Manage device** (`manage_access` on Android; `root_access` on
   desktop/server) as the owner-facing management gate.
3. **Explicit Remote shell grant** (`remote_shell`, proposed new permission
   key), false by default, shown as a separate owner toggle under Manage
   device in the User App.

| Access | Android permission state | Direct Connect |
|---|---|---|
| No grants | All false | Disabled |
| Monitor only | `command_execution` true; `manage_access` false; `remote_shell` false | Disabled; Monitor applies only to diagnostics/monitoring |
| Manage without shell consent | `manage_access` true; `remote_shell` false | Disabled; owner must explicitly grant Remote shell |
| Manage + shell consent | `manage_access` true; `remote_shell` true | Enabled as app-sandbox shell via `/system/bin/sh` |

The same explicit `remote_shell` grant is proposed for desktop/server
platforms, where the Manage key is `root_access`. On every OS, both the Manage
key and `remote_shell` are required for free-form Direct Connect shell entries;
see the security assessment in section 3.

Key constraints:

- `root_access` is never exposed on Android, so the elevated Direct Connect path
  (`run_command` / `run_script`) remains unavailable there.
- `manage_access` authorises Android Manage-tier commands such as app policy,
  screen lock, and agent restart. It must not unlock an Android shell by itself.
- `remote_shell` is required for Direct Connect and any free-form shell command
  (`run_command_unprivileged`, and elevated `run_command` / `run_script` on
  desktop). It is not implied by `command_execution`.
- `run_command` and `run_script` remain unsupported on Android and are rejected
  by both the queue endpoint and the device agent OS gate.
- Revoking either the Manage grant or `remote_shell` disables Direct Connect
  immediately for subsequent entries.

### 2.2 Proposed User App presentation

The User App currently has Monitor and Manage toggles. Add an explicit shell
consent control under Manage:

- Manage device: required; existing OS-specific meaning (`manage_access` on
  Android, `root_access` on desktop).
- Remote shell access: separate toggle, default off, enabled only when Manage
  is on.
- Turning Monitor or Manage off clears the shell ability; revoking Remote shell
  leaves Manage commands available.
- Android copy: "Allow an app-sandbox shell (`/system/bin/sh`) as the HOMEPOT
  app UID. No root or system privileges."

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
capability**. It needs explicit owner consent and should sit under the Manage
feature boundary rather than being implied by Monitor.

The current Monitor tier is already not strictly read-only: `notify_user` and
`disk_cleanup` are command-execution commands that mutate device state, and
desktop `run_command_unprivileged` already runs in the device-user context.
Documentation should call Monitor **bounded diagnostics/monitoring and limited
actions**, not read-only, and free-form shell access should be carved out under
explicit `remote_shell` consent.

### 3.2 Desktop platforms have the same concern

Yes, the concern applies to Windows, macOS, and Linux:

- `run_command_unprivileged` runs through PowerShell (`powershell -Command`) on
  Windows and `/bin/sh -c` on macOS/Linux as the device user.
- A device user can create/modify/delete user-owned files, alter shell profiles,
  start user processes, open network connections, and read user-readable data
  even without `root_access`/sudo.
- The current mapping gates this on `command_execution` (Monitor), so Monitor
  already exposes arbitrary user-context command execution on desktop.
- Elevated `run_command` / `run_script` are already under `root_access`
  (Manage), but adding `remote_shell` to both elevated and unprivileged shell
  paths makes shell consent explicit and consistent across platforms.

Proposed cross-platform rule:

| Shell path | Desktop required grants | Android required grants |
|---|---|---|
| Direct Connect unprivileged shell | `root_access` + `remote_shell` | `manage_access` + `remote_shell` (plus `command_execution` for transport) |
| Direct Connect elevated shell | `root_access` + `remote_shell` | Not available |
| Bounded diagnostics/monitoring | Monitor keys (`command_execution`, etc.) | Monitor keys (`command_execution`, etc.) |

The exact implementation can choose whether `command_execution` remains an
additional Android gate for shell transport. The security boundary is that
Monitor alone must not grant arbitrary shell execution.

### 3.3 Enforcement requirements before implementation

The draft proposes these mandatory controls:

1. **Backend queue gate**
   - Validate OS support, lifecycle, device access, `remote_shell`, and the
     Manage key before creating a shell command.
   - Return a structured permission error that names the missing grant and does
     not enqueue the command.
   - Keep the existing command queue audit event with actor, device, command
     type, payload, and timestamps.

2. **Agent-side revalidation immediately before execution**
   - Re-fetch the device's current permissions immediately before executing any
     shell command, rather than relying only on cached grants from polling.
   - Re-check OS support first, then Manage + `remote_shell`, immediately before
     spawning `/system/bin/sh`.
   - Fail closed with an explicit error and audit event if the grant was revoked
     after queueing or if permissions cannot be confirmed from the backend.
   - Keep the device agent as final authority even if the backend queue check
     was bypassed by a legacy/direct command.

3. **Timeout enforcement**
   - Clamp the request timeout to the agent's hard maximum of 300 seconds;
     reject or normalize values below/above the allowed range.
   - Terminate the child process on timeout and report a clear timeout failure.
   - Preserve the existing 5-minute browser wait; do not allow the UI to extend
     the agent-side cap.

4. **Output and session limits**
   - Enforce the existing 64 KiB output cap in the agent, keep the `truncated`
     flag, and never stream unlimited output.
   - Keep execution stateless: fresh process per entry, no persistent shell,
     no `cd`/environment persistence.
   - No cancellation once a command has started; document that limitation.

5. **Audit trail**
   - Record permission changes, queue, denial, execution start/result, exit
     code, timeout, truncation, actor, device, duration, and command identifier.
   - Keep the executed command text/result in command history for transparency,
     while warning operators that shell output may contain sensitive data.
   - Record explicit denial reasons when `remote_shell` or Manage is missing or
     revoked between queue and execution.

6. **UI gating**
   - Disable the Direct Connect button when Manage is missing or
     `remote_shell` is not granted.
   - Show a concise reason, for example "Manage access required" or "Remote
     shell access not granted".
   - Keep Monitor-only devices on diagnostics and monitoring; Monitor alone
     must not enable Direct Connect.

## 4. Execution model

Each Direct Connect entry follows the same command pipeline as the rest of the
Dashboard:

1. The browser queues a shell command with a `Remote Shell` title.
2. The backend validates device access, lifecycle, OS support, Manage access,
   and `remote_shell`.
3. The agent re-fetches current permissions and re-checks OS support, Manage,
   and `remote_shell` immediately before execution.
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
| Required grants | Manage (`manage_access`) + explicit `remote_shell` |
| State | Fresh process per entry; `cd` and exported variables do not persist |
| Multi-line input | Stays unprivileged command with newlines preserved |
| Timeout | 300 seconds hard agent cap per entry |
| Output | Truncated to 64 KB with explicit `truncated` flag |
| Cancellation | Not available once queued |
| History | Command queue history with title `Remote Shell` |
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
| Elevated tier | `run_command` / `run_script` with `root_access` + `remote_shell` | Not available |
| Unprivileged shell | `run_command_unprivileged` with Manage + `remote_shell` | `run_command_unprivileged` with `manage_access` + `remote_shell` |
| Bounded Monitor tier | Diagnostics/monitoring; no free-form shell without `remote_shell` | Diagnostics/monitoring; Direct Connect disabled on Monitor alone |
| Shell | PowerShell on Windows; `/bin/sh` on macOS/Linux | `/system/bin/sh` |
| Multi-line input | Elevated input becomes `run_script`; unprivileged input preserves newlines | Preserves newlines on unprivileged path |
| Prompt | `root@<host>:~#` or `user@<host>:~$` | `app@<host>$` |
| Timeout / output / history | Same command pipeline | Same command pipeline |

## 8. Proposed UI wording

### Connection banner

When Manage and `remote_shell` are granted:

```text
Connected to <device> — Android app shell (Manage access).
Commands run as the HOMEPOT app UID via /system/bin/sh. No root or system privileges.
```

When Manage or `remote_shell` is missing:

```text
No shell access granted.
Direct Connect requires Manage access and an explicit Remote shell grant on Android.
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
no root or system elevation. Requires Manage access and Remote shell consent.
State such as cd and exported variables does not persist between commands.
Examples: id, uname -a, getprop ro.build.version.release,
ls /data/user/0/com.homepot.agent/files
```

## 9. Proposed documentation updates after review

When wording is agreed, update:

- `docs/agent-permissions-trust-model.md` Remote Access section: add
  `remote_shell`, Manage requirement, and desktop applicability.
- `docs/android-manage-capabilities.md` with Android Direct Connect behavior,
  permission model, and limits.
- `docs/android-embedded-agent.md` with the app-sandbox shell note and link.
- `docs/pos-management.md` Direct Connect section with permission/prompt
  behavior.
- `docs/security-review.md` command execution gap for unprivileged shell.
- Frontend `devicePrompt.js` / `DeviceDetail.jsx` tests and copy.
- User App Permissions page with the explicit Remote shell toggle and tests.
- Android device validation checklist covering shell examples, restricted
  commands, permission revocation, agent-side revalidation, timeout, output
  truncation, and multi-line input.

## 10. Open review decisions

1. Confirm the new explicit permission name `remote_shell` and its placement
   under Manage in the User App. Alternative: reuse only `manage_access` with
   no separate key; that is simpler but gives every Manage grant shell access.
2. Confirm whether `run_command_unprivileged` should be gated on
   `remote_shell` alone (with Manage required at Direct Connect UI/policy layer)
   or require both `remote_shell` and the Manage key in the command permission
   map itself. Recommendation: require both centrally so the API and agent
   enforce the same rule.
3. Confirm the backward-compatibility policy: existing users with
   `command_execution` but no `remote_shell` lose Direct Connect until the
   owner explicitly grants it after the upgrade. Recommendation: fail closed
   and require re-consent.
4. Confirm whether shell command text and result output should remain stored in
   command history as today, or whether sensitive-output redaction is required
   before launch.
5. Confirm whether a real-device validation dependency for `/system/bin/sh`
   subprocess behavior should appear in the UI or remain documentation-only.
