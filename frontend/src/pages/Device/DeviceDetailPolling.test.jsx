import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

// The page fans out to many widgets on mount. Only the polling cadence is under
// test here, so every endpoint resolves empty and the router/auth hooks are
// stubbed.
vi.mock('@/services/api', () => ({
  default: {
    getDeviceCatalog: vi.fn(),
    devices: {
      getDeviceById: vi.fn(),
      getMetrics: vi.fn(),
      getAuditLogs: vi.fn(),
      getJobs: vi.fn(),
      getErrorLogs: vi.fn(),
      getCommands: vi.fn(),
      getPostureEvents: vi.fn(),
      getAlerts: vi.fn(),
      triggerAction: vi.fn(),
      toggleMonitor: vi.fn(),
      cancelCommand: vi.fn(),
    },
    ai: { getAnomalies: vi.fn() },
    agents: { sendPush: vi.fn() },
  },
}));

vi.mock('@/utils/analytics', () => ({ trackActivity: vi.fn() }));
vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: { email: 'technician@example.com' } }),
}));

import api from '@/services/api';

import { DEVICE_POLL_MS } from '@/config/polling';

import DeviceDetail, { POSTURE_HISTORY_LIMIT, POSTURE_POLL_INTERVAL_MS } from './DeviceDetail';

const DEVICE_POLL_INTERVAL_MS = DEVICE_POLL_MS;

/** Let the mount-time promise chain settle inside act(). */
async function settle() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/device/1']}>
      <Routes>
        <Route path="/device/:id" element={<DeviceDetail />} />
      </Routes>
    </MemoryRouter>
  );
}

describe('Device detail polling cadence', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    api.devices.getDeviceById.mockResolvedValue({
      device_id: '1',
      name: 'Example Device',
      device_permissions: {},
    });
    for (const method of [
      'getMetrics',
      'getAuditLogs',
      'getJobs',
      'getErrorLogs',
      'getCommands',
      'getPostureEvents',
      'getAlerts',
    ]) {
      api.devices[method].mockResolvedValue([]);
    }
    api.getDeviceCatalog.mockResolvedValue({ roles: [], legacy_device_types: {} });
    api.ai.getAnomalies.mockResolvedValue({ anomalies: [] });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.clearAllMocks();
  });

  it('refreshes posture on its own slow cadence', async () => {
    renderPage();
    await settle();

    expect(api.devices.getPostureEvents).toHaveBeenCalledTimes(1);
    expect(api.devices.getPostureEvents).toHaveBeenCalledWith('1', POSTURE_HISTORY_LIMIT);
    expect(api.devices.getMetrics).toHaveBeenCalledTimes(1);

    // Half the posture interval: telemetry has polled repeatedly, posture has not.
    await act(async () => {
      vi.advanceTimersByTime(POSTURE_POLL_INTERVAL_MS / 2);
      await Promise.resolve();
    });

    expect(api.devices.getMetrics.mock.calls.length).toBeGreaterThanOrEqual(
      POSTURE_POLL_INTERVAL_MS / 2 / DEVICE_POLL_INTERVAL_MS - 1
    );
    expect(api.devices.getPostureEvents).toHaveBeenCalledTimes(1);

    // The posture interval has now elapsed once.
    await act(async () => {
      vi.advanceTimersByTime(POSTURE_POLL_INTERVAL_MS / 2);
      await Promise.resolve();
    });

    expect(api.devices.getPostureEvents).toHaveBeenCalledTimes(2);
  });

  it('keeps posture well behind the telemetry cadence', () => {
    expect(POSTURE_POLL_INTERVAL_MS).toBeGreaterThan(DEVICE_POLL_INTERVAL_MS * 5);
  });

  it('shows core device actions for the other/unknown device role', async () => {
    api.devices.getDeviceById.mockResolvedValue({
      device_id: '1',
      name: 'Android POS',
      device_type: 'other',
      lifecycle_state: 'active',
      connectivity_state: 'online',
      device_permissions: {},
    });
    renderPage();
    await settle();

    expect(screen.getByRole('button', { name: 'Request Status' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Compose Command' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Suspend Device' })).toBeInTheDocument();
  });

  it('disables Direct Connect for Monitor-only Android devices', async () => {
    api.devices.getDeviceById.mockResolvedValue({
      device_id: '1',
      name: 'Android POS',
      device_type: 'other',
      lifecycle_state: 'active',
      connectivity_state: 'online',
      os_family: 'android',
      os_details: 'Android 17',
      device_permissions: { command_execution: true, manage_access: false },
    });
    renderPage();
    await settle();

    const direct = screen.getByRole('button', { name: /Direct Connect/i });
    expect(direct).toBeDisabled();
    expect(direct).toHaveAttribute('title', 'Manage access required for Direct Connect');
  });

  it('enables Android Direct Connect with Manage access and shows app prompt', async () => {
    api.devices.getDeviceById.mockResolvedValue({
      device_id: '1',
      name: 'Android POS',
      device_type: 'other',
      lifecycle_state: 'active',
      connectivity_state: 'online',
      os_family: 'android',
      os_details: 'Android 17',
      device_permissions: { command_execution: true, manage_access: true },
    });
    renderPage();
    await settle();

    const direct = screen.getByRole('button', { name: /Direct Connect/i });
    expect(direct).toBeEnabled();
    await act(async () => {
      fireEvent.click(direct);
      await Promise.resolve();
    });

    expect(screen.getByText('app@android-pos$')).toBeInTheDocument();
    expect(screen.getByText(/Android app shell \(Manage access\)/)).toBeInTheDocument();
  });

  it('disables Direct Connect for Monitor-only desktop devices', async () => {
    api.devices.getDeviceById.mockResolvedValue({
      device_id: '1',
      name: 'Windows POS',
      device_type: 'other',
      lifecycle_state: 'active',
      connectivity_state: 'online',
      os_family: 'windows',
      os_details: 'Windows 11',
      device_permissions: { command_execution: true, root_access: false },
    });
    renderPage();
    await settle();

    expect(screen.getByRole('button', { name: /Direct Connect/i })).toBeDisabled();
  });
});
