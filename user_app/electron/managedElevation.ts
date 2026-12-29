import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { execFile, execFileSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { promisify } from 'node:util'
import { recordAppEvent } from './appLog'
import { getProjectRoot } from './appPaths'
import { posixElevationState, type PosixElevationState } from './elevationState'
import { homepotDataDir } from './runtimePaths'

const execFileAsync = promisify(execFile)
const ELEVATION_TASK_NAME = 'HOMEPOT-Elevation'

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/** Install root of the elevation helper (`%PROGRAMDATA%\Homepot`). */
function elevationRootPath(): string {
  if (process.env.HOMEPOT_ELEVATION_ROOT) return process.env.HOMEPOT_ELEVATION_ROOT
  if (process.platform === 'win32') {
    return path.join(process.env.PROGRAMDATA || 'C:\\ProgramData', 'Homepot')
  }
  return '/usr/local/homepot'
}

function tryRemoveFile(filePath: string): void {
  try {
    fs.rmSync(filePath, { force: true })
  } catch {
    // Best effort: leftover files are overwritten or ignored by the next request.
  }
}

function readElevationResult(resultPath: string): { ok: boolean; stdout: string; stderr: string } {
  let parsed: Record<string, unknown> = {}
  try {
    // Windows PowerShell writes UTF-8 with a BOM, which JSON.parse rejects.
    parsed = JSON.parse(fs.readFileSync(resultPath, 'utf8').replace(/^\uFEFF/, '')) as Record<string, unknown>
  } catch {
    parsed = {}
  }
  tryRemoveFile(resultPath)
  const exitCode = typeof parsed.exit_code === 'number' ? parsed.exit_code : 1
  return {
    ok: exitCode === 0,
    stdout: typeof parsed.stdout === 'string' ? parsed.stdout : '',
    stderr: typeof parsed.stderr === 'string' ? parsed.stderr : '',
  }
}

async function waitForElevationResult(
  resultPath: string,
  timeoutMs: number,
): Promise<{ ok: boolean; stdout: string; stderr: string } | null> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    await sleep(500)
    if (!fs.existsSync(resultPath)) continue
    return readElevationResult(resultPath)
  }
  return null
}

/**
 * Run one fixed privileged operation through the installed POSIX helper
 * (`sudo -n <homepot-ctl> <op> [args]`) and return its result. Used on macOS
 * for the LaunchDaemon lifecycle; the helper itself validates its operands.
 */
export async function runPosixElevationOp(
  op: string,
  args: string[] = [],
  timeoutMs = 60_000,
): Promise<{ ok: boolean; stdout: string; stderr: string; error?: string }> {
  if (process.platform === 'win32') {
    return { ok: false, stdout: '', stderr: '', error: 'POSIX elevation is not available on Windows' }
  }
  const ctl = installedCtlPath()
  if (!fs.existsSync(ctl)) {
    return { ok: false, stdout: '', stderr: '', error: `homepot-ctl is not installed (${ctl})` }
  }
  try {
    const { stdout, stderr } = await execFileAsync('sudo', ['-n', ctl, op, ...args], {
      timeout: timeoutMs,
    })
    return { ok: true, stdout: String(stdout ?? ''), stderr: String(stderr ?? '') }
  } catch (error) {
    const failure = error as { stdout?: string; stderr?: string; message?: string }
    const stdout = String(failure.stdout ?? '')
    const stderr = String(failure.stderr ?? '')
    return {
      ok: false,
      stdout,
      stderr,
      error: stderr.trim() || failure.message || String(error),
    }
  }
}

/**
 * Run one privileged operation through the SYSTEM scheduled task and return its
 * result. Windows only; every caller already checks the platform.
 */
export async function runWindowsElevationOp(
  op: string,
  script: string | null,
  timeoutMs = 120_000,
): Promise<{ ok: boolean; stdout: string; stderr: string; error?: string }> {
  const requestId = randomBytes(16).toString('hex')
  const requestPath = path.join(elevationRootPath(), 'elevation-request.json')
  const resultPath = path.join(elevationRootPath(), `elevation-result-${requestId}.json`)
  tryRemoveFile(requestPath)
  tryRemoveFile(resultPath)
  try {
    fs.writeFileSync(requestPath, JSON.stringify({ request_id: requestId, op, script }))
  } catch (error) {
    return { ok: false, stdout: '', stderr: '', error: `could not write the elevation request: ${String(error)}` }
  }
  try {
    await execFileAsync('schtasks', ['/run', '/tn', ELEVATION_TASK_NAME], { timeout: 10000 })
  } catch (error) {
    tryRemoveFile(requestPath)
    return { ok: false, stdout: '', stderr: '', error: `could not trigger the elevation task: ${String(error)}` }
  }
  const result = await waitForElevationResult(resultPath, timeoutMs)
  if (result) return result
  tryRemoveFile(requestPath)
  return { ok: false, stdout: '', stderr: '', error: 'the elevation request timed out' }
}

// --- Managed elevation (scoped sudoers + homepot-ctl) ------------------------

/**
 * Managed elevation follows the trust model for real devices: install is
 * unprivileged, so the first "Manage device" (root_access) grant needs a
 * one-time OS admin prompt that installs `homepot-ctl` plus a sudoers rule
 * scoped to that single helper. The User App remembers that approval locally
 * so later grants reuse the installed layer without prompting again.
 *
 * Revoking Manage updates backend consent only. The local elevation layer and
 * boot-time agent service stay in place so the device remains enrolled and
 * connected; the backend permission gate refuses Manage commands until the
 * owner grants access again.
 */

const ELEVATION_OPS = ['restart', 'shutdown'] as const

export function elevationSupported(): boolean {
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

export function installedCtlPath(): string {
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
 * File the User App keeps to remember that the owner already approved the
 * one-time OS elevation install. It lives in the app's writable data directory
 * on POSIX and reuses the existing installed marker on Windows; tests redirect
 * it through HOMEPOT_ELEVATION_ROOT.
 */
function elevationApprovalMarkerPath(): string {
  if (process.platform === 'win32') return elevationDropinPath()
  if (process.env.HOMEPOT_ELEVATION_ROOT) {
    return path.join(process.env.HOMEPOT_ELEVATION_ROOT, 'elevation_installed.marker')
  }
  return path.join(homepotDataDir(), 'elevation_installed.marker')
}

function rememberElevationApproval(): void {
  try {
    const marker = elevationApprovalMarkerPath()
    fs.mkdirSync(path.dirname(marker), { recursive: true, mode: 0o700 })
    fs.writeFileSync(marker, 'installed', { mode: 0o600 })
    fs.chmodSync(marker, 0o600)
  } catch (error) {
    recordAppEvent(
      'warning',
      'elevation',
      `Could not persist the managed elevation approval locally: ${String(error)}`,
    )
  }
}

function hasRememberedElevationApproval(): boolean {
  return fs.existsSync(elevationApprovalMarkerPath())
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

export function managedElevationStatus() {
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

async function runMacElevationInstaller(
  installer: string,
  ctlSrc: string,
  elevationRoot: string,
  username: string,
): Promise<void> {
  let script = `/bin/sh ${shellQuote(installer)} --ctl ${shellQuote(ctlSrc)}`
  if (username) script += ` --uid ${shellQuote(username)}`
  if (elevationRoot) script += ` --root ${shellQuote(elevationRoot)}`
  // The one place the owner is explicitly asked for admin authorisation.
  await execFileAsync('osascript', ['-e', `do shell script ${JSON.stringify(script)} with administrator privileges`])
}

function quoteWindowsArgument(arg: string): string {
  const value = /\s/.test(arg) ? `"${arg.replace(/"/g, '\\"')}"` : arg
  return `'${value.replace(/'/g, "''")}'`
}

async function runWindowsElevationInstaller(
  installer: string,
  ctlSrc: string,
  elevationRoot: string,
): Promise<void> {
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
  const argList = psArgs.map(quoteWindowsArgument).join(',')
  const psScript =
    `$p = Start-Process -FilePath 'powershell.exe' -ArgumentList @(${argList}) ` +
    `-Verb RunAs -PassThru; $p.WaitForExit(); exit $p.ExitCode`
  await execFileAsync('powershell', ['-NoProfile', '-NonInteractive', '-Command', psScript])
}

async function runLinuxElevationInstaller(
  installer: string,
  ctlSrc: string,
  elevationRoot: string,
  username: string,
): Promise<void> {
  const args = ['/bin/sh', installer, '--ctl', ctlSrc]
  if (username) args.push('--uid', username)
  if (elevationRoot) args.push('--root', elevationRoot)
  await execFileAsync('pkexec', args)
}

async function runElevationInstaller(
  installer: string,
  ctlSrc: string,
  elevationRoot: string,
  username: string,
): Promise<void> {
  if (process.platform === 'darwin') {
    await runMacElevationInstaller(installer, ctlSrc, elevationRoot, username)
  } else if (process.platform === 'win32') {
    await runWindowsElevationInstaller(installer, ctlSrc, elevationRoot)
  } else {
    await runLinuxElevationInstaller(installer, ctlSrc, elevationRoot, username)
  }
}

async function waitForElevationProvisioned(
  check: () => boolean | Promise<boolean>,
): Promise<boolean> {
  for (let i = 0; i < 50; i++) {
    if (await check()) return true
    await sleep(100)
  }
  return false
}

async function confirmPosixInstall(): Promise<{ installed: boolean; reason: string | null }> {
  // Confirm through the helper's own status (sudo -n is available once the
  // drop-in is installed), so verification also works on distributions where
  // /etc/sudoers.d is not readable by the desktop user.
  const provisioned = await waitForElevationProvisioned(async () => (await posixElevationProbe()).provisioned)
  if (provisioned) {
    // Stage the root-owned allowlist immediately; the agent also reconciles
    // it on its next poll.
    try {
      const ctl = installedCtlPath()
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

function ensureWindowsElevationMarker(): boolean {
  try {
    const taskCheck = execFileSync('schtasks', ['/query', '/tn', ELEVATION_TASK_NAME], { encoding: 'utf8', stdio: 'pipe' })
    if (!taskCheck.includes(ELEVATION_TASK_NAME)) return false
    // Re-create the marker file since it's missing
    try {
      fs.writeFileSync(elevationDropinPath(), 'installed', { mode: 0o600 })
    } catch {
      // Best-effort
    }
    return true
  } catch {
    return false
  }
}

async function confirmWindowsInstall(): Promise<{ installed: boolean; reason: string | null }> {
  // The installer runs via ShellExecute (UAC), which can return before the
  // marker file is fully flushed to disk. Retry for up to 5 seconds.
  let provisioned = await waitForElevationProvisioned(() => fs.existsSync(elevationDropinPath()))
  const installStatus = readElevationInstallStatus()

  // Fallback: if the marker file is still missing but the installer reported
  // "ok" and the scheduled task exists, treat as provisioned. The marker
  // may have been created in a slightly different path or the file system
  // hasn't flushed yet.
  if (!provisioned && installStatus === 'ok') {
    provisioned = ensureWindowsElevationMarker()
  }
  if (installStatus && installStatus !== 'ok') {
    // The installer ran and reported a failure. The marker it may have left
    // behind is not proof that the elevation layer works, so report the
    // installer's own reason rather than a generic success.
    recordAppEvent('error', 'elevation', `Managed elevation install failed: ${installStatus}`)
    return { installed: false, reason: installStatus }
  }
  recordAppEvent(
    provisioned ? 'info' : 'warning',
    'elevation',
    provisioned ? 'Managed elevation installed' : 'Elevation install completed but the elevation marker was not created',
  )
  return { installed: provisioned, reason: provisioned ? null : 'Elevation installer ran but the elevation marker was not created' }
}

function reusableWindowsElevation(remembered: boolean): boolean {
  if (!remembered) return false
  const status = managedElevationStatus()
  return status.installed && status.provisioned && status.taskCurrent
}

async function reusablePosixElevation(remembered: boolean): Promise<boolean> {
  const ctl = installedCtlPath()
  if (!fs.existsSync(ctl)) return false
  // A working installed layer also proves prior owner approval, even if the
  // marker predates this version or was lost; remember it after verifying.
  try {
    await execFileAsync('sudo', ['-n', ctl, 'ensure-allowlist'], { timeout: 10000 })
  } catch (error) {
    if (remembered) {
      recordAppEvent(
        'warning',
        'elevation',
        `Remembered managed elevation approval could not be reused: ${String(error)}`,
      )
    }
    return false
  }
  if (!remembered) rememberElevationApproval()
  return true
}

async function reuseRememberedElevation(): Promise<{ installed: boolean; reason: string | null } | null> {
  const remembered = hasRememberedElevationApproval()
  const reusable = process.platform === 'win32'
    ? reusableWindowsElevation(remembered)
    : await reusablePosixElevation(remembered)
  if (!reusable) return null
  recordAppEvent('info', 'elevation', 'Reusing previously approved managed elevation')
  return { installed: true, reason: null }
}

export async function installManagedElevation(): Promise<{ installed: boolean; reason: string | null }> {
  if (elevationSupported() === false) {
    return { installed: false, reason: 'Manage elevation is only available on macOS, Linux, and Windows' }
  }
  const reused = await reuseRememberedElevation()
  if (reused) return reused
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
    await runElevationInstaller(installer, ctlSrc, elevationRoot, username)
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
    return { installed: false, reason }
  }
  const result = process.platform !== 'win32'
    ? await confirmPosixInstall()
    : await confirmWindowsInstall()
  if (result.installed) rememberElevationApproval()
  return result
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
export async function repairStaleElevationOnStartup(): Promise<void> {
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

async function checkDeprovisionPrecondition(
  ctl: string,
): Promise<{ deprovisioned: boolean; reason: string | null } | null> {
  if (elevationSupported() === false) return { deprovisioned: true, reason: null }
  if (process.platform === 'win32') {
    if (!fs.existsSync(elevationDropinPath())) return { deprovisioned: true, reason: null }
    if (!fs.existsSync(ctl)) {
      return { deprovisioned: false, reason: 'homepot-ctl is not installed on this device' }
    }
    return null
  }
  if (!fs.existsSync(ctl)) return { deprovisioned: true, reason: null }
  // On POSIX distributions where /etc/sudoers.d is not readable by the
  // desktop user, the helper status probe is authoritative. Always attempt
  // deprovision when a working NOPASSWD rule is detected.
  const state = await posixElevationProbe()
  if (!state.provisioned) return { deprovisioned: true, reason: null }
  return null
}

async function removeElevationRegistration(ctl: string): Promise<void> {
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
}

export async function deprovisionManagedElevation(): Promise<{ deprovisioned: boolean; reason: string | null }> {
  const ctl = installedCtlPath()
  const precondition = await checkDeprovisionPrecondition(ctl)
  if (precondition) return precondition
  try {
    await removeElevationRegistration(ctl)
    tryRemoveFile(elevationApprovalMarkerPath())
    recordAppEvent('info', 'elevation', 'Managed elevation deprovisioned')
    return { deprovisioned: true, reason: null }
  } catch (error) {
    recordAppEvent('warning', 'elevation', `Managed elevation deprovision failed: ${String(error)}`)
    return { deprovisioned: false, reason: error instanceof Error ? error.message : String(error) }
  }
}
