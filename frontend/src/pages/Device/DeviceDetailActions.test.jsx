import { describe, it, expect, vi, beforeEach, afterEach, beforeAll } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation, useParams } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  devices: {
    getDeviceById: vi.fn(),
    getMetrics: vi.fn(),
    getAuditLogs: vi.fn(),
    getJobs: vi.fn(),
    getErrorLogs: vi.fn(),
    getCommands: vi.fn(),
    getPostureEvents: vi.fn(),
    getAlerts: vi.fn(),
    toggleMonitor: vi.fn(),
    suspend: vi.fn(),
    resume: vi.fn(),
    retire: vi.fn(),
    triggerAction: vi.fn(),
    cancelCommand: vi.fn(),
  },
  ai: { getAnomalies: vi.fn() },
  agents: { sendPush: vi.fn() },
  getDeviceCatalog: vi.fn(),
  trackActivity: vi.fn(),
  auth: { current: { email: 'tech@example.com' } },
}));

vi.mock('@/services/api', () => ({
  default: {
    devices: mocks.devices,
    ai: mocks.ai,
    agents: mocks.agents,
    getDeviceCatalog: mocks.getDeviceCatalog,
  },
}));

vi.mock('@/utils/analytics', () => ({
  trackActivity: (...args) => mocks.trackActivity(...args),
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: mocks.auth.current }),
}));

import DeviceDetail from './DeviceDetail';

class FakeEventSource {
  static instances = [];

  constructor(url) {
    this.url = url;
    this.listeners = {};
    this.closed = false;
    this.onerror = null;
    FakeEventSource.instances.push(this);
  }

  addEventListener(type, handler) {
    this.listeners[type] ||= [];
    this.listeners[type].push(handler);
  }

  emit(type, payload) {
    for (const handler of this.listeners[type] || []) {
      handler({ data: JSON.stringify(payload) });
    }
  }

  close() {
    this.closed = true;
  }
}

function baseDevice(overrides = {}) {
  return {
    device_id: 'dev-1',
    name: 'Alpha POS',
    site_id: 'site-1',
    device_type: 'pos_terminal',
    os_family: 'linux',
    os_details: 'Ubuntu 24.04',
    lifecycle_state: 'active',
    connectivity_state: 'online',
    health_state: 'healthy',
    monitoring_active: false,
    device_permissions: {
      root_access: true,
      command_execution: true,
      process_monitoring: true,
    },
    task_health: { telemetry: true, commands: false },
    peripherals: {
      printers: [{ name: 'Receipt Printer', status: 'online', is_default: true }],
    },
    ...overrides,
  };
}

function LocationProbe() {
  const location = useLocation();
  return (
    <pre data-testid="route-state">
      {JSON.stringify({ pathname: location.pathname, state: location.state })}
    </pre>
  );
}

function SiteProbe() {
  const { siteId } = useParams();
  return <div>Site route {siteId}</div>;
}

function renderPage({ path = '/device/dev-1', state = undefined } = {}) {
  const entry = state ? { pathname: path, state } : path;
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/device/:id" element={<DeviceDetail />} />
        <Route path="/device/:id/push-review" element={<LocationProbe />} />
        <Route path="/device" element={<div>Device list route</div>} />
        <Route path="/device/:id/history" element={<div>History route</div>} />
        <Route path="/sites/:siteId" element={<SiteProbe />} />
        <Route path="/dashboard" element={<div>Dashboard route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

async function renderLoaded(device = baseDevice(), options = {}) {
  mocks.devices.getDeviceById.mockResolvedValue(device);
  const view = renderPage(options);
  await screen.findByRole('heading', { name: device.name || device.device_id });
  return view;
}

function statValue(label) {
  const labelNode = screen
    .getAllByText(label)
    .find((el) => el.className.includes('text-xs') && el.className.includes('text-slate-400'));
  return labelNode.parentElement.querySelector('.text-sm').textContent;
}

async function openTerminal() {
  fireEvent.click(screen.getByRole('button', { name: /Direct Connect/i }));
  await screen.findByText('Remote Shell - Alpha POS');
  return screen.getByPlaceholderText(/Enter command/i);
}

function submitTerminal(input, value) {
  fireEvent.change(input, { target: { value } });
  fireEvent.submit(input.closest('form'));
}

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

beforeEach(() => {
  Object.defineProperty(navigator, 'clipboard', {
    value: { writeText: vi.fn() },
    configurable: true,
  });
  FakeEventSource.instances = [];
  vi.stubGlobal('EventSource', FakeEventSource);
  mocks.auth.current = { email: 'tech@example.com' };

  for (const method of Object.values(mocks.devices)) {
    method.mockReset();
  }
  mocks.ai.getAnomalies.mockReset();
  mocks.agents.sendPush.mockReset();
  mocks.getDeviceCatalog.mockReset();
  mocks.trackActivity.mockReset();

  mocks.devices.getDeviceById.mockResolvedValue(baseDevice());
  for (const method of [
    'getMetrics',
    'getAuditLogs',
    'getJobs',
    'getErrorLogs',
    'getCommands',
    'getPostureEvents',
    'getAlerts',
  ]) {
    mocks.devices[method].mockResolvedValue([]);
  }
  mocks.ai.getAnomalies.mockResolvedValue({ anomalies: [] });
  mocks.getDeviceCatalog.mockResolvedValue({
    roles: [{ key: 'pos', label: 'POS Terminal' }],
    legacy_device_types: {},
  });
  mocks.devices.toggleMonitor.mockResolvedValue({
    is_monitored: true,
    monitor_dismissed_until: null,
    monitoring_active: true,
  });
  mocks.devices.suspend.mockResolvedValue({});
  mocks.devices.resume.mockResolvedValue({});
  mocks.devices.retire.mockResolvedValue({});
  mocks.devices.triggerAction.mockResolvedValue({ command_id: 'cmd-123' });
  mocks.devices.cancelCommand.mockResolvedValue({});
  mocks.trackActivity.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('DeviceDetail loading, errors, and data', () => {
  it('renders device info, metrics, tab content, and merged alerts', async () => {
    const user = userEvent.setup();
    mocks.devices.getMetrics.mockResolvedValue([
      {
        cpu_percent: 12.5,
        memory_percent: 45.2,
        disk_percent: 60,
        network_latency_ms: 10,
        extra_metrics: { uptime_seconds: 7200, disk_io_bytes_s: 100 },
      },
    ]);
    mocks.devices.getErrorLogs.mockResolvedValue([
      { severity: 'error', timestamp: '2026-12-26T10:00:00Z', error_message: 'Disk failure' },
    ]);
    mocks.devices.getAuditLogs.mockResolvedValue([
      { event_type: 'startup', description: 'Agent started', created_at: '2026-12-26T10:00:00Z' },
    ]);
    mocks.devices.getJobs.mockResolvedValue([
      {
        status: 'completed',
        action: 'Health Check',
        job_id: 'job-12345678',
        created_at: '2026-12-26T10:00:00Z',
      },
    ]);
    mocks.devices.getPostureEvents.mockResolvedValue([
      {
        timestamp: '2026-12-26T10:00:00Z',
        level: 'warning',
        summary: 'Security check: firewall disabled',
      },
    ]);
    mocks.devices.getCommands.mockResolvedValue([
      {
        command_id: 'cmd-1',
        command_type: 'health_check',
        status: 'pending',
        payload: { title: 'Health Check' },
        created_at: '2026-12-26T10:00:00Z',
      },
    ]);
    mocks.devices.getAlerts.mockResolvedValue([
      {
        id: 1,
        title: 'High CPU',
        description: 'CPU usage high',
        severity: 'warning',
        timestamp: '2026-12-26T10:00:00Z',
      },
    ]);
    mocks.ai.getAnomalies.mockResolvedValue({
      anomalies: [
        {
          device_id: 'dev-1',
          reasons: ['High CPU: 95%'],
          severity: 'warning',
          timestamp: '2026-12-26T11:00:00Z',
          score: 0.8,
        },
        {
          device_id: 'dev-1',
          reasons: ['Memory pressure: 90%'],
          severity: 'critical',
          timestamp: '2026-12-26T12:00:00Z',
          score: 0.9,
        },
        {
          device_id: 'dev-1',
          reasons: [],
          severity: 'low',
          timestamp: '2026-12-26T09:00:00Z',
          score: 0.4,
        },
        {
          device_id: 'other-device',
          reasons: ['Disk full'],
          severity: 'critical',
          timestamp: '2026-12-26T13:00:00Z',
          score: 0.7,
        },
      ],
    });

    await renderLoaded(baseDevice({ monitoring_active: true, site_id: 'site-1' }));

    expect(mocks.devices.getMetrics).toHaveBeenCalledWith('dev-1', 20);
    expect(mocks.devices.getAuditLogs).toHaveBeenCalledWith('dev-1', 10);
    expect(mocks.devices.getJobs).toHaveBeenCalledWith('dev-1', 10);
    expect(mocks.devices.getErrorLogs).toHaveBeenCalledWith('dev-1', 10);
    expect(mocks.devices.getCommands).toHaveBeenCalledWith('dev-1', 10);
    expect(mocks.devices.getPostureEvents).toHaveBeenCalledWith('dev-1', 50);
    expect(mocks.devices.getAlerts).toHaveBeenCalledWith('dev-1');
    expect(mocks.ai.getAnomalies).toHaveBeenCalledTimes(1);

    expect(statValue('CPU')).toBe('12.5%');
    expect(statValue('Memory')).toBe('45.2%');
    expect(statValue('Disk')).toBe('60.0%');
    expect(statValue('Network')).toBe('10ms');
    expect(statValue('Uptime')).toBe('2h 0m');
    expect(statValue('Alerts')).toBe('3');
    expect(screen.getByText('Receipt Printer')).toBeInTheDocument();
    expect(screen.getByText('Device ID: dev-1')).toBeInTheDocument();

    expect(screen.getByText('LIVE LOGS')).toBeInTheDocument();
    expect(screen.getByText('Disk failure')).toBeInTheDocument();
    expect(screen.getByText('Task Health:')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Audit Trail/ }));
    expect(screen.getByText('AUDIT TRAIL')).toBeInTheDocument();
    expect(screen.getByText('Agent started')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Job History/ }));
    expect(screen.getByText('JOB HISTORY')).toBeInTheDocument();
    expect(screen.getByText('Health Check')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Posture/ }));
    expect(screen.getByText('POSTURE')).toBeInTheDocument();
    expect(screen.getByText('firewall disabled')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Commands/ }));
    expect(screen.getByText('CAPABILITIES & PERMISSIONS')).toBeInTheDocument();
    expect(screen.getByText('PUSH HISTORY')).toBeInTheDocument();
    expect(screen.getByText('Health Check')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Alerts/ }));
    expect(screen.getByText('AI ALERTS')).toBeInTheDocument();
    expect(screen.getByText('Anomaly: Memory pressure: 90%')).toBeInTheDocument();
    expect(screen.getByText('High CPU: CPU usage high')).toBeInTheDocument();
    expect(screen.getByText('Anomaly Detected (Score: 0.4)')).toBeInTheDocument();
    expect(screen.queryByText(/Anomaly: High CPU/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Disk full/)).not.toBeInTheDocument();
    expect(screen.getByText('LATEST 3 ISSUES')).toBeInTheDocument();
  });

  it('shows the not-found error and a working Go Back button', async () => {
    mocks.devices.getDeviceById.mockResolvedValue(null);
    const back = vi.spyOn(window.history, 'back').mockImplementation(() => {});
    renderPage();

    expect(await screen.findByText('Device not found.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Go Back' }));
    expect(back).toHaveBeenCalledTimes(1);
  });

  it('shows an error when the device fetch fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const failure = new Error('network down');
    mocks.devices.getDeviceById.mockRejectedValue(failure);
    renderPage();

    expect(await screen.findByText('Failed to load device details.')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to fetch device:', failure);
  });

  it('keeps rendering when related data and alerts fail to load', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    mocks.devices.getMetrics.mockRejectedValue(new Error('metrics failed'));
    mocks.devices.getAlerts.mockRejectedValue(new Error('alerts failed'));

    await renderLoaded();

    expect(warnSpy).toHaveBeenCalledWith('Failed to fetch related device data', expect.any(Error));
    expect(warnSpy).toHaveBeenCalledWith('Failed to fetch device alerts:', expect.any(Error));
    expect(screen.getByRole('heading', { name: 'Alpha POS' })).toBeInTheDocument();
  });
});

describe('DeviceDetail header and navigation', () => {
  it('navigates back to the originating site, the device site, or the device list', async () => {
    const view = await renderLoaded(baseDevice(), {
      state: { from: 'site', siteId: 'site-9' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Back to Site/i }));
    expect(screen.getByText('Site route site-9')).toBeInTheDocument();
    view.unmount();

    const second = await renderLoaded(baseDevice({ site_id: 'site-1' }));
    fireEvent.click(screen.getByRole('button', { name: /Back to Site/i }));
    expect(screen.getByText('Site route site-1')).toBeInTheDocument();
    second.unmount();

    await renderLoaded(baseDevice({ site_id: null }));
    fireEvent.click(screen.getByRole('button', { name: /^Back$/i }));
    expect(screen.getByText('Device list route')).toBeInTheDocument();
  });

  it('exits to the dashboard', async () => {
    await renderLoaded();

    fireEvent.click(screen.getByRole('button', { name: 'Exit' }));

    expect(screen.getByText('Dashboard route')).toBeInTheDocument();
  });

  it('copies the device ID and resets the copied indicator', async () => {
    await renderLoaded();

    vi.useFakeTimers();
    fireEvent.click(screen.getByTitle('Copy Device ID'));
    await act(async () => {
      await Promise.resolve();
    });

    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('dev-1');
    expect(screen.getByTitle('Copy Device ID').querySelector('.lucide-check')).toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(screen.getByTitle('Copy Device ID').querySelector('.lucide-copy')).toBeInTheDocument();
  });

  it('toggles monitor state and logs failures', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = await renderLoaded(baseDevice({ monitoring_active: false }));

    fireEvent.click(screen.getByRole('button', { name: 'Add to Dashboard' }));
    await waitFor(() => expect(mocks.devices.toggleMonitor).toHaveBeenCalledWith('dev-1', true));
    expect(
      await screen.findByRole('button', { name: 'Remove from Dashboard' })
    ).toBeInTheDocument();
    view.unmount();

    const failure = new Error('toggle failed');
    mocks.devices.toggleMonitor.mockRejectedValue(failure);
    await renderLoaded(baseDevice({ monitoring_active: false }));
    fireEvent.click(screen.getByRole('button', { name: 'Add to Dashboard' }));
    await waitFor(() =>
      expect(errorSpy).toHaveBeenCalledWith('Failed to toggle monitor:', failure)
    );
    expect(screen.getByRole('button', { name: 'Add to Dashboard' })).toBeInTheDocument();
  });
});

describe('DeviceDetail actions', () => {
  it('opens Compose Command in Push Review', async () => {
    await renderLoaded();

    fireEvent.click(screen.getByRole('button', { name: 'Compose Command' }));

    const routeState = await screen.findByTestId('route-state');
    const route = JSON.parse(routeState.textContent);
    expect(route.pathname).toBe('/device/dev-1/push-review');
  });

  it('requests status, refreshes device and history, and shows a toast', async () => {
    await renderLoaded();
    mocks.devices.getDeviceById.mockClear();
    mocks.devices.getCommands.mockClear();

    fireEvent.click(screen.getByRole('button', { name: 'Request Status' }));

    expect(await screen.findByText(/Status request sent/)).toBeInTheDocument();
    expect(mocks.trackActivity).toHaveBeenCalledWith('click', '/devices/dev-1', {
      action: 'device_action',
      command: 'status_request',
      device_id: 'dev-1',
    });
    expect(mocks.devices.triggerAction).toHaveBeenCalledWith(
      'dev-1',
      'status_request',
      {},
      'tech@example.com'
    );
    expect(mocks.devices.getDeviceById).toHaveBeenCalledWith('dev-1');
    await waitFor(() => expect(mocks.devices.getCommands).toHaveBeenCalledWith('dev-1', 50));
  });

  it('shows an error toast when an action fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.devices.triggerAction.mockRejectedValue(new Error('device offline'));
    await renderLoaded();

    fireEvent.click(screen.getByRole('button', { name: 'Request Status' }));

    expect(await screen.findByText('Failed to trigger action: device offline')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to trigger action:', expect.any(Error));
    expect(screen.getByRole('button', { name: 'Request Status' })).toBeEnabled();
  });

  it('resumes a suspended device', async () => {
    await renderLoaded(
      baseDevice({ lifecycle_state: 'suspended', connectivity_state: 'offline' }),
      {}
    );
    mocks.devices.getDeviceById.mockResolvedValue(baseDevice());

    fireEvent.click(screen.getByRole('button', { name: 'Resume Device' }));

    expect(await screen.findByText('Device resumed successfully')).toBeInTheDocument();
    expect(mocks.devices.resume).toHaveBeenCalledWith('dev-1');
    expect(mocks.devices.getDeviceById).toHaveBeenCalledTimes(2);
    expect(await screen.findByRole('button', { name: 'Suspend Device' })).toBeInTheDocument();
  });

  it('suspends a device with a reason and supports cancel', async () => {
    await renderLoaded();
    mocks.devices.getDeviceById.mockResolvedValue({
      ...baseDevice(),
      lifecycle_state: 'suspended',
      connectivity_state: 'offline',
    });

    fireEvent.click(screen.getByRole('button', { name: 'Suspend Device' }));
    let modal = (await screen.findByRole('heading', { name: 'Suspend Device' })).closest(
      'div.fixed'
    );
    fireEvent.change(within(modal).getByPlaceholderText('Reason (optional)'), {
      target: { value: 'maintenance' },
    });
    fireEvent.click(within(modal).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('heading', { name: 'Suspend Device' })).not.toBeInTheDocument();
    expect(mocks.devices.suspend).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Suspend Device' }));
    modal = (await screen.findByRole('heading', { name: 'Suspend Device' })).closest('div.fixed');
    fireEvent.change(within(modal).getByPlaceholderText('Reason (optional)'), {
      target: { value: 'maintenance' },
    });
    fireEvent.click(within(modal).getByRole('button', { name: 'Suspend Device' }));

    expect(await screen.findByText('Device suspended successfully')).toBeInTheDocument();
    expect(mocks.devices.suspend).toHaveBeenCalledWith('dev-1', { reason: 'maintenance' });
    expect(screen.queryByRole('heading', { name: 'Suspend Device' })).not.toBeInTheDocument();
  });

  it('shows an error toast when suspending fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.devices.suspend.mockRejectedValue({
      response: { data: { detail: { message: 'Device busy' } } },
      message: 'request failed',
    });
    await renderLoaded();

    fireEvent.click(screen.getByRole('button', { name: 'Suspend Device' }));
    const modal = (await screen.findByRole('heading', { name: 'Suspend Device' })).closest(
      'div.fixed'
    );
    fireEvent.click(within(modal).getByRole('button', { name: 'Suspend Device' }));

    expect(await screen.findByText('Failed to suspend device: Device busy')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith(
      'Failed to suspend device:',
      expect.objectContaining({ message: 'request failed' })
    );
    expect(screen.getByRole('heading', { name: 'Suspend Device' })).toBeInTheDocument();
  });

  it('unpairs a device and navigates back after the toast delay', async () => {
    await renderLoaded();

    fireEvent.click(screen.getByRole('button', { name: 'Unpair Device' }));
    const modal = (await screen.findByRole('heading', { name: 'Unpair Device' })).closest(
      'div.fixed'
    );
    fireEvent.change(within(modal).getByPlaceholderText('Reason (optional)'), {
      target: { value: 'retired' },
    });
    vi.useFakeTimers();
    fireEvent.click(within(modal).getByRole('button', { name: 'Unpair Device' }));

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(mocks.devices.retire).toHaveBeenCalledWith('dev-1', { reason: 'retired' });
    expect(
      screen.getByText('Device unpaired. It is hidden from the Dashboard until it is re-enrolled.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Unpair Device' })).not.toBeInTheDocument();

    await act(async () => {
      vi.advanceTimersByTime(1200);
    });
    expect(screen.getByText('Site route site-1')).toBeInTheDocument();
  });

  it('shows an error toast when unpairing fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.devices.retire.mockRejectedValue({
      response: { data: { detail: 'Not allowed' } },
    });
    await renderLoaded();

    fireEvent.click(screen.getByRole('button', { name: 'Unpair Device' }));
    const modal = (await screen.findByRole('heading', { name: 'Unpair Device' })).closest(
      'div.fixed'
    );
    fireEvent.click(within(modal).getByRole('button', { name: 'Unpair Device' }));

    expect(await screen.findByText('Failed to unpair device: Not allowed')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith(
      'Failed to unpair device:',
      expect.objectContaining({ response: { data: { detail: 'Not allowed' } } })
    );
    expect(screen.getByRole('heading', { name: 'Unpair Device' })).toBeInTheDocument();
  });

  it('cancels a pending command from the commands tab and refreshes history', async () => {
    const pending = {
      command_id: 'cmd-1',
      command_type: 'health_check',
      status: 'pending',
      payload: { title: 'Health Check' },
      created_at: '2026-12-26T10:00:00Z',
    };
    mocks.devices.getCommands.mockResolvedValue([pending]);
    await renderLoaded();
    const user = userEvent.setup();

    await user.click(screen.getByRole('button', { name: /Commands/ }));
    const cancelButtons = screen.getAllByRole('button', { name: 'Cancel' });
    // The pending command row is the only cancel affordance in this tab.
    expect(cancelButtons.length).toBeGreaterThanOrEqual(1);
    fireEvent.click(cancelButtons[0]);
    const dialog = screen.getByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel Command' }));

    await waitFor(() => expect(mocks.devices.cancelCommand).toHaveBeenCalledWith('dev-1', 'cmd-1'));
    await waitFor(() =>
      expect(
        mocks.devices.getCommands.mock.calls.filter(
          ([deviceId, limit]) => deviceId === 'dev-1' && limit === 10
        )
      ).toHaveLength(2)
    );
  });
});

describe('DeviceDetail direct connect and terminal', () => {
  it('opens an elevated desktop shell and handles help, clear, and exit locally', async () => {
    await renderLoaded();

    const input = await openTerminal();
    expect(screen.getByText(/elevated shell \(Manage device\)/)).toBeInTheDocument();
    expect(screen.getByText(/Commands run with SYSTEM privileges/)).toBeInTheDocument();
    expect(screen.getByText('root@alpha-pos:~#')).toBeInTheDocument();

    submitTerminal(input, 'help');
    await screen.findByText(/Available commands: status, help, clear, exit/);
    expect(input.value).toBe('');

    submitTerminal(input, 'clear');
    expect(
      screen.queryByText(/Available commands: status, help, clear, exit/)
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/Connected to Alpha POS/)).not.toBeInTheDocument();

    submitTerminal(input, 'exit');
    expect(screen.queryByText('Remote Shell - Alpha POS')).not.toBeInTheDocument();
  });

  it('uses Android app-sandbox help and prompt text', async () => {
    await renderLoaded(
      baseDevice({
        os_family: 'android',
        os_details: 'Android 17',
        device_permissions: { manage_access: true, command_execution: true },
      })
    );

    fireEvent.click(screen.getByRole('button', { name: /Direct Connect/i }));
    await screen.findByText('Remote Shell - Alpha POS');
    expect(screen.getByText('app@alpha-pos$')).toBeInTheDocument();
    const input = screen.getByPlaceholderText(/Enter command/i);
    submitTerminal(input, 'help');

    expect(
      await screen.findByText(/Android app-sandbox shell \(\/system\/bin\/sh\)/)
    ).toBeInTheDocument();
  });

  it('routes the terminal status command through status_request and reports failures', async () => {
    await renderLoaded();

    const input = await openTerminal();
    submitTerminal(input, 'status');
    expect(
      await screen.findByText('Status request sent — see Live Logs and Commands for the report.')
    ).toBeInTheDocument();
    expect(mocks.devices.triggerAction).toHaveBeenCalledWith(
      'dev-1',
      'status_request',
      {},
      'tech@example.com'
    );

    mocks.devices.triggerAction.mockRejectedValue(new Error('offline'));
    submitTerminal(input, 'status');
    expect(await screen.findByText('Failed to request status: offline')).toBeInTheDocument();
  });

  it('streams a remote shell command result over EventSource', async () => {
    await renderLoaded();
    const input = await openTerminal();
    submitTerminal(input, 'id');

    await waitFor(() =>
      expect(mocks.devices.triggerAction).toHaveBeenCalledWith(
        'dev-1',
        'run_command',
        {
          title: 'Remote Shell',
          data: { command: 'id', timeout_seconds: 300 },
        },
        'tech@example.com'
      )
    );
    expect(
      await screen.findByText(
        'Command queued (cmd-123) as run_command — waiting for device response...'
      )
    ).toBeInTheDocument();
    expect(FakeEventSource.instances).toHaveLength(1);
    expect(FakeEventSource.instances[0].url).toContain(
      '/api/v1/devices/device/dev-1/commands/cmd-123/stream'
    );
    expect(screen.getByText('awaiting device response...')).toBeInTheDocument();

    await act(async () => {
      FakeEventSource.instances[0].emit('result', {
        status: 'completed',
        result: { stdout: 'uid=0' },
      });
      await Promise.resolve();
    });

    expect(await screen.findByText('uid=0')).toBeInTheDocument();
    expect(FakeEventSource.instances[0].closed).toBe(true);
    expect(screen.getByText('connected (command pipeline)')).toBeInTheDocument();
  });

  it('renders remote stream errors and send failures in the terminal', async () => {
    await renderLoaded();
    const input = await openTerminal();
    submitTerminal(input, 'id');

    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    await act(async () => {
      FakeEventSource.instances[0].onerror();
      await Promise.resolve();
    });
    expect(
      await screen.findByText('Connection to the command stream was lost.')
    ).toBeInTheDocument();

    mocks.devices.triggerAction.mockRejectedValue(new Error('send failed'));
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    submitTerminal(input, 'uname');
    expect(await screen.findByText('Failed to send command: send failed')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to run remote command:', expect.any(Error));
  });
});
