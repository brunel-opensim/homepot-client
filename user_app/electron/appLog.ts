import { app } from 'electron'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { appLogFilePath } from './runtimePaths'

export const MAX_APP_LOG_ENTRIES = 15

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
export function safeLog(message: string): void {
  try {
    console.log(message)
  } catch {
    // Broken/closed console; never crash the app because of it.
  }
}

export function safeError(message: string): void {
  try {
    console.error(message)
  } catch {
    // Broken/closed console; never crash the app because of it.
  }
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

export function readAppLog(): AppLogEntry[] {
  try {
    const data = JSON.parse(fs.readFileSync(getAppLogFile(), 'utf-8'))
    return Array.isArray(data) ? data.slice(-MAX_APP_LOG_ENTRIES) : []
  } catch {
    return []
  }
}

export function recordAppEvent(level: AppLogEntry['level'], category: string, message: string): void {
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

export { getAppLogFile }
