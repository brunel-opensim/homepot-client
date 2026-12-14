/**
 * Service-mode command handling for the local agent IPC queue.
 *
 * When the Windows service owns the agent (see
 * `docs/device-boot-resilience-service.md`), the agent runs as SYSTEM and
 * executes OS commands itself. Only the commands it cannot perform are routed
 * to this app over `GET /ipc/commands/pending`:
 *
 * - `update_app`  - the app self-updates (`runOneShotUpdate`).
 * - `rollback_app` - the app rolls back to the previous release.
 * - `notify_user` - the app renders a native toast.
 *
 * The permission gate already ran in the agent (`_check_permission` against the
 * backend `device_permissions`) before the command was routed, so anything that
 * reaches this module was granted by the device owner. Keeping the planning
 * logic here - free of Electron imports - makes it unit-testable.
 */

/** Command types the app executes in service mode. Keep in sync with
 * `APP_EXECUTED_COMMAND_TYPES` in
 * `backend/src/homepot/agent/utils/command_poller.py`. */
export const SERVICE_APP_COMMAND_TYPES = ['update_app', 'rollback_app', 'notify_user', 'lock_screen', 'start_program', 'stop_program'] as const

export type ServiceAppCommandType = (typeof SERVICE_APP_COMMAND_TYPES)[number]

/** Fallback toast title. Keep in sync with `DEFAULT_NOTIFY_TITLE` in
 * `backend/src/homepot/agent/utils/command_poller.py`. */
export const DEFAULT_NOTIFY_TITLE = 'Notification from HOMEPOT'

export interface PendingServiceCommand {
  command_id?: unknown
  command_type?: unknown
  payload?: unknown
}

export type ServiceCommandPlan =
  | { kind: 'update' }
  | { kind: 'rollback' }
  | { kind: 'notify'; title: string; message: string }
  | { kind: 'lock' }
  | { kind: 'start_program'; path: string; args: string[]; workingDir: string | null }
  | { kind: 'stop_program'; pid: number | null; name: string | null; force: boolean }
  | { kind: 'ignore'; reason: string }
  | { kind: 'failed'; error: string }

/** Whether `value` is a command type this app executes in service mode. */
export function isServiceAppCommandType(value: unknown): value is ServiceAppCommandType {
  return typeof value === 'string' && (SERVICE_APP_COMMAND_TYPES as readonly string[]).includes(value)
}

/**
 * Validate the body of `GET /ipc/commands/pending` into a list of commands.
 *
 * The endpoint returns a JSON array; anything else (an error payload, a partial
 * response, `null`) is treated as "nothing to do" rather than crashing the
 * poller.
 */
export function extractPendingCommands(body: unknown): PendingServiceCommand[] {
  if (!Array.isArray(body)) return []
  return body.filter((entry): entry is PendingServiceCommand => typeof entry === 'object' && entry !== null)
}

/** Return a usable command id, or an empty string when the command has none. */
export function pendingCommandId(command: PendingServiceCommand): string {
  const id = command.command_id
  return typeof id === 'string' ? id.trim() : id === undefined || id === null ? '' : String(id)
}

/**
 * Decide what the app should do with a routed command.
 *
 * `notify_user` mirrors the agent's local validation (`_run_notify_user`): a
 * non-empty `message` is required and `title` is optional. Unsupported command
 * types are ignored rather than executed - the agent should never route them,
 * so this is defence in depth, not a routing decision.
 */
export function planServiceCommand(commandType: unknown, payload: unknown): ServiceCommandPlan {
  if (commandType === 'update_app') return { kind: 'update' }
  if (commandType === 'rollback_app') return { kind: 'rollback' }
  if (commandType === 'lock_screen') return { kind: 'lock' }
  if (commandType === 'start_program') {
    const data = typeof payload === 'object' && payload !== null ? (payload as Record<string, unknown>) : {}
    const outer = typeof data.data === 'object' && data.data !== null ? (data.data as Record<string, unknown>) : data
    const rawPath = outer.path ?? outer.program ?? outer.name ?? outer.executable
    const path = typeof rawPath === 'string' ? rawPath.trim() : ''
    if (!path) return { kind: 'failed', error: "'path' is required" }
    const rawArgs = outer.args ?? outer.arguments
    const args = Array.isArray(rawArgs) ? rawArgs.map(String) : (typeof rawArgs === 'string' ? rawArgs.split(/\s+/).filter(Boolean) : [])
    const rawWd = outer.working_dir ?? outer.cwd
    const workingDir = typeof rawWd === 'string' && rawWd.trim() ? rawWd.trim() : null
    return { kind: 'start_program', path, args, workingDir }
  }
  if (commandType === 'stop_program') {
    const data = typeof payload === 'object' && payload !== null ? (payload as Record<string, unknown>) : {}
    const outer = typeof data.data === 'object' && data.data !== null ? (data.data as Record<string, unknown>) : data
    const rawPid = outer.pid
    const pid = typeof rawPid === 'number' ? rawPid : (typeof rawPid === 'string' ? parseInt(rawPid, 10) || null : null)
    const rawName = outer.name ?? outer.program
    const name = typeof rawName === 'string' && rawName.trim() ? rawName.trim() : null
    const force = outer.force === true
    if (pid === null && name === null) return { kind: 'failed', error: "'pid' or 'name' is required" }
    return { kind: 'stop_program', pid, name, force }
  }
  if (commandType === 'notify_user') {
    // The agent routes the command payload verbatim. Composed commands wrap
    // their fields under `data` (title + data), while directly-issued ones
    // put them at the top level, so check both shapes — mirroring
    // `_command_data` in the agent's command_poller.
    const outer = typeof payload === 'object' && payload !== null ? (payload as Record<string, unknown>) : {}
    const nested = typeof outer.data === 'object' && outer.data !== null ? (outer.data as Record<string, unknown>) : {}
    const rawMessage = typeof nested.message === 'string' ? nested.message : outer.message
    const message = typeof rawMessage === 'string' ? rawMessage.trim() : ''
    if (!message) return { kind: 'failed', error: "A 'message' value is required" }
    const rawTitle = typeof nested.title === 'string' ? nested.title : (typeof outer.title === 'string' ? outer.title : '')
    return { kind: 'notify', title: rawTitle.trim() || DEFAULT_NOTIFY_TITLE, message }
  }
  return { kind: 'ignore', reason: `not an app command: ${String(commandType)}` }
}
