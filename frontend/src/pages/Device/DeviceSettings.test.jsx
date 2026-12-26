import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  getDeviceById: vi.fn(),
  updateDevice: vi.fn(),
  listSites: vi.fn(),
  catalog: {
    roles: [{ key: 'pos', label: 'POS Terminal', platforms: {}, capabilities: {} }],
    legacy_device_types: { pos_terminal: 'pos' },
  },
}));

vi.mock('@/services/api', () => ({
  default: {
    devices: {
      getDeviceById: (...args) => mocks.getDeviceById(...args),
      update: (...args) => mocks.updateDevice(...args),
    },
    sites: { list: (...args) => mocks.listSites(...args) },
  },
}));

vi.mock('@/hooks/useDeviceCatalog', () => ({
  default: () => mocks.catalog,
}));

import DeviceSettings from './DeviceSettings';

const SITES = [{ id: 'site-1', site_id: 'SITE-1', name: 'North' }];

function renderPage(entry = '/device/dev-1/settings') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/device/:id/settings" element={<DeviceSettings />} />
        <Route path="/device/:id" element={<div>Device detail route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  mocks.getDeviceById.mockReset();
  mocks.updateDevice.mockReset();
  mocks.listSites.mockReset();
  mocks.getDeviceById.mockResolvedValue({
    name: 'Alpha POS',
    device_id: 'dev-1',
    device_type: 'pos_terminal',
    os_details: 'linux',
    site_id: 'SITE-1',
    ip_address: '10.0.0.1',
    mac_address: '00:11:22:33:44:55',
    firmware_version: '1.2.3',
  });
  mocks.updateDevice.mockResolvedValue({});
  mocks.listSites.mockResolvedValue({ sites: SITES });
});

describe('DeviceSettings', () => {
  it('loads read-only device settings and resolves the role from the catalog', async () => {
    renderPage();

    expect(await screen.findByRole('heading', { name: 'Device Settings' })).toBeInTheDocument();
    expect(screen.getByLabelText(/Assigned Site/)).toHaveValue('SITE-1');
    expect(screen.getByLabelText(/Assigned Site/)).toBeDisabled();
    expect(screen.getByLabelText(/Device Name/)).toHaveValue('Alpha POS');
    expect(screen.getByLabelText('IP Address')).toHaveValue('10.0.0.1');
    expect(mocks.getDeviceById).toHaveBeenCalledWith('dev-1');
    expect(mocks.listSites).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByLabelText(/Device Role/)).toHaveValue('pos'));
    expect(screen.getByLabelText(/Operating System/)).toBeDisabled();
  });

  it('updates the device and shows a success toast', async () => {
    const { container } = renderPage();
    await screen.findByRole('heading', { name: 'Device Settings' });

    fireEvent.change(screen.getByLabelText(/Device Name/), { target: { value: 'Renamed' } });
    fireEvent.submit(container.querySelector('form'));

    await waitFor(() =>
      expect(mocks.updateDevice).toHaveBeenCalledWith(
        'dev-1',
        expect.objectContaining({
          name: 'Renamed',
          device_role: 'pos',
          device_type: 'pos_terminal',
        })
      )
    );
    expect(await screen.findByText('Device updated successfully')).toBeInTheDocument();
  });

  it('shows an error toast when the update fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.updateDevice.mockRejectedValue(new Error('update failed'));
    const { container } = renderPage();
    await screen.findByRole('heading', { name: 'Device Settings' });

    fireEvent.submit(container.querySelector('form'));

    expect(await screen.findByText('Failed to update device')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to update device:', expect.any(Error));
    errorSpy.mockRestore();
  });

  it('shows a load error and the Back to Site label when opened from a site', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.getDeviceById.mockRejectedValue(new Error('missing'));
    renderPage({
      pathname: '/device/dev-1/settings',
      state: { from: 'site' },
    });

    expect(await screen.findByText('Failed to load device details.')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to load data:', expect.any(Error));
    expect(screen.getByRole('button', { name: /Back to Site/i })).toBeInTheDocument();
    errorSpy.mockRestore();
  });
});
