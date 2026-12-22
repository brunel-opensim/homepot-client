import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

vi.mock('@/services/api', () => ({
  default: {
    devices: {
      getDeviceById: vi.fn(),
      getCommands: vi.fn(() => Promise.resolve([])),
      triggerAction: vi.fn(),
      requestPermission: vi.fn(),
    },
    ai: {
      getComposeTemplates: vi.fn(() => Promise.resolve({ templates: {} })),
    },
  },
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: { email: 'engineer@example.com' } }),
}));

import api from '@/services/api';
import PushReview from './PushReview';

const ANDROID_DEVICE = {
  id: 'device-android-1',
  name: 'Android POS',
  os_details: 'Android 14',
  is_simulated: false,
  device_permissions: {
    root_access: false,
    manage_access: true,
    command_execution: true,
    process_monitoring: true,
    filesystem_access: true,
    network_monitoring: true,
  },
};

function renderCompose(command) {
  return render(
    <MemoryRouter
      initialEntries={[
        {
          pathname: '/device/device-android-1/compose',
          state: { initialCommand: command },
        },
      ]}
    >
      <Routes>
        <Route path="/device/:id/compose" element={<PushReview />} />
      </Routes>
    </MemoryRouter>
  );
}

describe('PushReview Android command permissions', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.devices.getDeviceById.mockResolvedValue(ANDROID_DEVICE);
  });

  it('allows update_app with the manage_access grant on Android', async () => {
    renderCompose('UPDATE_APP');
    expect(await screen.findByRole('button', { name: /Queue Command/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Request Access/i })).not.toBeInTheDocument();
  });

  it('allows rollback_app with the manage_access grant on Android', async () => {
    renderCompose('ROLLBACK_APP');
    expect(await screen.findByRole('button', { name: /Queue Command/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Request Access/i })).not.toBeInTheDocument();
  });

  it('requests manage_access for update_app when Manage is denied on Android', async () => {
    api.devices.getDeviceById.mockResolvedValue({
      ...ANDROID_DEVICE,
      device_permissions: { ...ANDROID_DEVICE.device_permissions, manage_access: false },
    });
    renderCompose('UPDATE_APP');
    const request = await screen.findByRole('button', { name: /Request Access/i });
    expect(screen.queryByRole('button', { name: /Queue Command/i })).not.toBeInTheDocument();
    expect(screen.getByText(/Manage device/i)).toBeInTheDocument();
    api.devices.requestPermission.mockResolvedValue({});
    fireEvent.click(request);
    await waitFor(() =>
      expect(api.devices.requestPermission).toHaveBeenCalledWith(
        'device-android-1',
        'manage_access'
      )
    );
  });

  it('does not offer Request Access for root-gated commands Android cannot grant', async () => {
    api.devices.getDeviceById.mockResolvedValue({
      ...ANDROID_DEVICE,
      capabilities: {
        root_access: false,
        manage_access: true,
        command_execution: true,
        process_monitoring: true,
        filesystem_access: true,
        network_monitoring: true,
      },
    });
    renderCompose('RUN_SCRIPT');
    const button = await screen.findByRole('button', { name: /Not Supported/i });
    expect(button).toBeDisabled();
    expect(screen.queryByRole('button', { name: /Request Access/i })).not.toBeInTheDocument();
    expect(screen.getByText(/not supported on this device's OS/i)).toBeInTheDocument();
    fireEvent.click(button);
    expect(api.devices.requestPermission).not.toHaveBeenCalled();
  });

  it('keeps Request Access for non-Android devices even when a capability is false', async () => {
    api.devices.getDeviceById.mockResolvedValue({
      ...ANDROID_DEVICE,
      os_details: 'Ubuntu 24.04',
      capabilities: { ...ANDROID_DEVICE.device_permissions, root_access: false },
    });
    renderCompose('REBOOT_SYSTEM');
    expect(await screen.findByRole('button', { name: /Request Access/i })).toBeEnabled();
    expect(screen.queryByRole('button', { name: /Not Supported/i })).not.toBeInTheDocument();
  });

  it('allows Reboot System with the manage_access grant on Android', async () => {
    renderCompose('REBOOT_SYSTEM');
    expect(await screen.findByRole('button', { name: /Queue Command/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Request Access/i })).not.toBeInTheDocument();
  });

  it('allows restart_agent with the manage_access grant on Android', async () => {
    renderCompose('RESTART_AGENT');
    expect(await screen.findByRole('button', { name: /Queue Command/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Request Access/i })).not.toBeInTheDocument();
  });

  it.each([
    'APPLY_CONFIG',
    'SET_SCREEN_LOCK_POLICY',
    'SET_APP_POLICY',
    'START_PROGRAM',
    'STOP_PROGRAM',
  ])('allows %s with the manage_access grant on Android', async (template) => {
    renderCompose(template);
    expect(await screen.findByRole('button', { name: /Queue Command/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Request Access/i })).not.toBeInTheDocument();
  });

  it.each(['SHUT_DOWN', 'SET_WIFI_POLICY', 'RUN_COMMAND'])(
    'marks %s as Not Supported on Android instead of offering Request Access',
    async (template) => {
      api.devices.getDeviceById.mockResolvedValue({
        ...ANDROID_DEVICE,
        capabilities: {
          root_access: false,
          manage_access: true,
          command_execution: true,
          process_monitoring: true,
          filesystem_access: true,
          network_monitoring: true,
        },
      });
      renderCompose(template);
      const button = await screen.findByRole('button', { name: /Not Supported/i });
      expect(button).toBeDisabled();
      expect(screen.queryByRole('button', { name: /Request Access/i })).not.toBeInTheDocument();
    }
  );
});
