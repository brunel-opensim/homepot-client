import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import path from 'node:path'

const mocks = vi.hoisted(() => ({
  app: {
    isPackaged: false,
    getAppPath: vi.fn(() => '/repo/user_app'),
    dock: { setIcon: vi.fn() } as { setIcon: (icon: unknown) => void } | null,
  },
  nativeImage: {
    createFromPath: vi.fn(),
  },
  fs: {
    existsSync: vi.fn(),
    accessSync: vi.fn(),
    constants: { X_OK: 1 },
  },
}))

vi.mock('electron', () => ({
  app: mocks.app,
  nativeImage: mocks.nativeImage,
}))

vi.mock('node:fs', () => ({
  default: mocks.fs,
}))

import {
  applySourceAppIcon,
  findPython,
  getAssetPath,
  getProjectRoot,
  getSourceResourcePath,
  packagedBinary,
} from '../../electron/appPaths'

const originalPlatform = process.platform
const originalResourcesPath = Object.getOwnPropertyDescriptor(process, 'resourcesPath')

function setPlatform(platform: NodeJS.Platform): void {
  Object.defineProperty(process, 'platform', { value: platform, configurable: true })
}

function setResourcesPath(value: string): void {
  Object.defineProperty(process, 'resourcesPath', { value, configurable: true })
}

beforeEach(() => {
  mocks.app.isPackaged = false
  mocks.app.getAppPath.mockReturnValue('/repo/user_app')
  mocks.app.dock = { setIcon: vi.fn() }
  mocks.nativeImage.createFromPath.mockReset()
  mocks.fs.existsSync.mockReset()
  mocks.fs.existsSync.mockReturnValue(false)
  mocks.fs.accessSync.mockReset()
  mocks.fs.accessSync.mockImplementation(() => {
    throw new Error('not executable')
  })
  setPlatform(originalPlatform)
  vi.stubEnv('VITE_DEV_SERVER_URL', '')
})

afterEach(() => {
  setPlatform(originalPlatform)
  if (originalResourcesPath) {
    Object.defineProperty(process, 'resourcesPath', originalResourcesPath)
  } else {
    Reflect.deleteProperty(process, 'resourcesPath')
  }
  vi.unstubAllEnvs()
})

describe('appPaths', () => {
  it('resolves asset paths for dev, packaged resources, and source layouts', () => {
    vi.stubEnv('VITE_DEV_SERVER_URL', 'http://localhost:5174')
    expect(getAssetPath('electron', 'tray-icon.png')).toBe(
      path.join(process.cwd(), 'electron', 'tray-icon.png'),
    )

    vi.stubEnv('VITE_DEV_SERVER_URL', '')
    setResourcesPath('/resources')
    mocks.app.isPackaged = true
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) => candidate === path.join('/resources', 'electron', 'tray-icon.png'),
    )
    expect(getAssetPath('electron', 'tray-icon.png')).toBe(
      path.join('/resources', 'electron', 'tray-icon.png'),
    )

    mocks.fs.existsSync.mockReturnValue(false)
    expect(getAssetPath('electron', 'tray-icon.png')).toMatch(/electron[/\\]tray-icon\.png$/)
  })

  it('finds source resources from candidate roots', () => {
    vi.stubEnv('VITE_DEV_SERVER_URL', 'http://localhost:5174')
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) => candidate === path.join(process.cwd(), 'resources', 'icon.png'),
    )
    expect(getSourceResourcePath('resources', 'icon.png')).toBe(
      path.join(process.cwd(), 'resources', 'icon.png'),
    )

    mocks.fs.existsSync.mockReturnValue(false)
    expect(getSourceResourcePath('resources', 'icon.png')).toBeNull()
  })

  it('applies the source app icon only for an unpackaged macOS app with a non-empty icon', () => {
    setPlatform('darwin')
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) => candidate === path.join(process.cwd(), 'resources', 'icon.png'),
    )
    mocks.nativeImage.createFromPath.mockReturnValue({ isEmpty: () => false })
    vi.stubEnv('VITE_DEV_SERVER_URL', 'http://localhost:5174')

    applySourceAppIcon()
    expect(mocks.nativeImage.createFromPath).toHaveBeenCalledWith(
      path.join(process.cwd(), 'resources', 'icon.png'),
    )
    expect(mocks.app.dock?.setIcon).toHaveBeenCalledTimes(1)

    mocks.nativeImage.createFromPath.mockClear()
    mocks.nativeImage.createFromPath.mockReturnValue({ isEmpty: () => true })
    applySourceAppIcon()
    expect(mocks.app.dock?.setIcon).toHaveBeenCalledTimes(1)

    mocks.fs.existsSync.mockReturnValue(false)
    applySourceAppIcon()
    mocks.app.isPackaged = true
    applySourceAppIcon()
    setPlatform('linux')
    applySourceAppIcon()
    setPlatform('darwin')
    mocks.app.isPackaged = false
    mocks.app.dock = null
    applySourceAppIcon()
    expect(mocks.nativeImage.createFromPath).toHaveBeenCalledTimes(1)
  })

  it('resolves packaged binaries with .exe preference and falls back to null', () => {
    setResourcesPath('/resources')
    mocks.fs.existsSync.mockReturnValue(false)
    expect(packagedBinary('homepot-agent')).toBeNull()

    mocks.app.isPackaged = true
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) =>
        candidate === path.join('/resources', 'bin', 'homepot-agent', 'homepot-agent.exe'),
    )
    expect(packagedBinary('homepot-agent')).toBe(
      path.join('/resources', 'bin', 'homepot-agent', 'homepot-agent.exe'),
    )

    mocks.fs.existsSync.mockImplementation(
      (candidate: string) =>
        candidate === path.join('/resources', 'bin', 'homepot-agent', 'homepot-agent'),
    )
    expect(packagedBinary('homepot-agent')).toBe(
      path.join('/resources', 'bin', 'homepot-agent', 'homepot-agent'),
    )

    mocks.fs.existsSync.mockReturnValue(false)
    expect(packagedBinary('homepot-agent')).toBeNull()
  })

  it('finds executable Python candidates or returns the command fallback', () => {
    const venvPython = path.join('/repo', '.venv', 'bin', 'python3')
    mocks.fs.accessSync.mockImplementation((candidate: string) => {
      if (candidate === venvPython) return
      throw new Error('missing')
    })
    expect(findPython('/repo')).toBe(venvPython)

    mocks.fs.accessSync.mockImplementation(() => {
      throw new Error('missing')
    })
    expect(findPython('/repo')).toBe('python3')
  })

  it('walks up from the app path to find the project root', () => {
    vi.stubEnv('VITE_DEV_SERVER_URL', 'http://localhost:5174')
    mocks.fs.existsSync.mockImplementation(
      (candidate: string) => candidate === path.join(process.cwd(), 'emulators'),
    )
    expect(getProjectRoot()).toBe(process.cwd())

    mocks.fs.existsSync.mockReturnValue(false)
    expect(getProjectRoot()).toBe(process.cwd())

    vi.stubEnv('VITE_DEV_SERVER_URL', '')
    mocks.app.getAppPath.mockReturnValue('/repo/user_app')
    mocks.fs.existsSync.mockImplementation((candidate: string) => candidate === '/repo/emulators')
    expect(getProjectRoot()).toBe('/repo')
  })
})
