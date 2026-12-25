import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import {
  isLinuxAutostartEnabled,
  linuxAutostartExecutable,
  linuxAutostartPath,
  renderLinuxAutostartEntry,
  setLinuxAutostart,
  syncLinuxAutostartExecutable,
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

  it('treats Hidden=true or X-GNOME-Autostart-enabled=false as disabled', () => {
    const file = linuxAutostartPath(env)
    fs.mkdirSync(path.dirname(file), { recursive: true })
    fs.writeFileSync(file, renderLinuxAutostartEntry('/opt/homepot-agent'))
    expect(isLinuxAutostartEnabled(env)).toBe(true)
    fs.writeFileSync(file, renderLinuxAutostartEntry('/opt/homepot-agent') + 'Hidden=true\n')
    expect(isLinuxAutostartEnabled(env)).toBe(false)
    fs.writeFileSync(file, renderLinuxAutostartEntry('/opt/homepot-agent').replace('enabled=true', 'enabled=false'))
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

  it('does not create an entry during executable sync when autostart is off', () => {
    const result = syncLinuxAutostartExecutable(env)
    expect(result).toEqual({ updated: false })
    expect(fs.existsSync(linuxAutostartPath(env))).toBe(false)
  })
})
