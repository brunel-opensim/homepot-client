import fs from 'node:fs'
import path from 'node:path'
import { escapeXml } from './xmlEscape'

/** launchd label for the root pre-login device agent service on macOS. */
export const MAC_LAUNCH_DAEMON_LABEL = 'com.homepot.agent.service'
/** System-wide plist installed by the elevation helper. */
export const MAC_LAUNCH_DAEMON_PLIST_PATH = `/Library/LaunchDaemons/${MAC_LAUNCH_DAEMON_LABEL}.plist`
/** Root-owned log file for the launchd supervisor and agent stdout. */
const MAC_LAUNCH_DAEMON_LOG_DIR = '/Library/Logs/Homepot'
export const MAC_LAUNCH_DAEMON_LOG_PATH = `${MAC_LAUNCH_DAEMON_LOG_DIR}/agent-service.log`

interface MacLaunchDaemonPlistOptions {
  agentBinary: string
  configPath: string
  logPath?: string
}

/**
 * Render the macOS LaunchDaemon that runs the bundled agent as root before any
 * user logs in. The frozen agent starts in `--service-supervisor` mode so a
 * crash/hang/restart_agent relaunches through launchd while a clean exit or
 * remote unpair stays stopped.
 */
export function renderMacLaunchDaemonPlist(options: MacLaunchDaemonPlistOptions): string {
  const agentBinary = escapeXml(options.agentBinary)
  const configPath = escapeXml(options.configPath)
  const logPath = escapeXml(options.logPath ?? MAC_LAUNCH_DAEMON_LOG_PATH)
  const workingDirectory = escapeXml(path.dirname(options.agentBinary))
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
    '<plist version="1.0">',
    '<dict>',
    `  <key>Label</key><string>${MAC_LAUNCH_DAEMON_LABEL}</string>`,
    '  <key>ProgramArguments</key>',
    '  <array>',
    `    <string>${agentBinary}</string>`,
    '    <string>--service-supervisor</string>',
    '  </array>',
    '  <key>WorkingDirectory</key>',
    `  <string>${workingDirectory}</string>`,
    '  <key>EnvironmentVariables</key>',
    '  <dict>',
    `    <key>HOMEPOT_AGENT_CONFIG</key><string>${configPath}</string>`,
    '  </dict>',
    '  <key>RunAtLoad</key><true/>',
    '  <key>KeepAlive</key>',
    '  <dict>',
    '    <key>SuccessfulExit</key><false/>',
    '  </dict>',
    '  <key>ThrottleInterval</key><integer>10</integer>',
    '  <key>ExitTimeOut</key><integer>45</integer>',
    '  <key>StandardOutPath</key>',
    `  <string>${logPath}</string>`,
    '  <key>StandardErrorPath</key>',
    `  <string>${logPath}</string>`,
    '</dict>',
    '</plist>',
    '',
  ].join('\n')
}

/**
 * Write the rendered LaunchDaemon plist to a user-readable staging path so the
 * root elevation helper can install it into /Library/LaunchDaemons.
 */
export function stageMacLaunchDaemonPlist(
  stagingPath: string,
  options: MacLaunchDaemonPlistOptions,
): string {
  fs.mkdirSync(path.dirname(stagingPath), { recursive: true, mode: 0o700 })
  fs.writeFileSync(stagingPath, renderMacLaunchDaemonPlist(options), { mode: 0o600 })
  fs.chmodSync(stagingPath, 0o600)
  return stagingPath
}
