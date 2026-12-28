/**
 * Service-mode command handling for the local agent IPC queue.
 *
 * When the boot-time service owns the agent (see
 * `docs/device-boot-resilience-service.md`), the agent runs as root/SYSTEM and
 * executes OS commands itself. Commands that need the Electron app or the
 * logged-in user session are routed to this app over `GET /ipc/commands/pending`:
 *
 * - `update_app`  - the app self-updates (`runOneShotUpdate`).
 * - `rollback_app` - the app rolls back to the previous release.
 * - `notify_user` - the app renders a native toast.
 * - `lock_screen`, `start_program`, `stop_program` - session/UI operations.
 * - `run_command_unprivileged` - the device-user shell must not run as the
 *   privileged service account.
 *
 * The permission gate already ran in the agent (`_check_permission` against the
 * backend `device_permissions`) before the command was routed, so anything that
 * reaches this module was granted by the device owner. Keeping the planning
 * logic here - free of Electron imports - makes it unit-testable.
 */

/** Command types the app executes in service mode. Keep in sync with
 * `APP_EXECUTED_COMMAND_TYPES` in
 * `backend/src/homepot/agent/utils/command_poller.py`. */
export const SERVICE_APP_COMMAND_TYPES = [
  'update_app',
  'rollback_app',
  'notify_user',
  'lock_screen',
  'start_program',
  'stop_program',
  'run_command_unprivileged',
] as const

type ServiceAppCommandType = (typeof SERVICE_APP_COMMAND_TYPES)[number]

/** Fallback toast title. Keep in sync with `DEFAULT_NOTIFY_TITLE` in
 * `backend/src/homepot/agent/utils/command_poller.py`. */
export const DEFAULT_NOTIFY_TITLE = 'Notification from HOMEPOT'

/** Default/cap for unprivileged shell commands (mirrors agent timeouts.py). */
const DEFAULT_UNPRIVILEGED_TIMEOUT_SECONDS = 30
const MAX_UNPRIVILEGED_TIMEOUT_SECONDS = 300

export interface PendingServiceCommand {
  command_id?: unknown
  command_type?: unknown
  payload?: unknown
}

type ServiceCommandPlan =
  | { kind: 'update' }
  | { kind: 'rollback' }
  | { kind: 'notify'; title: string; message: string }
  | { kind: 'lock' }
  | { kind: 'start_program'; path: string; args: string[]; workingDir: string | null }
  | { kind: 'stop_program'; pid: number | null; name: string | null; force: boolean }
  | { kind: 'run_command_unprivileged'; command: string; timeoutSeconds: number }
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

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : {}
}

function commandData(payload: unknown): Record<string, unknown> {
  const data = asRecord(payload)
  return typeof data.data === 'object' && data.data !== null
    ? (data.data as Record<string, unknown>)
    : data
}

function trimmedString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function planStartProgram(payload: unknown): ServiceCommandPlan {
  const outer = commandData(payload)
  const path = trimmedString(outer.path ?? outer.program ?? outer.name ?? outer.executable)
  if (!path) return { kind: 'failed', error: "'path' is required" }
  const rawArgs = outer.args ?? outer.arguments
  const args = Array.isArray(rawArgs)
    ? rawArgs.map(String)
    : typeof rawArgs === 'string'
      ? rawArgs.split(/\s+/).filter(Boolean)
      : []
  const rawWorkingDir = outer.working_dir ?? outer.cwd
  const workingDir =
    typeof rawWorkingDir === 'string' && rawWorkingDir.trim() ? rawWorkingDir.trim() : null
  return { kind: 'start_program', path, args, workingDir }
}

function planStopProgram(payload: unknown): ServiceCommandPlan {
  const outer = commandData(payload)
  const rawPid = outer.pid
  const pid =
    typeof rawPid === 'number'
      ? rawPid
      : typeof rawPid === 'string'
        ? parseInt(rawPid, 10) || null
        : null
  const rawName = outer.name ?? outer.program
  const name = typeof rawName === 'string' && rawName.trim() ? rawName.trim() : null
  const force = outer.force === true
  if (pid === null && name === null) return { kind: 'failed', error: "'pid' or 'name' is required" }
  return { kind: 'stop_program', pid, name, force }
}

function planNotifyUser(payload: unknown): ServiceCommandPlan {
  // The agent routes the command payload verbatim. Composed commands wrap
  // their fields under `data` (title + data), while directly-issued ones
  // put them at the top level, so check both shapes — mirroring
  // `_command_data` in the agent's command_poller.
  const outer = asRecord(payload)
  const nested = asRecord(outer.data)
  const rawMessage = typeof nested.message === 'string' ? nested.message : outer.message
  const message = trimmedString(rawMessage)
  if (!message) return { kind: 'failed', error: "A 'message' value is required" }
  const rawTitle =
    typeof nested.title === 'string'
      ? nested.title
      : typeof outer.title === 'string'
        ? outer.title
        : ''
  return { kind: 'notify', title: rawTitle.trim() || DEFAULT_NOTIFY_TITLE, message }
}

function planRunCommandUnprivileged(payload: unknown): ServiceCommandPlan {
  const outer = commandData(payload)
  const command = typeof outer.command === 'string' ? outer.command : ''
  if (!command.trim()) {
    return { kind: 'failed', error: "A non-empty 'command' value is required" }
  }
  const rawTimeout = outer.timeout_seconds
  const parsedTimeout =
    typeof rawTimeout === 'number'
      ? rawTimeout
      : typeof rawTimeout === 'string'
        ? Number.parseInt(rawTimeout, 10)
        : Number.NaN
  const timeoutSeconds = Number.isFinite(parsedTimeout)
    ? Math.max(1, Math.min(Math.trunc(parsedTimeout), MAX_UNPRIVILEGED_TIMEOUT_SECONDS))
    : DEFAULT_UNPRIVILEGED_TIMEOUT_SECONDS
  return { kind: 'run_command_unprivileged', command, timeoutSeconds }
}

const FIXED_COMMAND_PLANS: Record<string, ServiceCommandPlan> = {
  update_app: { kind: 'update' },
  rollback_app: { kind: 'rollback' },
  lock_screen: { kind: 'lock' },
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
  const fixed =
    typeof commandType === 'string' &&
    Object.prototype.hasOwnProperty.call(FIXED_COMMAND_PLANS, commandType)
      ? FIXED_COMMAND_PLANS[commandType]
      : null
  if (fixed) return fixed
  if (commandType === 'start_program') return planStartProgram(payload)
  if (commandType === 'stop_program') return planStopProgram(payload)
  if (commandType === 'notify_user') return planNotifyUser(payload)
  if (commandType === 'run_command_unprivileged') return planRunCommandUnprivileged(payload)
  return { kind: 'ignore', reason: `not an app command: ${String(commandType)}` }
}
