import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  trackActivity: vi.fn(),
  trackSearch: vi.fn(),
}));

vi.mock('@/services/api', () => ({
  default: { devices: { list: (...args) => mocks.list(...args) } },
}));

vi.mock('@/utils/analytics', () => ({
  trackActivity: (...args) => mocks.trackActivity(...args),
  trackSearch: (...args) => mocks.trackSearch(...args),
}));

vi.mock('@/hooks/useDeviceCatalog', () => ({
  default: () => ({
    roles: [{ key: 'pos', label: 'POS Terminal' }],
    legacy_device_types: {},
  }),
}));

import DeviceList from './DeviceList';

const DEVICES = [
  {
    device_id: 'dev-2',
    name: 'Beta',
    lifecycle_state: 'active',
    connectivity_state: 'online',
    site_id: 'site-1',
    site_name: 'North',
    device_role: 'pos',
    enrollment_method: 'emulated',
  },
  {
    device_id: 'dev-1',
    name: 'Alpha',
    lifecycle_state: 'suspended',
    connectivity_state: 'offline',
    site_id: 'site-2',
    device_role: 'pos',
    is_simulated: true,
  },
  {
    device_id: 'dev-3',
    name: '',
    lifecycle_state: null,
    connectivity_state: 'unknown',
    site_id: null,
    device_role: '',
    device_type: 'printer',
    agent_version: '0.3.67',
  },
];

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/device']}>
      <Routes>
        <Route path="/device" element={<DeviceList />} />
        <Route path="/dashboard" element={<div>Dashboard route</div>} />
        <Route path="/device/:id" element={<div>Device detail route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  mocks.list.mockReset();
  mocks.trackActivity.mockReset();
  mocks.trackSearch.mockReset();
  mocks.list.mockResolvedValue({ devices: DEVICES });
});

describe('DeviceList', () => {
  it('renders sorted devices with status, mode, site, and role labels', async () => {
    renderPage();

    expect(await screen.findByText('Managed Devices')).toBeInTheDocument();
    expect(mocks.list).toHaveBeenCalledTimes(1);
    expect(mocks.trackActivity).toHaveBeenCalledWith('page_view', '/device');

    const headings = screen.getAllByRole('heading', { level: 2 });
    expect(headings.map((node) => node.textContent)).toEqual(['dev-3', 'Alpha', 'Beta']);
    expect(screen.getAllByText('POS Terminal')).toHaveLength(2);
    expect(screen.getByText('EMU')).toBeInTheDocument();
    expect(screen.getByText('SIM')).toBeInTheDocument();
    expect(screen.getByText('REAL v0.3.67')).toBeInTheDocument();
    expect(screen.getByText('ACTIVE')).toBeInTheDocument();
    expect(screen.getByText('SUSPENDED')).toBeInTheDocument();
    expect(screen.getByText('UNKNOWN')).toBeInTheDocument();
    expect(screen.getAllByText('North')).toHaveLength(2);
    expect(screen.getByText('Unassigned')).toBeInTheDocument();
  });

  it('filters by search, lifecycle, and site and searches with activity tracking', async () => {
    renderPage();
    await screen.findByText('Managed Devices');

    const search = screen.getByPlaceholderText('Search by device ID or name');
    fireEvent.change(search, { target: { value: 'beta' } });
    expect(mocks.trackSearch).toHaveBeenCalledWith('beta', '/device', 0);
    expect(screen.getByText('Beta')).toBeInTheDocument();
    expect(screen.queryByText('Alpha')).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: '' } });
    fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: 'suspended' } });
    expect(screen.getByText('Alpha')).toBeInTheDocument();
    expect(screen.queryByText('Beta')).not.toBeInTheDocument();

    fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: '' } });
    fireEvent.change(screen.getAllByRole('combobox')[1], { target: { value: 'site-1' } });
    expect(screen.getByText('Beta')).toBeInTheDocument();
    expect(screen.queryByText('Alpha')).not.toBeInTheDocument();
    expect(screen.queryByText('dev-3')).not.toBeInTheDocument();
  });

  it('shows the empty filter message and supports direct array responses', async () => {
    mocks.list.mockResolvedValue([]);
    renderPage();

    expect(await screen.findByText('No devices found matching your criteria.')).toBeInTheDocument();
  });

  it('navigates to a device on card click and back to dashboard', async () => {
    const user = userEvent.setup();
    const view = renderPage();
    await screen.findByText('Managed Devices');

    await user.click(screen.getByText('Beta'));
    expect(screen.getByText('Device detail route')).toBeInTheDocument();
    view.unmount();

    renderPage();
    await screen.findByText('Managed Devices');
    await user.click(screen.getByRole('button', { name: /Back to Dashboard/i }));
    expect(screen.getByText('Dashboard route')).toBeInTheDocument();
  });

  it('logs fetch failures and clears loading', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.list.mockRejectedValue(new Error('list failed'));
    renderPage();

    expect(await screen.findByText('No devices found matching your criteria.')).toBeInTheDocument();
    await waitFor(() =>
      expect(errorSpy).toHaveBeenCalledWith('Failed to fetch devices:', expect.any(Error))
    );
    errorSpy.mockRestore();
  });
});
