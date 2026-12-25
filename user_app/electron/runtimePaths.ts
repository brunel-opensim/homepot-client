import os from 'node:os'
import path from 'node:path'

/**
 * Resolve the centralized Homepot data directory for the desktop runtime.
 *
 * Mirrors `_homepot_data_dir()` in
 * `backend/src/homepot/agent/utils/command_poller.py`: Windows uses
 * `%PROGRAMDATA%\Homepot`; Linux and macOS use `~/Homepot`.
 */
export function homepotDataDir(options: {
  platform?: NodeJS.Platform
  programData?: string
  home?: string
} = {}): string {
  const platform = options.platform ?? process.platform
  if (platform === 'win32') {
    return path.join(options.programData || process.env.PROGRAMDATA || 'C:\\ProgramData', 'Homepot')
  }
  return path.join(options.home || os.homedir(), 'Homepot')
}

/**
 * Resolve `app-events.json`.
 *
 * Packaged Linux/macOS builds store it under `~/Homepot` so the Python agent's
 * `collect_support_bundle` includes it (matching the Windows ProgramData
 * location). Source/dev runs keep Electron's userData directory.
 */
export function appLogFilePath(options: {
  platform?: NodeJS.Platform
  programData?: string
  home?: string
  userData?: string
  packaged?: boolean
} = {}): string {
  const platform = options.platform ?? process.platform
  if (platform === 'win32') {
    return path.join(homepotDataDir(options), 'app-events.json')
  }
  if (options.packaged) {
    return path.join(homepotDataDir(options), 'app-events.json')
  }
  const userData = options.userData || path.join(os.homedir(), '.config')
  return path.join(userData, 'app-events.json')
}

/**
 * Resolve the directory holding Electron-captured agent/emulator logs.
 *
 * - Windows: `%PROGRAMDATA%\Homepot\logs` (matches the agent data dir)
 * - Packaged Linux/macOS: `~/Homepot/logs` (writable on AppImage mounts and
 *   `/opt` installs, and included in support bundles)
 * - Dev/source: the repo `logs/` directory
 * - Last-resort fallback: Electron `userData/logs`
 */
export function deviceLogsDir(options: {
  platform?: NodeJS.Platform
  programData?: string
  home?: string
  userData?: string
  projectRoot?: string
  packaged?: boolean
} = {}): string {
  const platform = options.platform ?? process.platform
  if (platform === 'win32') {
    return path.join(homepotDataDir(options), 'logs')
  }
  if (options.packaged) {
    return path.join(homepotDataDir(options), 'logs')
  }
  if (options.projectRoot) {
    return path.join(options.projectRoot, 'logs')
  }
  const userData = options.userData || path.join(options.home || os.homedir(), '.config')
  return path.join(userData, 'logs')
}
