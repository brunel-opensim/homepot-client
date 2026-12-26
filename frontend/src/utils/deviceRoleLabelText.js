function prettifyDeviceType(value) {
  if (!value) return '';
  return value.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function roleLabel(roleKey, catalog) {
  const role = catalog?.roles?.find((r) => r.key === roleKey);
  if (role?.label) return role.label;
  return prettifyDeviceType(roleKey);
}
