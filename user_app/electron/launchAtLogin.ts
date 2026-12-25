import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

export interface LinuxAutostartEnvironment {
  home?: string
  configHome?: string
  executablePath?: string
  appImagePath?: string
}

export const LINUX_AUTOSTART_FILENAME = 'homepot-agent.desktop'

/** Directory holding XDG `~/.config/autostart` entries. */
export function linuxAutostartDir(env: LinuxAutostartEnvironment = {}): string {
  const home = env.home || os.homedir()
  const configHome = env.configHome ?? process.env.XDG_CONFIG_HOME ?? path.join(home, '.config')
  return path.join(configHome, 'autostart')
}

/** Path of the Linux autostart desktop entry for HOMEPOT Agent. */
export function linuxAutostartPath(env: LinuxAutostartEnvironment = {}): string {
  return path.join(linuxAutostartDir(env), LINUX_AUTOSTART_FILENAME)
}

/** Command executed at login: the AppImage path when running from one, else the executable. */
export function linuxAutostartExecutable(env: LinuxAutostartEnvironment = {}): string {
  const appImage = (env.appImagePath ?? process.env.APPIMAGE ?? '').trim()
  if (appImage && path.isAbsolute(appImage)) return appImage
  return env.executablePath || process.execPath
}

function quoteDesktopExecArg(value: string): string {
  const escaped = value
    .replace(/\\/g, '\\\\')
    .replace(/"/g, '\\"')
    .replace(/`/g, '\\`')
    .replace(/\$/g, '\\$')
  return `"${escaped}"`
}

/** Render a minimal XDG autostart entry that starts the app hidden in the tray. */
export function renderLinuxAutostartEntry(executable: string): string {
  return [
    '[Desktop Entry]',
    'Type=Application',
    'Version=1.0',
    'Name=HOMEPOT Agent',
    'Comment=HOMEPOT device agent',
    `Exec=${quoteDesktopExecArg(executable)} --hidden`,
    'Terminal=false',
    'X-GNOME-Autostart-enabled=true',
    '',
  ].join('\n')
}

/** Whether the Linux autostart entry is present and enabled. */
export function isLinuxAutostartEnabled(env: LinuxAutostartEnvironment = {}): boolean {
  const file = linuxAutostartPath(env)
  try {
    if (!fs.existsSync(file)) return false
    const text = fs.readFileSync(file, 'utf8')
    if (/^\s*Hidden\s*=\s*true\s*$/mi.test(text)) return false
    if (/^\s*X-GNOME-Autostart-enabled\s*=\s*false\s*$/mi.test(text)) return false
    return /^\s*Exec\s*=\s*\S/mi.test(text)
  } catch {
    return false
  }
}

/** Create or remove the Linux autostart entry. */
export function setLinuxAutostart(
  enabled: boolean,
  env: LinuxAutostartEnvironment = {},
): { ok: boolean; enabled: boolean; path: string; error?: string } {
  const file = linuxAutostartPath(env)
  try {
    if (!enabled) {
      fs.rmSync(file, { force: true })
      return { ok: true, enabled: false, path: file }
    }
    fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 })
    fs.writeFileSync(file, renderLinuxAutostartEntry(linuxAutostartExecutable(env)), { mode: 0o644 })
    fs.chmodSync(file, 0o644)
    return { ok: true, enabled: true, path: file }
  } catch (error) {
    return {
      ok: false,
      enabled: isLinuxAutostartEnabled(env),
      path: file,
      error: error instanceof Error ? error.message : String(error),
    }
  }
}

/**
 * Keep an existing Linux autostart entry pointing at the current executable.
 *
 * AppImage self-updates can replace the versioned AppImage path, so the login
 * entry is refreshed on startup while the owner still has it enabled.
 */
export function syncLinuxAutostartExecutable(
  env: LinuxAutostartEnvironment = {},
): { updated: boolean; error?: string } {
  if (!isLinuxAutostartEnabled(env)) return { updated: false }
  const file = linuxAutostartPath(env)
  const rendered = renderLinuxAutostartEntry(linuxAutostartExecutable(env))
  try {
    if (fs.readFileSync(file, 'utf8') === rendered) return { updated: false }
    fs.writeFileSync(file, rendered, { mode: 0o644 })
    fs.chmodSync(file, 0o644)
    return { updated: true }
  } catch (error) {
    return { updated: false, error: error instanceof Error ? error.message : String(error) }
  }
}
