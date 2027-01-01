import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import {
  isLinuxAutostartEnabled,
  isMacLaunchAgentEnabled,
  launchAtLoginPreferencePath,
  linuxAutostartEntryExists,
  linuxAutostartExecutable,
  linuxAutostartPath,
  macLaunchAgentPath,
  readLaunchAtLoginPreference,
  renderLinuxAutostartEntry,
  renderMacLaunchAgentPlist,
  setLinuxAutostart,
  setMacLaunchAgent,
  syncLinuxAutostartExecutable,
  syncMacLaunchAgentExecutable,
  writeLaunchAtLoginPreference,
} from '../../electron/launchAtLogin'

let root: string
let env: { home: string; configHome: string; executablePath: string }

beforeEach(() => {
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'homepot-autostart-'))
  env = {
    home: path.join(root, 'home'),
    configHome: path.join(root, 'config'),
    executablePath: '/opt/HOMEPOT Agent/homepot-agent',
  }
})

afterEach(() => {
  fs.rmSync(root, { recursive: true, force: true })
})

describe('launch-at-login preference', () => {
  it('stores an explicit true/false preference and defaults to null', () => {
    expect(readLaunchAtLoginPreference({ home: env.home })).toBeNull()
    expect(writeLaunchAtLoginPreference(false, { home: env.home })).toEqual({
      ok: true,
      path: launchAtLoginPreferencePath({ home: env.home }),
    })
    expect(readLaunchAtLoginPreference({ home: env.home })).toBe(false)
    expect(fs.statSync(launchAtLoginPreferencePath({ home: env.home })).mode & 0o777).toBe(0o600)
    expect(writeLaunchAtLoginPreference(true, { home: env.home }).ok).toBe(true)
    expect(readLaunchAtLoginPreference({ home: env.home })).toBe(true)
  })

  it('returns null for an unrecognised preference file', () => {
    const file = launchAtLoginPreferencePath({ home: env.home })
    fs.mkdirSync(path.dirname(file), { recursive: true })
    fs.writeFileSync(file, 'maybe')
    expect(readLaunchAtLoginPreference({ home: env.home })).toBeNull()
  })

  it('reports write errors without throwing', () => {
    const blocked = path.join(root, 'blocked')
    fs.writeFileSync(blocked, 'not a directory')
    const result = writeLaunchAtLoginPreference(true, { home: blocked })
    expect(result.ok).toBe(false)
    expect(result.error).toBeTruthy()
  })
})

describe('Linux XDG autostart', () => {
  it('writes an enabled desktop entry that starts hidden and removes it on disable', () => {
    const enabled = setLinuxAutostart(true, env)
    expect(enabled.ok).toBe(true)
    expect(enabled.enabled).toBe(true)
    const file = linuxAutostartPath(env)
    expect(file).toBe(path.join(env.configHome, 'autostart', 'homepot-agent.desktop'))
    const content = fs.readFileSync(file, 'utf8')
    expect(content).toContain('[Desktop Entry]')
    expect(content).toContain('Type=Application')
    expect(content).toContain('Exec="/opt/HOMEPOT Agent/homepot-agent" --hidden')
    expect(content).toContain('X-GNOME-Autostart-enabled=true')
    expect(fs.statSync(file).mode & 0o777).toBe(0o644)
    expect(isLinuxAutostartEnabled(env)).toBe(true)

    const disabled = setLinuxAutostart(false, env)
    expect(disabled.ok).toBe(true)
    expect(disabled.enabled).toBe(false)
    expect(fs.existsSync(file)).toBe(false)
    expect(isLinuxAutostartEnabled(env)).toBe(false)
  })

  it('prefers the AppImage path when running from an AppImage', () => {
    const appImage = '/home/demo/Applications/homepot-agent-0.3.66-linux-x86_64.AppImage'
    expect(linuxAutostartExecutable({ ...env, appImagePath: appImage })).toBe(appImage)
    expect(linuxAutostartExecutable(env)).toBe('/opt/HOMEPOT Agent/homepot-agent')
  })

  it('escapes desktop Exec characters', () => {
    const entry = renderLinuxAutostartEntry('/tmp/a "quoted" $path')
    expect(entry).toContain('Exec="/tmp/a \\"quoted\\" \\$path" --hidden')
  })

  it('treats Hidden=true or X-GNOME-Autostart-enabled=false as disabled while keeping the entry present', () => {
    const file = linuxAutostartPath(env)
    expect(linuxAutostartEntryExists(env)).toBe(false)
    fs.mkdirSync(path.dirname(file), { recursive: true })
    fs.writeFileSync(file, renderLinuxAutostartEntry('/opt/homepot-agent'))
    expect(linuxAutostartEntryExists(env)).toBe(true)
    expect(isLinuxAutostartEnabled(env)).toBe(true)
    fs.writeFileSync(file, renderLinuxAutostartEntry('/opt/homepot-agent') + 'Hidden=true\n')
    expect(linuxAutostartEntryExists(env)).toBe(true)
    expect(isLinuxAutostartEnabled(env)).toBe(false)
    fs.writeFileSync(file, renderLinuxAutostartEntry('/opt/homepot-agent').replace('enabled=true', 'enabled=false'))
    expect(linuxAutostartEntryExists(env)).toBe(true)
    expect(isLinuxAutostartEnabled(env)).toBe(false)
  })

  it('refreshes the executable path for AppImage updates while enabled', () => {
    setLinuxAutostart(true, env)
    const file = linuxAutostartPath(env)
    const result = syncLinuxAutostartExecutable({
      ...env,
      appImagePath: '/home/demo/Apps/homepot-agent-0.3.67-linux-x86_64.AppImage',
    })
    expect(result).toEqual({ updated: true })
    expect(fs.readFileSync(file, 'utf8')).toContain(
      'Exec="/home/demo/Apps/homepot-agent-0.3.67-linux-x86_64.AppImage" --hidden',
    )
    expect(syncLinuxAutostartExecutable({ ...env, appImagePath: '/home/demo/Apps/homepot-agent-0.3.67-linux-x86_64.AppImage' })).toEqual({
      updated: false,
    })
  })

  it('refreshes disabled entries while preserving desktop opt-out flags', () => {
    const file = linuxAutostartPath(env)
    fs.mkdirSync(path.dirname(file), { recursive: true })
    fs.writeFileSync(
      file,
      renderLinuxAutostartEntry('/old/homepot-agent') + 'Hidden=true\n',
    )

    expect(syncLinuxAutostartExecutable(env)).toEqual({ updated: true })
    let content = fs.readFileSync(file, 'utf8')
    expect(content).toContain('Exec="/opt/HOMEPOT Agent/homepot-agent" --hidden')
    expect(content).toContain('Hidden=true')
    expect(content).not.toContain('X-GNOME-Autostart-enabled=false')
    expect(isLinuxAutostartEnabled(env)).toBe(false)
    expect(linuxAutostartEntryExists(env)).toBe(true)
    expect(syncLinuxAutostartExecutable(env)).toEqual({ updated: false })

    fs.writeFileSync(
      file,
      renderLinuxAutostartEntry('/old/homepot-agent').replace(
        'X-GNOME-Autostart-enabled=true',
        'X-GNOME-Autostart-enabled=false',
      ),
    )
    expect(syncLinuxAutostartExecutable(env)).toEqual({ updated: true })
    content = fs.readFileSync(file, 'utf8')
    expect(content).toContain('Exec="/opt/HOMEPOT Agent/homepot-agent" --hidden')
    expect(content).toContain('X-GNOME-Autostart-enabled=false')
    expect(isLinuxAutostartEnabled(env)).toBe(false)
  })

  it('does not create an entry during executable sync when autostart is off', () => {
    const result = syncLinuxAutostartExecutable(env)
    expect(result).toEqual({ updated: false })
    expect(fs.existsSync(linuxAutostartPath(env))).toBe(false)
  })
})

describe('macOS LaunchAgent KeepAlive', () => {
  const executable = '/Applications/HOMEPOT Agent.app/Contents/MacOS/HOMEPOT Agent'

  function macEnv(overrides: Record<string, unknown> = {}) {
    return {
      home: path.join(root, 'home'),
      uid: 501,
      executablePath: executable,
      launchdManaged: false,
      runLaunchctl: vi.fn(() => true),
      ...overrides,
    }
  }

  it('renders a hidden RunAtLoad KeepAlive plist with XML escaping', () => {
    const plist = renderMacLaunchAgentPlist('/Applications/A & B "Agent"/bin')
    expect(plist).toContain('<key>Label</key><string>com.homepot.agent</string>')
    expect(plist).toContain('<string>/Applications/A &amp; B &quot;Agent&quot;/bin</string>')
    expect(plist).toContain('<string>--hidden</string>')
    expect(plist).toContain('<key>RunAtLoad</key><true/>')
    expect(plist).toContain('<key>KeepAlive</key>')
    expect(plist).toContain('<key>SuccessfulExit</key><false/>')
    expect(plist).toContain('<key>HOMEPOT_LAUNCH_AGENT</key><string>1</string>')
  })

  it('installs the plist and enables the launchctl job', () => {
    const env = macEnv()
    const result = setMacLaunchAgent(true, env)
    expect(result.ok).toBe(true)
    expect(result.enabled).toBe(true)
    expect(result.path).toBe(
      path.join(root, 'home', 'Library', 'LaunchAgents', 'com.homepot.agent.plist'),
    )
    expect(macLaunchAgentPath(env)).toBe(result.path)
    expect(isMacLaunchAgentEnabled(env)).toBe(true)
    expect(fs.statSync(result.path).mode & 0o777).toBe(0o644)
    expect(fs.readFileSync(result.path, 'utf8')).toContain(executable)
    expect(env.runLaunchctl).toHaveBeenCalledWith(['enable', 'gui/501/com.homepot.agent'])
  })

  it('removes the plist and boots out non-launchd-managed jobs on disable', () => {
    const env = macEnv()
    setMacLaunchAgent(true, env)
    const result = setMacLaunchAgent(false, env)
    expect(result).toEqual({ ok: true, enabled: false, path: macLaunchAgentPath(env) })
    expect(isMacLaunchAgentEnabled(env)).toBe(false)
    expect(env.runLaunchctl).toHaveBeenCalledWith(['bootout', 'gui/501/com.homepot.agent'])
  })

  it('does not boot out the live job when disabling from a launchd-managed app', () => {
    const env = macEnv({ launchdManaged: true })
    setMacLaunchAgent(true, env)
    env.runLaunchctl.mockClear()
    const result = setMacLaunchAgent(false, env)
    expect(result.ok).toBe(true)
    expect(isMacLaunchAgentEnabled(env)).toBe(false)
    expect(env.runLaunchctl).not.toHaveBeenCalled()
  })

  it('reports failures when writing the plist fails', () => {
    const env = macEnv({ home: '/dev/null/not-a-directory' })
    const result = setMacLaunchAgent(true, env)
    expect(result.ok).toBe(false)
    expect(result.error).toBeTruthy()
  })

  it('refreshes the executable path on startup while enabled', () => {
    const env = macEnv()
    setMacLaunchAgent(true, env)
    const updated = syncMacLaunchAgentExecutable({
      ...env,
      executablePath: '/Applications/HOMEPOT Agent.app/Contents/MacOS/HOMEPOT Agent',
    })
    expect(updated).toEqual({ updated: false })
    // Simulate a newer executable at another path.
    fs.writeFileSync(macLaunchAgentPath(env), renderMacLaunchAgentPlist('/old/path'))
    const refreshed = syncMacLaunchAgentExecutable(env)
    expect(refreshed).toEqual({ updated: true })
    expect(fs.readFileSync(macLaunchAgentPath(env), 'utf8')).toContain(executable)
    expect(syncMacLaunchAgentExecutable({ ...env, home: path.join(root, 'other') })).toEqual({
      updated: false,
    })
  })
})
