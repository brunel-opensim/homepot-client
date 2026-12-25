/**
 * Pure helpers for interpreting the POSIX `homepot-ctl status` probe.
 *
 * The unprivileged Electron process may not be able to stat files inside
 * `/etc/sudoers.d` on every distribution, so verification prefers the helper's
 * own status response and only falls back to the visible drop-in marker.
 */

export interface PosixCtlStatus {
  installed: boolean
  provisioned: boolean
  allowlist: boolean
}

export interface PosixElevationState {
  installed: boolean
  provisioned: boolean
}

export function parsePosixCtlStatus(output: string | null | undefined): PosixCtlStatus | null {
  if (!output) return null
  try {
    const parsed = JSON.parse(output.trim()) as Record<string, unknown>
    const yes = (value: unknown) => String(value).toLowerCase() === 'yes'
    return {
      installed: yes(parsed.installed),
      provisioned: yes(parsed.provisioned),
      allowlist: yes(parsed.allowlist),
    }
  } catch {
    return null
  }
}

export function posixElevationState(args: {
  ctlExists: boolean
  statusOutput?: string | null
  dropinExists: boolean
}): PosixElevationState {
  if (!args.ctlExists) return { installed: false, provisioned: false }
  const status = parsePosixCtlStatus(args.statusOutput)
  if (status) {
    return { installed: status.installed, provisioned: status.provisioned }
  }
  return { installed: true, provisioned: args.dropinExists }
}
