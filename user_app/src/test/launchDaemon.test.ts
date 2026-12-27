import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import {
  MAC_LAUNCH_DAEMON_LABEL,
  MAC_LAUNCH_DAEMON_LOG_PATH,
  MAC_LAUNCH_DAEMON_PLIST_PATH,
  renderMacLaunchDaemonPlist,
  stageMacLaunchDaemonPlist,
} from '../../electron/launchDaemon'

let root = ''

beforeEach(() => {
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'homepot-launch-daemon-'))
})

afterEach(() => {
  fs.rmSync(root, { recursive: true, force: true })
})

describe('macOS LaunchDaemon plist', () => {
  const options = {
    agentBinary: '/Applications/A & B "Agent"/bin/homepot-agent',
    configPath: '/Users/a&b/.homepot/agent/agent-config.json',
  }

  it('renders a root LaunchDaemon that runs the supervisor pre-login', () => {
    const plist = renderMacLaunchDaemonPlist(options)
    expect(plist).toContain(`<key>Label</key><string>${MAC_LAUNCH_DAEMON_LABEL}</string>`)
    expect(plist).toContain(
      '<string>/Applications/A &amp; B &quot;Agent&quot;/bin/homepot-agent</string>',
    )
    expect(plist).toContain('<string>--service-supervisor</string>')
    expect(plist).toContain('/Users/a&amp;b/.homepot/agent/agent-config.json')
    expect(plist).toContain('<key>RunAtLoad</key><true/>')
    expect(plist).toContain('<key>KeepAlive</key>')
    expect(plist).toContain('<key>SuccessfulExit</key><false/>')
    expect(plist).toContain('<key>ThrottleInterval</key><integer>10</integer>')
    expect(plist).toContain('<key>ExitTimeOut</key><integer>45</integer>')
    expect(plist).toContain(
      '<string>/Applications/A &amp; B &quot;Agent&quot;/bin</string>',
    )
    expect(plist).toContain(`<string>${MAC_LAUNCH_DAEMON_LOG_PATH}</string>`)
    expect(MAC_LAUNCH_DAEMON_PLIST_PATH).toBe(
      '/Library/LaunchDaemons/com.homepot.agent.service.plist',
    )
  })

  it('stages the plist with strict user permissions', () => {
    const stagingPath = path.join(root, 'home', 'agent', 'launchd.plist')
    const result = stageMacLaunchDaemonPlist(stagingPath, options)
    expect(result).toBe(stagingPath)
    expect(fs.statSync(stagingPath).mode & 0o777).toBe(0o600)
    expect(fs.readFileSync(stagingPath, 'utf8')).toContain('--service-supervisor')
  })
})
