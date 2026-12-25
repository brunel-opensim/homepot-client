import { describe, it, expect } from 'vitest'
import path from 'node:path'
import { appLogFilePath, deviceLogsDir, homepotDataDir } from '../../electron/runtimePaths'

describe('desktop runtime paths', () => {
  it('uses ProgramData on Windows and ~/Homepot on Linux/macOS', () => {
    expect(homepotDataDir({ platform: 'win32', programData: 'C:\\ProgramData', home: '/home/demo' })).toBe(
      path.join('C:\\ProgramData', 'Homepot'),
    )
    expect(homepotDataDir({ platform: 'linux', home: '/home/demo' })).toBe(
      path.join('/home/demo', 'Homepot'),
    )
    expect(homepotDataDir({ platform: 'darwin', home: '/Users/demo' })).toBe(
      path.join('/Users/demo', 'Homepot'),
    )
  })

  it('keeps packaged app events in the support-bundle data directory', () => {
    expect(appLogFilePath({ platform: 'win32', programData: 'C:\\ProgramData' })).toBe(
      path.join('C:\\ProgramData', 'Homepot', 'app-events.json'),
    )
    expect(
      appLogFilePath({ platform: 'linux', home: '/home/demo', userData: '/home/demo/.config/homepot', packaged: true }),
    ).toBe(path.join('/home/demo', 'Homepot', 'app-events.json'))
    expect(
      appLogFilePath({ platform: 'darwin', home: '/Users/demo', userData: '/Users/demo/Library/Application Support/homepot', packaged: true }),
    ).toBe(path.join('/Users/demo', 'Homepot', 'app-events.json'))
  })

  it('keeps dev app events in Electron userData', () => {
    expect(
      appLogFilePath({
        platform: 'linux',
        home: '/home/demo',
        userData: '/home/demo/.config/homepot-agent',
        packaged: false,
      }),
    ).toBe(path.join('/home/demo/.config/homepot-agent', 'app-events.json'))
  })

  it('uses a writable logs directory for packaged Linux/macOS builds', () => {
    expect(deviceLogsDir({ platform: 'win32', programData: 'C:\\ProgramData' })).toBe(
      path.join('C:\\ProgramData', 'Homepot', 'logs'),
    )
    expect(
      deviceLogsDir({
        platform: 'linux',
        home: '/home/demo',
        projectRoot: '/opt/HOMEPOT Agent/resources',
        packaged: true,
      }),
    ).toBe(path.join('/home/demo', 'Homepot', 'logs'))
    expect(
      deviceLogsDir({
        platform: 'darwin',
        home: '/Users/demo',
        projectRoot: '/Applications/HOMEPOT Agent.app/Contents/Resources',
        packaged: true,
      }),
    ).toBe(path.join('/Users/demo', 'Homepot', 'logs'))
  })

  it('keeps repo logs for dev runs and falls back to userData', () => {
    expect(
      deviceLogsDir({
        platform: 'linux',
        home: '/home/demo',
        projectRoot: '/repo',
        packaged: false,
      }),
    ).toBe(path.join('/repo', 'logs'))
    expect(
      deviceLogsDir({
        platform: 'linux',
        home: '/home/demo',
        userData: '/home/demo/.config/homepot-agent',
        packaged: false,
      }),
    ).toBe(path.join('/home/demo/.config/homepot-agent', 'logs'))
  })
})
