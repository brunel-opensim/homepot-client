import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

/**
 * Return the Python agent's clean-shutdown marker path for this host.
 *
 * Mirrors `_clean_shutdown_marker_path` in
 * `backend/src/homepot/agent/real_device_agent.py`: Windows stores it under
 * `%PROGRAMDATA%\Homepot`; other platforms use `~/Homepot`.
 */
export function cleanShutdownMarkerPath(
  platform: NodeJS.Platform = process.platform,
  programData: string | undefined = process.env.PROGRAMDATA,
  home: string = os.homedir(),
): string {
  if (platform === 'win32') {
    return path.join(programData || 'C:\\ProgramData', 'Homepot', 'clean-shutdown.marker')
  }
  return path.join(home, 'Homepot', 'clean-shutdown.marker')
}

/**
 * Mark an intentional agent stop so the next startup does not classify it as
 * an unexpected exit.
 *
 * The Python agent writes this marker at the end of its own graceful shutdown,
 * but on Windows Electron child processes and the frozen service wrapper are
 * terminated by the OS/Node rather than receiving a catchable signal. Writing
 * the marker from the supervisor before terminating them preserves the
 * distinction between an expected stop and a crash.
 */
export function writeCleanShutdownMarker(markerPath: string = cleanShutdownMarkerPath()): void {
  fs.mkdirSync(path.dirname(markerPath), { recursive: true })
  fs.writeFileSync(markerPath, new Date().toISOString(), { mode: 0o600 })
}
