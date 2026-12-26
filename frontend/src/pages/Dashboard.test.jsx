import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  getSystemPulse: vi.fn(),
  summary: vi.fn(),
  listSites: vi.fn(),
  listDevices: vi.fn(),
  getAnomalies: vi.fn(),
}));

vi.mock('@/services/api', () => ({
  default: {
    health: { getSystemPulse: (...args) => mocks.getSystemPulse(...args) },
    dashboard: { summary: (...args) => mocks.summary(...args) },
    sites: { list: (...args) => mocks.listSites(...args) },
    devices: { list: (...args) => mocks.listDevices(...args) },
    ai: { getAnomalies: (...args) => mocks.getAnomalies(...args) },
  },
}));

vi.mock('@/components/Dashboard/AskAIWidget', () => ({
  default: () => 'Ask AI stub',
}));

vi.mock('@/components/Dashboard/ActiveAlertsTicker', () => ({
  default: ({ alerts, compact }) =>
    `alerts:${alerts.map((alert) => `${alert.id}:${alert.message}:${alert.severity}`).join('|')}${compact ? '' : ':full'}`,
}));

import { MAX_AUTO_MONITORED_CARDS } from '@/utils/dashboardBoard';
import Dashboard from './Dashboard';

const SITES = [
  {
    site_id: 'site-1',
    name: 'North',
    is_monitored: true,
    os_types: ['windows', 'linux'],
    latitude: 10,
    longitude: 20,
  },
  { site_id: 'site-2', name: 'South', is_monitored: false },
];

const DEVICES = [
  {
    device_id: 'd-win',
    name: 'Win POS',
    site_id: 'site-1',
    is_monitored: true,
    os_details: 'Windows 11',
    connectivity_state: 'Online',
  },
  {
    device_id: 'd-lin',
    name: 'Linux POS',
    site_id: 'site-1',
    is_monitored: true,
    os_details: 'Ubuntu 24',
    connectivity_state: 'offline',
  },
  {
    device_id: 'd-mac',
    name: 'Mac POS',
    site_id: 'site-1',
    is_monitored: true,
    os_details: 'macOS 14',
  },
  {
    device_id: 'd-android',
    name: 'Android POS',
    site_id: 'site-1',
    is_monitored: true,
    os_details: 'Android 17',
  },
  {
    device_id: 'd-web',
    name: 'Web POS',
    site_id: 'site-1',
    is_monitored: true,
    os_details: 'web shell',
  },
  {
    device_id: 'd-iot',
    name: 'IoT Sensor',
    site_id: 'site-1',
    is_monitored: true,
    os_details: 'embedded',
  },
  {
    device_id: 'd-alert',
    name: 'Alerted POS',
    site_id: 'site-2',
    is_monitored: false,
    os_details: 'Linux',
    connectivity_state: 'online',
  },
  {
    device_id: 'd-dismissed',
    name: 'Dismissed POS',
    site_id: 'site-1',
    is_monitored: false,
    monitor_dismissed_until: new Date(Date.now() + 3600000).toISOString(),
    os_details: 'Linux',
  },
];

function minutesAgo(minutes) {
  return new Date(Date.now() - minutes * 60000).toISOString();
}

function renderPage(entry = '/dashboard') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/dashboard" element={<Dashboard />} />
        <Route path="/sites/:id" element={<div>Sites route</div>} />
        <Route path="/device/:id" element={<div>Device route</div>} />
        <Route path="/data-collection" element={<div>Data Collection route</div>} />
        <Route path="/useractivity" element={<div>User Activity route</div>} />
        <Route path="/agents" element={<div>Agents route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

function cardFor(name) {
  return screen.getByText(name).closest('.cursor-pointer');
}

beforeEach(() => {
  mocks.getSystemPulse.mockReset();
  mocks.summary.mockReset();
  mocks.listSites.mockReset();
  mocks.listDevices.mockReset();
  mocks.getAnomalies.mockReset();
  mocks.getSystemPulse.mockResolvedValue({
    status: 'ok',
    load_score: 95,
    cpu_percent: 20.4,
    memory_percent: 30.6,
  });
  mocks.summary.mockResolvedValue({
    total_devices: 5,
    connectivity_counts: { online: 3, offline: 2 },
    lifecycle_counts: { active: 4 },
  });
  mocks.listSites.mockResolvedValue({ sites: SITES });
  mocks.listDevices.mockResolvedValue({ devices: DEVICES });
  mocks.getAnomalies.mockResolvedValue({
    anomalies: [
      {
        id: 11,
        device_id: 'd-alert',
        device_name: 'Alerted POS',
        reasons: ['High CPU: 91%'],
        severity: 'warning',
        timestamp: minutesAgo(5),
      },
      {
        id: 12,
        device_id: 'd-alert',
        device_name: 'Alerted POS',
        reasons: ['High CPU: 99%'],
        severity: 'warning',
        timestamp: minutesAgo(1),
      },
      {
        id: 13,
        device_id: 'd-win',
        device_name: 'Win POS',
        severity: 'critical',
        score: 0.92,
        timestamp: minutesAgo(120),
      },
      {
        id: 14,
        device_id: 'd-dismissed',
        device_name: 'Dismissed POS',
        reasons: ['Low disk'],
        severity: 'warning',
        timestamp: minutesAgo(2),
      },
    ],
  });
});

describe('Dashboard', () => {
  it('shows loading then renders summary, pulse, monitored cards, and deduped alerts', async () => {
    renderPage();
    expect(screen.getByText('Loading sites...')).toBeInTheDocument();

    expect(await screen.findByText('Monitored Resources')).toBeInTheDocument();
    expect(screen.getByText('Total Devices')).toBeInTheDocument();
    expect(screen.getByText('5')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument();
    expect(screen.getByText('4')).toBeInTheDocument();
    expect(screen.getByText(/Load 95% · CPU 20% · Mem 31%/)).toBeInTheDocument();
    expect(document.querySelectorAll('.w-2.h-2.rounded-full')).toHaveLength(10);
    expect(screen.getByText('Ask AI stub')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'World Map' })).toBeInTheDocument();

    expect(
      screen.getByText(
        'alerts:12:Alerted POS: High CPU: 99%:warning|13:Win POS: CRITICAL - Score 0.92:critical|14:Dismissed POS: Low disk:warning'
      )
    ).toBeInTheDocument();

    expect(screen.queryByText('Dismissed POS')).not.toBeInTheDocument();
    expect(screen.getByText('Alerted POS')).toBeInTheDocument();
    expect(screen.getByText('North')).toBeInTheDocument();
    expect(screen.getByText('1 Online')).toBeInTheDocument();
    expect(screen.getAllByText('Online').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Last Alert: 2h ago')).toBeInTheDocument();
    expect(screen.getAllByText('Last Alert: 1m ago').length).toBeGreaterThanOrEqual(1);
  });

  it('maps device OS details to the right card icons', async () => {
    renderPage();
    await screen.findByText('Monitored Resources');

    expect(within(cardFor('Win POS')).getByAltText('Windows')).toBeInTheDocument();
    expect(within(cardFor('Linux POS')).getByAltText('Linux')).toBeInTheDocument();
    expect(within(cardFor('Mac POS')).getByAltText('Apple')).toBeInTheDocument();
    expect(within(cardFor('Android POS')).getByAltText('Android')).toBeInTheDocument();
    expect(cardFor('Web POS').querySelector('.lucide-globe')).toBeInTheDocument();
    expect(cardFor('IoT Sensor').querySelector('.lucide-cpu')).toBeInTheDocument();
    expect(within(cardFor('North')).getByAltText('Windows')).toBeInTheDocument();
    expect(within(cardFor('North')).getByAltText('Linux')).toBeInTheDocument();
  });

  it('reports hidden monitored cards with singular and plural wording', async () => {
    const many = (count) =>
      Array.from({ length: count }, (_, index) => ({
        device_id: `dev-${index}`,
        name: `Device ${index}`,
        site_id: 'site-1',
        is_monitored: true,
        os_details: 'Linux',
      }));

    mocks.listDevices.mockResolvedValueOnce({
      devices: many(MAX_AUTO_MONITORED_CARDS),
    });
    const first = renderPage();
    expect(await screen.findByText(/\+1 more item hidden/)).toBeInTheDocument();
    first.unmount();

    mocks.listDevices.mockResolvedValueOnce({
      devices: many(MAX_AUTO_MONITORED_CARDS + 1),
    });
    renderPage();
    expect(await screen.findByText(/\+2 more items hidden/)).toBeInTheDocument();
  });

  it('navigates from card clicks and action buttons', async () => {
    const user = userEvent.setup();
    const view = renderPage();
    await screen.findByText('Monitored Resources');

    await user.click(screen.getByText('Alerted POS'));
    expect(screen.getByText('Device route')).toBeInTheDocument();
    view.unmount();

    const second = renderPage();
    await screen.findByText('Monitored Resources');
    await user.click(screen.getByText('North'));
    expect(screen.getByText('Sites route')).toBeInTheDocument();
    second.unmount();

    const third = renderPage();
    await screen.findByText('Monitored Resources');
    await user.click(screen.getByRole('button', { name: 'Data Collection' }));
    expect(screen.getByText('Data Collection route')).toBeInTheDocument();
    third.unmount();

    const fourth = renderPage();
    await screen.findByText('Monitored Resources');
    await user.click(screen.getByRole('button', { name: 'User Activity' }));
    expect(screen.getByText('User Activity route')).toBeInTheDocument();
    fourth.unmount();

    renderPage();
    await screen.findByText('Monitored Resources');
    await user.click(screen.getByRole('button', { name: 'Agents' }));
    expect(screen.getByText('Agents route')).toBeInTheDocument();
  });

  it('logs pulse, summary, device, and anomaly failures safely', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.getSystemPulse.mockRejectedValue(new Error('pulse down'));
    mocks.summary.mockRejectedValue(new Error('summary down'));
    mocks.listDevices.mockRejectedValue(new Error('devices down'));
    mocks.getAnomalies.mockRejectedValue(new Error('anomalies down'));
    renderPage();

    expect(await screen.findByText('Monitored Resources')).toBeInTheDocument();
    await waitFor(() =>
      expect(errorSpy).toHaveBeenCalledWith('Failed to fetch system pulse', expect.any(Error))
    );
    expect(errorSpy).toHaveBeenCalledWith('Failed to fetch dashboard summary', expect.any(Error));
    expect(errorSpy).toHaveBeenCalledWith(
      'Failed to fetch devices for dashboard',
      expect.any(Error)
    );
    expect(errorSpy).toHaveBeenCalledWith('Failed to fetch anomalies:', expect.any(Error));
    expect(screen.getByText('North')).toBeInTheDocument();
    expect(screen.getByText('0 Online')).toBeInTheDocument();
    errorSpy.mockRestore();
  });

  it('clears monitored items when the site request fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.listSites.mockRejectedValue(new Error('sites down'));
    renderPage();

    expect(await screen.findByText('No items monitored.')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith(
      'Failed to fetch monitored dashboard data:',
      expect.any(Error)
    );
    errorSpy.mockRestore();
  });

  it('renders a zero-load pulse and handles empty monitored lists', async () => {
    mocks.getSystemPulse.mockResolvedValue({
      status: 'idle',
      load_score: 0,
      cpu_percent: 0,
      memory_percent: 0,
    });
    mocks.listSites.mockResolvedValue({ sites: [] });
    mocks.listDevices.mockResolvedValue({ devices: [] });
    mocks.getAnomalies.mockResolvedValue({ anomalies: [] });
    renderPage();

    expect(await screen.findByText('No items monitored.')).toBeInTheDocument();
    expect(screen.getByText(/Load 0% · CPU 0% · Mem 0%/)).toBeInTheDocument();
    expect(screen.getByText('alerts:')).toBeInTheDocument();
    expect(document.querySelectorAll('.bg-gray-800.w-2.h-2.rounded-full')).toHaveLength(10);
  });

  it('clears polling intervals on unmount', async () => {
    const setIntervalSpy = vi.spyOn(globalThis, 'setInterval');
    const clearIntervalSpy = vi.spyOn(globalThis, 'clearInterval');
    try {
      const view = renderPage();
      await screen.findByText('Monitored Resources');
      const intervalIds = setIntervalSpy.mock.results
        .filter((result) => result.type === 'return')
        .map((result) => result.value);
      expect(intervalIds.length).toBeGreaterThanOrEqual(2);

      view.unmount();

      for (const id of intervalIds) {
        expect(clearIntervalSpy).toHaveBeenCalledWith(id);
      }
    } finally {
      setIntervalSpy.mockRestore();
      clearIntervalSpy.mockRestore();
    }
  });
});
