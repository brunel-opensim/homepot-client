import { app, nativeImage } from 'electron'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))

export function getAssetPath(...segments: string[]): string {
  if (process.env.VITE_DEV_SERVER_URL) {
    return path.join(process.cwd(), ...segments)
  }
  // Packaged builds ship extraResources under process.resourcesPath, so check
  // there first (this is where the tray icon and elevation helpers live).
  if (app.isPackaged) {
    const resPath = path.join(process.resourcesPath, ...segments)
    if (fs.existsSync(resPath)) return resPath
  }
  return path.join(__dirname, ...segments)
}

/** Resolve a repo resource from source, dev-server, or preview launches. */
export function getSourceResourcePath(...segments: string[]): string | null {
  const roots = [
    process.env.VITE_DEV_SERVER_URL ? process.cwd() : '',
    path.join(getProjectRoot(), 'user_app'),
    path.join(__dirname, '..'),
  ].filter(Boolean)
  for (const root of roots) {
    const candidate = path.join(root, ...segments)
    if (fs.existsSync(candidate)) return candidate
  }
  return null
}

/**
 * Use the master HOMEPOT shield in the macOS Dock when running from source.
 * Packaged builds already carry resources/macos/icon.icns in their bundle.
 */
export function applySourceAppIcon(): void {
  if (process.platform !== 'darwin' || app.isPackaged || !app.dock) return
  const iconPath = getSourceResourcePath('resources', 'icon.png')
  if (!iconPath) return
  const icon = nativeImage.createFromPath(iconPath)
  if (!icon.isEmpty()) app.dock.setIcon(icon)
}

/**
 * Resolve the path of a frozen PyInstaller binary shipped as an
 * extraResource (``<resources>/bin/<name>/<name>``). Returns null in dev /
 * unpackaged runs so callers fall back to launching Python from the repo.
 */
export function packagedBinary(name: string): string | null {
  if (!app.isPackaged) return null
  const base = path.join(process.resourcesPath, 'bin', name, name)
  for (const candidate of [`${base}.exe`, base]) {
    if (fs.existsSync(candidate)) return candidate
  }
  return null
}

export function findPython(projectRoot: string): string {
  const candidates = [
    path.join(projectRoot, '.venv', 'bin', 'python3'),
    path.join(projectRoot, '.venv', 'Scripts', 'python.exe'),
    'python3',
    'python',
  ]
  for (const candidate of candidates) {
    try {
      fs.accessSync(candidate, fs.constants.X_OK)
      return candidate
    } catch {
      // Try next candidate
    }
  }
  return 'python3'
}

export function getProjectRoot(): string {
  let candidate = process.env.VITE_DEV_SERVER_URL
    ? process.cwd()
    : path.dirname(app.getAppPath())

  while (true) {
    if (fs.existsSync(path.join(candidate, 'emulators'))) {
      return candidate
    }
    const parent = path.dirname(candidate)
    if (parent === candidate) {
      return process.env.VITE_DEV_SERVER_URL ? process.cwd() : path.dirname(app.getAppPath())
    }
    candidate = parent
  }
}
