import { app, BrowserWindow, ipcMain, Tray, Menu, nativeImage, Notification, powerMonitor } from 'electron'
import { autoUpdater } from 'electron-updater'
import path from 'node:path'
import fs from 'node:fs'
import os from 'node:os'
import { spawn, execFile, execFileSync, type ChildProcess } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { promisify } from 'node:util'
import { fileURLToPath } from 'node:url'
import { AgentSupervisor, AGENT_SHUTDOWN_GRACE_MS } from './agentSupervisor'
import { cleanShutdownMarkerPath, writeCleanShutdownMarker } from './agentLifecycle'
import { NOTIFY_USER_MARKER, decodeNotifyMarker } from './notifyMarker'
import { appLogFilePath, deviceLogsDir } from './runtimePaths'
import {
  isLinuxAutostartEnabled,
  setLinuxAutostart,
  syncLinuxAutostartExecutable,
  type LinuxAutostartEnvironment,
} from './launchAtLogin'
import {
  posixElevationState,
  type PosixElevationState,
} from './elevationState'
import {
  extractPendingCommands,
  pendingCommandId,
  planServiceCommand,
  type PendingServiceCommand,
} from './serviceCommands'

const __dirname = path.dirname(fileURLToPath(import.meta.url))

const CREDENTIALS_DIR = path.join(os.homedir(), '.homepot')
const CREDENTIALS_FILE = path.join(CREDENTIALS_DIR, 'credentials')
const IDENTITY_FILE = path.join(CREDENTIALS_DIR, 'identity')
const EMULATOR_DIR = path.join(CREDENTIALS_DIR, 'emulators')

// The agent identity (config with device_id/api_key/backend_url) must be
// machine-readable so a Windows service running as SYSTEM can read it at boot,
// before any user logs in. On Windows it lives in %PROGRAMDATA%\Homepot;
// elsewhere it stays in the user's home directory.
const AGENT_ROOT =
  process.platform === 'win32' && process.env.PROGRAMDATA
    ? path.join(process.env.PROGRAMDATA, 'Homepot')
    : CREDENTIALS_DIR
const AGENT_DIR = path.join(AGENT_ROOT, 'agent')
const AGENT_CONFIG_FILE = path.join(AGENT_DIR, 'agent-config.json')
// Stable bearer token for the agent's localhost IPC. It is written into the
// agent config so the service-owned agent (started at boot) and this app share
// one value; a per-run token would be unknowable to the app.
const AGENT_IPC_TOKEN_FILE = path.join(AGENT_DIR, 'ipc-token')
// Boot-time service identity. Keep the service name in sync with
// `_svc_name_` in backend/utils/homepot_agent_service_frozen.py and the port
// with the agent's `ipc_port` default.
const AGENT_SERVICE_NAME = 'HomepotAgent'
// The SYSTEM scheduled task that runs `homepot-ctl.ps1 execute-request`
// (shared with the agent's elevation path).
const ELEVATION_TASK_NAME = 'HOMEPOT-Elevation'
const AGENT_IPC_HOST = '127.0.0.1'
const AGENT_IPC_PORT = 8765
// How often the app drains the agent's IPC command queue in service mode.
const AGENT_IPC_POLL_INTERVAL_MS = 5000
// How long a service state query is reused, so the executor's frequent checks
// do not spawn a process every cycle.
const AGENT_SERVICE_STATE_TTL_MS = 15000
const MAX_APP_LOG_ENTRIES = 15
const hasSingleInstanceLock = app.requestSingleInstanceLock()

// stdout/stderr may be a pipe (or socket) whose reader has already gone away
// when the app is launched with output redirected — e.g. previewing from a
// terminal that has exited. Node reports a write to the closed end with
// EPIPE/EIO, and unless the stream carries an 'error' listener that becomes an
// uncaught exception killing the whole app. It crashed device setup via the
// agent/emulator log forwarders (write EIO inside console.error).
process.stdout.on('error', () => {})
process.stderr.on('error', () => {})

/**
 * console.log/error while guarding for a broken pipe. The 'error' listener
 * above catches async stream errors; a failed write can also throw
 * synchronously inside console itself, so a try/catch makes it impossible for
 * output plumbing to take the app down. Best-effort only.
 */
function safeLog(message: string): void {
  try {
    console.log(message)
  } catch {
    // Broken/closed console; never crash the app because of it.
  }
}

function safeError(message: string): void {
  try {
    console.error(message)
  } catch {
    // Broken/closed console; never crash the app because of it.
  }
}

let mainWindow: BrowserWindow | null = null
let tray: Tray | null = null
// Set once a genuine quit (Cmd+Q / app.quit) is in progress so the window
// close-to-tray handler below does not swallow it.
let isQuitting = false
let emulatorProcess: ChildProcess | null = null
let emulatorDeviceId: string | null = null
let agentProcess: ChildProcess | null = null
let agentUnpaired = false
// Restarts the agent on an unexpected exit (crash) with crash-loop backoff,
// and never resurrects it after an intentional stop (unpair / re-enrol / quit).
const agentSupervisor = new AgentSupervisor()
// Recent stderr lines from the emulator process, surfaced in the setup error
// when the emulator fails to start (e.g. missing python/httpx).
let emulatorStderr: string[] = []

// --- Auto-update state (electron-updater packaged / git source) -------------
type BuildMode = 'packaged' | 'source' | 'none'

type UpdateState =
  | { kind: 'idle'; channel?: BuildMode }
  | { kind: 'checking'; channel?: BuildMode }
  | { kind: 'available'; version: string; detail?: string; channel: 'packaged' | 'source' }
  | { kind: 'not-available'; detail?: string }
  | { kind: 'downloading'; percent: number }
  | { kind: 'updating'; detail?: string }
  | { kind: 'downloaded'; version: string; detail?: string }
  | { kind: 'error'; message: string }
  | { kind: 'disabled'; reason?: string }

type SourceUpdateInfo = {
  mode: 'source'
  root: string
  branch: string
  headSha: string
  behindCount: number
  aheadCount: number
  dirty: boolean
  fetchSucceeded: boolean
  latestTag: string | null
  currentTag: string | null
  error: string | null
}

let updateState: UpdateState = { kind: 'idle' }
let lastCheckedAt: string | null = null

// Update detection cadence. The feed is a small latest*.yml, so polling often
// is cheap; the point is to surface a release within minutes, not hours.
const UPDATE_INITIAL_DELAY_MS = 5_000
const UPDATE_POLL_INTERVAL_MS = 10 * 60 * 1000
const UPDATE_FOCUS_MIN_GAP_MS = 2 * 60 * 1000

// Coalesce overlapping checks (launch timer, focus, Settings mount, resume)
// onto one in-flight promise: electron-updater rejects a second concurrent
// check, and callers should not have to care.
let updateCheckInFlight: Promise<Record<string, unknown>> | null = null

// The version known to be available, kept separately from updateState so a
// brief `checking` state does not make the tray indicator flicker off.
let availableUpdateVersion: string | null = null

// Last tray/badge representation applied, so download-progress events do not
// rebuild the tray menu on every percentage point.
let trayIndicatorKey = ''

// When true, a one-shot update (app:updateNow) is in flight: once an update is
// available it is downloaded, and once downloaded it is installed immediately.
// The background auto-check never sets this, so it stays check-only.
let installOnDownload = false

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

let lastAgentHeartbeat = 0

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

// True while a rollback to the `previous` channel is in flight, so the update
// lifecycle handlers can restore the default channel once it settles.
let rollingBack = false

// Command id (if any) of the in-flight `update_app` / `rollback_app` command
// triggered via the agent's stdout marker. When set, the lifecycle handlers
// report the terminal outcome back to the backend so the command log reflects
// success/failure instead of the initial "initiated" acknowledgement.
let pendingUpdateCommandId: string | undefined

// The app updates through electron-updater when packaged; when run from a git
// checkout (the rollout model for managed machines) updates come from the repo
// itself. 'none' means neither channel is usable, so the UI reports disabled.
function updateMode(): BuildMode {
  if (app.isPackaged) return 'packaged'
  const root = getProjectRoot()
  if (root && fs.existsSync(path.join(root, '.git'))) return 'source'
  return 'none'
}

function updaterConfigured(): boolean {
  // electron-updater is only usable in a packaged app that ships app-update.yml.
  return app.isPackaged
}

// Restore the default `latest` channel after a rollback attempt. The `channel`
// setter rejects `null` once a channel has been set and always flips
// `allowDowngrade` to true, so set a valid channel name and then disable
// downgrades explicitly. Without this a later normal check could keep reading
// `previous.yml` and silently downgrade.
function resetUpdaterChannel(): void {
  rollingBack = false
  autoUpdater.channel = 'latest'
  autoUpdater.allowDowngrade = false
  autoUpdater.disableDifferentialDownload = false
}

// Report the terminal outcome of an `update_app` / `rollback_app` command back
// to the backend so the command log reflects success/failure instead of the
// initial "initiated" acknowledgement. Device credentials are used, so the
// backend's device-authenticated status endpoint accepts it directly.
async function reportCommandResult(
  commandId: string | undefined,
  status: 'completed' | 'failed',
  result: Record<string, unknown>,
): Promise<void> {
  if (!commandId) return
  const credentials = readCredentialsFile()
  const deviceId = credentials.device_id
  const apiKey = credentials.api_key
  if (!deviceId || !apiKey) return
  const backendUrl = resolveBackendUrl(credentials)
  // backend_url is stored without the /api/v1 prefix (the setup wizard strips
  // it), and the Python agent prepends it when building request paths. This
  // function must do the same or the PUT lands on a frontend route and the
  // backend rejects it (HTTP 405), silently dropping the enriched outcome.
  const url = `${backendUrl}/api/v1/devices/${commandId}/status`
  const body = JSON.stringify({ status, result })
  const headers = {
    'Content-Type': 'application/json',
    'X-Device-ID': deviceId,
    'X-API-Key': apiKey,
  }
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const res = await fetch(url, { method: 'PUT', headers, body })
      if (res.ok) return
      recordAppEvent('warning', 'updater', `Command result report HTTP ${res.status} (attempt ${attempt + 1})`)
    } catch (err) {
      recordAppEvent('warning', 'updater', `Command result report failed (attempt ${attempt + 1}): ${String(err)}`)
    }
    await new Promise((resolve) => setTimeout(resolve, 500 * (attempt + 1)))
  }
}

function sendUpdateStatus(): void {
  const payload: Record<string, unknown> = {
    state: updateState,
    currentVersion: app.getVersion(),
    mode: updateMode(),
    lastCheckedAt,
  }
  for (const win of BrowserWindow.getAllWindows()) {
    win.webContents.send('app:update:status', payload)
  }
  refreshUpdateIndicators()
}

function setupAutoUpdater(): void {
  if (!updaterConfigured() || (autoUpdater as unknown as { __wired?: boolean }).__wired) {
    return
  }
  ;(autoUpdater as unknown as { __wired: boolean }).__wired = true

  autoUpdater.autoDownload = false

  autoUpdater.on('checking-for-update', () => {
    updateState = { kind: 'checking', channel: 'packaged' }
    sendUpdateStatus()
  })

  autoUpdater.on('update-available', (info) => {
    availableUpdateVersion = info.version
    updateState = { kind: 'available', version: info.version, channel: 'packaged' }
    sendUpdateStatus()
    recordAppEvent(
      'info',
      'updater',
      rollingBack
        ? `Previous version v${info.version} available`
        : `Update available v${info.version}`,
    )
    if (installOnDownload) {
      // One-shot: proceed straight to download; the downloader then auto-installs.
      updateState = { kind: 'downloading', percent: 0 }
      sendUpdateStatus()
      autoUpdater.downloadUpdate()
      return
    }
    try {
      new Notification({
        title: 'HOMEPOT Agent update available',
        body: `Version ${info.version} is ready to download.`,
      }).show()
    } catch {
      // Notifications may be unavailable on some platforms; ignore.
    }
  })

  autoUpdater.on('update-not-available', () => {
    const wasRollingBack = rollingBack
    const cmdId = pendingUpdateCommandId
    installOnDownload = false
    if (rollingBack) resetUpdaterChannel()
    pendingUpdateCommandId = undefined
    availableUpdateVersion = null
    updateState = { kind: 'not-available' }
    sendUpdateStatus()
    recordAppEvent(
      'info',
      'updater',
      wasRollingBack
        ? 'No previous version available to roll back to'
        : 'Update not available',
    )
    if (cmdId) {
      void reportCommandResult(
        cmdId,
        'completed',
        {
          message: wasRollingBack
            ? 'no previous version available to roll back to'
            : 'no update available',
        },
      )
    }
  })

  autoUpdater.on('download-progress', (progress) => {
    updateState = { kind: 'downloading', percent: Math.round(progress.percent) }
    sendUpdateStatus()
  })

  autoUpdater.on('update-downloaded', (info) => {
    availableUpdateVersion = info.version
    updateState = { kind: 'downloaded', version: info.version }
    sendUpdateStatus()
    recordAppEvent('info', 'updater', `Update downloaded v${info.version}`)
    if (installOnDownload) {
      const cmdId = pendingUpdateCommandId
      pendingUpdateCommandId = undefined
      recordAppEvent(
        'info',
        'updater',
        rollingBack
          ? 'Restarting to install the previous version'
          : 'Restarting to install the update',
      )
      if (cmdId) {
        // Report the terminal outcome before restarting, so the command log
        // reflects the download rather than the initial "initiated" ack.
        void reportCommandResult(
          cmdId,
          'completed',
          {
            message: rollingBack
              ? 'update downloaded; restarting to install previous version'
              : 'update downloaded; restarting to install',
          },
        ).then(() => {
          void prepareAndQuitAndInstall()
        })
        return
      }
      void prepareAndQuitAndInstall()
      return
    }
    try {
      new Notification({
        title: 'HOMEPOT Agent update ready',
        body: `Version ${info.version} has been downloaded. Restart to finish installing.`,
      }).show()
    } catch {
      // Notifications may be unavailable on some platforms; ignore.
    }
  })

  autoUpdater.on('error', (err) => {
    const cmdId = pendingUpdateCommandId
    installOnDownload = false
    if (rollingBack) resetUpdaterChannel()
    pendingUpdateCommandId = undefined
    const raw = String(err instanceof Error ? err.message : err)
    const message = friendlyUpdateError(raw)
    updateState = recoverFromDownloadError(message)
    sendUpdateStatus()
    recordAppEvent('error', 'updater', `Update error: ${raw}`)
    if (cmdId) {
      void reportCommandResult(cmdId, 'failed', { message })
    }
  })
}

// Map electron-updater's raw (and often verbose) error messages to short,
// actionable text for the UI. The raw message is still recorded in the app
// event log for debugging.
function friendlyUpdateError(message: string): string {
  const m = message.toLowerCase()
  if (m.includes('403') || m.includes('forbidden')) {
    return 'Update feed unavailable (access denied). The downloads may not be published yet.'
  }
  if (
    m.includes('404') ||
    m.includes('not found') ||
    m.includes('err_updater_channel_file_not_found') ||
    m.includes('cannot find channel')
  ) {
    return 'No update feed found. The server may not have published this release yet.'
  }
  if (
    m.includes('enotfound') ||
    m.includes('econnrefused') ||
    m.includes('etimedout') ||
    m.includes('econnreset') ||
    m.includes('network') ||
    m.includes('timeout') ||
    m.includes('socket hang up')
  ) {
    return 'Could not reach the update server. Check your network connection.'
  }
  if (message.length > 200) {
    return `${message.slice(0, 197)}...`
  }
  return message
}

// If a download error aborts an in-progress download, settle back to idle so
// the UI can start a fresh check; otherwise surface a terminal error state.
function recoverFromDownloadError(message: string): UpdateState {
  if (updateState.kind === 'downloading') {
    return { kind: 'idle' }
  }
  return { kind: 'error', message }
}

// --- Update check (shared by IPC handler and auto-check) ---------------------

function performUpdateCheck(): Promise<Record<string, unknown>> {
  if (updateCheckInFlight) return updateCheckInFlight
  updateCheckInFlight = doPerformUpdateCheck().finally(() => {
    updateCheckInFlight = null
  })
  return updateCheckInFlight
}

async function doPerformUpdateCheck(): Promise<Record<string, unknown>> {
  lastCheckedAt = new Date().toISOString()
  const mode = updateMode()
  const currentVersion = app.getVersion()

  if (mode === 'source') {
    updateState = { kind: 'checking', channel: 'source' }
    sendUpdateStatus()
    const info = await sourceUpdateInfo()
    if (info.behindCount > 0) {
      const version = info.latestTag ?? `+${info.behindCount} commit${info.behindCount === 1 ? '' : 's'}`
      const detail = sourceDetail(info)
      availableUpdateVersion = version
      updateState = { kind: 'available', version, detail, channel: 'source' }
      sendUpdateStatus()
      recordAppEvent('info', 'updater', `Source update available (${detail})`)
      return { mode, status: 'available', currentVersion, version, detail, info }
    }
    if (!info.fetchSucceeded) {
      const message = info.error ?? 'Could not reach the update source'
      updateState = { kind: 'error', message }
      sendUpdateStatus()
      return { mode, status: 'error', currentVersion, message, info }
    }
    const detail = `Up to date with origin/${info.branch}${info.dirty ? ' · working tree has uncommitted changes' : ''}`
    availableUpdateVersion = null
    updateState = { kind: 'not-available', detail }
    sendUpdateStatus()
    return { mode, status: 'not-available', currentVersion, detail, info }
  }

  setupAutoUpdater()
  const usable = updaterConfigured()
  if (!usable) {
    const reason =
      mode === 'none'
        ? 'This build was neither installed from a package nor run from a source checkout'
        : 'Automatic updates are not enabled for this build'
    updateState = { kind: 'disabled', reason }
    sendUpdateStatus()
    return { mode, status: 'disabled', currentVersion, message: reason }
  }
  try {
    updateState = { kind: 'checking', channel: 'packaged' }
    sendUpdateStatus()
    await autoUpdater.checkForUpdates()
    sendUpdateStatus()
    return { mode, status: 'checking', currentVersion }
  } catch (err) {
    const message = friendlyUpdateError(String(err instanceof Error ? err.message : err))
    recordAppEvent('error', 'updater', `Update check failed: ${String(err instanceof Error ? err.message : err)}`)
    updateState = { kind: 'error', message }
    sendUpdateStatus()
    return { mode, status: 'error', currentVersion, message }
  }
}

async function runAutoUpdateCheck(): Promise<void> {
  try {
    await performUpdateCheck()
  } catch (err) {
    recordAppEvent('error', 'updater', `Auto update check failed: ${String(err)}`)
  }
}

/** Run a background check unless one is in flight or the last one is recent. */
function maybeRunAutoUpdateCheck(minGapMs: number): void {
  if (updateCheckInFlight) return
  const last = lastCheckedAt ? Date.parse(lastCheckedAt) : 0
  if (Number.isFinite(last) && Date.now() - last < minGapMs) return
  void runAutoUpdateCheck()
}

function scheduleAutoUpdateChecks(): void {
  // Check shortly after launch, then on a short interval. The Settings page
  // and window focus also trigger a throttled check, so a release published
  // while the app is open shows up within minutes instead of hours.
  setTimeout(() => {
    void runAutoUpdateCheck()
  }, UPDATE_INITIAL_DELAY_MS)
  setInterval(() => {
    void runAutoUpdateCheck()
  }, UPDATE_POLL_INTERVAL_MS)

  // A machine that was asleep can be hours stale; re-check when it wakes.
  powerMonitor.on('resume', () => {
    void runAutoUpdateCheck()
  })
  powerMonitor.on('unlock-screen', () => {
    maybeRunAutoUpdateCheck(UPDATE_FOCUS_MIN_GAP_MS)
  })
}

// --- Source (git) update helpers -------------------------------------------

async function runGit(args: string[], opts: { cwd: string; timeout?: number }): Promise<string> {
  const { stdout } = await execFileAsync('git', args, {
    cwd: opts.cwd,
    timeout: opts.timeout ?? 30000,
    maxBuffer: 16 * 1024 * 1024,
  })
  return String(stdout ?? '').trim()
}

/** Run a git command tolerantly; returns ``null`` when it fails. */
async function tryGit(args: string[], cwd: string): Promise<string | null> {
  try {
    return await runGit(args, { cwd })
  } catch {
    return null
  }
}

function gitErrorMessage(err: unknown): string {
  const message = err instanceof Error ? err.message : String(err)
  return message.split('\n').filter(Boolean).join(' ').slice(0, 600)
}

function sourceRepoRoot(): string {
  const root = getProjectRoot()
  if (!root) throw new Error('Could not resolve the source checkout')
  return root
}

function sourceAppDir(): string {
  return path.join(sourceRepoRoot(), 'user_app')
}

async function sourceUpdateInfo(): Promise<SourceUpdateInfo> {
  const root = sourceRepoRoot()
  const result: SourceUpdateInfo = {
    mode: 'source',
    root,
    branch: '?',
    headSha: '?',
    behindCount: 0,
    aheadCount: 0,
    dirty: false,
    fetchSucceeded: false,
    latestTag: null,
    currentTag: null,
    error: null,
  }

  let fetchSucceeded = false
  let fetchError: string | null = null
  try {
    await runGit(['fetch', '--tags', 'origin'], { cwd: root, timeout: 60000 })
    fetchSucceeded = true
  } catch (err) {
    fetchError = `Could not reach the origin to check for updates (${gitErrorMessage(err)})`
  }
  result.fetchSucceeded = fetchSucceeded
  result.branch = (await tryGit(['rev-parse', '--abbrev-ref', 'HEAD'], root)) ?? '?'
  result.headSha = (await tryGit(['rev-parse', '--short', 'HEAD'], root)) ?? '?'
  result.currentTag = await tryGit(['describe', '--tags', '--exact-match', 'HEAD'], root)
  const tags = await tryGit(['tag', '--list', '--sort=-version:refname'], root)
  result.latestTag = tags ? tags.split('\n')[0] || null : null
  result.dirty = Boolean(await tryGit(['status', '--porcelain'], root))

  const upstream = await tryGit(['rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{u}'], root)
  const base = upstream ?? 'origin/HEAD'
  const ahead = await tryGit(['rev-list', '--count', `${base}..HEAD`], root)
  const behind = await tryGit(['rev-list', '--count', `HEAD..${base}`], root)
  result.aheadCount = Number.parseInt(ahead ?? '0', 10)
  result.behindCount = Number.parseInt(behind ?? '0', 10)

  if (!fetchSucceeded) result.error = fetchError
  return result
}

function sourceDetail(info: SourceUpdateInfo): string {
  const parts: string[] = [
    `${info.behindCount} commit${info.behindCount === 1 ? '' : 's'} behind origin/${info.branch}`,
  ]
  if (info.aheadCount > 0) parts.push(`${info.aheadCount} local commit(s) ahead`)
  if (info.dirty) parts.push('working tree has uncommitted changes')
  return parts.join(' · ')
}

async function applySourceUpdate(): Promise<
  { status: 'downloaded'; version: string; detail: string } | { status: 'error'; message: string }
> {
  const root = sourceRepoRoot()
  const appDir = sourceAppDir()
  const branch = (await tryGit(['rev-parse', '--abbrev-ref', 'HEAD'], root)) ?? 'main'
  const stage = (detail: string) => {
    updateState = { kind: 'updating', detail }
    sendUpdateStatus()
  }
  try {
    stage('Stopping device processes…')
    killEmulator()
    killAgent()

    stage(`Pulling origin/${branch}…`)
    await runGit(['pull', '--ff-only', 'origin', branch], { cwd: root, timeout: 180000 })

    // Keep dependencies current when the pulled revision changed them.
    if (fs.existsSync(path.join(appDir, 'package-lock.json'))) {
      stage('Installing dependencies…')
      await execFileAsync('npm', ['install', '--no-audit', '--no-fund', '--prefer-offline'], {
        cwd: appDir,
        timeout: 300000,
        maxBuffer: 16 * 1024 * 1024,
      })
    }

    stage('Rebuilding the app…')
    const viteBin = path.join(
      appDir,
      'node_modules',
      '.bin',
      process.platform === 'win32' ? 'vite.cmd' : 'vite',
    )
    await execFileAsync(viteBin, ['build'], {
      cwd: appDir,
      timeout: 600000,
      maxBuffer: 16 * 1024 * 1024,
      env: { ...process.env, VITE_ELECTRON: 'true' },
    })

    const info = await sourceUpdateInfo()
    const version = info.latestTag ?? `source @ ${info.headSha}`
    const detail = 'Source updated — restart to apply'
    updateState = { kind: 'downloaded', version, detail }
    sendUpdateStatus()
    return { status: 'downloaded', version, detail }
  } catch (err) {
    const message = `Source update failed: ${gitErrorMessage(err)}`
    recordAppEvent('error', 'updater', message)
    updateState = { kind: 'error', message }
    sendUpdateStatus()
    return { status: 'error', message }
  }
}

function restartToApplySourceUpdate(): { status: 'installing' } {
  recordAppEvent('info', 'updater', 'Restarting to apply the source update')
  killEmulator()
  killAgent()
  app.relaunch()
  app.exit(0)
  return { status: 'installing' }
}

interface EmulatorFileConfig {
  emulator_type?: string
  device_name?: string
  os_details?: string
}

interface EmulatorProfile {
  emulator_type: string
  os_details: string
  device_type: string
  mock_mac: string
}

const EMULATOR_PROFILES: Record<string, EmulatorProfile> = {
  linux_pos: { emulator_type: 'linux_pos', os_details: 'Linux 6.8.0 (Debian 12)', device_type: 'pos_terminal', mock_mac: '02:42:ac:11:00:02' },
  android_pos: { emulator_type: 'android_pos', os_details: 'Android 14', device_type: 'pos_terminal', mock_mac: '02:42:ac:11:00:03' },
  windows_pos: { emulator_type: 'windows_pos', os_details: 'Windows 11', device_type: 'pos_terminal', mock_mac: '02:42:ac:11:00:04' },
  macos_pos: { emulator_type: 'macos_pos', os_details: 'macOS 14', device_type: 'pos_terminal', mock_mac: '02:42:ac:11:00:05' },
  ios_pos: { emulator_type: 'ios_pos', os_details: 'iOS 17', device_type: 'tablet', mock_mac: '02:42:ac:11:00:06' },
}

function emulatorProfile(emulatorType: string): EmulatorProfile {
  return EMULATOR_PROFILES[emulatorType] ?? EMULATOR_PROFILES.linux_pos
}

function inferEmulatorType(osDetails?: string): string {
  const value = (osDetails ?? '').toLowerCase()
  if (value.includes('android')) return 'android_pos'
  if (value.includes('windows')) return 'windows_pos'
  if (value.includes('mac')) return 'macos_pos'
  if (value.includes('ios')) return 'ios_pos'
  return 'linux_pos'
}

interface AppLogEntry {
  id: string
  timestamp: string
  level: 'info' | 'warning' | 'error'
  category: string
  message: string
}

function getAppLogFile(): string {
  // Windows: %PROGRAMDATA%\\Homepot. Packaged Linux/macOS: ~/Homepot, matching
  // the agent data directory so collect_support_bundle includes it. Source/dev
  // runs keep Electron's userData directory.
  return appLogFilePath({
    platform: process.platform,
    programData: process.env.PROGRAMDATA,
    home: os.homedir(),
    userData: app.getPath('userData'),
    packaged: app.isPackaged,
  })
}

function readAppLog(): AppLogEntry[] {
  try {
    const data = JSON.parse(fs.readFileSync(getAppLogFile(), 'utf-8'))
    return Array.isArray(data) ? data.slice(-MAX_APP_LOG_ENTRIES) : []
  } catch {
    return []
  }
}

function recordAppEvent(level: AppLogEntry['level'], category: string, message: string): void {
  try {
    const logFile = getAppLogFile()
    fs.mkdirSync(path.dirname(logFile), { recursive: true, mode: 0o700 })
    const entries = [
      ...readAppLog(),
      {
        id: crypto.randomUUID(),
        timestamp: new Date().toISOString(),
        level,
        category,
        message,
      },
    ].slice(-MAX_APP_LOG_ENTRIES)
    fs.writeFileSync(logFile, JSON.stringify(entries, null, 2), { mode: 0o600 })
    fs.chmodSync(logFile, 0o600)
  } catch (error) {
    safeError(`[app-log] Failed to write event: ${String(error)}`)
  }
}

/**
 * Enable/disable launch-at-login so the OS starts the app after sign-in.
 *
 * - macOS/Windows: Electron login item.
 * - Linux: XDG autostart desktop entry (`~/.config/autostart/`), using the
 *   persistent AppImage path when running from an AppImage and `--hidden` so
 *   the app starts in the tray.
 *
 * Packaged builds only. A dev checkout would otherwise register the raw
 * electron binary with no project to open, so the running executable is
 * registered with the project as an arg (Windows only — macOS login items
 * always launch the app bundle and ignore path/args).
 */
function linuxAutostartEnv(): LinuxAutostartEnvironment {
  return {
    home: os.homedir(),
    configHome: process.env.XDG_CONFIG_HOME,
    executablePath: process.execPath,
    appImagePath: process.env.APPIMAGE,
  }
}

function linuxAutostartSupported(): boolean {
  return process.platform === 'linux' && app.isPackaged
}

function setLaunchAtLogin(openAtLogin: boolean): boolean {
  if (process.platform === 'linux') {
    if (!linuxAutostartSupported()) return false
    const result = setLinuxAutostart(Boolean(openAtLogin), linuxAutostartEnv())
    if (!result.ok) {
      recordAppEvent(
        'error',
        'settings',
        `Failed to update launch-at-login setting: ${result.error ?? 'unknown error'}`,
      )
    }
    return result.ok
  }
  try {
    const settings: Electron.Settings = { openAtLogin: Boolean(openAtLogin) }
    if (!app.isPackaged) {
      settings.path = process.execPath
      settings.args = [app.getAppPath()]
    }
    app.setLoginItemSettings(settings)
    return true
  } catch (error) {
    recordAppEvent('error', 'settings', `Failed to update launch-at-login setting: ${String(error)}`)
    return false
  }
}

if (!hasSingleInstanceLock) {
  app.quit()
}

app.on('second-instance', () => {
  recordAppEvent('warning', 'application', 'Another launch was redirected to the running application')
  mainWindow?.show()
  mainWindow?.focus()
})

function getAssetPath(...segments: string[]): string {
  if (process.env.VITE_DEV_SERVER_URL) {
    return path.join(process.cwd(), ...segments)
  }
  // Packaged builds ship extraResources under process.resourcesPath, so check
  // there first (this is where the tray icon and elevation helpers live).
  if (app.isPackaged) {
    const resPath = path.join(process.resourcesPath, ...segments)
    if (fs.existsSync(resPath)) return resPath
  }
  return path.join(__dirname, ...segments)
}

/** Resolve a repo resource from source, dev-server, or preview launches. */
function getSourceResourcePath(...segments: string[]): string | null {
  const roots = [
    process.env.VITE_DEV_SERVER_URL ? process.cwd() : '',
    path.join(getProjectRoot(), 'user_app'),
    path.join(__dirname, '..'),
  ].filter(Boolean)
  for (const root of roots) {
    const candidate = path.join(root, ...segments)
    if (fs.existsSync(candidate)) return candidate
  }
  return null
}

/**
 * Use the master HOMEPOT shield in the macOS Dock when running from source.
 * Packaged builds already carry resources/macos/icon.icns in their bundle.
 */
function applySourceAppIcon(): void {
  if (process.platform !== 'darwin' || app.isPackaged || !app.dock) return
  const iconPath = getSourceResourcePath('resources', 'icon.png')
  if (!iconPath) return
  const icon = nativeImage.createFromPath(iconPath)
  if (!icon.isEmpty()) app.dock.setIcon(icon)
}

let hiddenLoginLaunch = false

function createWindow() {
  const sourceIcon = !app.isPackaged
    ? getSourceResourcePath(
        'resources',
        ...(process.platform === 'win32' ? ['windows', 'icon.ico'] : ['icon.png']),
      )
    : null
  mainWindow = new BrowserWindow({
    width: 420,
    height: 740,
    resizable: false,
    fullscreenable: false,
    title: 'HOMEPOT Agent',
    ...(sourceIcon ? { icon: sourceIcon } : {}),
    // The window is created hidden and revealed in ready-to-show. When the app
    // was launched by the login item (wasOpenedAtLogin) it is left in the tray
    // until the operator opens it — macOS 13+ ignores the deprecated
    // openAsHidden login-item flag, so the app owns the hide-at-login behaviour.
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  })

  if (process.env.VITE_DEV_SERVER_URL) {
    mainWindow.loadURL(process.env.VITE_DEV_SERVER_URL)
    mainWindow.webContents.openDevTools({ mode: 'detach' })
  } else {
    mainWindow.loadFile(path.join(__dirname, '../dist/index.html'))
  }

  mainWindow.once('ready-to-show', () => {
    if (!hiddenLoginLaunch) {
      mainWindow?.show()
    }
  })

  mainWindow.webContents.on('did-finish-load', () => {
    recordAppEvent('info', 'application', 'User interface ready')
  })
  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    recordAppEvent('error', 'application', `User interface stopped unexpectedly (${details.reason})`)
  })

  mainWindow.on('close', (event) => {
    if (tray && !isQuitting) {
      event.preventDefault()
      mainWindow?.hide()
    }
  })

  // Opening the window is a natural moment to refresh the update state. The
  // throttle keeps repeated focus changes from hammering the feed.
  mainWindow.on('focus', () => {
    maybeRunAutoUpdateCheck(UPDATE_FOCUS_MIN_GAP_MS)
  })
}

function showMainWindow(): void {
  mainWindow?.show()
  mainWindow?.focus()
}

function openSettingsFromTray(): void {
  showMainWindow()
  mainWindow?.webContents.send('app:navigate', '/settings')
}

function buildTrayMenu(): Menu {
  const items: Electron.MenuItemConstructorOptions[] = [
    { label: 'Show', click: showMainWindow },
  ]
  if (availableUpdateVersion) {
    items.push(
      { type: 'separator' },
      {
        label: `Update v${availableUpdateVersion} available`,
        click: openSettingsFromTray,
      },
    )
  }
  items.push(
    { type: 'separator' },
    {
      label: 'Quit',
      click: () => {
        tray?.destroy()
        tray = null
        app.quit()
      },
    },
  )
  return Menu.buildFromTemplate(items)
}

/** Reflect update availability in the tray, dock badge, and taskbar overlay. */
function refreshUpdateIndicators(): void {
  const version = availableUpdateVersion
  const key = version ?? 'none'
  if (key === trayIndicatorKey) return
  trayIndicatorKey = key

  if (tray) {
    tray.setToolTip(version ? `HOMEPOT Agent - Update v${version} available` : 'HOMEPOT Agent')
    tray.setContextMenu(buildTrayMenu())
    if (process.platform === 'darwin') {
      // A short title is visible next to the icon in the macOS menu bar.
      tray.setTitle(version ? 'Update' : '')
    }
  }

  if (process.platform === 'darwin') {
    app.dock?.setBadge(version ? '1' : '')
  } else if (process.platform === 'win32' && mainWindow) {
    if (version) {
      const overlay = nativeImage
        .createFromPath(getAssetPath('electron', 'tray-icon.png'))
        .resize({ width: 16, height: 16 })
      mainWindow.setOverlayIcon(overlay, `Update v${version} available`)
    } else {
      mainWindow.setOverlayIcon(null, '')
    }
  }
}

function createTray() {
  const iconPath = getAssetPath('electron', 'tray-icon.png')
  let icon: Electron.NativeImage
  try {
    icon = nativeImage.createFromPath(iconPath)
  } catch {
    icon = nativeImage.createEmpty()
  }

  tray = new Tray(icon)
  tray.setToolTip('HOMEPOT Agent')
  tray.setContextMenu(buildTrayMenu())
  tray.on('click', showMainWindow)

  // A state may already be known if the tray is recreated after a check.
  trayIndicatorKey = ''
  refreshUpdateIndicators()
}

function ensureCredentialsDir(): void {
  if (!fs.existsSync(CREDENTIALS_DIR)) {
    fs.mkdirSync(CREDENTIALS_DIR, { recursive: true, mode: 0o700 })
  }
}

function readCredentialsFile(): Record<string, string> {
  ensureCredentialsDir()
  try {
    if (fs.existsSync(CREDENTIALS_FILE)) {
      const raw = fs.readFileSync(CREDENTIALS_FILE, 'utf-8')
      return JSON.parse(raw)
    }
  } catch {
    // Invalid or unreadable credentials are treated as absent.
  }
  return {}
}

function writeCredentialsFile(data: Record<string, string>): void {
  ensureCredentialsDir()
  fs.writeFileSync(CREDENTIALS_FILE, JSON.stringify(data, null, 2), { mode: 0o600 })
  fs.chmodSync(CREDENTIALS_FILE, 0o600)
}

/**
 * Adopt an already-provisioned emulator device so a plain launch bypasses the
 * Setup wizard and lands on Home.
 *
 * When a device is created outside this app (e.g. via scripts/start-emulator.sh),
 * its credentials live only in the emulator stash (~/.homepot/emulators/<name>.json,
 * written by pos_engine.py). With no ~/.homepot/credentials file the app would
 * otherwise boot into Setup despite a device existing on the Dashboard. If a
 * credentials file is absent and a valid emulator credential file is present,
 * promote the most recently written one into the app credentials so routing
 * treats the app as provisioned.
 */
function adoptExistingEmulatorDevice(): void {
  if (Object.keys(readCredentialsFile()).length > 0) return

  ensureCredentialsDir()
  if (!fs.existsSync(EMULATOR_DIR)) return

  let candidates: string | null = null
  let bestMtime = -1
  for (const entry of fs.readdirSync(EMULATOR_DIR)) {
    // Emulator credential files are <device>.json (device_id + api_key);
    // skip the <device>-config.json files written by emulator:start.
    if (!entry.endsWith('.json') || entry.endsWith('-config.json')) continue
    const filePath = path.join(EMULATOR_DIR, entry)
    const stat = fs.statSync(filePath)
    if (stat.isDirectory()) continue
    if (stat.mtimeMs > bestMtime) {
      bestMtime = stat.mtimeMs
      candidates = filePath
    }
  }
  if (!candidates) return

  try {
    const emulatorCreds = JSON.parse(fs.readFileSync(candidates, 'utf-8')) as Record<string, string>
    if (!emulatorCreds.device_id || !emulatorCreds.api_key) return
    writeCredentialsFile({
      device_id: emulatorCreds.device_id,
      api_key: emulatorCreds.api_key,
      device_name: emulatorCreds.device_name ?? '',
      device_type: emulatorCreds.device_type ?? 'pos_terminal',
      device_os: emulatorCreds.os_details ?? '',
      site_id: emulatorCreds.site_id ?? '',
      enrollment_method: 'emulated',
    })
    safeLog(`[emulator] Adopted persisted device ${emulatorCreds.device_name ?? emulatorCreds.device_id}`)
    recordAppEvent('info', 'setup', `Adopted existing emulated device (${emulatorCreds.device_name ?? emulatorCreds.device_id})`)
  } catch (error) {
    safeError(`[emulator] Failed to adopt persisted device: ${String(error)}`)
  }
}

function getOrCreateDeviceIdentity(): { deviceId: string; machineId: string } {
  ensureCredentialsDir()
  try {
    if (fs.existsSync(IDENTITY_FILE)) {
      const raw = fs.readFileSync(IDENTITY_FILE, 'utf-8')
      return JSON.parse(raw)
    }
  } catch {
    // Invalid or unreadable identity data is replaced below.
  }

  const machineId = os.hostname()
  const deviceId = `device-${crypto.randomUUID()}`
  const identity = { deviceId, machineId }
  fs.writeFileSync(IDENTITY_FILE, JSON.stringify(identity, null, 2), { mode: 0o600 })
  return identity
}

// One-shot update: check, download, and restart-to-install in a single action.
// The background auto-check stays check-only; only the IPC handler and the
// `update_app` command (via the agent's stdout marker) arm the auto-install
// path through `installOnDownload`.
async function runOneShotUpdate(commandId?: string): Promise<Record<string, unknown>> {
  pendingUpdateCommandId = commandId
  // A normal update must never downgrade; drop any channel left from a rollback.
  if (rollingBack) resetUpdaterChannel()
  if (updateMode() === 'source') {
    const result = await applySourceUpdate()
    const cmdId = pendingUpdateCommandId
    pendingUpdateCommandId = undefined
    if (result.status === 'downloaded') {
      if (cmdId) await reportCommandResult(cmdId, 'completed', { message: 'update downloaded; restarting to install' })
      restartToApplySourceUpdate()
      return result
    }
    if (cmdId) {
      const status = result.status === 'error' ? 'failed' : 'completed'
      await reportCommandResult(cmdId, status, { message: String(result.message ?? result.status) })
    }
    return result
  }
  if (!updaterConfigured()) {
    const cmdId = pendingUpdateCommandId
    pendingUpdateCommandId = undefined
    if (cmdId) await reportCommandResult(cmdId, 'failed', { message: 'updates not available for this build' })
    return { status: 'disabled' }
  }
  setupAutoUpdater()
  installOnDownload = true
  try {
    const result = await performUpdateCheck()
    // Outcome is reported by the lifecycle handlers (no-update / downloaded / error).
    return result
  } catch (err) {
    const cmdId = pendingUpdateCommandId
    pendingUpdateCommandId = undefined
    installOnDownload = false
    const raw = String(err instanceof Error ? err.message : err)
    const message = friendlyUpdateError(raw)
    recordAppEvent('error', 'updater', `One-shot update failed: ${raw}`)
    if (cmdId) await reportCommandResult(cmdId, 'failed', { message })
    return { status: 'error', message }
  }
}

// Roll back to the previously served release through the `previous` update
// channel. The channel setter enables `allowDowngrade`, so the older version is
// treated as an available update. Differential download is disabled: a
// downgrade has no valid "old" blockmap base, and a full re-download is the
// reliable path for an emergency rollback. The lifecycle handlers restore the
// `latest` channel if the rollback cannot start (no previous feed, download
// error).
async function runRollback(commandId?: string): Promise<Record<string, unknown>> {
  pendingUpdateCommandId = commandId
  if (updateMode() === 'source') {
    const cmdId = pendingUpdateCommandId
    pendingUpdateCommandId = undefined
    const message = 'Rollback is only available for packaged builds'
    recordAppEvent('error', 'updater', message)
    if (cmdId) await reportCommandResult(cmdId, 'failed', { message })
    return { status: 'disabled', message }
  }
  if (!updaterConfigured()) {
    const cmdId = pendingUpdateCommandId
    pendingUpdateCommandId = undefined
    if (cmdId) await reportCommandResult(cmdId, 'failed', { message: 'updates not available for this build' })
    return { status: 'disabled' }
  }
  setupAutoUpdater()
  rollingBack = true
  autoUpdater.channel = 'previous'
  autoUpdater.allowDowngrade = true
  autoUpdater.disableDifferentialDownload = true
  installOnDownload = true
  try {
    const result = await performUpdateCheck()
    // Only a successful check that found the previous release ('checking') may
    // keep the rollback channel armed; the download/install handlers take over
    // from here. On a failed or empty check the lifecycle handlers may not have
    // run (e.g. an early provider error), so restore the default channel too.
    if (result.status !== 'checking') {
      const cmdId = pendingUpdateCommandId
      pendingUpdateCommandId = undefined
      installOnDownload = false
      resetUpdaterChannel()
      if (cmdId) await reportCommandResult(cmdId, 'failed', { message: String(result.message ?? 'rollback failed') })
    }
    return result
  } catch (err) {
    const cmdId = pendingUpdateCommandId
    pendingUpdateCommandId = undefined
    installOnDownload = false
    resetUpdaterChannel()
    const raw = String(err instanceof Error ? err.message : err)
    const message = friendlyUpdateError(raw)
    recordAppEvent('error', 'updater', `Rollback failed: ${raw}`)
    if (cmdId) await reportCommandResult(cmdId, 'failed', { message })
    return { status: 'error', message }
  }
}

function registerIpcHandlers() {
  ipcMain.handle('credentials:save', (_event, data: Record<string, string>) => {
    writeCredentialsFile(data)
    recordAppEvent('info', 'setup', 'Device setup completed successfully')
    return true
  })

  ipcMain.handle('credentials:getAll', () => {
    return readCredentialsFile()
  })

  ipcMain.handle('credentials:get', (_event, key: string) => {
    const data = readCredentialsFile()
    return data[key] ?? null
  })

  ipcMain.handle('credentials:clear', () => {
    ensureCredentialsDir()
    try {
      if (fs.existsSync(CREDENTIALS_FILE)) {
        fs.unlinkSync(CREDENTIALS_FILE)
      }
    } catch {
      // Clearing an already unavailable credentials file is idempotent.
    }
    return true
  })

  ipcMain.handle('credentials:isProvisioned', () => {
    const data = readCredentialsFile()
    return !!data.device_id
  })

  ipcMain.handle('device:identity', () => {
    return getOrCreateDeviceIdentity()
  })

  ipcMain.handle('device:dna', () => {
    const interfaces = os.networkInterfaces()
    let mac = '00:00:00:00:00:00'
    let ip = '127.0.0.1'
    for (const iface of Object.values(interfaces)) {
      if (!iface) continue
      for (const addr of iface) {
        if (!addr.internal && addr.family === 'IPv4') {
          mac = addr.mac
          ip = addr.address
          break
        }
      }
      if (mac !== '00:00:00:00:00:00') break
    }
    return {
      hostname: os.hostname(),
      platform: os.platform(),
      release: os.release(),
      mac,
      ip,
    }
  })

  ipcMain.handle('app:getVersion', () => {
    return app.getVersion()
  })

  // --- Launch at login ------------------------------------------------------
  // Registers a login item so the OS launches the app after sign-in, letting
  // the agent resume without the operator opening it manually. Only packaged
  // builds can register meaningfully (dev runs would bind the raw electron
  // binary), so the toggle is only surfaced when `supported` is true.

  ipcMain.handle('app:getLoginItemSettings', () => {
    if (process.platform === 'linux') {
      const supported = linuxAutostartSupported()
      return {
        enabled: supported && isLinuxAutostartEnabled(linuxAutostartEnv()),
        supported,
      }
    }
    try {
      const settings = app.getLoginItemSettings()
      return { enabled: Boolean(settings.openAtLogin), supported: app.isPackaged }
    } catch (error) {
      recordAppEvent('error', 'settings', `Failed to read launch-at-login setting: ${String(error)}`)
      return { enabled: false, supported: false }
    }
  })

  ipcMain.handle('app:setLoginItemSettings', (_event, openAtLogin: boolean) => {
    const ok = setLaunchAtLogin(Boolean(openAtLogin))
    const enabled =
      process.platform === 'linux'
        ? linuxAutostartSupported() && isLinuxAutostartEnabled(linuxAutostartEnv())
        : Boolean(openAtLogin)
    recordAppEvent('info', 'settings', `Launch at login ${enabled ? 'enabled' : 'disabled'}`)
    return { enabled, ok }
  })

  // --- Update checks ---------------------------------------------------------
  // Packaged builds update through electron-updater (requires app-update.yml +
  // a publish provider). Source checkouts update from their own git repo.
  // 'none' reports disabled with a reason instead of a silent dead end.

  ipcMain.handle('app:checkForUpdates', async () => {
    return performUpdateCheck()
  })

  // One-shot update: check, download, and restart-to-install in a single action.
  // The background auto-check stays check-only; only this handler and the
  // `update_app` command arm the auto-install path via `installOnDownload`.
  ipcMain.handle('app:updateNow', async () => {
    return runOneShotUpdate()
  })

  ipcMain.handle('app:getUpdateState', () => {
    return { state: updateState, currentVersion: app.getVersion(), mode: updateMode(), lastCheckedAt }
  })

  ipcMain.handle('app:getRecentLogs', (_event, requestedLimit = MAX_APP_LOG_ENTRIES) => {
    const limit = Math.max(1, Math.min(MAX_APP_LOG_ENTRIES, Number(requestedLimit) || MAX_APP_LOG_ENTRIES))
    return readAppLog().slice(-limit).reverse()
  })

  ipcMain.handle('emulator:start', async (_event, config: {
    emulatorType: string
    backendUrl: string
    siteId: string
    bootstrapKey: string
    deviceName: string
    mockMac?: string
    mockIp?: string
    mockHostname?: string
  }) => {
    recordAppEvent('info', 'emulator', `Starting ${config.emulatorType} device emulator`)
    if (emulatorProcess) {
      killEmulator()
    }

    const profile = emulatorProfile(config.emulatorType)

    const tempConfig = {
      emulator_type: config.emulatorType,
      backend_url: config.backendUrl,
      site_id: config.siteId,
      bootstrap_key: config.bootstrapKey,
      device_name: config.deviceName,
      device_type: profile.device_type,
      os_details: profile.os_details,
      mock_mac: config.mockMac ?? profile.mock_mac,
      mock_ip: config.mockIp ?? '192.168.1.100',
      mock_hostname: config.mockHostname ?? config.deviceName,
      heartbeat_interval_seconds: 10,
      telemetry_interval_seconds: 15,
      command_poll_interval_seconds: 15,
      // The app's device experience should not randomly simulate command/push
      // failures (the failure rate is a standalone start-emulator.sh testing
      // knob); the wake-up must fire reliably so commands are pulled instantly.
      command_failure_rate: 0,
      // Poll the pending-push queue frequently so a command wake-up is
      // discovered quickly (near-instant pull) instead of the default 15s.
      push_poll_interval_seconds: 2,
      permission_consent_mode: 'external',
    }

    ensureCredentialsDir()
    if (!fs.existsSync(EMULATOR_DIR)) {
      fs.mkdirSync(EMULATOR_DIR, { recursive: true, mode: 0o700 })
    }

    const configPath = path.join(EMULATOR_DIR, `${config.deviceName}-config.json`)
    fs.writeFileSync(configPath, JSON.stringify(tempConfig, null, 2), { mode: 0o600 })

    const credsPath = path.join(EMULATOR_DIR, `${config.deviceName}.json`)
    if (fs.existsSync(credsPath)) {
      fs.unlinkSync(credsPath)
    }

    try {
      startEmulatorProcess(config.emulatorType, configPath)
    } catch (error) {
      recordAppEvent('error', 'emulator', `Device emulator failed to start: ${error instanceof Error ? error.message : 'unknown error'}`)
      throw error
    }

    const creds = await pollForCredentials(credsPath, 30_000)
    if (!creds) {
      killEmulator()
      const stderr = emulatorStderr.join('\n')
      recordAppEvent('error', 'setup', 'Device emulator setup timed out')
      const detail = stderr
        ? ` Emulator output: ${stderr.slice(0, 500)}`
        : ' The emulator did not provision within 30 seconds.'
      throw new Error(`Device emulator failed to start.${detail}`)
    }

    emulatorDeviceId = creds.device_id
    recordAppEvent('info', 'emulator', 'Device emulator started successfully')
    return { deviceId: creds.device_id, apiKey: creds.api_key }
  })

  ipcMain.handle('emulator:stop', async () => {
    killEmulator()
    return true
  })

  ipcMain.handle('emulator:cleanup', async () => {
    // Delete persisted emulator stash files (~/.homepot/emulators/<device>.json
    // and <device>-config.json) so an unpaired device is not re-adopted on the
    // next launch (see adoptExistingEmulatorDevice). Also drop that device's
    // stdout/stderr log files.
    ensureCredentialsDir()
    let removed = 0
    if (fs.existsSync(EMULATOR_DIR)) {
      for (const entry of fs.readdirSync(EMULATOR_DIR)) {
        if (!entry.endsWith('.json')) continue
        try {
          fs.unlinkSync(path.join(EMULATOR_DIR, entry))
          removed += 1
        } catch {
          // Best-effort cleanup; ignore files that cannot be removed.
        }
      }
    }
    removed += removeDeviceLogs('emulator')
    if (removed > 0) {
      recordAppEvent('info', 'emulator', `Cleaned up ${removed} emulator stash file(s) after unpair`)
    }
    return removed
  })

  ipcMain.handle('emulator:status', async () => {
    return {
      running: emulatorProcess !== null,
      pid: emulatorProcess?.pid ?? null,
      deviceId: emulatorDeviceId,
    }
  })

  ipcMain.handle('agent:start', async () => {
    recordAppEvent('info', 'agent', 'Starting on-device agent')
    // Re-enrolment must restart the agent so it picks up the freshly issued
    // device credentials. Without this, a stale agent started under the
    // previous device id keeps heartbeating with the old credentials forever
    // (startAgentProcess no-ops when an agent is already running), and the
    // backend rejects it with 401/404 while the new device never comes online.
    killAgent()
    // A manual (re-)start gets a fresh crash budget; only automatic restarts
    // after an unexpected exit count toward the crash-loop limit.
    agentSupervisor.resetCrashLoop()
    const started = startAgentProcess()
    return { started }
  })

  ipcMain.handle('agent:status', async () => {
    const serviceMode = agentServiceRunning(true)
    return {
      // A service-owned agent has no child pid, so `running` must reflect the
      // service too or the UI would report a healthy device as stopped.
      running: serviceMode || agentProcess !== null,
      pid: agentProcess?.pid ?? null,
      mode: serviceMode ? 'service' : 'child',
    }
  })

  ipcMain.handle('agent:stop', async () => {
    // A service-owned agent cannot be stopped from the app: it is not our
    // child. Stopping it means stopping the Windows service from the OS.
    if (agentServiceRunning(true)) {
      recordAppEvent(
        'warning',
        'agent',
        'The agent is run by the HomepotAgent service; stop the service to stop the agent',
      )
      return false
    }
    killAgent()
    return true
  })

  ipcMain.handle('agent:cleanup', async () => {
    // Delete persisted on-device agent files so an unpaired real device is not
    // re-adopted from a stale config. The config is regenerated from the stored
    // credentials on the next agent start (writeAgentConfig), so removing it is
    // safe. Also drop that device's stdout/stderr log files.
    let removed = 0
    // The boot-time service must go first: it is a SYSTEM service that would
    // otherwise keep starting an agent for a device that was just unpaired.
    if (agentServiceInstalled()) {
      if (await removeAgentService()) removed += 1
    }
    if (fs.existsSync(AGENT_DIR)) {
      try {
        // ~/.homepot/agent holds only agent-config.json; remove the whole dir.
        fs.rmSync(AGENT_DIR, { recursive: true, force: true })
        removed += 1
      } catch {
        // Best-effort cleanup; ignore files that cannot be removed.
      }
    }
    removed += removeDeviceLogs('agent')
    if (removed > 0) {
      recordAppEvent('info', 'agent', 'Cleaned up persisted agent files after unpair')
    }
    return removed
  })

  ipcMain.handle('elevation:supported', () => elevationSupported())

  ipcMain.handle('elevation:status', () => managedElevationStatus())

  ipcMain.handle('elevation:install', async () => {
    return installManagedElevation()
  })

  ipcMain.handle('elevation:deprovision', async () => {
    // Remove the boot-time service first: unregistering the elevation task
    // would leave no way to stop a SYSTEM service once "Manage device" is
    // revoked, which is exactly what the owner asked to undo.
    await removeAgentService()
    const result = await deprovisionManagedElevation()
    // Revoking Manage must not unenrol the device. The SYSTEM service is gone,
    // so resume the unprivileged child-process agent with the same credentials
    // (Monitor-only access continues from the device-user context).
    const credentials = readCredentialsFile()
    if (
      credentials.device_id &&
      credentials.api_key &&
      credentials.enrollment_method !== 'emulated'
    ) {
      agentSupervisor.resetCrashLoop()
      startAgentProcess()
    }
    return result
  })
}

// --- On-device agent (real command execution) -------------------------------

/**
 * The self-contained User App runs the bundled Python device agent
 * (`homepot.agent.real_device_agent`) as a background child process. The agent
 * registers with the backend, streams telemetry/heartbeats, polls pending
 * commands, executes them against the host OS via `command_poller.process_command`,
 * and reports results — the same runtime the emulators simulate.
 *
 * Credential handoff: the agent's `create_credential_storage()` reads
 * `~/.homepot/credentials` (the same file Electron writes), and we also write an
 * explicit config file so `device_id`/`api_key`/`backend_url` are always present.
 */
function resolveBackendUrl(credentials: Record<string, string>): string {
  if (process.env.HOMEPOT_BACKEND_URL) return process.env.HOMEPOT_BACKEND_URL
  if (credentials.backend_url) return credentials.backend_url
  return 'http://localhost:8000'
}

// One-time migration: move a legacy per-user agent identity
// (~/.homepot/agent/agent-config.json) into the machine-wide location on
// Windows so a boot-time service can read it. `writeAgentConfig` regenerates
// the file from credentials on the next start anyway, so this only covers the
// edge where the credentials file was removed but the config survived.
function migrateAgentConfigToMachineRoot(): void {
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

// --- Boot-time agent service (Windows) ---------------------------------------
//
// When the HomepotAgent Windows service runs, it owns the agent's lifetime: the
// agent starts at boot as SYSTEM, before any user logs in. The app must then
// talk to that agent over the local IPC socket and never spawn a second one.
// Everything below is inert on macOS/Linux and when the service is absent, so
// the child-process model remains the fallback.

/**
 * Query the service control manager for the HomepotAgent service.
 *
 * Returns `absent` when the query fails (Windows always answers `sc query` for
 * an existing service, even when it is stopped), so callers can distinguish
 * "not installed" from "installed but stopped".
 */
function queryAgentService(): 'running' | 'stopped' | 'absent' {
  if (process.platform !== 'win32') return 'absent'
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

/**
 * Whether the HomepotAgent Windows service is running (or starting).
 *
 * Fail-closed by design: only a positive `RUNNING`/`START_PENDING` answer from
 * the service control manager suppresses the child spawn. Any failure (no
 * service, `sc` missing, unexpected output) returns `false` so the app keeps
 * the child-process model instead of ending up with no agent at all.
 */
function agentServiceRunning(force = false): boolean {
  if (process.platform !== 'win32') return false
  const now = Date.now()
  if (!force && agentServiceState && now - agentServiceState.checkedAt < AGENT_SERVICE_STATE_TTL_MS) {
    return agentServiceState.running
  }
  const running = queryAgentService() === 'running'
  agentServiceState = { checkedAt: now, running }
  return running
}

/** Whether the HomepotAgent Windows service is registered, running or not. */
function agentServiceInstalled(): boolean {
  return queryAgentService() !== 'absent'
}

/**
 * Read the agent's local IPC bearer token, creating it on first use.
 *
 * The same file backs both the config written for the service and the app's own
 * IPC requests, so the service-owned agent (which reads its token from the
 * config at boot) and the app always agree on one value.
 */
function readOrCreateAgentIpcToken(): string {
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
  if (plan.kind === 'lock') {
    try {
      execFileSync('rundll32.exe', ['user32.dll,LockWorkStation'], { stdio: 'ignore', timeout: 5000 })
    } catch (error) {
      recordAppEvent('warning', 'agent', `Lock screen failed: ${String(error)}`)
      await submitServiceCommandResult(commandId, 'failed', { error: String(error) })
      return
    }
    await submitServiceCommandResult(commandId, 'completed', { message: 'screen locked' })
    return
  }
  if (plan.kind === 'start_program') {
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
    return
  }
  if (plan.kind === 'stop_program') {
    try {
      if (plan.pid !== null) {
        try {
          execFileSync('taskkill', ['/PID', String(plan.pid), '/F', '/T'], { stdio: 'ignore', timeout: 10000 })
        } catch {
          // Process may have already exited; treat as success (killed: 0).
          await submitServiceCommandResult(commandId, 'completed', { message: 'process not running', pid: plan.pid, killed: 0 })
          return
        }
        await submitServiceCommandResult(commandId, 'completed', { message: 'program stopped', pid: plan.pid, killed: 1 })
      } else if (plan.name) {
        try {
          execFileSync('taskkill', ['/IM', plan.name, '/F', '/T'], { stdio: 'ignore', timeout: 10000 })
        } catch {
          await submitServiceCommandResult(commandId, 'completed', { message: 'process not running', killed: 0 })
          return
        }
        await submitServiceCommandResult(commandId, 'completed', { message: 'program stopped', killed: 1 })
      } else {
        await submitServiceCommandResult(commandId, 'failed', { error: "'pid' or 'name' is required" })
      }
    } catch (error) {
      recordAppEvent('warning', 'agent', `Stop program failed: ${String(error)}`)
      await submitServiceCommandResult(commandId, 'failed', { error: String(error) })
    }
    return
  }
  if (plan.kind === 'notify') {
    try {
      // Operator-to-user message: keep it on screen until dismissed, like the
      // stdout-marker path above.
      new Notification({ title: plan.title, body: plan.message, timeoutType: 'never' }).show()
    } catch {
      // Notifications may be unavailable on some platforms; the command still
      // succeeded as far as the agent is concerned.
    }
    await submitServiceCommandResult(commandId, 'completed', { message: 'notification sent' })
    return
  }
  if (plan.kind === 'update') {
    recordAppEvent('info', 'agent', 'Update requested by the backend via service IPC; starting one-shot update')
    // Acknowledge first (mirrors the agent's local `update_app` result): the
    // app reports the terminal outcome to the backend itself once the update
    // is downloaded, and it restarts to install.
    await submitServiceCommandResult(commandId, 'completed', { message: 'update initiated' })
    void runOneShotUpdate(commandId)
    return
  }
  recordAppEvent('info', 'agent', 'Rollback requested by the backend via service IPC; starting rollback')
  await submitServiceCommandResult(commandId, 'completed', { message: 'rollback initiated' })
  void runRollback(commandId)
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
  let body: unknown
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
      return
    }
    if (!response.ok) return
    body = await response.json()
  } catch {
    // Agent or IPC not reachable yet: it starts at boot, so try again next cycle.
    // Track consecutive failures so a stopped service (e.g. after a remote
    // unpair) is detected and cleaned up instead of failing silently.
    ipcFailureCount++
    if (ipcFailureCount >= 6 && !serviceUpdateInProgress && !serviceStopExpected) {
      // ~30 s of no IPC. Check whether the service has gone away.
      const stillRunning = agentServiceRunning(true)
      if (serviceWasRunning && !stillRunning) {
        recordAppEvent('info', 'agent', 'HomepotAgent service stopped unexpectedly; treating as remote unpair')
        void handleServiceStopped()
      }
    }
    return
  }
  serviceIpcAuthFailureLogged = false
  ipcFailureCount = 0
  serviceWasRunning = true
  for (const command of extractPendingCommands(body)) {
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
function startServiceCommandExecutor(): void {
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

// --- Agent service installation (Windows, through the elevation helper) -----
//
// The boot-time service is installed by the SYSTEM `homepot-ctl.ps1` helper, the
// same one that already provides managed elevation, using the agent's existing
// request/result protocol: write a request JSON, trigger the scheduled task,
// poll for the result file.

/** Install root of the elevation helper (`%PROGRAMDATA%\Homepot`). */
function elevationRootPath(): string {
  if (process.env.HOMEPOT_ELEVATION_ROOT) return process.env.HOMEPOT_ELEVATION_ROOT
  if (process.platform === 'win32') {
    return path.join(process.env.PROGRAMDATA || 'C:\\ProgramData', 'Homepot')
  }
  return '/usr/local/homepot'
}

/**
 * Run one privileged operation through the SYSTEM scheduled task and return its
 * result. Windows only; every caller already checks the platform.
 */
async function runWindowsElevationOp(
  op: string,
  script: string | null,
  timeoutMs = 120_000,
): Promise<{ ok: boolean; stdout: string; stderr: string; error?: string }> {
  const requestId = randomBytes(16).toString('hex')
  const requestPath = path.join(elevationRootPath(), 'elevation-request.json')
  const resultPath = path.join(elevationRootPath(), `elevation-result-${requestId}.json`)
  for (const stale of [requestPath, resultPath]) {
    try {
      fs.rmSync(stale, { force: true })
    } catch {
      // A leftover request is overwritten below; a leftover result is ignored.
    }
  }
  try {
    fs.writeFileSync(requestPath, JSON.stringify({ request_id: requestId, op, script }))
  } catch (error) {
    return { ok: false, stdout: '', stderr: '', error: `could not write the elevation request: ${String(error)}` }
  }
  try {
    await execFileAsync('schtasks', ['/run', '/tn', ELEVATION_TASK_NAME], { timeout: 10000 })
  } catch (error) {
    try {
      fs.rmSync(requestPath, { force: true })
    } catch {
      // Best effort: the helper deletes the request when it runs.
    }
    return { ok: false, stdout: '', stderr: '', error: `could not trigger the elevation task: ${String(error)}` }
  }
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 500))
    if (!fs.existsSync(resultPath)) continue
    let parsed: Record<string, unknown> = {}
    try {
      // Windows PowerShell writes UTF-8 with a BOM, which JSON.parse rejects.
      parsed = JSON.parse(fs.readFileSync(resultPath, 'utf8').replace(/^\uFEFF/, '')) as Record<string, unknown>
    } catch {
      parsed = {}
    }
    try {
      fs.rmSync(resultPath, { force: true })
    } catch {
      // The next request id has its own result file.
    }
    const exitCode = typeof parsed.exit_code === 'number' ? parsed.exit_code : 1
    return {
      ok: exitCode === 0,
      stdout: typeof parsed.stdout === 'string' ? parsed.stdout : '',
      stderr: typeof parsed.stderr === 'string' ? parsed.stderr : '',
    }
  }
  try {
    fs.rmSync(requestPath, { force: true })
  } catch {
    // Best effort: never leave a request the task would replay out of band.
  }
  return { ok: false, stdout: '', stderr: '', error: 'the elevation request timed out' }
}

/** Paths the packaged app ships for the service wrapper and the agent binary. */
function agentServiceBinaries(): { agent_binary: string; service_binary: string } | null {
  if (process.platform !== 'win32') return null
  const agentBinary = packagedBinary('homepot-agent')
  const serviceBinary = packagedBinary('homepot-agent-service')
  if (!agentBinary || !serviceBinary) return null
  return { agent_binary: agentBinary, service_binary: serviceBinary }
}

/**
 * Install and start the boot-time agent service when it is missing.
 *
 * Requires the owner's "Manage device" grant: the service is registered by the
 * SYSTEM elevation helper, so without managed elevation there is nothing to
 * call. Failures are reported and the caller keeps the child-process model, so
 * a device without the service still comes online at login.
 */
async function ensureAgentService(): Promise<{ installed: boolean; reason: string | null }> {
  if (process.platform !== 'win32') return { installed: false, reason: 'only available on Windows' }
  if (agentServiceRunning(true)) return { installed: true, reason: null }
  if (!app.isPackaged) return { installed: false, reason: 'only packaged builds ship the service binary' }
  const binaries = agentServiceBinaries()
  if (!binaries) return { installed: false, reason: 'the agent service binaries are missing from this build' }
  if (!managedElevationStatus().provisioned) {
    return { installed: false, reason: 'managed elevation is not provisioned (Manage device)' }
  }
  // The service reads its config once, at start, so the service-mode config
  // (IPC enabled, stable token, command_consumer "app") must be on disk first.
  if (!writeAgentConfig({ serviceMode: true })) {
    return { installed: false, reason: 'the agent config could not be written' }
  }
  const result = await runWindowsElevationOp('install-agent-service', JSON.stringify(binaries))
  agentServiceState = null
  if (!result.ok) {
    const detail = result.error || result.stderr || result.stdout || 'unknown error'
    recordAppEvent('error', 'agent', `Agent service install failed: ${detail}`)
    return { installed: false, reason: detail }
  }
  recordAppEvent('info', 'agent', 'Installed the HomepotAgent service; the agent now starts at boot, before login')
  return { installed: true, reason: null }
}

/**
 * Remove the boot-time agent service (unpair, or "Manage device" revoked).
 *
 * Must run while managed elevation is still provisioned: the request is
 * executed by the same SYSTEM task that installs the service.
 */
async function removeAgentService(): Promise<boolean> {
  if (process.platform !== 'win32' || !agentServiceInstalled()) return false
  const binaries = agentServiceBinaries()
  const script = JSON.stringify({ service_binary: binaries?.service_binary ?? '' })
  // This stop is intentional (Manage revoked or unpair cleanup); do not let
  // the IPC failure watcher misclassify it as a remote unpair and wipe the UI.
  serviceStopExpected = true
  try {
    const result = await runWindowsElevationOp('uninstall-agent-service', script)
    agentServiceState = null
    if (!result.ok) {
      const detail = result.error || result.stderr || result.stdout || 'unknown error'
      recordAppEvent('warning', 'agent', `Agent service removal failed: ${detail}`)
      return false
    }
    stopServiceCommandExecutor()
    recordAppEvent('info', 'agent', 'Removed the HomepotAgent service')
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
  recordAppEvent('info', 'agent', 'HomepotAgent service stopped; running unpair cleanup')
  // Best-effort local teardown, mirroring agent:cleanup.
  try {
    if (fs.existsSync(AGENT_DIR)) fs.rmSync(AGENT_DIR, { recursive: true, force: true })
  } catch { /* ignore */ }
  try {
    const credsPath = path.join(CREDENTIALS_DIR, 'credentials.json')
    if (fs.existsSync(credsPath)) fs.rmSync(credsPath, { force: true })
  } catch { /* ignore */ }
  if (mainWindow?.webContents) {
    mainWindow.webContents.send('device:unpaired')
  }
}

/**
 * Stop the boot-time agent service so its binary can be replaced during an
 * update. Unlike `removeAgentService`, this leaves the service registered and
 * AUTO_START, so it comes back on the next boot or app launch. Used before
 * `autoUpdater.quitAndInstall()` so the NSIS installer never hits a locked
 * `homepot-agent-service.exe` and prompts "HOMEPOT Agent cannot be closed".
 */
async function stopAgentServiceForUpdate(): Promise<void> {
  if (process.platform !== 'win32' || !agentServiceRunning(true)) return
  try {
    const result = await runWindowsElevationOp('stop-agent-service', '{}')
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
  // Give the SCM a moment to release the binary lock.
  await new Promise((resolve) => setTimeout(resolve, 1500))
}

async function prepareAndQuitAndInstall(): Promise<void> {
  // Suppress remote-unpair detection while we intentionally stop the service.
  serviceUpdateInProgress = true
  // Stop the boot-time service first so its binary is not locked when the
  // installer runs (otherwise NSIS prompts "HOMEPOT Agent cannot be closed").
  await stopAgentServiceForUpdate()
  // In child mode, stop the agent process we own so it releases its files.
  killAgent()
  autoUpdater.quitAndInstall()
}

function writeAgentConfig(options: { serviceMode?: boolean } = {}): string | null {
  const credentials = readCredentialsFile()
  const deviceId = credentials.device_id
  const apiKey = credentials.api_key
  if (!deviceId || !apiKey) return null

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
  const serviceMode = options.serviceMode ?? agentServiceRunning()
  const config = {
    backend_url: resolveBackendUrl(credentials),
    device_id: deviceId,
    api_key: apiKey,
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

  ensureCredentialsDir()
  if (!fs.existsSync(AGENT_DIR)) {
    fs.mkdirSync(AGENT_DIR, { recursive: true, mode: 0o700 })
  }
  fs.writeFileSync(AGENT_CONFIG_FILE, JSON.stringify(config, null, 2), { mode: 0o600 })
  return AGENT_CONFIG_FILE
}

function startAgentProcess(): boolean {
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

  // A freshly-spawned agent is expected to keep running; if it exits without
  // an explicit stop, treat that as a crash and restart it.
  agentSupervisor.resetIntentionalStop()

  child.stdout?.on('data', (data: Buffer) => {
    for (const line of data.toString().split('\n').filter(Boolean)) {
      const markerParts = line.trim().split(/\s+/)
      if (markerParts[0] === AGENT_ALIVE_MARKER) {
        // Periodic liveness heartbeat; never logged, only used to reset the
        // hang timer below.
        lastAgentHeartbeat = Date.now()
        continue
      }
      if (markerParts[0] === UPDATE_APP_MARKER) {
        // The agent acknowledged an `update_app` command; run the one-shot
        // update. The agent keeps running through the download, then the app
        // restarts to install. The command_id (if present) lets us report the
        // terminal outcome back to the backend.
        const commandId = markerParts[1]
        recordAppEvent('info', 'agent', 'Update requested by the backend; starting one-shot update')
        void runOneShotUpdate(commandId)
        continue
      }
      if (markerParts[0] === ROLLBACK_APP_MARKER) {
        // The agent acknowledged a `rollback_app` command; roll back through
        // the `previous` channel. The command_id (if present) lets us report
        // the terminal outcome back to the backend.
        const commandId = markerParts[1]
        recordAppEvent('info', 'agent', 'Rollback requested by the backend; starting rollback')
        void runRollback(commandId)
        continue
      }
      if (markerParts[0] === UNPAIRED_MARKER) {
        // The agent detected that the device has been unpaired (revoked
        // credentials / 403). Mark the in-flight stop as intentional so the
        // supervisor does not restart it, and flag for cleanup on exit.
        recordAppEvent('info', 'agent', 'Device unpaired remotely; stopping agent')
        agentUnpaired = true
        agentSupervisor.markIntentionalStop()
        continue
      }
      if (markerParts[0] === NOTIFY_USER_MARKER) {
        // The agent received a `notify_user` command; render it as a native
        // toast attributed to this app (never the local Windows account).
        const decoded = decodeNotifyMarker(markerParts[1])
        if (decoded) {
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
        } else {
          recordAppEvent('error', 'agent', 'Malformed notify_user marker from agent')
        }
        continue
      }
      safeLog(`[agent] ${line}`)
      appendDeviceLog(logFile, 'agent', line)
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
      agentUnpaired = false
      recordAppEvent('info', 'agent', 'Device agent stopped (unpaired)')
      if (agentProcess === child) agentProcess = null
      agentSupervisor.markIntentionalStop()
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
      if (mainWindow?.webContents) {
        mainWindow.webContents.send('device:unpaired')
      }
      return
    }
    recordAppEvent(code === 0 ? 'info' : 'error', 'agent', `Device agent exited with code ${code ?? 'unknown'}`)
    // A stale child (superseded by a newer agent) must not drive a restart.
    if (agentProcess !== child) return
    agentProcess = null
    const decision = agentSupervisor.onExit()
    if (decision.kind === 'restart') {
      recordAppEvent('error', 'agent', 'Device agent exited unexpectedly; restarting')
      startAgentProcess()
    } else if (decision.kind === 'crash-loop-limit') {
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

function killAgent(): void {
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

// --- Managed elevation (scoped sudoers + homepot-ctl) ------------------------

/**
 * Managed elevation follows the trust model for real devices: install is
 * unprivileged, so granting "Manage device" (root_access) needs a one-time OS
 * admin prompt that installs `homepot-ctl` plus a sudoers rule scoped to that
 * single helper. Revoking the grant tears the rule down *autonomously* through
 * the helper (no prompt) so the OS never keeps a NOPASSWD grant the backend
 * has withdrawn.
 */

const ELEVATION_OPS = ['restart', 'shutdown'] as const

function elevationSupported(): boolean {
  return process.platform === 'darwin' || process.platform === 'linux' || process.platform === 'win32'
}

function elevationPaths(): { privilegedDir: string; ctlSrc: string; installer: string; elevationRoot: string } {
  const projectRoot = getProjectRoot()
  const privilegedDir = path.join(projectRoot, 'user_app', 'electron', 'privileged')
  const isWindows = process.platform === 'win32'
  return {
    privilegedDir,
    ctlSrc: process.env.HOMEPOT_CTL_PATH || path.join(privilegedDir, isWindows ? 'homepot-ctl.ps1' : 'homepot-ctl'),
    installer: path.join(privilegedDir, isWindows ? 'homepot-ctl-install.ps1' : 'homepot-ctl-install.sh'),
    elevationRoot: process.env.HOMEPOT_ELEVATION_ROOT || '',
  }
}

function installedCtlPath(): string {
  if (process.platform === 'win32') {
    const programData = process.env.PROGRAMDATA || 'C:\\ProgramData'
    return process.env.HOMEPOT_CTL_PATH
      || (process.env.HOMEPOT_ELEVATION_ROOT
        ? path.join(process.env.HOMEPOT_ELEVATION_ROOT, 'homepot-ctl.ps1')
        : path.join(programData, 'Homepot', 'homepot-ctl.ps1'))
  }
  return process.env.HOMEPOT_CTL_PATH
    || (process.env.HOMEPOT_ELEVATION_ROOT
      ? path.join(process.env.HOMEPOT_ELEVATION_ROOT, 'homepot-ctl')
      : '/usr/local/homepot/homepot-ctl')
}

function elevationDropinPath(): string {
  if (process.platform === 'win32') {
    const programData = process.env.PROGRAMDATA || 'C:\\ProgramData'
    return process.env.HOMEPOT_ELEVATION_ROOT
      ? path.join(process.env.HOMEPOT_ELEVATION_ROOT, 'elevation_installed.marker')
      : path.join(programData, 'Homepot', 'elevation_installed.marker')
  }
  return process.env.HOMEPOT_ELEVATION_ROOT
    ? path.join(process.env.HOMEPOT_ELEVATION_ROOT, 'sudoers.d', 'homepot')
    : '/etc/sudoers.d/homepot'
}

/**
 * Path of the file the Windows installer writes its outcome to.
 *
 * The installer is started through ShellExecute (UAC), which cannot capture
 * stdout/stderr, so it reports through this file instead.
 */
function elevationInstallStatusPath(): string {
  if (process.platform !== 'win32') return ''
  const programData = process.env.PROGRAMDATA || 'C:\\ProgramData'
  return process.env.HOMEPOT_ELEVATION_ROOT
    ? path.join(process.env.HOMEPOT_ELEVATION_ROOT, 'elevation_install_status.txt')
    : path.join(programData, 'Homepot', 'elevation_install_status.txt')
}

function readElevationInstallStatus(): string {
  const statusPath = elevationInstallStatusPath()
  if (!statusPath) return ''
  try {
    return fs.readFileSync(statusPath, 'utf-8').replace(/^\uFEFF/, '').trim()
  } catch {
    return ''
  }
}

function windowsElevationTaskStatus(): 'current' | 'stale' | 'missing' | 'unknown' {
  // Ask the Task Scheduler API instead of `schtasks /fo LIST`: the listing
  // wraps long values at the console width and can split the
  // `execute-request` verb, making a working task look stale and triggering a
  // needless repair prompt.
  if (process.platform !== 'win32') return 'current'
  try {
    const script =
      `$t = Get-ScheduledTask -TaskName '${ELEVATION_TASK_NAME}' -ErrorAction SilentlyContinue; ` +
      "if (-not $t) { 'missing' } " +
      "elseif ((($t.Actions | ForEach-Object { $_.Arguments }) -join ' ') -match 'execute-request') { 'current' } " +
      "else { 'stale' }"
    const out = execFileSync(
      'powershell',
      ['-NoProfile', '-NonInteractive', '-Command', script],
      { encoding: 'utf8', stdio: 'pipe' }
    )
      .trim()
      .toLowerCase()
    if (out === 'current' || out === 'stale' || out === 'missing') return out
    return 'unknown'
  } catch {
    return 'unknown'
  }
}

function isWindowsTaskCurrent(): boolean {
  // Unknown counts as current: a repair costs the owner a UAC prompt, so only
  // a positively stale or missing task justifies one.
  const status = windowsElevationTaskStatus()
  return status === 'current' || status === 'unknown'
}

function posixCtlStatusSync(ctl: string): string | null {
  try {
    return String(
      execFileSync('sudo', ['-n', ctl, 'status'], {
        encoding: 'utf8',
        stdio: 'pipe',
        timeout: 5000,
      }) ?? '',
    )
  } catch {
    return null
  }
}

function posixCtlStatus(ctl: string): Promise<string | null> {
  return execFileAsync('sudo', ['-n', ctl, 'status'], { timeout: 5000 })
    .then(({ stdout }) => String(stdout ?? ''))
    .catch(() => null)
}

function posixElevationProbeSync(): PosixElevationState {
  const ctl = installedCtlPath()
  const ctlExists = fs.existsSync(ctl)
  return posixElevationState({
    ctlExists,
    statusOutput: ctlExists ? posixCtlStatusSync(ctl) : null,
    dropinExists: fs.existsSync(elevationDropinPath()),
  })
}

async function posixElevationProbe(): Promise<PosixElevationState> {
  const ctl = installedCtlPath()
  const ctlExists = fs.existsSync(ctl)
  const statusOutput = ctlExists ? await posixCtlStatus(ctl) : null
  return posixElevationState({
    ctlExists,
    statusOutput,
    dropinExists: fs.existsSync(elevationDropinPath()),
  })
}

function managedElevationStatus() {
  const supported = elevationSupported()
  if (!supported) {
    return {
      supported: false,
      installed: false,
      provisioned: false,
      taskCurrent: isWindowsTaskCurrent(),
      ops: [...ELEVATION_OPS],
    }
  }
  if (process.platform === 'win32') {
    return {
      supported,
      installed: fs.existsSync(installedCtlPath()),
      provisioned: fs.existsSync(elevationDropinPath()),
      taskCurrent: isWindowsTaskCurrent(),
      ops: [...ELEVATION_OPS],
    }
  }
  const state = posixElevationProbeSync()
  return {
    supported,
    installed: state.installed,
    provisioned: state.provisioned,
    taskCurrent: isWindowsTaskCurrent(),
    ops: [...ELEVATION_OPS],
  }
}

function shellQuote(value: string): string {
  return `'${value.replace(/'/g, `'\\''`)}'`
}

const execFileAsync = promisify(execFile)

async function installManagedElevation(): Promise<{ installed: boolean; reason: string | null }> {
  if (elevationSupported() === false) {
    return { installed: false, reason: 'Manage elevation is only available on macOS, Linux, and Windows' }
  }
  const { ctlSrc, installer, elevationRoot } = elevationPaths()
  if (!fs.existsSync(installer) || !fs.existsSync(ctlSrc)) {
    return { installed: false, reason: `Elevation installer not found (${installer})` }
  }
  let username: string
  try {
    username = os.userInfo().username
  } catch {
    username = ''
  }
  try {
    if (process.platform === 'darwin') {
      let script = `/bin/sh ${shellQuote(installer)} --ctl ${shellQuote(ctlSrc)}`
      if (username) script += ` --uid ${shellQuote(username)}`
      if (elevationRoot) script += ` --root ${shellQuote(elevationRoot)}`
      // The one place the owner is explicitly asked for admin authorisation.
      await execFileAsync('osascript', ['-e', `do shell script ${JSON.stringify(script)} with administrator privileges`])
    } else if (process.platform === 'win32') {
      // Windows: run the PowerShell installer with UAC elevation
      const psArgs = [
        '-NoProfile',
        '-NonInteractive',
        '-ExecutionPolicy', 'Bypass',
        '-File', installer,
        '-CtlPath', ctlSrc,
      ]
      if (elevationRoot) {
        psArgs.push('-Root', elevationRoot)
      }
      // Start-Process with -Verb RunAs triggers UAC elevation. `-Wait` is
      // unreliable with `-Verb RunAs` (ShellExecute), and piping the result to
      // `Select-Object -ExpandProperty ExitCode` then throws "Process must exit
      // before requested information can be determined". Grab the process handle
      // and wait on it explicitly instead, then propagate the child's exit code.
      //
      // `Start-Process` joins -ArgumentList with plain spaces and adds no
      // quotes of its own, so any argument containing a space has to carry its
      // own double quotes or the elevated process receives a truncated path.
      const argList = psArgs
        .map((arg) => (/\s/.test(arg) ? `"${arg.replace(/"/g, '\\"')}"` : arg))
        .map((arg) => `'${arg.replace(/'/g, "''")}'`)
        .join(',')
      const psScript =
        `$p = Start-Process -FilePath 'powershell.exe' -ArgumentList @(${argList}) ` +
        `-Verb RunAs -PassThru; $p.WaitForExit(); exit $p.ExitCode`
      await execFileAsync('powershell', ['-NoProfile', '-NonInteractive', '-Command', psScript])
    } else {
      const args = ['/bin/sh', installer, '--ctl', ctlSrc]
      if (username) args.push('--uid', username)
      if (elevationRoot) args.push('--root', elevationRoot)
      await execFileAsync('pkexec', args)
    }
  } catch (error) {
    // The installer reports its own reason through the status file; prefer it
    // over the generic "command failed" message, which says nothing about
    // what actually went wrong inside the elevated process.
    const installStatus = readElevationInstallStatus()
    const reason =
      installStatus && installStatus !== 'ok'
        ? installStatus
        : error instanceof Error
          ? error.message
          : 'Elevation setup was cancelled or failed'
    recordAppEvent('error', 'elevation', `Managed elevation install failed: ${reason}`)
    return {
      installed: false,
      reason,
    }
  }
  if (process.platform !== 'win32') {
    // Confirm through the helper's own status (sudo -n is available once the
    // drop-in is installed), so verification also works on distributions where
    // /etc/sudoers.d is not readable by the desktop user.
    let provisioned = false
    const ctl = installedCtlPath()
    for (let i = 0; i < 50; i++) {
      const state = await posixElevationProbe()
      if (state.provisioned) {
        provisioned = true
        break
      }
      await new Promise((resolve) => setTimeout(resolve, 100))
    }
    if (provisioned) {
      // Stage the root-owned allowlist immediately; the agent also reconciles
      // it on its next poll.
      try {
        await execFileAsync('sudo', ['-n', ctl, 'ensure-allowlist'], { timeout: 10000 })
      } catch (error) {
        recordAppEvent(
          'warning',
          'elevation',
          `Managed elevation installed but the allowlist could not be staged: ${String(error)}`,
        )
      }
      recordAppEvent('info', 'elevation', 'Managed elevation installed')
      return { installed: true, reason: null }
    }
    recordAppEvent(
      'warning',
      'elevation',
      'Elevation install completed but the elevation layer could not be confirmed',
    )
    return {
      installed: false,
      reason: 'Elevation installer ran but the elevation layer could not be confirmed',
    }
  }

  // The installer runs via ShellExecute (UAC), which can return before the
  // marker file is fully flushed to disk.  Retry for up to 5 seconds.
  let provisioned = false
  for (let i = 0; i < 50; i++) {
    if (fs.existsSync(elevationDropinPath())) {
      provisioned = true
      break
    }
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
  const installStatus = readElevationInstallStatus()

  // Fallback: if the marker file is still missing but the installer reported
  // "ok" and the scheduled task exists, treat as provisioned.  The marker
  // may have been created in a slightly different path or the file system
  // hasn't flushed yet.
  if (!provisioned && installStatus === 'ok') {
    try {
      const taskCheck = execFileSync('schtasks', ['/query', '/tn', ELEVATION_TASK_NAME], { encoding: 'utf8', stdio: 'pipe' })
      if (taskCheck.includes(ELEVATION_TASK_NAME)) {
        provisioned = true
        // Re-create the marker file since it's missing
        try {
          fs.writeFileSync(elevationDropinPath(), 'installed', { mode: 0o600 })
        } catch {
          // Best-effort
        }
      }
    } catch {
      // schtasks failed; fall through
    }
  }
  if (installStatus && installStatus !== 'ok') {
    // The installer ran and reported a failure. The marker it may have left
    // behind is not proof that the elevation layer works, so report the
    // installer's own reason rather than a generic success.
    recordAppEvent('error', 'elevation', `Managed elevation install failed: ${installStatus}`)
    return { installed: false, reason: installStatus }
  }
  recordAppEvent(provisioned ? 'info' : 'warning', 'elevation', provisioned ? 'Managed elevation installed' : 'Elevation install completed but the elevation marker was not created')
  return { installed: provisioned, reason: provisioned ? null : 'Elevation installer ran but the elevation marker was not created' }
}

/**
 * Re-run the installer when the elevation task is positively stale or missing.
 *
 * The task is created once during the "Manage device" grant. If an older
 * installer left an outdated action (or the task was removed), the agent
 * cannot self-repair because re-creating it needs UAC. The owner already
 * granted access, so we repair it automatically instead of asking them to
 * toggle the permission again; the only interaction is the OS UAC prompt.
 *
 * Runs once per launch and, on failure, at most once per 24h so a declined
 * prompt is not re-offered every time the app starts. An unreadable task is
 * left alone: a needless UAC prompt is worse than a detection miss.
 */
async function repairStaleElevationOnStartup(): Promise<void> {
  if (process.platform !== 'win32') return
  try {
    const status = managedElevationStatus()
    if (!status.provisioned || status.taskCurrent) return
    const cooldownFile = path.join(os.tmpdir(), 'homepot-elevation-repair-attempt.txt')
    try {
      if (fs.existsSync(cooldownFile)) {
        const last = parseInt(fs.readFileSync(cooldownFile, 'utf8').trim(), 10)
        if (Date.now() - last < 24 * 60 * 60 * 1000) return
      }
    } catch {
      // A broken cooldown file must not block a legitimate repair.
    }
    try {
      fs.writeFileSync(cooldownFile, String(Date.now()))
    } catch {
      // Best effort: without the cooldown we may retry once per launch.
    }
    recordAppEvent('info', 'elevation', 'Elevation task stale or missing; repairing automatically')
    const res = await installManagedElevation()
    if (res.installed) {
      try {
        fs.rmSync(cooldownFile, { force: true })
      } catch {
        // Ignore: a leftover cooldown only delays the next repair.
      }
      recordAppEvent('info', 'elevation', 'Elevation repaired automatically')
    } else {
      recordAppEvent('warning', 'elevation', `Elevation auto-repair failed: ${res.reason}`)
    }
  } catch (err) {
    recordAppEvent('warning', 'elevation', `Elevation auto-repair check failed: ${err instanceof Error ? err.message : String(err)}`)
  }
}

async function deprovisionManagedElevation(): Promise<{ deprovisioned: boolean; reason: string | null }> {
  if (elevationSupported() === false) return { deprovisioned: true, reason: null }
  const ctl = installedCtlPath()
  if (process.platform === 'win32') {
    if (!fs.existsSync(elevationDropinPath())) return { deprovisioned: true, reason: null }
    if (!fs.existsSync(ctl)) {
      return { deprovisioned: false, reason: 'homepot-ctl is not installed on this device' }
    }
  } else {
    if (!fs.existsSync(ctl)) return { deprovisioned: true, reason: null }
    // On POSIX distributions where /etc/sudoers.d is not readable by the
    // desktop user, the helper status probe is authoritative. Always attempt
    // deprovision when a working NOPASSWD rule is detected.
    const state = await posixElevationProbe()
    if (!state.provisioned) return { deprovisioned: true, reason: null }
  }
  try {
    if (process.platform === 'win32') {
      // Windows: remove the scheduled task and marker file
      const removeScript = `
        Unregister-ScheduledTask -TaskName '${ELEVATION_TASK_NAME}' -Confirm:$false -ErrorAction SilentlyContinue
        Remove-Item -Path '${elevationDropinPath()}' -Force -ErrorAction SilentlyContinue
      `
      await execFileAsync('powershell', ['-NoProfile', '-NonInteractive', '-Command', removeScript])
    } else {
      await execFileAsync('sudo', ['-n', ctl, 'deprovision'])
    }
    recordAppEvent('info', 'elevation', 'Managed elevation deprovisioned')
    return { deprovisioned: true, reason: null }
  } catch (error) {
    recordAppEvent('warning', 'elevation', `Managed elevation deprovision failed: ${String(error)}`)
    return { deprovisioned: false, reason: error instanceof Error ? error.message : String(error) }
  }
}

async function startDeviceAgentIfProvisioned(): Promise<void> {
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

// Watchdog for the agent child process: a crashed agent is caught by the exit
// handler, but a hung agent never exits. This timer SIGKILLs it after the
// heartbeat has been silent for AGENT_HANG_TIMEOUT_MS, and the exit handler
// then restarts it through the crash-loop supervisor.
function startAgentHangWatcher(): void {
  setInterval(() => {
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

function killEmulator(): void {
  if (!emulatorProcess) return
  recordAppEvent('info', 'emulator', 'Stopping device emulator')
  const processToKill = emulatorProcess
  try {
    processToKill.kill('SIGTERM')
    const killed = processToKill.killed
    emulatorProcess = null
    emulatorDeviceId = null
    if (!killed) {
      setTimeout(() => {
        try { processToKill.kill('SIGKILL') } catch { /* ignore */ }
      }, 3000)
    }
  } catch {
    emulatorProcess = null
    emulatorDeviceId = null
  }
}

/**
 * Persist device (emulator/agent) stdout+stderr to a dedicated file under the
 * repo's `logs/` dir so live output (telemetry, commands, wake-ups) is
 * available on disk regardless of where Electron's console goes. Falls back
 * silently when the logs dir isn't writable (e.g. packaged apps).
 */
/**
 * Resolve a per-device log file under the repo's `logs/` dir, mirroring the
 * standalone launcher convention (`logs/emulator-<instance>.log`).
 */
/**
 * Resolve the centralized logs directory.
 *
 * Windows uses %PROGRAMDATA%\Homepot\logs. Packaged Linux/macOS builds use
 * ~/Homepot/logs because the app resources directory is read-only (AppImage)
 * or root-owned (/opt), and ~/Homepot is where the agent and support bundle
 * collect runtime data. Source/dev runs use the repo logs/ directory.
 */
function getLogsDir(): string {
  let projectRoot: string | undefined
  if (!app.isPackaged) {
    try {
      projectRoot = getProjectRoot()
    } catch {
      projectRoot = undefined
    }
  }
  return deviceLogsDir({
    platform: process.platform,
    programData: process.env.PROGRAMDATA,
    home: os.homedir(),
    userData: app.getPath('userData'),
    projectRoot,
    packaged: app.isPackaged,
  })
}

/** Best-effort log file path; returns null when logging cannot be initialized. */
function deviceLogFile(slug: string, kind: 'emulator' | 'agent'): string | null {
  const safeSlug = slug.replace(/[\\/]/g, '_')
  try {
    const logsDir = getLogsDir()
    fs.mkdirSync(logsDir, { recursive: true })
    const logFile = path.join(logsDir, `${kind}-${safeSlug}.log`)
    // Seed the file eagerly so it exists the moment the process starts, even
    // before the first output line arrives.
    if (!fs.existsSync(logFile)) {
      fs.writeFileSync(
        logFile,
        `[${new Date().toISOString()}] [${kind}] ${kind} log for '${safeSlug}' created\n`,
      )
    }
    return logFile
  } catch {
    // Log file is best-effort; never block agent/emulator startup because of it.
    return null
  }
}

/**
 * Delete per-device stdout/stderr log files (logs/agent-*.log, emulator-*.log)
 * written by deviceLogFile. Best-effort; returns the number removed.
 */
function removeDeviceLogs(kind: 'agent' | 'emulator'): number {
  let entries: string[]
  let logsDir: string
  try {
    logsDir = getLogsDir()
    if (!fs.existsSync(logsDir)) return 0
    entries = fs.readdirSync(logsDir)
  } catch {
    return 0
  }
  let removed = 0
  for (const entry of entries) {
    // Match both active logs (agent-foo.log) and rotated backups
    // (agent-foo.log.1, agent-foo.log.2, …).
    if (!entry.startsWith(`${kind}-`)) continue
    if (!entry.endsWith('.log') && !/\.log\.\d+$/.test(entry)) continue
    try {
      fs.unlinkSync(path.join(logsDir, entry))
      removed += 1
    } catch {
      // Best-effort cleanup; ignore files that cannot be removed.
    }
  }
  return removed
}

/**
 * Persist device (emulator/agent) stdout+stderr to a per-device file so live
 * output (telemetry, commands, wake-ups) is available on disk regardless of
 * where Electron's console goes. Falls back silently when not writable.
 */
// Rotating file handler constants — mirror the Python agent's RotatingFileHandler
// (10 MiB per file, 5 backups) so Electron-captured device logs don't grow
// unbounded on disk.
const DEVICE_LOG_MAX_BYTES = 10 * 1024 * 1024  // 10 MiB
const DEVICE_LOG_BACKUP_COUNT = 5

/**
 * Rotate a device log file when it exceeds DEVICE_LOG_MAX_BYTES.
 *
 * Renames the current file to ``.1``, shifts existing backups (``.1`` → ``.2``,
 * etc.), and deletes the oldest backup (``.5``).  Best-effort: any IO error
 * is swallowed so logging never breaks the app.
 */
function rotateDeviceLog(logFile: string): void {
  try {
    const stat = fs.statSync(logFile)
    if (stat.size < DEVICE_LOG_MAX_BYTES) return

    // Delete the oldest backup
    try { fs.unlinkSync(`${logFile}.${DEVICE_LOG_BACKUP_COUNT}`) } catch { /* ignore */ }

    // Shift existing backups: .4 → .5, .3 → .4, …, .1 → .2
    for (let i = DEVICE_LOG_BACKUP_COUNT - 1; i >= 1; i--) {
      const src = `${logFile}.${i}`
      const dst = `${logFile}.${i + 1}`
      try {
        if (fs.existsSync(src)) {
          try { fs.unlinkSync(dst) } catch { /* ignore */ }
          fs.renameSync(src, dst)
        }
      } catch {
        // Best-effort; ignore individual rotation errors.
      }
    }

    // Rotate current → .1
    const backup1 = `${logFile}.1`
    try { fs.unlinkSync(backup1) } catch { /* ignore */ }
    fs.renameSync(logFile, backup1)
  } catch {
    // Best-effort; never break the app because of log rotation.
  }
}

/**
 * Persist device (emulator/agent) stdout+stderr to a per-device file so live
 * output (telemetry, commands, wake-ups) is available on disk regardless of
 * where Electron's console goes.  Rotates the file when it exceeds 10 MiB
 * (5 backups).  Falls back silently when not writable.
 */
function appendDeviceLog(logFile: string | null, tag: string, line: string): void {
  if (!logFile) return
  try {
    rotateDeviceLog(logFile)
    fs.appendFileSync(logFile, `[${new Date().toISOString()}] [${tag}] ${line}\n`)
  } catch {
    // Log file is best-effort; never break the app because of it.
  }
}

function startEmulatorProcess(emulatorType: string, configPath: string): void {
  const projectRoot = getProjectRoot()
  const emulatorBinary = packagedBinary('homepot-emulator')

  let command: string
  let args: string[]
  let cwd: string | undefined

  if (emulatorBinary) {
    // Packaged apps ship a frozen dispatcher that maps emulator_type → wrapper.
    command = emulatorBinary
    args = ['--config', configPath]
    cwd = undefined
  } else {
    const emulatorScript = path.join(projectRoot, 'emulators', `${emulatorType}_emulator.py`)
    if (!fs.existsSync(emulatorScript)) {
      throw new Error(`Emulator script not found: ${emulatorScript}`)
    }
    const pythonExe = findPython(projectRoot)
    command = pythonExe
    args = ['-u', emulatorScript, '--config', configPath]
    cwd = projectRoot
  }

  emulatorStderr = []
  const deviceSlug = path.basename(configPath).replace(/-config\.json$/, '')
  const logFile = deviceLogFile(deviceSlug, 'emulator')
  const child = spawn(command, args, {
    cwd,
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  emulatorProcess = child

  child.stdout?.on('data', (data: Buffer) => {
    const lines = data.toString().split('\n').filter(Boolean)
    for (const line of lines) {
      safeLog(`[emulator] ${line}`)
      appendDeviceLog(logFile, 'emulator', line)
    }
  })

  child.stderr?.on('data', (data: Buffer) => {
    const lines = data.toString().split('\n').filter(Boolean)
    for (const line of lines) {
      safeError(`[emulator:err] ${line}`)
      appendDeviceLog(logFile, 'emulator:err', line)
    }
    emulatorStderr = [...emulatorStderr, ...lines].slice(-15)
  })

  child.on('error', (error) => {
    recordAppEvent('error', 'emulator', `Device emulator process error: ${error.message}`)
  })

  child.on('exit', (code) => {
    safeLog(`[emulator] exited with code ${code}`)
    recordAppEvent(code === 0 ? 'info' : 'error', 'emulator', `Device emulator exited with code ${code ?? 'unknown'}`)
    if (emulatorProcess === child) {
      emulatorProcess = null
      emulatorDeviceId = null
    }
  })
}

function resumePersistedEmulator(): void {
  const credentials = readCredentialsFile()
  const deviceName = credentials.device_name
  if (credentials.enrollment_method !== 'emulated' || !credentials.device_id || !deviceName) {
    return
  }

  const configPath = path.join(EMULATOR_DIR, `${deviceName}-config.json`)
  const emulatorCredentialsPath = path.join(EMULATOR_DIR, `${deviceName}.json`)
  if (!fs.existsSync(configPath) || !fs.existsSync(emulatorCredentialsPath)) {
    console.warn(`[emulator] Cannot resume ${deviceName}: saved config or credentials are missing`)
    recordAppEvent('warning', 'emulator', 'Saved device emulator could not resume because local files are missing')
    return
  }

  try {
    const config = JSON.parse(fs.readFileSync(configPath, 'utf-8')) as EmulatorFileConfig
    const emulatorType = config.emulator_type ?? inferEmulatorType(config.os_details)
    startEmulatorProcess(emulatorType, configPath)
    emulatorDeviceId = credentials.device_id
    safeLog(`[emulator] Resumed ${deviceName} (${emulatorDeviceId})`)
    recordAppEvent('info', 'emulator', 'Saved device emulator resumed successfully')
  } catch (error) {
    safeError(`[emulator] Failed to resume ${deviceName}: ${String(error)}`)
    recordAppEvent('error', 'emulator', `Saved device emulator failed to resume: ${error instanceof Error ? error.message : 'unknown error'}`)
  }
}

/**
 * Resolve the path of a frozen PyInstaller binary shipped as an
 * extraResource (``<resources>/bin/<name>/<name>``). Returns null in dev /
 * unpackaged runs so callers fall back to launching Python from the repo.
 */
function packagedBinary(name: string): string | null {
  if (!app.isPackaged) return null
  const base = path.join(process.resourcesPath, 'bin', name, name)
  for (const candidate of [`${base}.exe`, base]) {
    if (fs.existsSync(candidate)) return candidate
  }
  return null
}

function findPython(projectRoot: string): string {
  const candidates = [
    path.join(projectRoot, '.venv', 'bin', 'python3'),
    path.join(projectRoot, '.venv', 'Scripts', 'python.exe'),
    'python3',
    'python',
  ]
  for (const candidate of candidates) {
    try {
      fs.accessSync(candidate, fs.constants.X_OK)
      return candidate
    } catch {
      // Try next candidate
    }
  }
  return 'python3'
}

function getProjectRoot(): string {
  let candidate = process.env.VITE_DEV_SERVER_URL
    ? process.cwd()
    : path.dirname(app.getAppPath())

  while (true) {
    if (fs.existsSync(path.join(candidate, 'emulators'))) {
      return candidate
    }
    const parent = path.dirname(candidate)
    if (parent === candidate) {
      return process.env.VITE_DEV_SERVER_URL ? process.cwd() : path.dirname(app.getAppPath())
    }
    candidate = parent
  }
}

function pollForCredentials(credsPath: string, timeoutMs: number): Promise<Record<string, string> | null> {
  return new Promise((resolve) => {
    const start = Date.now()
    const poll = () => {
      if (fs.existsSync(credsPath)) {
        try {
          const data = JSON.parse(fs.readFileSync(credsPath, 'utf-8'))
          if (data.device_id && data.api_key) {
            resolve(data)
            return
          }
        } catch { /* file may still be being written */ }
      }
      // Abort early if the emulator process has already exited (e.g. a python
      // import failure like missing httpx) so the error surfaces immediately
      // instead of waiting out the timeout.
      if (!emulatorProcess) {
        resolve(null)
        return
      }
      if (Date.now() - start >= timeoutMs) {
        resolve(null)
        return
      }
      setTimeout(poll, 500)
    }
    poll()
  })
}

app.whenReady().then(() => {
  if (!hasSingleInstanceLock) return
  if (process.platform === 'win32') {
    app.setAppUserModelId('com.homepot.agent')
  }
  applySourceAppIcon()
  if (linuxAutostartSupported()) {
    const sync = syncLinuxAutostartExecutable(linuxAutostartEnv())
    if (sync.error) {
      recordAppEvent('warning', 'settings', `Failed to refresh Linux autostart entry: ${sync.error}`)
    } else if (sync.updated) {
      recordAppEvent('info', 'settings', 'Updated Linux autostart entry for the current executable')
    }
  }
  const isFirstLaunch = !fs.existsSync(getAppLogFile())
  if (isFirstLaunch) {
    recordAppEvent('info', 'installation', 'Installation completed; HOMEPOT Agent launched for the first time')
    // New packaged installs resume automatically after a reboot — a host
    // restart must not leave the device offline until the app is reopened.
    // Source/dev checkouts are left untouched so the raw electron binary is
    // never registered as a login item.
    if (app.isPackaged) {
      setLaunchAtLogin(true)
      recordAppEvent('info', 'settings', 'Launch at login enabled automatically for the packaged install')
    }
  }
  recordAppEvent('info', 'application', `HOMEPOT Agent ${app.getVersion()} started`)
  // macOS launches the app already in its hidden state when it is a hidden
  // login item. On Linux the XDG autostart entry passes --hidden so the same
  // tray-first startup applies; the window is revealed from the tray.
  hiddenLoginLaunch =
    process.platform === 'darwin'
      ? app.getLoginItemSettings().wasOpenedAtLogin
      : process.platform === 'linux' && process.argv.includes('--hidden')
  registerIpcHandlers()
  adoptExistingEmulatorDevice()
  resumePersistedEmulator()
  migrateAgentConfigToMachineRoot()
  // Async because the service install (Windows) must finish before the app
  // decides between the service and the child-process model.
  void startDeviceAgentIfProvisioned()
  startAgentHangWatcher()
  createWindow()
  createTray()
  // Repair a stale elevation task in the background so a UAC prompt never
  // blocks the window from appearing.
  void repairStaleElevationOnStartup()

  scheduleAutoUpdateChecks()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow()
    } else if (mainWindow) {
      // The window can exist but stay hidden after a login-item or tray launch;
      // a dock click is the operator asking for it back on screen.
      mainWindow.show()
      mainWindow.focus()
    }
  })
})

app.on('before-quit', () => {
  isQuitting = true
  recordAppEvent('info', 'application', 'HOMEPOT Agent is stopping')
  killEmulator()
  killAgent()
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit()
  }
})
