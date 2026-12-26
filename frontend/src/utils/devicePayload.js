import { FALLBACK_LEGACY_TYPES } from './deviceRoleCatalog';

export function roleToLegacyType(roleKey, catalog) {
  const map = catalog?.legacy_device_types || {};
  const entry = Object.keys(map).find((k) => map[k] === roleKey);
  return entry || FALLBACK_LEGACY_TYPES[roleKey] || roleKey;
}

// Translate a form's device_role into the payload the backend expects:
// a legacy device_type plus the explicit role.
export function buildDevicePayload(formData, catalog) {
  const role = formData.device_role;
  if (!role) return formData;
  return {
    ...formData,
    device_type: roleToLegacyType(role, catalog),
    device_role: role,
  };
}
