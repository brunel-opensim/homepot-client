// Lightweight pub/sub so the Permissions page refreshes immediately after a
// permission decision is made elsewhere (e.g. the consent prompt), instead of
// waiting for its 15s polling interval.

type Listener = () => void

const listeners = new Set<Listener>()

export function onPermissionsChanged(fn: Listener): () => void {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}

export function emitPermissionsChanged(): void {
  listeners.forEach((fn) => fn())
}

// The owner-facing permission tier groups. "Monitor device" maps to the
// non-root read-only capabilities (diagnostics, monitoring); "Manage device"
// maps to the OS-specific management grant:
// - desktop/server: root_access (scoped elevation; command/script execution,
//   filesystem scans, config/firmware updates, reboot/shutdown);
// - Android: manage_access (non-root Manage tier for app update/rollback,
//   configuration, screen-lock/app policies, app controls, agent restart,
//   app-sandbox shell / Direct Connect, and device-owner reboot; Android
//   deliberately has no root_access).
export const MANAGE_KEY = 'root_access'
export const MANAGE_ACCESS_KEY = 'manage_access'
export const MANAGE_KEYS = [MANAGE_KEY, MANAGE_ACCESS_KEY]
export const MONITOR_KEYS = [
  'command_execution',
  'filesystem_access',
  'process_monitoring',
  'network_monitoring',
]

// Pick the Manage-tier key a device actually supports. Falls back to
// root_access so an unsupported device still renders the Manage toggle as
// disabled rather than pretending another key is available.
export function resolveManageKey(
  capabilities?: Record<string, boolean> | null,
): string {
  if (capabilities?.[MANAGE_KEY]) return MANAGE_KEY
  if (capabilities?.[MANAGE_ACCESS_KEY]) return MANAGE_ACCESS_KEY
  return MANAGE_KEY
}