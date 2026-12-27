import fs from 'node:fs'
import path from 'node:path'

/** systemd unit name for the root pre-login device agent service on Linux. */
export const LINUX_SERVICE_UNIT_NAME = 'com.homepot.agent.service'
/** System-wide unit file installed by the elevation helper. */
export const LINUX_SERVICE_UNIT_PATH = `/etc/systemd/system/${LINUX_SERVICE_UNIT_NAME}`
/** Persistent machine copy of the bundled agent binary directory. */
const LINUX_SERVICE_AGENT_DIR = '/usr/local/homepot/agent-bin'
export const LINUX_SERVICE_AGENT_BINARY = `${LINUX_SERVICE_AGENT_DIR}/homepot-agent`
/** Root-owned service log for the systemd supervisor output. */
export const LINUX_SERVICE_LOG_PATH = '/var/log/homepot/agent-service.log'

interface LinuxSystemdUnitOptions {
  agentBinary: string
  configPath: string
  logPath?: string
}

function escapeUnitValue(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/%/g, '%%')
}

function quoteUnitPath(value: string): string {
  const escaped = escapeUnitValue(value)
  return /\s/.test(value) ? `"${escaped}"` : escaped
}

/**
 * Render the Linux systemd service that runs the bundled agent as root before
 * any user logs in. The frozen agent starts in `--service-supervisor` mode so
 * crashes/hangs/restart_agent use systemd's `Restart=on-failure` while clean
 * exits and remote unpair stay stopped.
 */
export function renderLinuxSystemdUnit(options: LinuxSystemdUnitOptions): string {
  const agentBinary = quoteUnitPath(options.agentBinary)
  const workingDirectory = quoteUnitPath(path.dirname(options.agentBinary))
  const configPath = escapeUnitValue(options.configPath)
  const logPath = escapeUnitValue(options.logPath ?? LINUX_SERVICE_LOG_PATH)
  return [
    '[Unit]',
    'Description=HOMEPOT Device Agent',
    'After=network-online.target',
    'Wants=network-online.target',
    'StartLimitIntervalSec=0',
    '',
    '[Service]',
    'Type=simple',
    `ExecStart=${agentBinary} --service-supervisor`,
    `WorkingDirectory=${workingDirectory}`,
    `Environment="HOMEPOT_AGENT_CONFIG=${configPath}"`,
    'Restart=on-failure',
    'RestartSec=10',
    'TimeoutStopSec=45',
    'KillMode=mixed',
    `StandardOutput=append:${logPath}`,
    `StandardError=append:${logPath}`,
    '',
    '[Install]',
    'WantedBy=multi-user.target',
    '',
  ].join('\n')
}

/**
 * Write the rendered systemd unit to a user-readable staging path so the root
 * elevation helper can install it into /etc/systemd/system.
 */
export function stageLinuxSystemdUnit(
  stagingPath: string,
  options: LinuxSystemdUnitOptions,
): string {
  fs.mkdirSync(path.dirname(stagingPath), { recursive: true, mode: 0o700 })
  fs.writeFileSync(stagingPath, renderLinuxSystemdUnit(options), { mode: 0o600 })
  fs.chmodSync(stagingPath, 0o600)
  return stagingPath
}
