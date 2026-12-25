const DEVICE_ACTIONS = {
  pos_terminal: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  iot_sensor: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  industrial_controller: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  gateway: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  unknown: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  desktop: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  laptop: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  virtual_terminal: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  kiosk: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  tablet: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  phone: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
  mobile_scanner: [
    { key: 'status_request', label: 'Request Status' },
    { key: 'update_settings', label: 'Compose Command' },
    { key: 'suspend', label: 'Suspend Device' },
    { key: 'resume', label: 'Resume Device' },
  ],
};

export function buildDeviceActions(device) {
  return [
    ...(DEVICE_ACTIONS[device?.device_type] || DEVICE_ACTIONS.unknown),
    { key: 'unpair', label: 'Unpair Device' },
  ].filter((action) => {
    if (action.key === 'suspend') {
      return device?.lifecycle_state === 'active' && device?.connectivity_state === 'online';
    }
    if (action.key === 'resume') return device?.lifecycle_state === 'suspended';
    if (action.key === 'unpair') {
      return ['pending', 'active', 'suspended'].includes(device?.lifecycle_state);
    }
    return true;
  });
}

export function buildStatCards(stats, alerts, sparkData) {
  return [
    {
      key: 'cpu',
      label: 'CPU',
      value: stats.cpu.value,
      subtitle: stats.cpu.subtitle,
      data: stats.cpu.data.length > 0 ? stats.cpu.data : sparkData.small,
    },
    {
      key: 'memory',
      label: 'Memory',
      value: stats.memory.value,
      subtitle: stats.memory.subtitle,
      data: stats.memory.data.length > 0 ? stats.memory.data : sparkData.small,
    },
    {
      key: 'disk',
      label: 'Disk',
      value: stats.disk.value,
      subtitle: stats.disk.subtitle,
      data: stats.disk.data.length > 0 ? stats.disk.data : sparkData.small,
    },
    {
      key: 'uptime',
      label: 'Uptime',
      value: stats.uptime?.value || '0s',
      subtitle: stats.uptime?.subtitle || 'system up',
      data: stats.uptime?.data?.length > 0 ? stats.uptime.data : [0, 1, 2, 3, 4],
    },
    {
      key: 'network',
      label: 'Network',
      value: stats.network.value,
      subtitle: stats.network.subtitle,
      data: stats.network.data.length > 0 ? stats.network.data : sparkData.medium,
    },
    {
      key: 'alerts',
      label: 'Alerts',
      value: alerts.length.toString(),
      subtitle: 'active',
      data: [4, 6, 5, 6, 7, 6, 8],
    },
  ];
}
