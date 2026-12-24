# Android Direct Connect (Remote Shell) — Draft

**Status:** Draft for review. This document describes the proposed Android
experience and wording. UI/code changes will follow after review and agreement.

**Related docs:** `docs/agent-permissions-trust-model.md`,
`docs/android-manage-capabilities.md`, `docs/android-embedded-agent.md`,
`docs/pos-management.md`, `docs/windows-device-management.md`,
`docs/macos-device-management.md`.

## 1. Summary

On Android, **Direct Connect** is a command-pipeline terminal backed by the
HOMEPOT app-sandbox shell. It is not an interactive SSH session and it does not
provide root or elevated privileges.

Proposed description:

> On Android, Direct Connect opens the HOMEPOT app-sandbox shell through
> `run_command_unprivileged` (Monitor device / `command_execution`). Each entry
> runs in a fresh `/system/bin/sh` process as the HOMEPOT Agent app UID, without
> root, elevation, or system-service privileges. `manage_access` does not add
> shell privileges; Android managed actions use their dedicated commands
> instead.

## 2. Permission and capability model

Android has one Direct Connect shell tier, not the two tiers available on
desktop platforms.

| Access | Permission | Command path | Prompt (proposed) |
|---|---|---|---|
| Monitor device | `command_execution` | `run_command_unprivileged` via `/system/bin/sh` | `app@<device>:~$` |
| Manage device only | `manage_access` | No shell access | No prompt |
| No shell grant | None | No shell access | No prompt |

Key constraints:

- `root_access` is never exposed on Android, so the elevated Direct Connect path
  (`run_command` / `run_script`) is unavailable.
- `manage_access` authorises Android Manage-tier commands such as app policy,
  screen lock, and agent restart. It must not unlock an Android shell.
- `run_command_unprivileged` remains gated on `command_execution`.
- `run_command` and `run_script` remain unsupported on Android and are rejected
  by both the queue endpoint and the device agent OS gate.

## 3. Execution model

Each Direct Connect entry follows the same command pipeline as the rest of the
Dashboard:

1. The browser queues `run_command_unprivileged` with a `Remote Shell` title.
2. The backend validates device access, lifecycle, OS support, and permissions.
3. The Android agent runs `/system/bin/sh -c <entry>` as the HOMEPOT app UID.
4. stdout, stderr, exit code, and truncation state are returned through the
   normal command result path.
5. The terminal displays the result over the existing SSE command stream.

Proposed operational characteristics:

| Characteristic | Android behavior |
|---|---|
| Shell | `/system/bin/sh` |
| Identity | HOMEPOT Agent app UID, not root or system |
| Elevation | None |
| State | Fresh process per entry; `cd` and exported variables do not persist |
| Multi-line input | Stays `run_command_unprivileged` with newlines preserved |
| Timeout | 300 seconds per entry |
| Output | Truncated to 64 KB, delivered as one result batch |
| Cancellation | Not available once queued |
| History | Command queue history with title `Remote Shell` |
| Built-in local commands | `help`, `clear`, `exit`, `status` |

## 4. What Android Direct Connect can inspect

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

## 5. What Android Direct Connect cannot do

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

## 6. Comparison with Windows and macOS Direct Connect

| Aspect | Windows / macOS / Linux | Android |
|---|---|---|
| Elevated tier | `run_command` / `run_script` with `root_access` | Not available |
| Monitor tier | `run_command_unprivileged` in device user context | `run_command_unprivileged` in app-sandbox context |
| Shell | PowerShell on Windows; `/bin/sh` on macOS/Linux | `/system/bin/sh` |
| Multi-line input | Elevated input becomes `run_script`; Monitor input stays unprivileged | Always stays `run_command_unprivileged` |
| Prompt | `root@<host>:~#` or `user@<host>:~$` | Proposed `app@<host>:~$` |
| Missing grant guidance | Grant Monitor or Manage device access | Grant Monitor device access; Manage does not enable shell access |
| Timeout / output / history | Same command pipeline | Same command pipeline |

## 7. Proposed UI wording

### Connection banner

When `command_execution` is granted:

```text
Connected to <device> — Android app shell (Monitor device).
Commands run as the HOMEPOT app UID via /system/bin/sh. No root or system privileges.
```

When `command_execution` is not granted:

```text
No shell access granted.
Ask the device owner to grant Monitor device access on Android. Manage access does not enable the app shell.
```

### Terminal prompt

Proposed Android prompt:

```text
app@<device>:~$
```

The desktop prompts remain unchanged:

```text
root@<device>:~#   (Manage / elevated)
user@<device>:~$   (Monitor / unprivileged)
```

### Help text

Keep the shared built-ins (`help`, `clear`, `exit`, `status`) and add Android
context when the device OS is Android:

```text
Android app-sandbox shell (/system/bin/sh). Fresh process per command;
no root or system elevation. State such as cd and exported variables does not
persist between commands.
Examples: id, uname -a, getprop ro.build.version.release,
ls /data/user/0/com.homepot.agent/files
```

## 8. Proposed documentation updates after review

When wording is agreed, update:

- `docs/android-manage-capabilities.md` with Android Direct Connect behavior
  and limits.
- `docs/android-embedded-agent.md` with the app-sandbox shell note and link.
- `docs/agent-permissions-trust-model.md` Remote Access section with an
  Android row/note.
- `docs/pos-management.md` Direct Connect section with Android-specific
  permission and prompt behavior.
- Frontend `devicePrompt.js` tests and `DeviceDetail.jsx` connect/help copy.
- Android device validation checklist covering shell examples, restricted
  commands, permission revocation, and multi-line input.

## 9. Open review questions

1. Prompt choice: `app@<device>:~$` or `android@<device>:/$`?
2. Should Direct Connect open the panel with an error when Monitor access is
   missing, or disable the button with a tooltip on Android?
3. Should the Android help text include more device-specific examples, or stay
   short and cross-platform?
4. Should Android Direct Connect expose only the built-in `status` shortcut or
   also link to Compose Command for managed actions?
5. Should we explicitly mention the real-device validation dependency for
   `/system/bin/sh` subprocess behavior in the UI, or keep that in docs only?
