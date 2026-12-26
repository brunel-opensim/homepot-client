import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import api from '@/services/api';
import SiteDetail from '@/pages/Sites/SiteDetail';

vi.mock('@/services/api');
vi.mock('@/utils/analytics', () => ({
  trackActivity: vi.fn().mockResolvedValue(undefined),
  trackSearch: vi.fn().mockResolvedValue(undefined),
}));

const activeDevice = {
  id: 1,
  device_id: 'DEV-ACTIVE',
  name: 'Active POS',
  device_type: 'pos_terminal',
  is_active: true,
  lifecycle_state: 'active',
  status: 'online',
  connectivity_state: 'online',
  health_state: 'healthy',
  enrollment_method: 'self-enrolled',
  active_alerts: 0,
  last_seen: null,
};

const suspendedDevice = {
  id: 2,
  device_id: 'DEV-SUSP',
  name: 'Suspended POS',
  device_type: 'pos_terminal',
  is_active: false,
  lifecycle_state: 'suspended',
  status: 'offline',
  connectivity_state: 'offline',
  health_state: 'unknown',
  enrollment_method: 'self-enrolled',
  active_alerts: 0,
  last_seen: null,
};

const activeSite = {
  site_id: 'SITE-RES',
  id: 'SITE-RES',
  name: 'Restored Co',
  location: 'London',
  is_active: true,
  lifecycle_state: 'active',
  is_monitored: false,
};

describe('SiteDetail Model B', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.sites.get.mockResolvedValue(activeSite);
    api.devices.getSiteId.mockResolvedValue([activeDevice, suspendedDevice]);
    api.sites.getDashboard.mockResolvedValue({
      total_devices: 2,
      connectivity_counts: { online: 1, offline: 1 },
      health_counts: { healthy: 1, warning: 0, error: 0, maintenance: 0, unknown: 1 },
    });
  });

  const renderDetail = () =>
    render(
      <MemoryRouter initialEntries={['/sites/SITE-RES']}>
        <Routes>
          <Route path="/sites/:id" element={<SiteDetail />} />
        </Routes>
      </MemoryRouter>
    );

  it('fetches devices with includeUnpaired on a restored (active) site', async () => {
    renderDetail();

    expect(await screen.findByText('Active POS')).toBeInTheDocument();
    expect(screen.getByText('Suspended POS')).toBeInTheDocument();
    expect(api.devices.getSiteId).toHaveBeenCalledWith('SITE-RES', { includeUnpaired: true });
  });

  it('shows a view action for suspended devices and edit for active devices', async () => {
    renderDetail();

    await screen.findByText('Active POS');

    // Suspended device gets a View action
    expect(screen.getByTitle('View device details')).toBeInTheDocument();
  });

  it('does not show a view action for active devices', async () => {
    renderDetail();

    await screen.findByText('Active POS');

    // Only one view button (for the suspended device), not two
    expect(screen.getAllByTitle('View device details')).toHaveLength(1);
  });

  it('restores an archived site and reloads its details', async () => {
    const archivedSite = {
      ...activeSite,
      is_active: false,
      lifecycle_state: 'archived',
    };
    api.sites.get.mockReset();
    api.sites.get.mockResolvedValueOnce(archivedSite).mockResolvedValueOnce(activeSite);
    api.sites.restore.mockResolvedValue({});

    renderDetail();

    expect(await screen.findByRole('button', { name: /Restore Site/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Restore Site/i }));

    await waitFor(() => expect(api.sites.restore).toHaveBeenCalledWith('SITE-RES'));
    await waitFor(() => expect(api.sites.get).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole('button', { name: /Add to Dashboard/i })).toBeInTheDocument();
  });

  it('alerts with detail or message when restoring fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {});
    api.sites.get.mockResolvedValue({
      ...activeSite,
      is_active: false,
      lifecycle_state: 'archived',
    });
    api.sites.restore
      .mockRejectedValueOnce({ response: { data: { detail: 'Cannot restore' } } })
      .mockRejectedValueOnce(new Error('plain failure'));

    renderDetail();
    const restore = await screen.findByRole('button', { name: /Restore Site/i });
    fireEvent.click(restore);
    await waitFor(() =>
      expect(alertSpy).toHaveBeenCalledWith('Failed to restore site: Cannot restore')
    );

    fireEvent.click(screen.getByRole('button', { name: /Restore Site/i }));
    await waitFor(() =>
      expect(alertSpy).toHaveBeenCalledWith('Failed to restore site: plain failure')
    );
    expect(errorSpy).toHaveBeenCalledWith('Failed to restore site:', expect.anything());
    errorSpy.mockRestore();
    alertSpy.mockRestore();
  });

  it('deletes a device after confirmation and updates the list', async () => {
    api.devices.delete.mockResolvedValue({});

    renderDetail();
    const row = (await screen.findByText('Active POS')).closest('tr');
    fireEvent.click(within(row).getByTitle('Purge device permanently'));

    expect(await screen.findByRole('heading', { name: 'Purge Device' })).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText('Active POS'), {
      target: { value: 'Active POS' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Purge Device' }));

    await waitFor(() => expect(api.devices.delete).toHaveBeenCalledWith('DEV-ACTIVE'));
    await waitFor(() => expect(screen.queryByText('Active POS')).not.toBeInTheDocument());
    expect(screen.getByText('Suspended POS')).toBeInTheDocument();
  });

  it('alerts with detail or message when device deletion fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {});
    api.devices.delete
      .mockRejectedValueOnce({ response: { data: { detail: 'Device busy' } } })
      .mockRejectedValueOnce(new Error('plain delete failure'));

    renderDetail();
    const row = (await screen.findByText('Active POS')).closest('tr');
    const openDialog = () => {
      fireEvent.click(within(row).getByTitle('Purge device permanently'));
      fireEvent.change(screen.getByPlaceholderText('Active POS'), {
        target: { value: 'Active POS' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Purge Device' }));
    };

    openDialog();
    await waitFor(() =>
      expect(alertSpy).toHaveBeenCalledWith('Failed to delete device: Device busy')
    );

    openDialog();
    await waitFor(() =>
      expect(alertSpy).toHaveBeenCalledWith('Failed to delete device: plain delete failure')
    );
    expect(errorSpy).toHaveBeenCalledWith('Failed to delete device:', expect.anything());
    errorSpy.mockRestore();
    alertSpy.mockRestore();
  });
});
