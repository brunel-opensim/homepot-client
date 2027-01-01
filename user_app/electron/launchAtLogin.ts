import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { escapeXml } from './xmlEscape'

export interface LinuxAutostartEnvironment {
  home?: string
  configHome?: string
  executablePath?: string
  appImagePath?: string
}

export interface MacLaunchAgentEnvironment {
  home?: string
  uid?: number
  executablePath?: string
  launchdManaged?: boolean
  runLaunchctl?: (args: string[]) => boolean
}

const LINUX_AUTOSTART_FILENAME = 'homepot-agent.desktop'
const MAC_LAUNCH_AGENT_LABEL = 'com.homepot.agent'
const MAC_LAUNCH_AGENT_ENV = 'HOMEPOT_LAUNCH_AGENT'
const MAC_LAUNCH_AGENT_FILENAME = `${MAC_LAUNCH_AGENT_LABEL}.plist`
const LAUNCH_AT_LOGIN_PREFERENCE_FILENAME = 'launch-at-login-preference'

interface LaunchAtLoginPreferenceEnvironment {
  home?: string
}

/**
 * Path of the explicit user preference for Start at login.
 *
 * The OS entry remains the source of truth for whether it is currently
 * installed; this marker distinguishes an explicit user opt-out from a fresh
 * install/upgrade where the default (enabled) should apply.
 */
export function launchAtLoginPreferencePath(
  env: LaunchAtLoginPreferenceEnvironment = {},
): string {
  const home = env.home || os.homedir()
  return path.join(home, '.homepot', LAUNCH_AT_LOGIN_PREFERENCE_FILENAME)
}

/** Read the explicit Start at login preference, or null when unset/unreadable. */
export function readLaunchAtLoginPreference(
  env: LaunchAtLoginPreferenceEnvironment = {},
): boolean | null {
  try {
    const raw = fs.readFileSync(launchAtLoginPreferencePath(env), 'utf8').trim()
    if (raw === 'true') return true
    if (raw === 'false') return false
    return null
  } catch {
    return null
  }
}

/** Persist the explicit Start at login preference from the Settings toggle. */
export function writeLaunchAtLoginPreference(
  enabled: boolean,
  env: LaunchAtLoginPreferenceEnvironment = {},
): { ok: boolean; path: string; error?: string } {
  const file = launchAtLoginPreferencePath(env)
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 })
    fs.writeFileSync(file, enabled ? 'true' : 'false', { mode: 0o600 })
    fs.chmodSync(file, 0o600)
    return { ok: true, path: file }
  } catch (error) {
    return {
      ok: false,
      path: file,
      error: error instanceof Error ? error.message : String(error),
    }
  }
}

/** Directory holding XDG `~/.config/autostart` entries. */
function linuxAutostartDir(env: LinuxAutostartEnvironment = {}): string {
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

/** Whether the Linux autostart desktop entry exists, enabled or disabled. */
export function linuxAutostartEntryExists(env: LinuxAutostartEnvironment = {}): boolean {
  try {
    return fs.existsSync(linuxAutostartPath(env))
  } catch {
    return false
  }
}

function isLinuxAutostartTextDisabled(text: string): boolean {
  return (
    /^\s*Hidden\s*=\s*true\s*$/mi.test(text) ||
    /^\s*X-GNOME-Autostart-enabled\s*=\s*false\s*$/mi.test(text)
  )
}

/** Whether the Linux autostart entry is present and enabled. */
export function isLinuxAutostartEnabled(env: LinuxAutostartEnvironment = {}): boolean {
  const file = linuxAutostartPath(env)
  try {
    if (!fs.existsSync(file)) return false
    const text = fs.readFileSync(file, 'utf8')
    if (isLinuxAutostartTextDisabled(text)) return false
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

function syncEntryFile(
  file: string,
  rendered: string,
): { updated: boolean; error?: string } {
  try {
    if (fs.readFileSync(file, 'utf8') === rendered) return { updated: false }
    fs.writeFileSync(file, rendered, { mode: 0o644 })
    fs.chmodSync(file, 0o644)
    return { updated: true }
  } catch (error) {
    return { updated: false, error: error instanceof Error ? error.message : String(error) }
  }
}

function refreshLinuxAutostartEntryText(text: string, executable: string): string | null {
  if (!/^\s*Exec\s*=\s*\S/mi.test(text)) return null
  if (!isLinuxAutostartTextDisabled(text)) return renderLinuxAutostartEntry(executable)
  return text.replace(
    /^\s*Exec\s*=.*$/mi,
    `Exec=${quoteDesktopExecArg(executable)} --hidden`,
  )
}

/**
 * Keep an existing Linux autostart entry pointing at the current executable.
 *
 * AppImage self-updates can replace the versioned AppImage path, so the login
 * entry is refreshed on startup. Desktop-disabled entries are refreshed too,
 * while preserving their `Hidden` / `X-GNOME-Autostart-enabled` opt-out flags
 * so re-enabling them from the desktop launches the current executable.
 */
export function syncLinuxAutostartExecutable(
  env: LinuxAutostartEnvironment = {},
): { updated: boolean; error?: string } {
  const file = linuxAutostartPath(env)
  let existing: string
  try {
    existing = fs.readFileSync(file, 'utf8')
  } catch {
    return { updated: false }
  }
  const rendered = refreshLinuxAutostartEntryText(existing, linuxAutostartExecutable(env))
  if (rendered === null) return { updated: false }
  return syncEntryFile(file, rendered)
}

/** Directory holding per-user macOS LaunchAgents. */
function macLaunchAgentDir(env: MacLaunchAgentEnvironment = {}): string {
  const home = env.home || os.homedir()
  return path.join(home, 'Library', 'LaunchAgents')
}

/** Path of the per-user macOS LaunchAgent plist for HOMEPOT Agent. */
export function macLaunchAgentPath(env: MacLaunchAgentEnvironment = {}): string {
  return path.join(macLaunchAgentDir(env), MAC_LAUNCH_AGENT_FILENAME)
}

/**
 * Render a per-user LaunchAgent that starts HOMEPOT Agent hidden at login and
 * asks launchd to relaunch it after abnormal exits (crash, SIGKILL). Clean
 * exits (normal Quit) are not restarted because SuccessfulExit is false.
 */
export function renderMacLaunchAgentPlist(executable: string): string {
  const safeExecutable = escapeXml(executable)
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
    '<plist version="1.0">',
    '<dict>',
    `  <key>Label</key><string>${MAC_LAUNCH_AGENT_LABEL}</string>`,
    '  <key>ProgramArguments</key>',
    '  <array>',
    `    <string>${safeExecutable}</string>`,
    '    <string>--hidden</string>',
    '  </array>',
    '  <key>EnvironmentVariables</key>',
    '  <dict>',
    `    <key>${MAC_LAUNCH_AGENT_ENV}</key><string>1</string>`,
    '  </dict>',
    '  <key>RunAtLoad</key><true/>',
    '  <key>KeepAlive</key>',
    '  <dict>',
    '    <key>SuccessfulExit</key><false/>',
    '  </dict>',
    '  <key>ProcessType</key><string>Interactive</string>',
    '  <key>ThrottleInterval</key><integer>10</integer>',
    '  <key>LimitLoadToSessionType</key><string>Aqua</string>',
    '</dict>',
    '</plist>',
    '',
  ].join('\n')
}

/** Whether the per-user macOS LaunchAgent plist is installed. */
export function isMacLaunchAgentEnabled(env: MacLaunchAgentEnvironment = {}): boolean {
  try {
    const file = macLaunchAgentPath(env)
    if (!fs.existsSync(file)) return false
    const text = fs.readFileSync(file, 'utf8')
    return text.includes(`<key>Label</key><string>${MAC_LAUNCH_AGENT_LABEL}</string>`)
  } catch {
    return false
  }
}

function runLaunchctl(args: string[]): boolean {
  try {
    execFileSync('launchctl', args, { encoding: 'utf8', stdio: 'pipe', timeout: 5000 })
    return true
  } catch {
    return false
  }
}

/**
 * Install or remove the per-user macOS LaunchAgent plist.
 *
 * `launchctl bootstrap` is not run while the app is already running: launchd
 * would start a second instance that immediately exits on the single-instance
 * lock and the job would then stop supervising the live process. The plist is
 * picked up automatically by launchd at the next login. When the app is already
 * launchd-managed (HOMEPOT_LAUNCH_AGENT=1), disabling removes the plist without
 * booting out the current session's job so the running app is not killed.
 */
export function setMacLaunchAgent(
  enabled: boolean,
  env: MacLaunchAgentEnvironment = {},
): { ok: boolean; enabled: boolean; path: string; error?: string } {
  const file = macLaunchAgentPath(env)
  const launchctl = env.runLaunchctl ?? runLaunchctl
  const uid = env.uid ?? process.getuid?.() ?? 0
  const launchdManaged = env.launchdManaged ?? process.env[MAC_LAUNCH_AGENT_ENV] === '1'
  try {
    if (!enabled) {
      fs.rmSync(file, { force: true })
      if (!launchdManaged) {
        launchctl(['bootout', `gui/${uid}/${MAC_LAUNCH_AGENT_LABEL}`])
      }
      return { ok: true, enabled: false, path: file }
    }

    fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o755 })
    const executable = env.executablePath || process.execPath
    fs.writeFileSync(file, renderMacLaunchAgentPlist(executable), { mode: 0o644 })
    fs.chmodSync(file, 0o644)
    // Clear any previous launchctl disable state; bootstrap is deferred to the
    // next login when the app is already running.
    launchctl(['enable', `gui/${uid}/${MAC_LAUNCH_AGENT_LABEL}`])
    return { ok: true, enabled: true, path: file }
  } catch (error) {
    return {
      ok: false,
      enabled: isMacLaunchAgentEnabled(env),
      path: file,
      error: error instanceof Error ? error.message : String(error),
    }
  }
}

/** Keep an installed macOS LaunchAgent pointed at the current executable. */
export function syncMacLaunchAgentExecutable(
  env: MacLaunchAgentEnvironment = {},
): { updated: boolean; error?: string } {
  if (!isMacLaunchAgentEnabled(env)) return { updated: false }
  const file = macLaunchAgentPath(env)
  const rendered = renderMacLaunchAgentPlist(env.executablePath || process.execPath)
  return syncEntryFile(file, rendered)
}
