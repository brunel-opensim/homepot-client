import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  listSites: vi.fn(),
  createDevice: vi.fn(),
  formatError: vi.fn(),
  catalog: {
    roles: [{ key: 'pos', label: 'POS Terminal', platforms: {}, capabilities: {} }],
    legacy_device_types: {},
  },
}));

vi.mock('@/services/api', () => ({
  default: {
    sites: { list: (...args) => mocks.listSites(...args) },
    devices: { create: (...args) => mocks.createDevice(...args) },
    get apiHelpers() {
      return { formatError: mocks.formatError };
    },
  },
}));

vi.mock('@/hooks/useDeviceCatalog', () => ({
  default: () => mocks.catalog,
}));

import DeviceRegistration from './DeviceRegistration';

const SITES = [
  { id: 'site-1', site_id: 'SITE-1', name: 'North' },
  { id: 'site-2', site_id: 'SITE-2', name: 'South' },
];

function renderPage(entry = '/device/new') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/device/new" element={<DeviceRegistration />} />
        <Route path="/device" element={<div>Device list route</div>} />
        <Route path="/sites/:siteId" element={<div>Sites route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  mocks.listSites.mockReset();
  mocks.createDevice.mockReset();
  mocks.formatError.mockReset();
  mocks.listSites.mockResolvedValue({ sites: SITES });
  mocks.createDevice.mockResolvedValue({});
  mocks.formatError.mockReturnValue('Formatted error');
});

describe('DeviceRegistration', () => {
  it('loads sites, preselects the routed site, and registers a device', async () => {
    const { container } = renderPage({
      pathname: '/device/new',
      state: { siteId: 'SITE-2' },
    });

    expect(await screen.findByRole('heading', { name: 'Register New Device' })).toBeInTheDocument();
    expect(screen.getByLabelText(/Assign to Site/)).toHaveValue('SITE-2');
    expect(screen.getByRole('button', { name: /Back to Site/i })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Device Name/), { target: { value: 'Alpha' } });
    fireEvent.change(screen.getByLabelText(/Device ID/), { target: { value: 'dev-1' } });
    fireEvent.change(screen.getByLabelText(/Device Role/), { target: { value: 'pos' } });
    fireEvent.submit(container.querySelector('form'));

    await waitFor(() =>
      expect(mocks.createDevice).toHaveBeenCalledWith('SITE-2', {
        name: 'Alpha',
        device_id: 'dev-1',
        device_role: 'pos',
        device_type: 'pos_terminal',
        os_details: '',
        site_id: 'SITE-2',
        ip_address: '',
        mac_address: '',
        firmware_version: '',
      })
    );
    expect(await screen.findByText('Sites route')).toBeInTheDocument();
  });

  it('selects the first site when no matching state site is provided', async () => {
    renderPage();

    expect(await screen.findByText(/Back to North/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Assign to Site/)).toHaveValue('SITE-1');
  });

  it('falls back to the devices list when no sites are available', async () => {
    mocks.listSites.mockResolvedValue({ sites: [] });
    const { container } = renderPage();
    await screen.findByRole('heading', { name: 'Register New Device' });

    expect(screen.getByRole('button', { name: /Back to Devices/i })).toBeInTheDocument();
    expect(screen.getByText('No sites available. Please create a site first.')).toBeInTheDocument();

    fireEvent.submit(container.querySelector('form'));
    await waitFor(() => expect(mocks.createDevice).toHaveBeenCalled());
    expect(await screen.findByText('Device list route')).toBeInTheDocument();
  });

  it('shows errors when site loading or device creation fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.listSites.mockRejectedValue(new Error('sites down'));
    const view = renderPage();

    expect(
      await screen.findByText(
        'Failed to load sites. Please ensure you have created at least one site.'
      )
    ).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to fetch sites:', expect.any(Error));
    view.unmount();

    mocks.listSites.mockResolvedValue({ sites: SITES });
    mocks.createDevice.mockRejectedValue(new Error('create failed'));
    const { container } = renderPage();
    await screen.findByRole('heading', { name: 'Register New Device' });
    fireEvent.submit(container.querySelector('form'));

    expect(await screen.findByText('Formatted error')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to register device:', expect.any(Error));
    errorSpy.mockRestore();
  });
});
