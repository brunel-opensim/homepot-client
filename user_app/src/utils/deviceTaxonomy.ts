import type { DeviceCatalog } from '../services/api'

// Roles valid on an OS family; an empty family returns every role.
export function rolesForFamily(catalog: DeviceCatalog | null, family: string | null) {
  const roles = catalog?.roles || []
  if (!family) return roles
  return roles.filter((r) => Object.prototype.hasOwnProperty.call(r.platforms, family))
}

// Canonical legacy device_type for a role, derived from the catalog's
// legacy_device_types map (device_type -> role). Picks the first alias.
export function roleToLegacyType(role: string, catalog: DeviceCatalog | null): string {
  const map = catalog?.legacy_device_types || {}
  const entry = Object.keys(map).find((k) => map[k] === role)
  return entry || role
}
