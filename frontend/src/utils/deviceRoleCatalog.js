// Roles supported on an OS family; an empty family returns every role.
export const FALLBACK_ROLES = [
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

// Canonical legacy device_type for a role, derived from the catalog's
// legacy_device_types map (device_type -> role). Picks the first alias so the
// backend still stores a legacy-compatible value for pre-taxonomy consumers.
export const FALLBACK_LEGACY_TYPES = {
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
