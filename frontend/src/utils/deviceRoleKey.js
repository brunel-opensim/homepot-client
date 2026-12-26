export function resolveRoleKey(device, catalog) {
  if (device?.device_role) return device.device_role;
  if (catalog?.legacy_device_types?.[device?.device_type]) {
    return catalog.legacy_device_types[device.device_type];
  }
  return device?.device_type || 'other';
}
