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
const FALLBACK_ROLES = [
  { key: 'pos', label: 'POS Terminal', kind: 'function', platforms: {}, capabilities: {} },
  {
    key: 'self_service_kiosk',
    label: 'Self-Service Kiosk',
    kind: 'function',
    platforms: {},
    capabilities: {},
  },
  {
    key: 'kitchen_display',
    label: 'Kitchen Display System',
    kind: 'function',
    platforms: {},
    capabilities: {},
  },
  { key: 'printer', label: 'Printer', kind: 'function', platforms: {}, capabilities: {} },
  { key: 'desktop', label: 'Desktop', kind: 'form_factor', platforms: {}, capabilities: {} },
  { key: 'laptop', label: 'Laptop', kind: 'form_factor', platforms: {}, capabilities: {} },
  { key: 'tablet', label: 'Tablet', kind: 'form_factor', platforms: {}, capabilities: {} },
  { key: 'phone', label: 'Phone', kind: 'form_factor', platforms: {}, capabilities: {} },
  { key: 'scanner', label: 'Barcode Scanner', kind: 'function', platforms: {}, capabilities: {} },
  { key: 'sensor', label: 'IoT Sensor', kind: 'function', platforms: {}, capabilities: {} },
  {
    key: 'controller',
    label: 'Industrial Controller',
    kind: 'function',
    platforms: {},
    capabilities: {},
  },
  { key: 'gateway', label: 'Gateway', kind: 'function', platforms: {}, capabilities: {} },
  { key: 'other', label: 'Other', kind: 'other', platforms: {}, capabilities: {} },
];

export function rolesForFamily(catalog, family) {
  const roles = catalog?.roles?.length ? catalog.roles : FALLBACK_ROLES;
  if (!family) return roles;
  const filtered = roles.filter((r) =>
    Object.prototype.hasOwnProperty.call(r.platforms || {}, family)
  );
  return filtered.length ? filtered : roles;
}

// Canonical legacy device_type for a role, derived from the catalog's
// legacy_device_types map (device_type -> role). Picks the first alias so the
// backend still stores a legacy-compatible value for pre-taxonomy consumers.
const FALLBACK_LEGACY_TYPES = {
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
};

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
