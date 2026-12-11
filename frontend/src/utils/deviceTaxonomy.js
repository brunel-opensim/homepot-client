// Pure helpers for rendering the device taxonomy catalog.
// The catalog comes from GET /api/v1/device-catalog (see useDeviceCatalog).

export function prettifyDeviceType(value) {
  if (!value) return '';
  return value.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function resolveRoleKey(device, catalog) {
  if (device?.device_role) return device.device_role;
  if (catalog?.legacy_device_types?.[device?.device_type]) {
    return catalog.legacy_device_types[device.device_type];
  }
  return device?.device_type || 'other';
}

export function roleLabel(roleKey, catalog) {
  const role = catalog?.roles?.find((r) => r.key === roleKey);
  if (role?.label) return role.label;
  return prettifyDeviceType(roleKey);
}

export function roleLabelFor(device, catalog) {
  return roleLabel(resolveRoleKey(device, catalog), catalog);
}

// Roles supported on an OS family; an empty family returns every role.
export function rolesForFamily(catalog, family) {
  const roles = catalog?.roles || [];
  if (!family) return roles;
  return roles.filter((r) => Object.prototype.hasOwnProperty.call(r.platforms, family));
}

// Canonical legacy device_type for a role, derived from the catalog's
// legacy_device_types map (device_type -> role). Picks the first alias so the
// backend still stores a legacy-compatible value for pre-taxonomy consumers.
export function roleToLegacyType(roleKey, catalog) {
  const map = catalog?.legacy_device_types || {};
  const entry = Object.keys(map).find((k) => map[k] === roleKey);
  return entry || roleKey;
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
