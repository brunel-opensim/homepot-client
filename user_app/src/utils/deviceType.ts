const ROLE_LABELS: Record<string, string> = {
  pos: 'POS Terminal',
  self_service_kiosk: 'Self-Service Kiosk',
  kitchen_display: 'Kitchen Display System',
  printer: 'Printer',
  desktop: 'Desktop',
  laptop: 'Laptop',
  tablet: 'Tablet',
  phone: 'Phone',
  scanner: 'Barcode Scanner',
  sensor: 'IoT Sensor',
  controller: 'Industrial Controller',
  gateway: 'Gateway',
  other: 'Other',
}

export function formatDeviceType(v: string) {
  return ROLE_LABELS[v] || v.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())
}
