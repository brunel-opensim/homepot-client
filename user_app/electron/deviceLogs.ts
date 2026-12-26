import { app } from 'electron'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { getProjectRoot } from './appPaths'
import { deviceLogsDir } from './runtimePaths'

// Rotating file handler constants — mirror the Python agent's RotatingFileHandler
// (10 MiB per file, 5 backups) so Electron-captured device logs don't grow
// unbounded on disk.
const DEVICE_LOG_MAX_BYTES = 10 * 1024 * 1024  // 10 MiB
const DEVICE_LOG_BACKUP_COUNT = 5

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
export function deviceLogFile(slug: string, kind: 'emulator' | 'agent'): string | null {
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
export function removeDeviceLogs(kind: 'agent' | 'emulator'): number {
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
export function appendDeviceLog(logFile: string | null, tag: string, line: string): void {
  if (!logFile) return
  try {
    rotateDeviceLog(logFile)
    fs.appendFileSync(logFile, `[${new Date().toISOString()}] [${tag}] ${line}\n`)
  } catch {
    // Log file is best-effort; never break the app because of it.
  }
}
