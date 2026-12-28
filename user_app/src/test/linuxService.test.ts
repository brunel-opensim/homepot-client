import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import {
  LINUX_SERVICE_AGENT_BINARY,
  LINUX_SERVICE_LOG_PATH,
  LINUX_SERVICE_UNIT_NAME,
  LINUX_SERVICE_UNIT_PATH,
  renderLinuxSystemdUnit,
  stageLinuxSystemdUnit,
} from '../../electron/linuxService'

let root = ''

beforeEach(() => {
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'homepot-linux-service-'))
})

afterEach(() => {
  fs.rmSync(root, { recursive: true, force: true })
})

describe('Linux systemd agent service', () => {
  const options = {
    agentBinary: LINUX_SERVICE_AGENT_BINARY,
    configPath: '/home/a user/.homepot/agent/agent-config.json',
  }

  it('renders a root systemd unit that runs the supervisor at boot', () => {
    const unit = renderLinuxSystemdUnit(options)
    expect(unit).toContain('[Unit]')
    expect(unit).toContain('After=network-online.target')
    expect(unit).toContain('StartLimitIntervalSec=0')
    expect(unit).toContain(
      'ExecStart=/usr/local/homepot/agent-bin/homepot-agent --service-supervisor',
    )
    expect(unit).toContain('WorkingDirectory=/usr/local/homepot/agent-bin')
    expect(unit).toContain(
      'Environment="HOMEPOT_AGENT_CONFIG=/home/a user/.homepot/agent/agent-config.json"',
    )
    expect(unit).toContain('Restart=on-failure')
    expect(unit).toContain('RestartSec=10')
    expect(unit).toContain('TimeoutStopSec=45')
    expect(unit).toContain('KillMode=mixed')
    expect(unit).toContain(`StandardOutput=append:${LINUX_SERVICE_LOG_PATH}`)
    expect(unit).toContain(`StandardError=append:${LINUX_SERVICE_LOG_PATH}`)
    expect(unit).toContain('WantedBy=multi-user.target')
    expect(LINUX_SERVICE_UNIT_NAME).toBe('com.homepot.agent.service')
    expect(LINUX_SERVICE_UNIT_PATH).toBe(
      '/etc/systemd/system/com.homepot.agent.service',
    )
  })

  it('quotes paths with spaces and escapes environment percent signs', () => {
    const unit = renderLinuxSystemdUnit({
      agentBinary: '/opt/Homepot Agent/homepot-agent',
      configPath: '/home/test/100%/.homepot/agent/agent-config.json',
    })
    expect(unit).toContain(
      'ExecStart="/opt/Homepot Agent/homepot-agent" --service-supervisor',
    )
    expect(unit).toContain('100%%')
  })

  it('stages the unit with strict user permissions', () => {
    const stagingPath = path.join(root, 'home', 'agent', 'homepot.service.unit')
    const result = stageLinuxSystemdUnit(stagingPath, options)
    expect(result).toBe(stagingPath)
    expect(fs.statSync(stagingPath).mode & 0o777).toBe(0o600)
    expect(fs.readFileSync(stagingPath, 'utf8')).toContain('--service-supervisor')
  })
})
