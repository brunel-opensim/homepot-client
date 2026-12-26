import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

export const CREDENTIALS_DIR = path.join(os.homedir(), '.homepot')
export const CREDENTIALS_FILE = path.join(CREDENTIALS_DIR, 'credentials')
const IDENTITY_FILE = path.join(CREDENTIALS_DIR, 'identity')
export const EMULATOR_DIR = path.join(CREDENTIALS_DIR, 'emulators')

// The agent identity (config with device_id/api_key/backend_url) must be
// machine-readable so a Windows service running as SYSTEM can read it at boot,
// before any user logs in. On Windows it lives in %PROGRAMDATA%\Homepot;
// elsewhere it stays in the user's home directory.
export const AGENT_ROOT =
  process.platform === 'win32' && process.env.PROGRAMDATA
    ? path.join(process.env.PROGRAMDATA, 'Homepot')
    : CREDENTIALS_DIR
export const AGENT_DIR = path.join(AGENT_ROOT, 'agent')
export const AGENT_CONFIG_FILE = path.join(AGENT_DIR, 'agent-config.json')
// Stable bearer token for the agent's localhost IPC. It is written into the
// agent config so the service-owned agent (started at boot) and this app share
// one value; a per-run token would be unknowable to the app.
export const AGENT_IPC_TOKEN_FILE = path.join(AGENT_DIR, 'ipc-token')

export function ensureCredentialsDir(): void {
  if (!fs.existsSync(CREDENTIALS_DIR)) {
    fs.mkdirSync(CREDENTIALS_DIR, { recursive: true, mode: 0o700 })
  }
}

export function readCredentialsFile(): Record<string, string> {
  ensureCredentialsDir()
  try {
    if (fs.existsSync(CREDENTIALS_FILE)) {
      const raw = fs.readFileSync(CREDENTIALS_FILE, 'utf-8')
      return JSON.parse(raw)
    }
  } catch {
    // Invalid or unreadable credentials are treated as absent.
  }
  return {}
}

export function writeCredentialsFile(data: Record<string, string>): void {
  ensureCredentialsDir()
  fs.writeFileSync(CREDENTIALS_FILE, JSON.stringify(data, null, 2), { mode: 0o600 })
  fs.chmodSync(CREDENTIALS_FILE, 0o600)
}

export function getOrCreateDeviceIdentity(): { deviceId: string; machineId: string } {
  ensureCredentialsDir()
  try {
    if (fs.existsSync(IDENTITY_FILE)) {
      const raw = fs.readFileSync(IDENTITY_FILE, 'utf-8')
      return JSON.parse(raw)
    }
  } catch {
    // Invalid or unreadable identity data is replaced below.
  }

  const machineId = os.hostname()
  const deviceId = `device-${crypto.randomUUID()}`
  const identity = { deviceId, machineId }
  fs.writeFileSync(IDENTITY_FILE, JSON.stringify(identity, null, 2), { mode: 0o600 })
  return identity
}

export function resolveBackendUrl(credentials: Record<string, string>): string {
  if (process.env.HOMEPOT_BACKEND_URL) return process.env.HOMEPOT_BACKEND_URL
  if (credentials.backend_url) return credentials.backend_url
  return 'http://localhost:8000'
}
