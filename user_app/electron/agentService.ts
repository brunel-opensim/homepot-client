import { app, Notification } from 'electron'
import fs from 'node:fs'
import path from 'node:path'
import { execFileSync, spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { recordAppEvent } from './appLog'
import { packagedBinary } from './appPaths'
import {
  AGENT_CONFIG_FILE,
  AGENT_DIR,
  AGENT_IPC_TOKEN_FILE,
  CREDENTIALS_DIR,
  readCredentialsFile,
} from './credentials'
import {
  installedCtlPath,
  managedElevationStatus,
  runPosixElevationOp,
  runWindowsElevationOp,
} from './managedElevation'
import {
  MAC_LAUNCH_DAEMON_LABEL,
  MAC_LAUNCH_DAEMON_LOG_PATH,
  MAC_LAUNCH_DAEMON_PLIST_PATH,
  stageMacLaunchDaemonPlist,
} from './launchDaemon'
import {
  LINUX_SERVICE_AGENT_BINARY,
  LINUX_SERVICE_LOG_PATH,
  LINUX_SERVICE_UNIT_NAME,
  LINUX_SERVICE_UNIT_PATH,
  stageLinuxSystemdUnit,
} from './linuxService'
import {
  extractPendingCommands,
  pendingCommandId,
  planServiceCommand,
  type PendingServiceCommand,
} from './serviceCommands'
import { runOneShotUpdate, runRollback } from './updater'

const AGENT_SERVICE_NAME = 'HomepotAgent'
export const AGENT_IPC_HOST = '127.0.0.1'
export const AGENT_IPC_PORT = 8765
// How often the app drains the agent's IPC command queue in service mode.
const AGENT_IPC_POLL_INTERVAL_MS = 5000
// How long a service state query is reused, so the executor's frequent checks
// do not spawn a process every cycle.
const AGENT_SERVICE_STATE_TTL_MS = 15000
const MAC_SERVICE_LABEL = MAC_LAUNCH_DAEMON_LABEL
const MAC_SERVICE_STAGING_NAME = `${MAC_LAUNCH_DAEMON_LABEL}.plist`
const LINUX_SERVICE_STAGING_NAME = `${LINUX_SERVICE_UNIT_NAME}.unit`

interface AgentServiceHooks {
  writeAgentConfig: (options?: { serviceMode?: boolean }) => string | null
  notifyDeviceUnpaired: () => void
  resumeChildAgent: () => void
}

let agentServiceHooks: AgentServiceHooks = {
  writeAgentConfig: () => null,
  notifyDeviceUnpaired: () => {},
  resumeChildAgent: () => {},
}

export function configureAgentService(hooks: AgentServiceHooks): void {
  agentServiceHooks = hooks
}

// Cached result of the Windows service query so the frequent service-mode
// checks do not spawn a process each time.
let agentServiceState: { checkedAt: number; running: boolean } | null = null

// Command ids the app is currently executing in service mode. The agent keeps a
// routed command queued until a result is posted, so without this a 5s poll
// would start the same update several times.
const serviceCommandsInFlight = new Set<string>()
// Command ids already logged as "not an app command", so a stale entry the
// agent will never remove is not logged on every poll.
const serviceCommandsIgnored = new Set<string>()
let serviceCommandExecutorStarted = false
let serviceCommandPollTimer: NodeJS.Timeout | null = null
let serviceIpcAuthFailureLogged = false
let serviceWasRunning = false
let ipcFailureCount = 0
let serviceUpdateInProgress = false
let serviceStopExpected = false
let serviceUnpairHandled = false

function queryWindowsAgentService(): 'running' | 'stopped' | 'absent' {
  try {
    const output = execFileSync('sc.exe', ['query', AGENT_SERVICE_NAME], {
      encoding: 'utf8',
      stdio: 'pipe',
      timeout: 5000,
    })
    return /\b(RUNNING|START_PENDING)\b/.test(output) ? 'running' : 'stopped'
  } catch {
    return 'absent'
  }
}

function queryMacAgentService(): 'running' | 'stopped' | 'absent' {
  try {
    const output = execFileSync('launchctl', ['print', `system/${MAC_SERVICE_LABEL}`], {
      encoding: 'utf8',
      stdio: 'pipe',
      timeout: 5000,
    })
    if (/\bpid = \d+/.test(output)) return 'running'
    return /\bstate = not running\b/.test(output) ? 'stopped' : 'running'
  } catch {
    return 'absent'
  }
}

function queryLinuxAgentService(): 'running' | 'stopped' | 'absent' {
  try {
    const output = execFileSync('systemctl', ['is-active', LINUX_SERVICE_UNIT_NAME], {
      encoding: 'utf8',
      stdio: 'pipe',
      timeout: 5000,
    })
    return /\b(active|activating|reloading)\b/.test(output) ? 'running' : 'stopped'
  } catch (error) {
    const failure = error as { code?: string; stdout?: string | Buffer }
    if (failure.code === 'ENOENT') return 'absent'
    const output = String(failure.stdout ?? '')
    if (/\b(active|activating|reloading)\b/.test(output)) return 'running'
    return /\b(inactive|failed|deactivating)\b/.test(output) ? 'stopped' : 'absent'
  }
}

/**
 * Query the OS supervisor for the boot-time agent service: Windows SCM
 * (`sc query HomepotAgent`), macOS system launchd
 * (`com.homepot.agent.service`), or the Linux systemd unit.
 *
 * Returns `absent` when the query fails, so callers can distinguish "not
 * installed" from "installed but stopped". On macOS a loaded launchd job in
 * its restart throttle (`state = spawn scheduled`) counts as running because
 * launchd will relaunch it; a clean exit (`state = not running`) is stopped.
 */
function queryAgentService(): 'running' | 'stopped' | 'absent' {
  if (process.platform === 'win32') return queryWindowsAgentService()
  if (process.platform === 'darwin') return queryMacAgentService()
  if (process.platform === 'linux') return queryLinuxAgentService()
  return 'absent'
}

/**
 * Whether the boot-time agent service is running (or starting).
 *
 * Fail-closed by design: only a positive answer from the OS supervisor
 * suppresses the child spawn. Any failure (no service, missing supervisor
 * command, unexpected output) returns `false` so the app keeps the
 * child-process model instead of ending up with no agent at all.
 */
export function agentServiceRunning(force = false): boolean {
  if (
    process.platform !== 'win32' &&
    process.platform !== 'darwin' &&
    process.platform !== 'linux'
  ) {
    return false
  }
  const now = Date.now()
  if (!force && agentServiceState && now - agentServiceState.checkedAt < AGENT_SERVICE_STATE_TTL_MS) {
    return agentServiceState.running
  }
  const running = queryAgentService() === 'running'
  agentServiceState = { checkedAt: now, running }
  return running
}

/** Whether the boot-time agent service is registered/loaded, running or not. */
export function agentServiceInstalled(): boolean {
  if (process.platform === 'darwin') {
    return fs.existsSync(MAC_LAUNCH_DAEMON_PLIST_PATH)
  }
  if (process.platform === 'linux') {
    return fs.existsSync(LINUX_SERVICE_UNIT_PATH)
  }
  return queryAgentService() !== 'absent'
}

/**
 * Read the agent's local IPC bearer token, creating it on first use.
 *
 * The same file backs both the config written for the service and the app's own
 * IPC requests, so the service-owned agent (which reads its token from the
 * config at boot) and the app always agree on one value.
 */
export function readOrCreateAgentIpcToken(): string {
  try {
    const existing = fs.readFileSync(AGENT_IPC_TOKEN_FILE, 'utf8').trim()
    if (existing) return existing
  } catch {
    // Missing or unreadable: mint a new token below.
  }
  const token = randomBytes(32).toString('base64url')
  try {
    if (!fs.existsSync(AGENT_DIR)) {
      fs.mkdirSync(AGENT_DIR, { recursive: true, mode: 0o700 })
    }
    fs.writeFileSync(AGENT_IPC_TOKEN_FILE, token, { mode: 0o600 })
    fs.chmodSync(AGENT_IPC_TOKEN_FILE, 0o600)
  } catch (error) {
    recordAppEvent('warning', 'agent', `Could not persist the agent IPC token: ${String(error)}`)
  }
  return token
}

/** Call the agent's localhost IPC with the shared token and a hard timeout. */
async function agentIpcFetch(pathname: string, init: RequestInit = {}): Promise<Response> {
  const headers: Record<string, string> = {
    ...(init.headers as Record<string, string> | undefined),
    'X-Agent-Token': readOrCreateAgentIpcToken(),
  }
  return fetch(`http://${AGENT_IPC_HOST}:${AGENT_IPC_PORT}${pathname}`, {
    ...init,
    headers,
    signal: AbortSignal.timeout(5000),
  })
}

/** Report one command result to the agent, which forwards it to the backend. */
async function submitServiceCommandResult(
  commandId: string,
  status: 'completed' | 'failed',
  result: Record<string, unknown>,
): Promise<void> {
  try {
    await agentIpcFetch(`/ipc/commands/${encodeURIComponent(commandId)}/result`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status, result }),
    })
  } catch (error) {
    recordAppEvent('warning', 'agent', `Could not deliver command ${commandId} result to the agent: ${String(error)}`)
  }
}

type ServiceCommandPlan = ReturnType<typeof planServiceCommand>

async function executeLockCommand(commandId: string): Promise<void> {
  const command =
    process.platform === 'darwin'
      ? {
          file: 'osascript',
          args: [
            '-e',
            'tell application "System Events" to keystroke "q" using {command down, control down}',
          ],
        }
      : { file: 'rundll32.exe', args: ['user32.dll,LockWorkStation'] }
  try {
    execFileSync(command.file, command.args, { stdio: 'ignore', timeout: 5000 })
  } catch (error) {
    recordAppEvent('warning', 'agent', `Lock screen failed: ${String(error)}`)
    await submitServiceCommandResult(commandId, 'failed', { error: String(error) })
    return
  }
  await submitServiceCommandResult(commandId, 'completed', { message: 'screen locked' })
}

async function executeStartProgramCommand(
  plan: Extract<ServiceCommandPlan, { kind: 'start_program' }>,
  commandId: string,
): Promise<void> {
  try {
    const child = spawn(plan.path, plan.args, {
      cwd: plan.workingDir ?? undefined,
      detached: true,
      stdio: 'ignore',
      windowsHide: false,
    })
    child.unref()
    await submitServiceCommandResult(commandId, 'completed', { message: 'program started', pid: child.pid })
  } catch (error) {
    recordAppEvent('warning', 'agent', `Start program failed: ${String(error)}`)
    await submitServiceCommandResult(commandId, 'failed', { error: String(error) })
  }
}

function tryTaskkill(args: string[]): boolean {
  try {
    execFileSync('taskkill', args, { stdio: 'ignore', timeout: 10000 })
    return true
  } catch {
    return false
  }
}

function tryStopPosixPid(pid: number, force: boolean): boolean {
  try {
    process.kill(pid, force ? 'SIGKILL' : 'SIGTERM')
    return true
  } catch {
    return false
  }
}

function tryStopPosixName(name: string, force: boolean): boolean {
  try {
    execFileSync('pkill', [force ? '-9' : '-15', name], { stdio: 'ignore', timeout: 10000 })
    return true
  } catch {
    return false
  }
}

async function executeStopProgramCommand(
  plan: Extract<ServiceCommandPlan, { kind: 'stop_program' }>,
  commandId: string,
): Promise<void> {
  try {
    if (plan.pid !== null) {
      const killed =
        process.platform === 'win32'
          ? tryTaskkill(['/PID', String(plan.pid), '/F', '/T'])
          : tryStopPosixPid(plan.pid, plan.force)
      await submitServiceCommandResult(commandId, 'completed', {
        message: killed ? 'program stopped' : 'process not running',
        pid: plan.pid,
        killed: killed ? 1 : 0,
      })
      return
    }
    if (plan.name) {
      const killed =
        process.platform === 'win32'
          ? tryTaskkill(['/IM', plan.name, '/F', '/T'])
          : tryStopPosixName(plan.name, plan.force)
      await submitServiceCommandResult(commandId, 'completed', {
        message: killed ? 'program stopped' : 'process not running',
        killed: killed ? 1 : 0,
      })
      return
    }
    await submitServiceCommandResult(commandId, 'failed', { error: "'pid' or 'name' is required" })
  } catch (error) {
    recordAppEvent('warning', 'agent', `Stop program failed: ${String(error)}`)
    await submitServiceCommandResult(commandId, 'failed', { error: String(error) })
  }
}

const MAX_UNPRIVILEGED_OUTPUT_BYTES = 64 * 1024

function createOutputTail(maxBytes: number) {
  const chunks: Buffer[] = []
  let total = 0
  let dropped = false
  return {
    push(chunk: Buffer) {
      if (!chunk.length) return
      chunks.push(chunk)
      total += chunk.length
      if (total > maxBytes) {
        dropped = true
        let excess = total - maxBytes
        while (excess > 0 && chunks.length > 0) {
          const head = chunks[0]
          if (head.length <= excess) {
            chunks.shift()
            total -= head.length
            excess -= head.length
          } else {
            chunks[0] = head.subarray(excess)
            total -= excess
            excess = 0
          }
        }
      }
    },
    text() {
      return Buffer.concat(chunks, total).toString('utf8')
    },
    truncated() {
      return dropped
    },
  }
}

async function executeRunCommandUnprivilegedCommand(
  plan: Extract<ServiceCommandPlan, { kind: 'run_command_unprivileged' }>,
  commandId: string,
): Promise<void> {
  const argv =
    process.platform === 'win32'
      ? ['powershell', '-NoProfile', '-NonInteractive', '-Command', plan.command]
      : ['/bin/sh', '-c', plan.command]
  await new Promise<void>((resolve) => {
    let settled = false
    let timer: NodeJS.Timeout | null = null
    const stdout = createOutputTail(MAX_UNPRIVILEGED_OUTPUT_BYTES)
    const stderr = createOutputTail(MAX_UNPRIVILEGED_OUTPUT_BYTES)
    const finish = async (
      status: 'completed' | 'failed',
      result: Record<string, unknown>,
    ) => {
      if (settled) return
      settled = true
      if (timer) clearTimeout(timer)
      await submitServiceCommandResult(commandId, status, result)
      resolve()
    }

    let child: ReturnType<typeof spawn>
    try {
      child = spawn(argv[0], argv.slice(1), {
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: true,
      })
    } catch (error) {
      recordAppEvent('warning', 'agent', `Unprivileged command failed: ${String(error)}`)
      void finish('failed', { error: String(error) })
      return
    }

    const pushChunk = (target: ReturnType<typeof createOutputTail>) => {
      return (chunk: Buffer | string) => {
        target.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk))
      }
    }
    child.stdout?.on('data', pushChunk(stdout))
    child.stderr?.on('data', pushChunk(stderr))
    child.on('error', (error) => {
      recordAppEvent('warning', 'agent', `Unprivileged command failed: ${String(error)}`)
      void finish('failed', { error: String(error) })
    })
    child.on('close', (code) => {
      const result = {
        exit_code: code ?? -1,
        stdout: stdout.text(),
        stderr: stderr.text(),
        truncated: stdout.truncated() || stderr.truncated(),
      }
      void finish(code === 0 ? 'completed' : 'failed', result)
    })
    timer = setTimeout(() => {
      try {
        child.kill('SIGKILL')
      } catch {
        // Process may already have exited; finish() below still settles.
      }
      void finish('failed', {
        error: `Command timed out after ${plan.timeoutSeconds} seconds`,
      })
    }, plan.timeoutSeconds * 1000)
    timer.unref?.()
  })
}

async function executeNotifyCommand(
  plan: Extract<ServiceCommandPlan, { kind: 'notify' }>,
  commandId: string,
): Promise<void> {
  try {
    // Operator-to-user message: keep it on screen until dismissed, like the
    // stdout-marker path above.
    new Notification({ title: plan.title, body: plan.message, timeoutType: 'never' }).show()
  } catch {
    // Notifications may be unavailable on some platforms; the command still
    // succeeded as far as the agent is concerned.
  }
  await submitServiceCommandResult(commandId, 'completed', { message: 'notification sent' })
}

async function executeUpdateCommand(commandId: string): Promise<void> {
  recordAppEvent('info', 'agent', 'Update requested by the backend via service IPC; starting one-shot update')
  // Acknowledge first (mirrors the agent's local `update_app` result): the
  // app reports the terminal outcome to the backend itself once the update
  // is downloaded, and it restarts to install.
  await submitServiceCommandResult(commandId, 'completed', { message: 'update initiated' })
  void runOneShotUpdate(commandId)
}

async function executeRollbackCommand(commandId: string): Promise<void> {
  recordAppEvent('info', 'agent', 'Rollback requested by the backend via service IPC; starting rollback')
  await submitServiceCommandResult(commandId, 'completed', { message: 'rollback initiated' })
  void runRollback(commandId)
}

async function executePlannedServiceCommand(
  plan: ServiceCommandPlan,
  commandId: string,
): Promise<void> {
  switch (plan.kind) {
    case 'lock':
      await executeLockCommand(commandId)
      return
    case 'start_program':
      await executeStartProgramCommand(plan, commandId)
      return
    case 'stop_program':
      await executeStopProgramCommand(plan, commandId)
      return
    case 'run_command_unprivileged':
      await executeRunCommandUnprivilegedCommand(plan, commandId)
      return
    case 'notify':
      await executeNotifyCommand(plan, commandId)
      return
    case 'update':
      await executeUpdateCommand(commandId)
      return
    case 'rollback':
      await executeRollbackCommand(commandId)
      return
  }
}

/** Execute one routed command and post its acknowledgement back to the agent. */
async function executeServiceCommand(command: PendingServiceCommand, commandId: string): Promise<void> {
  const plan = planServiceCommand(command.command_type, command.payload)
  if (plan.kind === 'ignore') {
    // Never routed by this version of the agent; log once and leave it queued
    // for whichever component owns it.
    if (!serviceCommandsIgnored.has(commandId)) {
      serviceCommandsIgnored.add(commandId)
      recordAppEvent('warning', 'agent', `Ignoring command ${commandId}: ${plan.reason}`)
    }
    return
  }
  if (plan.kind === 'failed') {
    recordAppEvent('error', 'agent', `Command ${commandId} rejected: ${plan.error}`)
    await submitServiceCommandResult(commandId, 'failed', { error: plan.error })
    return
  }
  await executePlannedServiceCommand(plan, commandId)
}

function handleServiceIpcFailure(): void {
  ipcFailureCount++
  if (ipcFailureCount < 6 || serviceUpdateInProgress || serviceStopExpected) return
  // ~30 s of no IPC. Check whether the service has gone away.
  const stillRunning = agentServiceRunning(true)
  if (serviceWasRunning && !stillRunning) {
    recordAppEvent('info', 'agent', 'HomepotAgent service stopped unexpectedly; treating as remote unpair')
    void handleServiceStopped()
  }
}

async function fetchPendingServiceCommands(): Promise<{ ok: true; body: unknown } | { ok: false }> {
  try {
    const response = await agentIpcFetch('/ipc/commands/pending')
    if (response.status === 401) {
      if (!serviceIpcAuthFailureLogged) {
        serviceIpcAuthFailureLogged = true
        recordAppEvent(
          'error',
          'agent',
          'Agent IPC rejected the app token (401); restart the HomepotAgent service so it picks up the current agent config',
        )
      }
      return { ok: false }
    }
    if (!response.ok) return { ok: false }
    return { ok: true, body: await response.json() }
  } catch {
    // Agent or IPC not reachable yet: it starts at boot, so try again next cycle.
    // Track consecutive failures so a stopped service (e.g. after a remote
    // unpair) is detected and cleaned up instead of failing silently.
    handleServiceIpcFailure()
    return { ok: false }
  }
}

/**
 * Drain the agent's IPC command queue once.
 *
 * Only the app-executed types are acted on; the agent already gated every
 * command on the backend `device_permissions` before routing it here. Transport
 * failures are silent (the service may still be starting) except for an auth
 * failure, which is logged once because it means the agent started with a
 * different token than the config now holds.
 */
async function pollServiceCommands(): Promise<void> {
  const pending = await fetchPendingServiceCommands()
  if (!pending.ok) return
  serviceIpcAuthFailureLogged = false
  ipcFailureCount = 0
  serviceWasRunning = true
  for (const command of extractPendingCommands(pending.body)) {
    const commandId = pendingCommandId(command)
    if (!commandId) continue
    if (serviceCommandsInFlight.has(commandId)) continue
    serviceCommandsInFlight.add(commandId)
    try {
      await executeServiceCommand(command, commandId)
    } catch (error) {
      recordAppEvent('error', 'agent', `Service command ${commandId} failed: ${String(error)}`)
    } finally {
      serviceCommandsInFlight.delete(commandId)
    }
  }
}

/**
 * Start the service-mode command executor once.
 *
 * The executor is what replaces the stdout-marker path when the agent is owned
 * by the Windows service: `update_app`, `rollback_app` and `notify_user` arrive
 * on the IPC queue instead of on the child's stdout.
 */
export function startServiceCommandExecutor(): void {
  if (serviceCommandExecutorStarted) return
  serviceCommandExecutorStarted = true
  serviceWasRunning = true
  serviceStopExpected = false
  serviceUnpairHandled = false
  recordAppEvent('info', 'agent', 'Agent service detected; polling the agent IPC queue for app commands')
  void pollServiceCommands()
  serviceCommandPollTimer = setInterval(() => {
    void pollServiceCommands()
  }, AGENT_IPC_POLL_INTERVAL_MS)
}

/** Stop polling the service-owned agent IPC queue after an intentional stop. */
function stopServiceCommandExecutor(): void {
  if (serviceCommandPollTimer) {
    clearInterval(serviceCommandPollTimer)
    serviceCommandPollTimer = null
  }
  serviceCommandExecutorStarted = false
  serviceWasRunning = false
  ipcFailureCount = 0
  serviceIpcAuthFailureLogged = false
}

/**
 * Paths the packaged app ships for the service wrapper and the agent binary.
 *
 * Windows needs the frozen pywin32 service wrapper plus the agent binary.
 * macOS runs the frozen agent binary directly in `--service-supervisor` mode
 * from the LaunchDaemon plist. Linux copies the frozen agent directory out of
 * the AppImage into a persistent machine path for the systemd unit.
 */
function agentServiceBinaries(): { agent_binary: string; service_binary?: string } | null {
  if (process.platform === 'win32') {
    const agentBinary = packagedBinary('homepot-agent')
    const serviceBinary = packagedBinary('homepot-agent-service')
    if (!agentBinary || !serviceBinary) return null
    return { agent_binary: agentBinary, service_binary: serviceBinary }
  }
  if (process.platform === 'darwin' || process.platform === 'linux') {
    const agentBinary = packagedBinary('homepot-agent')
    return agentBinary ? { agent_binary: agentBinary } : null
  }
  return null
}

function elevationFailureDetail(
  result: { error?: string; stderr?: string; stdout?: string },
): string {
  return result.error || result.stderr || result.stdout || 'unknown error'
}

async function installPosixAgentService(
  stagingName: string,
  stage: (stagingPath: string) => void,
  helperArgs: (stagingPath: string) => string[],
  installedMessage: string,
): Promise<{ installed: boolean; reason: string | null }> {
  const stagingPath = path.join(AGENT_DIR, stagingName)
  try {
    stage(stagingPath)
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error)
    recordAppEvent('error', 'agent', `Agent service install failed: ${detail}`)
    return { installed: false, reason: detail }
  }
  const result = await runPosixElevationOp('install-agent-service', helperArgs(stagingPath))
  try {
    fs.rmSync(stagingPath, { force: true })
  } catch {
    // Best effort: the next install overwrites the staged service file.
  }
  agentServiceState = null
  if (!result.ok) {
    const detail = elevationFailureDetail(result)
    recordAppEvent('error', 'agent', `Agent service install failed: ${detail}`)
    return { installed: false, reason: detail }
  }
  recordAppEvent('info', 'agent', installedMessage)
  return { installed: true, reason: null }
}

async function ensureMacLaunchDaemon(
  agentBinary: string,
): Promise<{ installed: boolean; reason: string | null }> {
  return installPosixAgentService(
    MAC_SERVICE_STAGING_NAME,
    (stagingPath) =>
      stageMacLaunchDaemonPlist(stagingPath, {
        agentBinary,
        configPath: AGENT_CONFIG_FILE,
        logPath: MAC_LAUNCH_DAEMON_LOG_PATH,
      }),
    (stagingPath) => [stagingPath],
    'Installed the HOMEPOT LaunchDaemon; the agent now starts at boot, before login',
  )
}

async function ensureLinuxSystemdService(
  sourceAgentBinary: string,
): Promise<{ installed: boolean; reason: string | null }> {
  return installPosixAgentService(
    LINUX_SERVICE_STAGING_NAME,
    (stagingPath) =>
      stageLinuxSystemdUnit(stagingPath, {
        agentBinary: LINUX_SERVICE_AGENT_BINARY,
        configPath: AGENT_CONFIG_FILE,
        logPath: LINUX_SERVICE_LOG_PATH,
      }),
    (stagingPath) => [stagingPath, sourceAgentBinary],
    'Installed the HOMEPOT systemd service; the agent now starts at boot, before login',
  )
}

async function installWindowsAgentService(
  binaries: { agent_binary: string; service_binary?: string },
): Promise<{ installed: boolean; reason: string | null }> {
  const result = await runWindowsElevationOp('install-agent-service', JSON.stringify(binaries))
  agentServiceState = null
  if (!result.ok) {
    const detail = elevationFailureDetail(result)
    recordAppEvent('error', 'agent', `Agent service install failed: ${detail}`)
    return { installed: false, reason: detail }
  }
  recordAppEvent('info', 'agent', 'Installed the HomepotAgent service; the agent now starts at boot, before login')
  return { installed: true, reason: null }
}

/**
 * Install and start the boot-time agent service when it is missing.
 *
 * Requires the owner's "Manage device" grant: the service is registered by the
 * elevation helper, so without managed elevation there is nothing to call.
 * Failures are reported and the caller keeps the child-process model, so a
 * device without the service still comes online at login.
 */
export async function ensureAgentService(): Promise<{ installed: boolean; reason: string | null }> {
  if (
    process.platform !== 'win32' &&
    process.platform !== 'darwin' &&
    process.platform !== 'linux'
  ) {
    return { installed: false, reason: 'only available on Windows, macOS, and Linux' }
  }
  if (agentServiceRunning(true)) return { installed: true, reason: null }
  if (!app.isPackaged) return { installed: false, reason: 'only packaged builds ship the service binary' }
  const binaries = agentServiceBinaries()
  if (!binaries) return { installed: false, reason: 'the agent service binaries are missing from this build' }
  if (!managedElevationStatus().provisioned) {
    return { installed: false, reason: 'managed elevation is not provisioned (Manage device)' }
  }
  // The service reads its config once, at start, so the service-mode config
  // (IPC enabled, stable token, command_consumer "app") must be on disk first.
  if (!agentServiceHooks.writeAgentConfig({ serviceMode: true })) {
    return { installed: false, reason: 'the agent config could not be written' }
  }
  if (process.platform === 'darwin') {
    return ensureMacLaunchDaemon(binaries.agent_binary)
  }
  if (process.platform === 'linux') {
    return ensureLinuxSystemdService(binaries.agent_binary)
  }
  return installWindowsAgentService(binaries)
}

/**
 * Remove the boot-time agent service (unpair / explicit cleanup).
 *
 * Manage revocation no longer calls this: withdrawing consent updates the
 * backend only, so the device stays connected through the existing service.
 * Must run while managed elevation is still provisioned: the request is
 * executed by the same elevation helper that installs the service.
 */
export async function removeAgentService(): Promise<boolean> {
  if (
    (process.platform !== 'win32' &&
      process.platform !== 'darwin' &&
      process.platform !== 'linux') ||
    !agentServiceInstalled()
  ) {
    return false
  }
  // This stop is intentional (explicit teardown or unpair cleanup); do not let
  // the IPC failure watcher misclassify it as a remote unpair and wipe the UI.
  serviceStopExpected = true
  try {
    const binaries = agentServiceBinaries()
    const script = JSON.stringify({ service_binary: binaries?.service_binary ?? '' })
    const result =
      process.platform === 'win32'
        ? await runWindowsElevationOp('uninstall-agent-service', script)
        : await runPosixElevationOp('uninstall-agent-service')
    agentServiceState = null
    if (!result.ok) {
      const detail = elevationFailureDetail(result)
      recordAppEvent('warning', 'agent', `Agent service removal failed: ${detail}`)
      return false
    }
    stopServiceCommandExecutor()
    recordAppEvent(
      'info',
      'agent',
      process.platform === 'darwin'
        ? 'Removed the HOMEPOT LaunchDaemon'
        : process.platform === 'linux'
          ? 'Removed the HOMEPOT systemd service'
          : 'Removed the HomepotAgent service',
    )
    return true
  } finally {
    serviceStopExpected = false
  }
}

/**
 * React to the boot-time service stopping unexpectedly (e.g. after a remote
 * unpair). The service removes its own identity files and exits cleanly; the
 * app must finish the cleanup and tell the renderer so the UI resets.
 */
async function handleServiceStopped(): Promise<void> {
  if (serviceUnpairHandled || serviceStopExpected) return
  serviceUnpairHandled = true
  serviceWasRunning = false
  stopServiceCommandExecutor()
  try {
    const credentials = readCredentialsFile()
    if (
      credentials.device_id &&
      credentials.api_key &&
      credentials.enrollment_method !== 'emulated' &&
      fs.existsSync(AGENT_CONFIG_FILE)
    ) {
      // The service stopped while the device is still enrolled: most likely
      // the service was stopped by the OS or an explicit cleanup. A remote
      // unpair removes the service config as well, so keep the enrolment only
      // when the config still exists and resume the unprivileged child agent in
      // Monitor-only mode.
      recordAppEvent(
        'info',
        'agent',
        'Agent service stopped but device credentials remain; resuming child agent',
      )
      agentServiceHooks.resumeChildAgent()
      return
    }
  } catch {
    // Fall through to unpair cleanup if credentials cannot be read.
  }
  recordAppEvent('info', 'agent', 'HomepotAgent service stopped; running unpair cleanup')
  // Best-effort local teardown, mirroring agent:cleanup.
  try {
    if (fs.existsSync(AGENT_DIR)) fs.rmSync(AGENT_DIR, { recursive: true, force: true })
  } catch { /* ignore */ }
  try {
    const credsPath = path.join(CREDENTIALS_DIR, 'credentials')
    if (fs.existsSync(credsPath)) fs.rmSync(credsPath, { force: true })
  } catch { /* ignore */ }
  try {
    const legacyCredsPath = path.join(CREDENTIALS_DIR, 'credentials.json')
    if (fs.existsSync(legacyCredsPath)) fs.rmSync(legacyCredsPath, { force: true })
  } catch { /* ignore */ }
  agentServiceHooks.notifyDeviceUnpaired()
}

/**
 * Wake a POSIX service-owned agent (macOS LaunchDaemon or Linux systemd) after
 * resume from sleep or a network change. The app cannot signal the root process
 * directly, so the installed elevation helper resolves the service process and
 * sends SIGUSR1. Windows has no SIGUSR1 and relies on polling/WNS.
 */
export function wakeServiceAgent(): boolean {
  if (
    (process.platform !== 'darwin' && process.platform !== 'linux') ||
    !agentServiceRunning()
  ) {
    return false
  }
  try {
    execFileSync('sudo', ['-n', installedCtlPath(), 'wake-agent-service'], {
      stdio: 'pipe',
      timeout: 5000,
    })
    return true
  } catch (error) {
    recordAppEvent(
      'warning',
      'agent',
      `Could not wake the service-owned agent: ${String(error)}`,
    )
    return false
  }
}

/**
 * Stop the boot-time agent service so its binary can be replaced during an
 * update. Unlike `removeAgentService`, this leaves the service registered, so
 * it comes back on the next boot or app launch. Used before
 * `autoUpdater.quitAndInstall()` so the NSIS installer never hits a locked
 * `homepot-agent-service.exe` and prompts "HOMEPOT Agent cannot be closed".
 */
export async function stopAgentServiceForUpdate(): Promise<void> {
  if (
    (process.platform !== 'win32' &&
      process.platform !== 'darwin' &&
      process.platform !== 'linux') ||
    !agentServiceRunning(true)
  ) {
    return
  }
  try {
    const result =
      process.platform === 'win32'
        ? await runWindowsElevationOp('stop-agent-service', '{}')
        : await runPosixElevationOp('stop-agent-service')
    if (!result.ok) {
      recordAppEvent(
        'warning',
        'agent',
        `Could not stop the HomepotAgent service before update: ${result.error || result.stderr || result.stdout}`,
      )
    } else {
      recordAppEvent('info', 'agent', 'Stopped the HomepotAgent service for update')
    }
  } catch (error) {
    recordAppEvent('warning', 'agent', `Could not stop the HomepotAgent service before update: ${String(error)}`)
  }
  if (process.platform === 'win32') {
    // Give the SCM a moment to release the binary lock.
    await new Promise((resolve) => setTimeout(resolve, 1500))
  }
}

export function markServiceUpdateInProgress(): void {
  serviceUpdateInProgress = true
}

/** Re-enable remote-unpair detection after an update attempt failed safely. */
export function clearServiceUpdateInProgress(): void {
  serviceUpdateInProgress = false
}
