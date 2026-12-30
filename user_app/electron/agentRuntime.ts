import { app, Notification } from 'electron'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { spawn, type ChildProcess } from 'node:child_process'
import { AgentSupervisor, AGENT_SHUTDOWN_GRACE_MS } from './agentSupervisor'
import { cleanShutdownMarkerPath, writeCleanShutdownMarker } from './agentLifecycle'
import { recordAppEvent, safeError, safeLog } from './appLog'
import { findPython, getProjectRoot, packagedBinary } from './appPaths'
import {
  agentServiceRunning,
  ensureAgentService,
  AGENT_IPC_HOST,
  AGENT_IPC_PORT,
  readOrCreateAgentIpcToken,
  startServiceCommandExecutor,
  wakeServiceAgent,
} from './agentService'
import {
  AGENT_CONFIG_FILE,
  AGENT_DIR,
  AGENT_ROOT,
  CREDENTIALS_DIR,
  EMULATOR_DIR,
  ensureCredentialsDir,
  readCredentialsFile,
  resolveBackendUrl,
} from './credentials'
import { appendDeviceLog, deviceLogFile } from './deviceLogs'
import { NOTIFY_USER_MARKER, decodeNotifyMarker } from './notifyMarker'
import { runOneShotUpdate, runRollback } from './updater'

// The device agent prints this reserved line to stdout after an `update_app`
// command is acknowledged. We then run the one-shot update while the agent
// stays alive through the download; the app restarts at the end. Keep in sync
// with UPDATE_APP_MARKER in
// backend/src/homepot/agent/utils/command_poller.py.
const UPDATE_APP_MARKER = '__HOMEPOT_UPDATE_APP__'

// The device agent prints this reserved line to stdout after a `rollback_app`
// command is acknowledged. We then roll back through the `previous` update
// channel. Keep in sync with ROLLBACK_APP_MARKER in
// backend/src/homepot/agent/utils/command_poller.py.
const ROLLBACK_APP_MARKER = '__HOMEPOT_ROLLBACK_APP__'

// The device agent prints this reserved line after it detects the device has
// been unpaired (revoked credentials / 403). The supervisor reacts by stopping
// the agent without counting it as a crash and running the unpair cleanup.
// Keep in sync with UNPAIRED_MARKER / UNPAIRED_EXIT_CODE in
// backend/src/homepot/agent/utils/command_poller.py.
const UNPAIRED_MARKER = '__HOMEPOT_UNPAIRED__'
const UNPAIRED_EXIT_CODE = 43

// The agent exits with this reserved code after a `restart_agent` command is
// acknowledged, so the supervisor can distinguish a requested restart from a
// crash and respawn without counting it against the crash-loop budget. Keep in
// sync with RESTART_AGENT_EXIT_CODE in
// backend/src/homepot/agent/utils/command_poller.py.
const RESTART_AGENT_EXIT_CODE = 42

// The agent prints this reserved line once per watchdog cycle when spawned with
// HOMEPOT_AGENT_HEARTBEAT=1, so the supervisor can tell a live-but-hung agent
// (no output, no exit) from a healthy one and force-restart it. Keep in sync
// with the marker in real_device_agent.py.
const AGENT_ALIVE_MARKER = '__HOMEPOT_AGENT_ALIVE__'

// How long without an ALIVE marker (and without the process exiting) before the
// supervisor considers the agent hung and SIGKILLs it for a restart. The agent
// emits every watchdog_interval_seconds (default 10s), so 60s is six misses.
const AGENT_HANG_TIMEOUT_MS = 60_000

// After the crash-loop limit is hit, wait this long before resetting the budget
// and trying once more, so a genuinely broken agent still gets periodic retries
// instead of staying down forever.
const CRASH_LOOP_COOLDOWN_MS = 10 * 60 * 1000

let agentProcess: ChildProcess | null = null
let agentUnpaired = false
// Restarts the agent on an unexpected exit (crash) with crash-loop backoff,
// and never resurrects it after an intentional stop (unpair / re-enrol / quit).
const agentSupervisor = new AgentSupervisor()
let lastAgentHeartbeat = 0
let agentHeartbeatSeen = false
let systemSuspended = false

interface AgentLocalHealth {
  status: 'healthy' | 'starting' | 'restarting' | 'stopped'
  healthy: boolean
  lastHeartbeatAt: string | null
  pid: number | null
}

interface AgentRuntimeHooks {
  notifyDeviceUnpaired: () => void
}

let agentRuntimeHooks: AgentRuntimeHooks = {
  notifyDeviceUnpaired: () => {},
}

export function configureAgentRuntime(hooks: AgentRuntimeHooks): void {
  agentRuntimeHooks = hooks
}

export function getAgentProcessPid(): number | null {
  return agentProcess?.pid ?? null
}

export function isAgentChildRunning(): boolean {
  return agentProcess !== null
}

export function resetAgentCrashLoop(): void {
  agentSupervisor.resetCrashLoop()
}

/**
 * Local agent health independent of the Dashboard/backend connection.
 *
 * The renderer uses this to distinguish "agent healthy but server unreachable"
 * from "agent stopped/crashed" during an outage (W8).
 */
export function getAgentLocalHealth(now = Date.now()): AgentLocalHealth {
  if (!agentProcess) {
    return { status: 'stopped', healthy: false, lastHeartbeatAt: null, pid: null }
  }
  const visited = lastAgentHeartbeat > 0
  const age = now - lastAgentHeartbeat
  const lastHeartbeatAt = visited ? new Date(lastAgentHeartbeat).toISOString() : null
  if (age > AGENT_HANG_TIMEOUT_MS) {
    return {
      status: 'restarting',
      healthy: false,
      lastHeartbeatAt,
      pid: agentProcess.pid ?? null,
    }
  }
  if (!agentHeartbeatSeen) {
    return {
      status: 'starting',
      healthy: false,
      lastHeartbeatAt,
      pid: agentProcess.pid ?? null,
    }
  }
  return {
    status: 'healthy',
    healthy: true,
    lastHeartbeatAt,
    pid: agentProcess.pid ?? null,
  }
}

// One-time migration: move a legacy per-user agent identity
// (~/.homepot/agent/agent-config.json) into the machine-wide location on
// Windows so a boot-time service can read it. `writeAgentConfig` regenerates
// the file from credentials on the next start anyway, so this only covers the
// edge where the credentials file was removed but the config survived.
export function migrateAgentConfigToMachineRoot(): void {
  if (AGENT_ROOT === CREDENTIALS_DIR) return // non-Windows: nothing to move
  if (fs.existsSync(AGENT_CONFIG_FILE)) return // already migrated
  const legacyFile = path.join(CREDENTIALS_DIR, 'agent', 'agent-config.json')
  if (!fs.existsSync(legacyFile)) return // nothing to migrate
  try {
    fs.mkdirSync(AGENT_DIR, { recursive: true, mode: 0o700 })
    fs.copyFileSync(legacyFile, AGENT_CONFIG_FILE)
    fs.chmodSync(AGENT_CONFIG_FILE, 0o600)
    recordAppEvent('info', 'settings', 'Migrated agent identity to the machine-wide location')
  } catch (error) {
    recordAppEvent('error', 'settings', `Failed to migrate agent identity: ${String(error)}`)
  }
}

function buildAgentConfig(credentials: Record<string, string>, serviceMode: boolean) {
  // Identity and connectivity only. The Python agent owns the cadence and
  // logging defaults (heartbeat/telemetry/command-poll/security intervals,
  // log rotation, watchdog) and applies them via setdefault in
  // real_device_agent.load_agent_config(), so they are deliberately omitted
  // here to keep one source of truth and avoid drift (e.g. a stale
  // command_poll_interval_seconds of 15 vs the agent's 60).
  //
  // `ipc_enabled` / `command_consumer` are the deliberate overrides:
  // - child model (this app spawns the agent): no IPC server, the agent routes
  //   commands to itself and signals the app over stdout markers;
  // - service model (SYSTEM agent at boot): the agent serves IPC, and only
  //   update_app / rollback_app / notify_user are handed to this app.
  return {
    backend_url: resolveBackendUrl(credentials),
    device_id: credentials.device_id,
    api_key: credentials.api_key,
    site_id: credentials.site_id ?? '',
    device_name: credentials.device_name ?? '',
    device_type: credentials.device_type ?? 'pos_terminal',
    os_details: credentials.device_os ?? os.platform(),
    app_version: app.getVersion(),
    ipc_enabled: serviceMode,
    ipc_host: AGENT_IPC_HOST,
    ipc_port: AGENT_IPC_PORT,
    ipc_token: readOrCreateAgentIpcToken(),
    command_consumer: serviceMode ? 'app' : 'ipc',
  }
}

export function writeAgentConfig(options: { serviceMode?: boolean } = {}): string | null {
  const credentials = readCredentialsFile()
  const deviceId = credentials.device_id
  const apiKey = credentials.api_key
  if (!deviceId || !apiKey) return null

  const serviceMode = options.serviceMode ?? agentServiceRunning()
  const config = buildAgentConfig(credentials, serviceMode)

  ensureCredentialsDir()
  if (!fs.existsSync(AGENT_DIR)) {
    fs.mkdirSync(AGENT_DIR, { recursive: true, mode: 0o700 })
  }
  fs.writeFileSync(AGENT_CONFIG_FILE, JSON.stringify(config, null, 2), { mode: 0o600 })
  return AGENT_CONFIG_FILE
}

function handleAgentMarker(parts: string[]): boolean {
  const marker = parts[0]
  if (marker === AGENT_ALIVE_MARKER) {
    // Periodic liveness heartbeat; never logged, only used to reset the
    // hang timer and local-health status.
    lastAgentHeartbeat = Date.now()
    agentHeartbeatSeen = true
    return true
  }
  if (marker === UPDATE_APP_MARKER) {
    // The agent acknowledged an `update_app` command; run the one-shot
    // update. The agent keeps running through the download, then the app
    // restarts to install. The command_id (if present) lets us report the
    // terminal outcome back to the backend.
    const commandId = parts[1]
    recordAppEvent('info', 'agent', 'Update requested by the backend; starting one-shot update')
    void runOneShotUpdate(commandId)
    return true
  }
  if (marker === ROLLBACK_APP_MARKER) {
    // The agent acknowledged a `rollback_app` command; roll back through
    // the `previous` channel. The command_id (if present) lets us report
    // the terminal outcome back to the backend.
    const commandId = parts[1]
    recordAppEvent('info', 'agent', 'Rollback requested by the backend; starting rollback')
    void runRollback(commandId)
    return true
  }
  if (marker === UNPAIRED_MARKER) {
    // The agent detected that the device has been unpaired (revoked
    // credentials / 403). Mark the in-flight stop as intentional so the
    // supervisor does not restart it, and flag for cleanup on exit.
    recordAppEvent('info', 'agent', 'Device unpaired remotely; stopping agent')
    agentUnpaired = true
    agentSupervisor.markIntentionalStop()
    return true
  }
  if (marker === NOTIFY_USER_MARKER) {
    handleNotifyMarker(parts[1])
    return true
  }
  return false
}

function handleNotifyMarker(encoded: string | undefined): void {
  // The agent received a `notify_user` command; render it as a native
  // toast attributed to this app (never the local Windows account).
  const decoded = decodeNotifyMarker(encoded)
  if (!decoded) {
    recordAppEvent('error', 'agent', 'Malformed notify_user marker from agent')
    return
  }
  try {
    new Notification({
      title: decoded.title,
      body: decoded.message,
      // notify_user is an operator pinging the person at the device, so
      // it must not auto-dismiss after the ~5s default. `timeoutType:
      // 'never'` keeps the toast on screen until it is explicitly
      // dismissed (supported on Windows and Linux).
      timeoutType: 'never',
    }).show()
  } catch {
    // Notifications may be unavailable on some platforms; ignore.
  }
}

function handleAgentStdoutLine(line: string, logFile: string | null): void {
  const markerParts = line.trim().split(/\s+/)
  if (handleAgentMarker(markerParts)) return
  safeLog(`[agent] ${line}`)
  appendDeviceLog(logFile, 'agent', line)
}

function cleanupUnpairedFiles(): void {
  // Best-effort cleanup, mirroring the local unpair flow.
  try {
    if (fs.existsSync(AGENT_DIR)) fs.rmSync(AGENT_DIR, { recursive: true, force: true })
  } catch { /* ignore */ }
  try {
    if (fs.existsSync(EMULATOR_DIR)) {
      for (const entry of fs.readdirSync(EMULATOR_DIR)) {
        if (entry.endsWith('.json')) {
          try { fs.unlinkSync(path.join(EMULATOR_DIR, entry)) } catch { /* ignore */ }
        }
      }
    }
  } catch { /* ignore */ }
}

function handleAgentUnpairedExit(child: ChildProcess): void {
  agentUnpaired = false
  recordAppEvent('info', 'agent', 'Device agent stopped (unpaired)')
  if (agentProcess === child) agentProcess = null
  agentSupervisor.markIntentionalStop()
  cleanupUnpairedFiles()
  agentRuntimeHooks.notifyDeviceUnpaired()
}

function handleAgentExitDecision(decision: ReturnType<AgentSupervisor['onExit']>): void {
  if (decision.kind === 'restart') {
    recordAppEvent('error', 'agent', 'Device agent exited unexpectedly; restarting')
    startAgentProcess()
    return
  }
  if (decision.kind !== 'crash-loop-limit') return
  recordAppEvent('error', 'agent', 'Device agent crash loop detected; retrying after cooldown')
  // A broken agent should not stay down forever: reset the budget after a
  // cooldown and try once more, so a transient outage self-recovers.
  setTimeout(() => {
    if (agentProcess) return // already running again
    recordAppEvent('info', 'agent', 'Crash-loop cooldown elapsed; retrying agent')
    agentSupervisor.resetCrashLoop()
    startAgentProcess()
  }, CRASH_LOOP_COOLDOWN_MS)
}

function handleAgentUnexpectedExit(child: ChildProcess, code: number | null): void {
  recordAppEvent(code === 0 ? 'info' : 'error', 'agent', `Device agent exited with code ${code ?? 'unknown'}`)
  // A stale child (superseded by a newer agent) must not drive a restart.
  if (agentProcess !== child) return
  agentProcess = null
  handleAgentExitDecision(agentSupervisor.onExit())
}

function handleAgentExit(child: ChildProcess, code: number | null): void {
  safeLog(`[agent] exited with code ${code}`)
  // A `restart_agent` command exits with a reserved code so we can respawn
  // cleanly without counting it against the crash-loop budget. See the
  // RESTART_AGENT_EXIT_CODE constant above (kept in sync with command_poller.py).
  if (code === RESTART_AGENT_EXIT_CODE) {
    recordAppEvent('info', 'agent', 'Device agent restarted on request')
    if (agentProcess === child) agentProcess = null
    agentSupervisor.resetCrashLoop()
    startAgentProcess()
    return
  }
  if (code === UNPAIRED_EXIT_CODE || agentUnpaired) {
    handleAgentUnpairedExit(child)
    return
  }
  handleAgentUnexpectedExit(child, code)
}

export function startAgentProcess(): boolean {
  // Under the Windows service the agent is already running at boot and owns its
  // own lifetime; spawning a second one would double the heartbeat stream. The
  // IPC executor is the app's only job in that mode.
  if (agentServiceRunning()) {
    writeAgentConfig({ serviceMode: true })
    startServiceCommandExecutor()
    return true
  }
  const configPath = writeAgentConfig()
  if (!configPath) return false
  if (agentProcess) return true

  const credentials = readCredentialsFile()
  const deviceSlug = credentials.device_name || credentials.device_id || 'agent'
  const logFile = deviceLogFile(deviceSlug, 'agent')

  const agentBinary = packagedBinary('homepot-agent')
  const projectRoot = getProjectRoot()
  const pythonExe = findPython(projectRoot)

  // Packaged apps ship a frozen `homepot-agent` binary (extraResource); dev /
  // unpackaged runs fall back to launching Python from the checkout.
  const child = agentBinary
    ? spawn(agentBinary, [], {
        env: {
          ...process.env,
          HOMEPOT_AGENT_CONFIG: configPath,
          HOMEPOT_AGENT_HEARTBEAT: '1',
        },
        stdio: ['ignore', 'pipe', 'pipe'],
      })
    : spawn(pythonExe, ['-u', '-m', 'homepot.agent.real_device_agent'], {
        cwd: projectRoot,
        env: {
          ...process.env,
          PYTHONPATH: path.join(projectRoot, 'backend', 'src'),
          HOMEPOT_AGENT_CONFIG: configPath,
          HOMEPOT_AGENT_HEARTBEAT: '1',
        },
        stdio: ['ignore', 'pipe', 'pipe'],
      })
  agentProcess = child
  lastAgentHeartbeat = Date.now()
  agentHeartbeatSeen = false

  // A freshly-spawned agent is expected to keep running; if it exits without
  // an explicit stop, treat that as a crash and restart it.
  agentSupervisor.resetIntentionalStop()

  child.stdout?.on('data', (data: Buffer) => {
    for (const line of data.toString().split('\n').filter(Boolean)) {
      handleAgentStdoutLine(line, logFile)
    }
  })
  child.stderr?.on('data', (data: Buffer) => {
    for (const line of data.toString().split('\n').filter(Boolean)) {
      safeError(`[agent:err] ${line}`)
      appendDeviceLog(logFile, 'agent:err', line)
    }
  })
  child.on('error', (error) => {
    recordAppEvent('error', 'agent', `Device agent process error: ${error.message}`)
  })
  child.on('exit', (code) => {
    handleAgentExit(child, code)
  })

  recordAppEvent('info', 'agent', 'Device agent started')
  return true
}

function markAgentIntentionalStop(): void {
  try {
    writeCleanShutdownMarker()
  } catch (error) {
    recordAppEvent(
      'warning',
      'agent',
      `Could not write agent clean-shutdown marker (${cleanShutdownMarkerPath()}): ${String(error)}`,
    )
  }
}

export function killAgent(): void {
  if (!agentProcess) return
  recordAppEvent('info', 'agent', 'Stopping device agent')
  agentSupervisor.markIntentionalStop()
  // On Windows Node terminates child processes rather than delivering SIGTERM,
  // so the Python agent cannot write its own marker before an intentional stop.
  markAgentIntentionalStop()
  const processToKill = agentProcess
  try {
    processToKill.kill('SIGTERM')
    agentProcess = null
    if (!processToKill.killed) {
      setTimeout(() => {
        try { processToKill.kill('SIGKILL') } catch { /* ignore */ }
      }, AGENT_SHUTDOWN_GRACE_MS)
    }
  } catch {
    agentProcess = null
  }
}

export async function startDeviceAgentIfProvisioned(): Promise<void> {
  const credentials = readCredentialsFile()
  if (!credentials.device_id || !credentials.api_key) return
  // Emulated devices keep using the emulator process instead.
  if (credentials.enrollment_method === 'emulated') return
  // Windows: make sure the boot-time service exists before deciding how to run
  // the agent. Installing it only after spawning a child would leave two agents
  // heartbeating until the next launch.
  if (!agentServiceRunning()) {
    await ensureAgentService()
  }
  // Boot-time service model: the service-owned agent is already running, so the
  // app only writes the service-mode config and drains its command queue.
  if (agentServiceRunning()) {
    const configPath = writeAgentConfig({ serviceMode: true })
    recordAppEvent(
      'info',
      'agent',
      configPath
        ? 'HomepotAgent service is running; using the service-owned agent over IPC'
        : 'HomepotAgent service is running but the agent config could not be written',
    )
    startServiceCommandExecutor()
    return
  }
  // App-launch start is a fresh start, not an automatic crash-restart.
  agentSupervisor.resetCrashLoop()
  startAgentProcess()
}

/**
 * Wake the running child agent after a host resume or network change.
 *
 * On macOS/Linux the agent registers a SIGUSR1 handler that runs its wake
 * callback (resetting stale HTTP keep-alive connections) and wakes heartbeat,
 * command-poll, and retry-flush loops immediately. Windows has no SIGUSR1;
 * the service-owned or child agent relies on its polling loops and WNS push
 * channel for wake and recovery after resume or network changes.
 */
export function wakeAgent(reason: string): boolean {
  if (agentServiceRunning()) {
    if (process.platform !== 'darwin') return false
    if (wakeServiceAgent()) {
      recordAppEvent('info', 'agent', `Device agent wake signal sent after ${reason}`)
      return true
    }
    recordAppEvent('warning', 'agent', `Device agent wake signal failed after ${reason}`)
    return false
  }
  if (!agentProcess) return false
  lastAgentHeartbeat = Date.now()
  if (process.platform === 'win32') return false
  try {
    const signalled = agentProcess.kill('SIGUSR1')
    if (signalled) {
      recordAppEvent('info', 'agent', `Device agent wake signal sent after ${reason}`)
      return true
    }
  } catch (error) {
    recordAppEvent('warning', 'agent', `Device agent wake signal failed after ${reason}: ${String(error)}`)
    return false
  }
  recordAppEvent('warning', 'agent', `Device agent wake signal unavailable after ${reason}`)
  return false
}

/**
 * Pause the hang watchdog during system sleep and reset its deadline on resume
 * before signalling the agent, so a long sleep is never mistaken for a hang.
 */
export function handleSystemSuspend(): void {
  systemSuspended = true
  recordAppEvent('info', 'agent', 'System suspend detected; pausing agent hang watchdog')
}

export function handleSystemResume(): void {
  systemSuspended = false
  lastAgentHeartbeat = Date.now()
  recordAppEvent('info', 'agent', 'System resumed; checking device agent')
  if (!wakeAgent('system-resume')) {
    const credentials = readCredentialsFile()
    if (credentials.device_id && credentials.api_key && credentials.enrollment_method !== 'emulated') {
      startAgentProcess()
    }
  }
}

// Watchdog for the agent child process: a crashed agent is caught by the exit
// handler, but a hung agent never exits. This timer SIGKILLs it after the
// heartbeat has been silent for AGENT_HANG_TIMEOUT_MS, and the exit handler
// then restarts it through the crash-loop supervisor.
export function startAgentHangWatcher(): void {
  setInterval(() => {
    if (systemSuspended) return
    if (!agentProcess) return
    if (Date.now() - lastAgentHeartbeat <= AGENT_HANG_TIMEOUT_MS) return
    recordAppEvent('error', 'agent', 'Device agent appears hung (no heartbeat); force-restarting')
    const hung = agentProcess
    try {
      hung.kill('SIGKILL') // a stuck event loop cannot ignore this
    } catch {
      /* already gone; the exit handler will deal with it */
    }
  }, 10_000)
}
