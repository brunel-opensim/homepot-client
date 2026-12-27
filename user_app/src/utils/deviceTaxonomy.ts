import type { DeviceCatalog, DeviceCatalogRole } from '../services/api'

// Fallback roles used when the device catalog cannot be fetched (e.g. during
// first-run enrolment before the backend is reachable). Mirrors the backend's
// ROLE_LABELS so the setup wizard always offers a choice instead of an empty
// list.
const PLATFORM_AGENT = { mode: 'agent' }
const PLATFORM_INVENTORY = { mode: 'inventory' }

const FALLBACK_ROLES: DeviceCatalogRole[] = [
  {
    key: 'pos',
    label: 'POS Terminal',
    kind: 'function',
    platforms: { windows: PLATFORM_AGENT, macos: PLATFORM_AGENT, linux: PLATFORM_AGENT, android: PLATFORM_AGENT },
    capabilities: {},
  },
  {
    key: 'self_service_kiosk',
    label: 'Self-Service Kiosk',
    kind: 'function',
    platforms: { windows: PLATFORM_AGENT, macos: PLATFORM_AGENT, linux: PLATFORM_AGENT, android: PLATFORM_AGENT },
    capabilities: {},
  },
  {
    key: 'kitchen_display',
    label: 'Kitchen Display System',
    kind: 'function',
    platforms: { windows: PLATFORM_AGENT, macos: PLATFORM_AGENT, linux: PLATFORM_AGENT, android: PLATFORM_AGENT },
    capabilities: {},
  },
  {
    key: 'printer',
    label: 'Printer',
    kind: 'function',
    platforms: { windows: PLATFORM_INVENTORY, macos: PLATFORM_INVENTORY, linux: PLATFORM_INVENTORY, android: PLATFORM_INVENTORY, ios: PLATFORM_INVENTORY },
    capabilities: {},
  },
  {
    key: 'desktop',
    label: 'Desktop',
    kind: 'form_factor',
    platforms: { windows: PLATFORM_AGENT, macos: PLATFORM_AGENT, linux: PLATFORM_AGENT },
    capabilities: {},
  },
  {
    key: 'laptop',
    label: 'Laptop',
    kind: 'form_factor',
    platforms: { windows: PLATFORM_AGENT, macos: PLATFORM_AGENT, linux: PLATFORM_AGENT },
    capabilities: {},
  },
  {
    key: 'tablet',
    label: 'Tablet',
    kind: 'form_factor',
    platforms: { windows: PLATFORM_AGENT, android: PLATFORM_AGENT },
    capabilities: {},
  },
  {
    key: 'phone',
    label: 'Phone',
    kind: 'form_factor',
    platforms: { android: PLATFORM_AGENT },
    capabilities: {},
  },
  {
    key: 'scanner',
    label: 'Barcode Scanner',
    kind: 'function',
    platforms: { windows: PLATFORM_AGENT, linux: PLATFORM_AGENT, android: PLATFORM_AGENT },
    capabilities: {},
  },
  {
    key: 'sensor',
    label: 'IoT Sensor',
    kind: 'function',
    platforms: { windows: PLATFORM_INVENTORY, macos: PLATFORM_INVENTORY, linux: PLATFORM_AGENT, android: PLATFORM_INVENTORY },
    capabilities: {},
  },
  {
    key: 'controller',
    label: 'Industrial Controller',
    kind: 'function',
    platforms: { windows: PLATFORM_INVENTORY, macos: PLATFORM_INVENTORY, linux: PLATFORM_AGENT, android: PLATFORM_INVENTORY },
    capabilities: {},
  },
  {
    key: 'gateway',
    label: 'Gateway',
    kind: 'function',
    platforms: { windows: PLATFORM_INVENTORY, macos: PLATFORM_INVENTORY, linux: PLATFORM_AGENT, android: PLATFORM_INVENTORY },
    capabilities: {},
  },
  {
    key: 'other',
    label: 'Other',
    kind: 'other',
    platforms: { windows: PLATFORM_AGENT, macos: PLATFORM_AGENT, linux: PLATFORM_AGENT, android: PLATFORM_AGENT },
    capabilities: {},
  },
]

// Roles valid on an OS family; an empty family returns every role.
export function rolesForFamily(catalog: DeviceCatalog | null, family: string | null) {
  const roles = catalog?.roles?.length ? catalog.roles : FALLBACK_ROLES
  if (!family) return roles
  return roles.filter((r) => Object.prototype.hasOwnProperty.call(r.platforms ?? {}, family))
}

// Canonical legacy device_type for a role, derived from the catalog's
// legacy_device_types map (device_type -> role). Picks the first alias.
// Falls back to a built-in map when the catalog is unavailable.
const FALLBACK_LEGACY_TYPES: Record<string, string> = {
  pos: 'pos_terminal',
  self_service_kiosk: 'self_service_kiosk',
  kitchen_display: 'kitchen_display_system',
  printer: 'printer',
  desktop: 'desktop',
  laptop: 'laptop',
  tablet: 'tablet',
  phone: 'phone',
  scanner: 'barcode_scanner',
  sensor: 'iot_sensor',
  controller: 'industrial_controller',
  gateway: 'gateway',
  other: 'other',
}

export function roleToLegacyType(role: string, catalog: DeviceCatalog | null): string {
  const map = catalog?.legacy_device_types || {}
  const entry = Object.keys(map).find((k) => map[k] === role)
  return entry || FALLBACK_LEGACY_TYPES[role] || role
}
