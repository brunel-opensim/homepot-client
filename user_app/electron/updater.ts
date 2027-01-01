import {
  app,
  autoUpdater as nativeAutoUpdater,
  BrowserWindow,
  Notification,
  powerMonitor,
} from 'electron'
import { autoUpdater } from 'electron-updater'
import fs from 'node:fs'
import path from 'node:path'
import os from 'node:os'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { recordAppEvent } from './appLog'
import { getProjectRoot } from './appPaths'
import { readCredentialsFile, resolveBackendUrl } from './credentials'
import type { BuildMode, SourceUpdateInfo, UpdateState } from '../src/types/update'

const execFileAsync = promisify(execFile)

// On macOS, Gatekeeper sets the com.apple.quarantine extended attribute on
// files downloaded via HTTP. Squirrel.Mac inherits this flag on the installed
// app, which blocks launch without "Open Anyway". Remove it so auto-updates
// work seamlessly, mirroring the silent NSIS install on Windows.
async function removeMacQuarantine(filePath: string): Promise<void> {
  if (process.platform !== 'darwin') return
  try {
    await execFileAsync('xattr', ['-dr', 'com.apple.quarantine', filePath])
  } catch {
    // xattr returns non-zero if the attribute is absent; that is fine.
  }
}

interface UpdaterHooks {
  refreshUpdateIndicators: () => void
  prepareAndQuitAndInstall: () => Promise<void>
  stopDeviceProcessesForUpdate: () => void
  resumeAfterFailedInstall: () => void | Promise<void>
}

let updaterHooks: UpdaterHooks = {
  refreshUpdateIndicators: () => {},
  prepareAndQuitAndInstall: async () => {},
  stopDeviceProcessesForUpdate: () => {},
  resumeAfterFailedInstall: () => {},
}

export function configureUpdater(hooks: UpdaterHooks): void {
  updaterHooks = hooks
}

// --- Auto-update state (electron-updater packaged / git source) -------------
let updateState: UpdateState = { kind: 'idle' }
let lastCheckedAt: string | null = null

// Update detection cadence. The feed is a small latest*.yml, so polling often
// is cheap; the point is to surface a release within minutes, not hours.
const UPDATE_INITIAL_DELAY_MS = 5_000
const UPDATE_POLL_INTERVAL_MS = 10 * 60 * 1000
export const UPDATE_FOCUS_MIN_GAP_MS = 2 * 60 * 1000

// Coalesce overlapping checks (launch timer, focus, Settings mount, resume)
// onto one in-flight promise: electron-updater rejects a second concurrent
// check, and callers should not have to care.
let updateCheckInFlight: Promise<Record<string, unknown>> | null = null

// The version known to be available, kept separately from updateState so a
// brief `checking` state does not make the tray indicator flicker off.
let availableUpdateVersion: string | null = null

// When true, a one-shot update (app:updateNow) is in flight: once an update is
// available it is downloaded, and once downloaded it is installed immediately.
// The background auto-check never sets this, so it stays check-only.
let installOnDownload = false

// True while a rollback to the `previous` channel is in flight, so the update
// lifecycle handlers can restore the default channel once it settles.
let rollingBack = false

// Command id (if any) of the in-flight `update_app` / `rollback_app` command
// triggered via the agent's stdout marker. When set, the lifecycle handlers
// report the terminal outcome back to the backend so the command log reflects
// success/failure instead of the initial "initiated" acknowledgement.
let pendingUpdateCommandId: string | undefined

// Set right before calling quitAndInstall() so an error emitted by Squirrel
// can restore the agent service the caller stopped to prepare the install.
let installStarted = false

// macOS Squirrel.Mac emits its own native 'update-downloaded' event only after
// it has fetched and staged the update bundle and is ready to install. The
// electron-updater 'update-downloaded' event fires earlier, when the JS
// download lands in the updater cache. Installing on that early event races a
// still-running Squirrel fetch (or reuses a stale squirrelDownloadedUpdate flag
// inside MacUpdater and closes the proxy server before Squirrel reads it), so
// on macOS wait for the native event before stopping services and quitting.
let nativeMacUpdateReady = false
let pendingMacInstall = false

function clearPendingMacInstall(): void {
  pendingMacInstall = false
}

function wireNativeMacUpdater(): void {
  if (process.platform !== 'darwin') return
  const native = nativeAutoUpdater as unknown as {
    on?: (event: string, handler: () => void) => void
  }
  if (!native || typeof native.on !== 'function') return
  native.on('update-downloaded', () => {
    nativeMacUpdateReady = true
    if (!pendingMacInstall) return
    pendingMacInstall = false
    recordAppEvent('info', 'updater', 'macOS updater staged the update bundle')
    if (installOnDownload) beginInstallAfterDownloaded()
  })
}

export function getAvailableUpdateVersion(): string | null {
  return availableUpdateVersion
}

export function quitAndInstallUpdate(): void {
  installStarted = true
  try {
    autoUpdater.quitAndInstall()
  } catch (err) {
    handleUpdaterError(err)
  }
}

export function getUpdateSnapshot(): {
  state: UpdateState
  currentVersion: string
  mode: BuildMode
  lastCheckedAt: string | null
} {
  return { state: updateState, currentVersion: app.getVersion(), mode: updateMode(), lastCheckedAt }
}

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

function takePendingUpdateCommand(): string | undefined {
  const commandId = pendingUpdateCommandId
  pendingUpdateCommandId = undefined
  return commandId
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
  updaterHooks.refreshUpdateIndicators()
}

function showUpdateNotification(title: string, body: string): void {
  try {
    new Notification({ title, body }).show()
  } catch {
    // Notifications may be unavailable on some platforms; ignore.
  }
}

function handleUpdateAvailable(info: { version: string }): void {
  availableUpdateVersion = info.version
  // While the native macOS updater is still staging the bundle, a repeated
  // check must not reset the pending install or restart the download:
  // electron-updater may return the still-active download promise without
  // emitting another 'update-downloaded' event, stranding the one-shot update.
  if (pendingMacInstall) {
    recordAppEvent(
      'info',
      'updater',
      `Ignoring repeated update-available v${info.version} while macOS updater stages the update`,
    )
    return
  }
  recordAppEvent('info', 'updater', `Update available: version=${info.version} full=${JSON.stringify(info)}`)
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
    // A new download must wait for a fresh native Squirrel event on macOS
    // instead of reusing readiness left over from an earlier download.
    if (process.platform === 'darwin') {
      nativeMacUpdateReady = false
      clearPendingMacInstall()
    }
    updateState = { kind: 'downloading', percent: 0 }
    sendUpdateStatus()
    autoUpdater.downloadUpdate()
    return
  }
  showUpdateNotification(
    'HOMEPOT Agent update available',
    `Version ${info.version} is ready to download.`,
  )
}

function handleUpdateNotAvailable(): void {
  recordAppEvent('info', 'updater', 'Update not available (current version is up to date)')
  const wasRollingBack = rollingBack
  const cmdId = pendingUpdateCommandId
  installOnDownload = false
  clearPendingMacInstall()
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
}

function beginInstallAfterDownloaded(): void {
  // Installation is taking over; do not let a later background check start
  // another automatic download while the quit is still in flight.
  installOnDownload = false
  const cmdId = takePendingUpdateCommand()
  recordAppEvent(
    'info',
    'updater',
    rollingBack
      ? 'Restarting to install the previous version'
      : 'Restarting to install the update',
  )
  if (!cmdId) {
    void updaterHooks.prepareAndQuitAndInstall()
    return
  }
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
    void updaterHooks.prepareAndQuitAndInstall()
  })
}

function handleUpdateDownloaded(info: { version: string }): void {
  availableUpdateVersion = info.version
  // Remove the quarantine flag from the cached update zip before Squirrel.Mac
  // installs it, so Gatekeeper does not block the relaunch.
  if (process.platform === 'darwin') {
    const cacheDir = path.join(os.homedir(), 'Library', 'Caches', 'homepot-agent-updater')
    void removeMacQuarantine(path.join(cacheDir, 'update.zip'))
  }
  updateState = { kind: 'downloaded', version: info.version }
  sendUpdateStatus()
  recordAppEvent('info', 'updater', `Update downloaded v${info.version}`)
  if (!installOnDownload) {
    showUpdateNotification(
      'HOMEPOT Agent update ready',
      `Version ${info.version} has been downloaded. Restart to finish installing.`,
    )
    return
  }
  if (process.platform === 'darwin' && !nativeMacUpdateReady) {
    pendingMacInstall = true
    recordAppEvent('info', 'updater', 'Waiting for macOS updater to stage the update bundle')
    return
  }
  beginInstallAfterDownloaded()
}

function handleUpdaterError(err: unknown): void {
  const installAttemptFailed = installStarted
  installStarted = false
  const cmdId = takePendingUpdateCommand()
  installOnDownload = false
  clearPendingMacInstall()
  if (rollingBack) resetUpdaterChannel()
  const raw = String(err instanceof Error ? err.message : err)
  const stack = err instanceof Error ? (err.stack ?? '') : ''
  const message = friendlyUpdateError(raw)
  updateState = recoverFromDownloadError(message)
  sendUpdateStatus()
  recordAppEvent('error', 'updater', `Update error: ${raw}`)
  recordAppEvent('error', 'updater', `Update error stack: ${stack}`)
  recordAppEvent('error', 'updater', `Update error state: kind=${updateState.kind} installAttemptFailed=${installAttemptFailed} cmdId=${cmdId ?? 'none'}`)
  if (installAttemptFailed) {
    void updaterHooks.resumeAfterFailedInstall()
  }
  if (cmdId) {
    void reportCommandResult(cmdId, 'failed', { message })
  }
}

function setupAutoUpdater(): void {
  if (!updaterConfigured() || (autoUpdater as unknown as { __wired?: boolean }).__wired) {
    return
  }
  ;(autoUpdater as unknown as { __wired: boolean }).__wired = true

  autoUpdater.autoDownload = false
  wireNativeMacUpdater()

  // Log the resolved feed configuration for debugging update failures.
  try {
    const feedUrl = (autoUpdater as unknown as { feedUrl?: string }).feedUrl
    recordAppEvent('info', 'updater', `Auto-updater configured: feedUrl=${feedUrl ?? '<from app-update.yml>'} channel=${autoUpdater.channel ?? '<default>'} platform=${process.platform} version=${app.getVersion()}`)
  } catch (e) {
    recordAppEvent('warning', 'updater', `Could not log auto-updater config: ${String(e)}`)
  }

  autoUpdater.on('checking-for-update', () => {
    updateState = { kind: 'checking', channel: 'packaged' }
    sendUpdateStatus()
  })
  autoUpdater.on('update-available', handleUpdateAvailable)
  autoUpdater.on('update-not-available', handleUpdateNotAvailable)
  autoUpdater.on('download-progress', (progress) => {
    updateState = { kind: 'downloading', percent: Math.round(progress.percent) }
    sendUpdateStatus()
  })
  autoUpdater.on('update-downloaded', handleUpdateDownloaded)
  autoUpdater.on('error', handleUpdaterError)
}

// Map electron-updater's raw (and often verbose) error messages to short,
// actionable text for the UI. The raw message is still recorded in the app
// event log for debugging.
function friendlyUpdateError(message: string): string {
  const m = message.toLowerCase()
  if (m.includes('403') || m.includes('forbidden')) {
    return 'Update feed unavailable (access denied). The downloads may not be published yet.'
  }
  if (['404', 'not found', 'err_updater_channel_file_not_found', 'cannot find channel'].some((s) => m.includes(s))) {
    return 'No update feed found. The server may not have published this release yet.'
  }
  if (['enotfound', 'econnrefused', 'etimedout', 'econnreset', 'network', 'timeout', 'socket hang up'].some((s) => m.includes(s))) {
    return 'Could not reach the update server. Check your network connection.'
  }
  if (
    m.includes('code signature') ||
    m.includes('did not pass validation') ||
    m.includes('code failed to satisfy')
  ) {
    return 'Automatic update could not be installed because this macOS build is not Developer ID signed. Install the latest DMG or ZIP manually from the Downloads page.'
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

export function performUpdateCheck(): Promise<Record<string, unknown>> {
  if (updateCheckInFlight) return updateCheckInFlight
  updateCheckInFlight = doPerformUpdateCheck().finally(() => {
    updateCheckInFlight = null
  })
  return updateCheckInFlight
}

async function performSourceUpdateCheck(
  mode: BuildMode,
  currentVersion: string,
): Promise<Record<string, unknown>> {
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

async function performPackagedUpdateCheck(
  mode: BuildMode,
  currentVersion: string,
): Promise<Record<string, unknown>> {
  setupAutoUpdater()
  if (!updaterConfigured()) {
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
    recordAppEvent('info', 'updater', `Starting packaged update check (version=${currentVersion}, mode=${mode})`)
    await autoUpdater.checkForUpdates()
    sendUpdateStatus()
    recordAppEvent('info', 'updater', `Packaged update check completed (version=${currentVersion})`)
    return { mode, status: 'checking', currentVersion }
  } catch (err) {
    const raw = String(err instanceof Error ? err.message : err)
    const stack = err instanceof Error ? (err.stack ?? '') : ''
    const message = friendlyUpdateError(raw)
    recordAppEvent('error', 'updater', `Update check failed: ${raw}`)
    recordAppEvent('error', 'updater', `Update check error stack: ${stack}`)
    recordAppEvent('error', 'updater', `Update check error detail: mode=${mode} version=${currentVersion} raw=${raw}`)
    updateState = { kind: 'error', message }
    sendUpdateStatus()
    return { mode, status: 'error', currentVersion, message }
  }
}

async function doPerformUpdateCheck(): Promise<Record<string, unknown>> {
  lastCheckedAt = new Date().toISOString()
  const mode = updateMode()
  const currentVersion = app.getVersion()
  if (mode === 'source') {
    return performSourceUpdateCheck(mode, currentVersion)
  }
  return performPackagedUpdateCheck(mode, currentVersion)
}

async function runAutoUpdateCheck(): Promise<void> {
  try {
    await performUpdateCheck()
  } catch (err) {
    recordAppEvent('error', 'updater', `Auto update check failed: ${String(err)}`)
  }
}

/** Run a background check unless one is in flight or the last one is recent. */
export function maybeRunAutoUpdateCheck(minGapMs: number): void {
  if (updateCheckInFlight) return
  const last = lastCheckedAt ? Date.parse(lastCheckedAt) : 0
  if (Number.isFinite(last) && Date.now() - last < minGapMs) return
  void runAutoUpdateCheck()
}

export function scheduleAutoUpdateChecks(): void {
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

async function readSourceGitState(root: string, result: SourceUpdateInfo): Promise<void> {
  result.branch = (await tryGit(['rev-parse', '--abbrev-ref', 'HEAD'], root)) ?? '?'
  result.headSha = (await tryGit(['rev-parse', '--short', 'HEAD'], root)) ?? '?'
  result.currentTag = await tryGit(['describe', '--tags', '--exact-match', 'HEAD'], root)
  const tags = await tryGit(['tag', '--list', '--sort=-version:refname'], root)
  result.latestTag = tags ? tags.split('\n')[0] || null : null
  result.dirty = Boolean(await tryGit(['status', '--porcelain'], root))
}

async function readSourceTracking(root: string, result: SourceUpdateInfo): Promise<void> {
  const upstream = await tryGit(['rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{u}'], root)
  const base = upstream ?? 'origin/HEAD'
  const ahead = await tryGit(['rev-list', '--count', `${base}..HEAD`], root)
  const behind = await tryGit(['rev-list', '--count', `HEAD..${base}`], root)
  result.aheadCount = Number.parseInt(ahead ?? '0', 10)
  result.behindCount = Number.parseInt(behind ?? '0', 10)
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
  await readSourceGitState(root, result)
  await readSourceTracking(root, result)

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
    updaterHooks.stopDeviceProcessesForUpdate()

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
  updaterHooks.stopDeviceProcessesForUpdate()
  app.relaunch()
  app.exit(0)
  return { status: 'installing' }
}

async function runSourceOneShotUpdate(): Promise<Record<string, unknown>> {
  const result = await applySourceUpdate()
  const cmdId = takePendingUpdateCommand()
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

async function runPackagedOneShotUpdate(): Promise<Record<string, unknown>> {
  if (!updaterConfigured()) {
    const cmdId = takePendingUpdateCommand()
    if (cmdId) await reportCommandResult(cmdId, 'failed', { message: 'updates not available for this build' })
    return { status: 'disabled' }
  }
  setupAutoUpdater()
  installOnDownload = true
  try {
    // Outcome is reported by the lifecycle handlers (no-update / downloaded / error).
    return await performUpdateCheck()
  } catch (err) {
    const cmdId = takePendingUpdateCommand()
    installOnDownload = false
    const raw = String(err instanceof Error ? err.message : err)
    const message = friendlyUpdateError(raw)
    recordAppEvent('error', 'updater', `One-shot update failed: ${raw}`)
    if (cmdId) await reportCommandResult(cmdId, 'failed', { message })
    return { status: 'error', message }
  }
}

// One-shot update: check, download, and restart-to-install in a single action.
// The background auto-check stays check-only; only the IPC handler and the
// `update_app` command (via the agent's stdout marker) arm the auto-install
// path through `installOnDownload`.
export async function runOneShotUpdate(commandId?: string): Promise<Record<string, unknown>> {
  pendingUpdateCommandId = commandId
  // A normal update must never downgrade; drop any channel left from a rollback.
  if (rollingBack) resetUpdaterChannel()
  if (updateMode() === 'source') {
    return runSourceOneShotUpdate()
  }
  return runPackagedOneShotUpdate()
}

async function clearRollbackAndReport(cmdId: string | undefined, message: string): Promise<void> {
  installOnDownload = false
  resetUpdaterChannel()
  if (cmdId) await reportCommandResult(cmdId, 'failed', { message })
}

// Roll back to the previously served release through the `previous` update
// channel. The channel setter enables `allowDowngrade`, so the older version is
// treated as an available update. Differential download is disabled: a
// downgrade has no valid "old" blockmap base, and a full re-download is the
// reliable path for an emergency rollback. The lifecycle handlers restore the
// `latest` channel if the rollback cannot start (no previous feed, download
// error).
export async function runRollback(commandId?: string): Promise<Record<string, unknown>> {
  pendingUpdateCommandId = commandId
  if (updateMode() === 'source') {
    const cmdId = takePendingUpdateCommand()
    const message = 'Rollback is only available for packaged builds'
    recordAppEvent('error', 'updater', message)
    if (cmdId) await reportCommandResult(cmdId, 'failed', { message })
    return { status: 'disabled', message }
  }
  if (!updaterConfigured()) {
    const cmdId = takePendingUpdateCommand()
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
      const cmdId = takePendingUpdateCommand()
      await clearRollbackAndReport(cmdId, String(result.message ?? 'rollback failed'))
      return result
    }
    return result
  } catch (err) {
    const cmdId = takePendingUpdateCommand()
    const raw = String(err instanceof Error ? err.message : err)
    const message = friendlyUpdateError(raw)
    recordAppEvent('error', 'updater', `Rollback failed: ${raw}`)
    await clearRollbackAndReport(cmdId, message)
    return { status: 'error', message }
  }
}
