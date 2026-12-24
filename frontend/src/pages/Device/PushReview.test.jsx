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
  os_family: 'android',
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

const WINDOWS_DEVICE = {
  id: 'device-android-1',
  name: 'Windows POS',
  os_details: 'Windows 11',
  os_family: 'windows',
  is_simulated: false,
  device_permissions: {
    root_access: true,
    manage_access: false,
    command_execution: true,
    process_monitoring: true,
    filesystem_access: true,
    network_monitoring: true,
  },
};

const LINUX_DEVICE = {
  id: 'device-android-1',
  name: 'Linux POS',
  os_details: 'Ubuntu 24.04',
  os_family: 'linux',
  is_simulated: false,
  device_permissions: {
    root_access: true,
    manage_access: false,
    command_execution: true,
    process_monitoring: true,
    filesystem_access: true,
    network_monitoring: true,
  },
};

const MACOS_DEVICE = {
  id: 'device-android-1',
  name: 'macOS POS',
  os_details: 'macOS 14',
  os_family: 'macos',
  is_simulated: false,
  device_permissions: {
    root_access: true,
    manage_access: false,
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

  it('hides unsupported Android commands from the picker and falls back to Health Check', async () => {
    renderCompose('RUN_SCRIPT');
    expect(await screen.findByRole('button', { name: /Queue Command/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Not Supported/i })).not.toBeInTheDocument();
    const trigger = await screen.findByRole('button', { name: /Health Check/i });
    fireEvent.click(trigger);
    expect(screen.queryByRole('button', { name: /Run Script/i })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Bootstrap Winget \(App Installer\)/i })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Diagnose Agent Service \(Windows\)/i })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Tail System Log/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Shut Down System/i })).not.toBeInTheDocument();
  });

  it('keeps Request Access for non-Android devices even when a capability is false', async () => {
    api.devices.getDeviceById.mockResolvedValue({
      ...LINUX_DEVICE,
      device_permissions: { ...LINUX_DEVICE.device_permissions, root_access: false },
      capabilities: { ...LINUX_DEVICE.device_permissions, root_access: false },
    });
    renderCompose('REBOOT_SYSTEM');
    expect(await screen.findByRole('button', { name: /Request Access/i })).toBeEnabled();
    expect(screen.queryByRole('button', { name: /Not Supported/i })).not.toBeInTheDocument();
  });

  it('uses Android defaults and Android-specific descriptions', async () => {
    renderCompose('RUN_COMMAND_UNPRIVILEGED');
    expect(await screen.findByDisplayValue(/"command": "id"/)).toBeInTheDocument();
    const trigger = await screen.findByRole('button', { name: /Run Command \(Unprivileged\)/i });
    fireEvent.click(trigger);
    expect(screen.getByRole('button', { name: /Collect Support Bundle/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /List Installed Programs/i }));
    expect(
      await screen.findByText(/launchable apps installed on the Android device/i)
    ).toBeInTheDocument();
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
    'RUN_COMMAND_UNPRIVILEGED',
  ])('allows %s with the manage_access grant on Android', async (template) => {
    renderCompose(template);
    expect(await screen.findByRole('button', { name: /Queue Command/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Request Access/i })).not.toBeInTheDocument();
  });
});

describe('PushReview OS-oriented command catalog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows Windows-only commands and uses root_access permission on Windows', async () => {
    api.devices.getDeviceById.mockResolvedValue(WINDOWS_DEVICE);
    renderCompose('UPDATE_APP');
    expect(await screen.findByRole('button', { name: /Queue Command/i })).toBeInTheDocument();
    const trigger = await screen.findByRole('button', { name: /Update User App/i });
    fireEvent.click(trigger);
    expect(
      screen.getByRole('button', { name: /Bootstrap Winget \(App Installer\)/i })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Install Program$/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Run Script/i })).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Diagnose Agent Service \(Windows\)/i })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /List Installed Programs/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Collect Support Bundle/i })).toBeInTheDocument();
  });

  it('uses Windows defaults for Start Program', async () => {
    api.devices.getDeviceById.mockResolvedValue(WINDOWS_DEVICE);
    renderCompose('START_PROGRAM');
    expect(await screen.findByDisplayValue(/"path": "notepad\.exe"/)).toBeInTheDocument();
  });

  it('shows Linux-compatible commands and Linux defaults', async () => {
    api.devices.getDeviceById.mockResolvedValue(LINUX_DEVICE);
    renderCompose('SET_SERVICE_STATE');
    expect(await screen.findByDisplayValue(/"service_name": "cron"/)).toBeInTheDocument();
    const trigger = await screen.findByRole('button', { name: /Set Service State/i });
    fireEvent.click(trigger);
    expect(screen.getByRole('button', { name: /Run Script/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Tail System Log/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Restart Service/i })).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Run Command \(Unprivileged\)/i })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Bootstrap Winget \(App Installer\)/i })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Install Program$/i })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Diagnose Agent Service \(Windows\)/i })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /List Installed Programs/i })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Set Wi-Fi Policy/i })).not.toBeInTheDocument();
  });

  it('shows macOS-compatible commands, defaults, and hides unsupported ones', async () => {
    api.devices.getDeviceById.mockResolvedValue(MACOS_DEVICE);
    renderCompose('START_PROGRAM');
    expect(await screen.findByDisplayValue(/Calculator\.app/)).toBeInTheDocument();
    const trigger = await screen.findByRole('button', { name: /Start Program/i });
    fireEvent.click(trigger);
    expect(screen.getByRole('button', { name: /Run Script/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Tail System Log/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Restart Service/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Set Service State/i })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Set Screen Lock Policy/i })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Bootstrap Winget \(App Installer\)/i })
    ).not.toBeInTheDocument();
  });

  it('uses launchd macOS defaults for service commands', async () => {
    api.devices.getDeviceById.mockResolvedValue(MACOS_DEVICE);
    renderCompose('SET_SERVICE_STATE');
    expect(
      await screen.findByDisplayValue(/"service_name": "com\.apple\.syslogd"/)
    ).toBeInTheDocument();
  });

  it('falls back to Health Check when a command is unsupported on macOS', async () => {
    api.devices.getDeviceById.mockResolvedValue(MACOS_DEVICE);
    renderCompose('SET_WIFI_POLICY');
    expect(await screen.findByRole('button', { name: /Queue Command/i })).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: /Health Check/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Set Wi-Fi Policy/i })).not.toBeInTheDocument();
  });

  it.each([
    ['unknown OS', { ...ANDROID_DEVICE, os_details: 'UnknownOS 1.0', os_family: null }],
    ['iOS inventory-only', { ...ANDROID_DEVICE, os_details: 'iOS 17', os_family: 'ios' }],
  ])('shows an empty state and disables queueing for %s', async (_label, device) => {
    api.devices.getDeviceById.mockResolvedValue(device);
    renderCompose('HEALTH_CHECK');
    expect(await screen.findByTestId('no-os-commands')).toBeInTheDocument();
    const button = screen.getByRole('button', { name: /No Commands Available/i });
    expect(button).toBeDisabled();
    expect(screen.queryByRole('button', { name: /Queue Command/i })).not.toBeInTheDocument();
    fireEvent.click(button);
    expect(api.devices.triggerAction).not.toHaveBeenCalled();
  });
});
