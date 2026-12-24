import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { cleanShutdownMarkerPath, writeCleanShutdownMarker } from '../../electron/agentLifecycle'

describe('agent clean-shutdown marker', () => {
  it('uses ProgramData on Windows and ~/Homepot elsewhere', () => {
    expect(cleanShutdownMarkerPath('win32', 'C:\\ProgramData', '/home/example')).toBe(
      path.join('C:\\ProgramData', 'Homepot', 'clean-shutdown.marker'),
    )
    expect(cleanShutdownMarkerPath('win32', undefined, '/home/example')).toBe(
      path.join('C:\\ProgramData', 'Homepot', 'clean-shutdown.marker'),
    )
    expect(cleanShutdownMarkerPath('linux', 'C:\\ProgramData', '/home/example')).toBe(
      '/home/example/Homepot/clean-shutdown.marker',
    )
  })

  it('creates the marker parent directory and writes a timestamp', () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'homepot-marker-'))
    try {
      const marker = path.join(root, 'nested', 'clean-shutdown.marker')
      writeCleanShutdownMarker(marker)
      expect(fs.existsSync(marker)).toBe(true)
      expect(fs.readFileSync(marker, 'utf-8')).toMatch(/^\d{4}-\d{2}-\d{2}T/)
    } finally {
      fs.rmSync(root, { recursive: true, force: true })
    }
  })
})
