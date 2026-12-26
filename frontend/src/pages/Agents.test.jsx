import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  catalog: {
    roles: [{ key: 'pos', label: 'POS Terminal' }],
    legacy_device_types: {},
  },
}));

vi.mock('@/services/api', () => ({
  default: {
    agents: {
      list: mocks.list,
    },
  },
}));

vi.mock('@/hooks/useDeviceCatalog', () => ({
  default: () => mocks.catalog,
}));

import Agents from './Agents';

const AGENTS = [
  {
    device_id: 'dev-1',
    name: 'Alpha POS',
    site_name: 'North Site',
    site_id: 'site-north',
    os_details: 'windows 11 pos',
    device_role: 'pos',
    ip_address: '10.0.0.1',
    connectivity_state: 'online',
    lifecycle_state: 'active',
    health_state: 'healthy',
    enrollment_method: 'device_agent',
    agent_version: '1.2.3',
    last_seen: '2026-12-26T10:00:00.123Z',
  },
  {
    device_id: 'dev-2',
    name: 'Beta Kiosk',
    site_name: 'South Site',
    site_id: 'site-south',
    os_details: 'android 14',
    device_role: 'kiosk',
    ip_address: '10.0.0.2',
    connectivity_state: 'offline',
    lifecycle_state: 'suspended',
    health_state: 'unhealthy',
    enrollment_method: 'emulated',
    agent_version: null,
    last_seen: null,
  },
  {
    device_id: 'dev-3',
    site_id: 'site-north',
    os_details: null,
    device_type: 'printer',
    ip_address: null,
    connectivity_state: 'online',
    lifecycle_state: 'pending',
    health_state: 'unknown',
    device_source: 'emulator',
    last_health_check: { timestamp: 'invalid-date' },
  },
  {
    device_id: 'dev-4',
    name: 'Delta Sensor',
    site_id: 'site-south',
    device_type: 'sensor',
    os_details: 'linux 6',
    connectivity_state: 'offline',
    lifecycle_state: 'unpaired',
    health_state: 'degraded',
    is_simulated: true,
    last_health_check: { timestamp: '2026-12-26T11:30:00.987Z' },
  },
  {
    device_id: 'dev-5',
    name: 'Echo Generic',
    site_id: 'site-west',
    device_type: 'other',
    connectivity_state: 'offline',
    lifecycle_state: null,
    health_state: null,
    last_seen: '2026-12-26T12:00:00Z',
  },
];

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/agents']}>
      <Routes>
        <Route path="/agents" element={<Agents />} />
        <Route path="/device/:id" element={<div>Device detail route</div>} />
        <Route path="/dashboard" element={<div>Dashboard route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

async function renderLoaded(agents = AGENTS) {
  mocks.list.mockResolvedValueOnce({ agents });
  const view = renderPage();
  await screen.findByRole('heading', { name: 'Device Agents' });
  return view;
}

function agentRow(text) {
  return screen.getByText(text).closest('tr');
}

function statCard(label) {
  const labelNode = screen
    .getAllByText(label)
    .find((el) => el.className.includes('text-sm') && el.className.includes('font-medium'));
  return labelNode.closest('div.rounded-xl');
}

function lastSeenText(row) {
  return row.querySelectorAll('td')[8].textContent.trim();
}

beforeEach(() => {
  mocks.list.mockReset();
  mocks.catalog = {
    roles: [{ key: 'pos', label: 'POS Terminal' }],
    legacy_device_types: {},
  };
});

describe('Agents page', () => {
  it('loads agents and renders totals, table rows, roles, modes, statuses, and dates', async () => {
    await renderLoaded();

    expect(mocks.list).toHaveBeenCalledTimes(1);
    expect(statCard('Total Agents')).toHaveTextContent('Total Agents5');
    expect(statCard('Online')).toHaveTextContent('Online2');
    expect(statCard('Offline')).toHaveTextContent('Offline3');

    const alphaRow = agentRow('Alpha POS');
    const alpha = within(alphaRow);
    expect(alpha.getByText('North Site')).toBeInTheDocument();
    expect(alpha.getByText('site-north')).toBeInTheDocument();
    expect(alpha.getByText('Windows 11 Pos')).toBeInTheDocument();
    expect(alpha.getByText('POS Terminal')).toBeInTheDocument();
    expect(alpha.getByText('10.0.0.1')).toBeInTheDocument();
    expect(alpha.getByText('Online')).toBeInTheDocument();
    expect(alpha.getByText('active')).toBeInTheDocument();
    expect(alpha.getByText('Healthy')).toBeInTheDocument();
    expect(alpha.getByText('REAL v1.2.3')).toBeInTheDocument();
    expect(lastSeenText(alphaRow)).not.toBe('—');

    const betaRow = agentRow('Beta Kiosk');
    const beta = within(betaRow);
    expect(beta.getByText('Offline')).toBeInTheDocument();
    expect(beta.getByText('suspended')).toBeInTheDocument();
    expect(beta.getByText('Unhealthy')).toBeInTheDocument();
    expect(beta.getByText('EMU')).toBeInTheDocument();
    expect(beta.queryByText(/v1\.2\.3/)).not.toBeInTheDocument();
    expect(lastSeenText(betaRow)).toBe('—');

    const devThreeRow = screen.getAllByText('dev-3')[0].closest('tr');
    const devThree = within(devThreeRow);
    expect(devThree.getAllByText('dev-3').length).toBeGreaterThanOrEqual(1);
    expect(devThree.getByText('Printer')).toBeInTheDocument();
    expect(devThree.getByText('Unknown')).toBeInTheDocument();
    expect(devThree.getByText('Online')).toBeInTheDocument();
    expect(devThree.queryByText('10.0.0.1')).not.toBeInTheDocument();
    expect(lastSeenText(devThreeRow)).toBe('—');

    const deltaRow = agentRow('Delta Sensor');
    const delta = within(deltaRow);
    expect(delta.getByText('Sensor')).toBeInTheDocument();
    expect(delta.getByText('unpaired')).toBeInTheDocument();
    expect(delta.getByText('Degraded')).toBeInTheDocument();
    expect(delta.getByText('SIM')).toBeInTheDocument();
    expect(lastSeenText(deltaRow)).not.toBe('—');

    const echoRow = agentRow('Echo Generic');
    const echo = within(echoRow);
    expect(echo.getByText('Other')).toBeInTheDocument();
    expect(echo.getByText('unknown')).toBeInTheDocument();
    expect(echo.getByText('REAL')).toBeInTheDocument();
    expect(lastSeenText(echoRow)).not.toBe('—');
  });

  it('shows an empty-state message when there are no agents', async () => {
    await renderLoaded([]);

    expect(
      screen.getByText('No agents found. Register a device to get started.')
    ).toBeInTheDocument();
    expect(statCard('Total Agents')).toHaveTextContent('Total Agents0');
  });

  it('logs and clears loading when fetching agents fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const failure = new Error('list failed');
    mocks.list.mockRejectedValueOnce(failure);

    renderPage();

    expect(await screen.findByRole('heading', { name: 'Device Agents' })).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to fetch agents:', failure);
    expect(
      screen.getByText('No agents found. Register a device to get started.')
    ).toBeInTheDocument();
    errorSpy.mockRestore();
  });

  it('refreshes the list and disables the refresh button while fetching', async () => {
    const user = userEvent.setup();
    const pendingRefresh = deferred();
    mocks.list
      .mockResolvedValueOnce({ agents: AGENTS })
      .mockReturnValueOnce(pendingRefresh.promise);
    renderPage();
    await screen.findByRole('heading', { name: 'Device Agents' });

    const refresh = screen.getByRole('button', { name: /Refresh List/i });
    await user.click(refresh);

    expect(mocks.list).toHaveBeenCalledTimes(2);
    expect(refresh).toBeDisabled();
    expect(refresh.querySelector('svg')).toHaveClass('animate-spin');

    await act(async () => {
      pendingRefresh.resolve({
        agents: [
          {
            ...AGENTS[0],
            device_id: 'dev-new',
            name: 'Fresh Agent',
            site_name: 'Fresh Site',
          },
        ],
      });
    });

    await waitFor(() => expect(refresh).toBeEnabled());
    expect(screen.getByText('Fresh Agent')).toBeInTheDocument();
    expect(screen.getByText('Fresh Site')).toBeInTheDocument();
    expect(statCard('Total Agents')).toHaveTextContent('Total Agents1');
  });

  it('sorts rows by status and toggles ascending/descending on repeated clicks', async () => {
    const user = userEvent.setup();
    await renderLoaded();

    const statusHeader = screen.getByRole('columnheader', { name: 'Status' });
    await user.click(statusHeader);
    const ascRows = screen.getAllByRole('row').slice(1);
    expect(ascRows[0]).toHaveTextContent('Beta Kiosk');
    expect(ascRows[1]).toHaveTextContent('Delta Sensor');
    expect(ascRows[2]).toHaveTextContent('Echo Generic');
    expect(ascRows[3]).toHaveTextContent('Alpha POS');
    expect(ascRows[4]).toHaveTextContent('dev-3');

    await user.click(statusHeader);
    const descRows = screen.getAllByRole('row').slice(1);
    expect(descRows[0]).toHaveTextContent('Alpha POS');
    expect(descRows[1]).toHaveTextContent('dev-3');
    expect(descRows[2]).toHaveTextContent('Beta Kiosk');
    expect(descRows[3]).toHaveTextContent('Delta Sensor');
    expect(descRows[4]).toHaveTextContent('Echo Generic');
  });

  it('wires sorting to the Device, Lifecycle, Health, and Last Seen headers', async () => {
    const user = userEvent.setup();
    await renderLoaded();

    await user.click(screen.getByRole('columnheader', { name: 'Device' }));
    expect(screen.getAllByRole('row')[1]).toHaveTextContent('Alpha POS');

    await user.click(screen.getByRole('columnheader', { name: 'Lifecycle' }));
    expect(screen.getAllByRole('row')[1]).toHaveTextContent('dev-3');

    await user.click(screen.getByRole('columnheader', { name: 'Health' }));
    expect(screen.getAllByRole('row')[1]).toHaveTextContent('Beta Kiosk');

    await user.click(screen.getByRole('columnheader', { name: 'Last Seen' }));
    expect(screen.getAllByRole('row')[1]).toHaveTextContent('Beta Kiosk');
  });

  it('navigates to a device when a row is clicked', async () => {
    const user = userEvent.setup();
    await renderLoaded();

    await user.click(agentRow('Alpha POS'));

    expect(screen.getByText('Device detail route')).toBeInTheDocument();
  });

  it('navigates to a device from the View Details button without row navigation', async () => {
    const user = userEvent.setup();
    await renderLoaded();

    const row = agentRow('Alpha POS');
    await user.click(within(row).getByRole('button', { name: 'View Details' }));

    expect(screen.getByText('Device detail route')).toBeInTheDocument();
  });

  it('navigates back to the dashboard from the page shell', async () => {
    const user = userEvent.setup();
    await renderLoaded();

    await user.click(screen.getByRole('button', { name: /Back to Dashboard/i }));

    expect(screen.getByText('Dashboard route')).toBeInTheDocument();
  });
});
