# AI command payload and execution transparency (design note)

This document captures a design discussion about the mismatch between the JSON
payloads the AI proposes and the mixed Python/PowerShell execution that happens
on the device. The two-layer model (Option A) remains in effect, and both
Option C (`result.command_executed`) and Option D (pre-execution command
preview) are now implemented; see
[How a Compose template becomes an executed command](adding-a-device-command.md#how-a-compose-template-becomes-an-executed-command)
for the full template-to-execution walkthrough, including a worked
`REBOOT_SYSTEM` example.

## The observation

Not all HOMEPOT commands are pure JSON. The command flow has two layers:

1. **AI proposal layer** (`ai/actions.py`, `ai/tools.py`): the AI proposes a
   structured JSON payload, e.g. `{"config": {"brightness": 30}}` or
   `{"command": "ipconfig"}`. This is what gets stored in `ai_action_step.params`
   and shown in the Final Payload Preview.

2. **Device execution layer** (`command_poller.py`): the device agent receives the
   JSON payload and translates it into an actual OS operation — a PowerShell
   script for brightness, a ctypes Core Audio call for volume, a subprocess for
   `run_command`, a winget invocation for `install_program`, etc.

So the AI's JSON payload is **not the final command**. It is a *parameter
specification* that the device agent expands into a platform-specific
implementation. The actual executed command (the PowerShell script, the
subprocess argv) is generated on the device at execution time and is never seen
by the AI or the technician in the proposal.

## Why this is problematic

### 1. Transparency gap

A technician reviewing an AI proposal sees:

```
Action: update_config
Params: {"config": {"brightness": 30}}
```

But what actually runs on the device is a 40-line PowerShell script (dxva2 +
WMI fallback). The technician cannot verify from the proposal alone what OS
command will execute. The dry-run preview (`POST /ai/action-plans/{id}/dry-run`)
shows "predicted_change: {config_keys: [brightness], values: {brightness: 30}}"
but not the generated script.

### 2. Auditability

The command result (stored in `device_commands.result`) contains the stdout/stderr
of the actual OS command. So the *result* is auditable, but the *command* that
produced it is not stored as a single string — it is reconstructed by the device
agent from the payload at execution time. If the agent version changes, the same
payload might produce a different OS command.

### 3. Injection risk

For `run_command` and `run_script`, the AI specifies `{"command": "..."}` and
the device agent passes it to a shell. The executor and policy engine validate
the action (risk tier, permissions) but do not sanitize the command string.
A malicious or confused AI could propose a command that does more than intended.

### 4. Reuse mismatch

The "Reuse Command" feature in push history reuses `payload.data` (the JSON
params). For AI-created commands, this is the params dict, not the full OS
command. Reusing an AI health_check command sends `{"data": {}}` which is fine
(no params needed). But reusing an AI `run_command` sends `{"data": {"command":
"ipconfig"}}` which works because the device agent reads `data.command`. So
reuse works, but the technician is reusing the *params*, not the *executed
command*.

## What the AI can and cannot see

| Layer | AI sees? | Technician sees (proposal)? | Technician sees (result)? |
|-------|----------|----------------------------|---------------------------|
| Action name (e.g. `update_config`) | Yes | Yes | Yes |
| JSON params (e.g. `{"brightness": 30}`) | Yes | Yes | Yes |
| Device command type (e.g. `update_config`) | No (indirect) | Yes (dry-run/preview) | Yes (in command history) |
| OS command / script (e.g. PowerShell) | No | Yes (`command_preview` in dry-run) | Yes (in result stdout/stderr) |
| Final payload (title + data) | No | No | Yes (in command history) |

## Options

### Option A — Keep the two-layer model (current)

The AI proposes parameters; the device agent expands them. The technician
reviews the *intent* (action + params) and the *result* (stdout/stderr), but not
the intermediate OS command.

**Pros:** Clean separation of concerns. The AI never needs to know OS-specific
implementation details. Adding a new OS platform doesn't require AI changes.

**Cons:** Transparency gap. Technicians can't fully verify what will run from
the proposal alone. Injection risk for `run_command`/`run_script`.

### Option B — AI proposes the full command string

Extend the AI action registry so `run_command` and `run_script` accept a
command string that is shown verbatim in the proposal and dry-run preview.
The device agent executes it as-is (no expansion).

**Pros:** Full transparency — what the AI proposes is what runs. Reuse is
exact.

**Cons:** The AI would need to know OS-specific command syntax (PowerShell vs
bash). This pushes platform knowledge into the LLM, increasing error rates.
Higher injection risk if the AI generates unsafe commands.

### Option C — Store the generated OS command in the result

Keep the two-layer model, but have the device agent include the exact command
it executed in the result payload (e.g. `{"command_executed": "powershell -c ...",
"status": "applied"}`). The technician can then see what ran after the fact.

**Pros:** No change to the proposal flow. Full auditability of what actually
ran. Reuse still works on params.

**Cons:** Post-hoc only — the technician can't preview the OS command before
approval.

### Option D — Hybrid: show generated command in dry-run (implemented)

`preview_command()` in `command_poller.py` reuses the same OS-command mapping
as the post-execution `command_executed` field, parameterized by the target
device's OS family so it never guesses from the server host. It never runs
anything.

- **Compose Command:** `POST /api/v1/devices/{device_id}/commands/preview`
  validates access, lifecycle, command type, and OS support like queueing but
  returns `{command_type, os_family, command_preview}` without creating a
  command row. The payload preview panel shows the generated OS command before
  the technician queues it (including when a required grant is still missing).
- **AI action plan dry-run:** `POST /ai/action-plans/{plan_id}/dry-run` now
  includes per-step `command_type` and `command_preview` (null when the target
  OS is unknown or unsupported) alongside `predicted_change`; the proposals UI
  renders the generated command before approval.

**Pros:** Best of both — transparency before approval, no AI knowledge of OS
details, and preview/history share one mapping so they cannot drift.

**Cons:** The preview is the same descriptive string as `command_executed`,
not a byte-for-byte argv trace. For example, Windows restart executes the
elevation helper with `shutdown /r /t 5` while the audit/preview description is
`shutdown /r /t 0`.

## Recommendation

**Short term (demo):** Option A is fine. The device agent already logs the
full stdout/stderr in the result, so what ran is visible after the fact. The
dry-run shows the intent. This is acceptable for a demo where technicians
understand the two-layer model.

**Medium term:** Option C (store the generated command in the result) is cheap
and high-value. Add a `command_executed` field to the result payload so the
push history shows exactly what ran. This requires a small change to
`command_poller.py` (each applier returns the command it ran) and to the
result serialization.

**Long term:** Option D (dry-run shows the generated command) is the
production-grade solution. It requires either a preview endpoint on the device
agent or a server-side template engine that mirrors the agent's applier logic.

## Action items

1. **Option C (done):** `process_command()` annotates results with
   `command_executed`; `DeviceHistory.jsx` displays it.
2. **Option D (done):** `preview_command()` powers the Compose preview endpoint
   and the AI dry-run per-step `command_preview`; both UIs display it.
3. **Security (open):** Add command-string sanitization for
   `run_command`/`run_script` (reject shell metacharacters, allow-list known
   commands).

## Status

- **Option A (two-layer model):** implemented and remains the architecture.
  Templates and proposals carry parameters; the device agent builds the
  platform-specific OS command in Python handlers.
- **Option C (`command_executed`):** implemented. `process_command()` in
  `backend/src/homepot/agent/utils/command_poller.py` annotates results with
  `_describe_executed_command()`; the backend enriches older agent results, and
  `DeviceHistory.jsx` / `DeviceWidgets.jsx` display the value. Parameterless
  Compose templates therefore show `{}` before execution while the executed OS
  command is visible in the command result/history after execution.
- **Option D (pre-execution preview of the generated OS command):** implemented.
  `preview_command()` in `command_poller.py` uses the target device's OS family
  and the same mapping as `command_executed`. The Compose page fetches
  `POST /api/v1/devices/{device_id}/commands/preview` and displays
  `command_preview`; AI plan dry-runs return per-step `command_type` and
  `command_preview`, rendered in the proposals UI before approval.

