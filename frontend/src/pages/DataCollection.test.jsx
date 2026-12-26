import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  getListAgents: vi.fn(),
  getSimulationStatus: vi.fn(),
  startSimulation: vi.fn(),
  stopSimulation: vi.fn(),
}));

vi.mock('@/services/api', () => ({
  default: {
    agents: {
      getListAgents: (...args) => mocks.getListAgents(...args),
      getSimulationStatus: (...args) => mocks.getSimulationStatus(...args),
      startSimulation: (...args) => mocks.startSimulation(...args),
      stopSimulation: (...args) => mocks.stopSimulation(...args),
    },
  },
}));

import DataCollection from './DataCollection';

function LocationProbe() {
  const location = useLocation();
  return <div>Route: {location.pathname}</div>;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/data-collection']}>
      <Routes>
        <Route path="/data-collection" element={<DataCollection />} />
        <Route path="/dashboard" element={<div>Dashboard</div>} />
        <Route path="/device/:id" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>
  );
}

const AGENTS = [
  {
    device_id: 'dev-1',
    agent_version: '1.2.3',
    connectivity_state: 'online',
    last_health_check: {
      timestamp: '2026-12-26T10:00:00Z',
      metrics: {
        cpu_usage_percent: 12.34,
        memory_usage_percent: 56.78,
        network_latency_ms: 1.25,
        error_rate: 0,
        transactions_today: 1200,
      },
    },
  },
  {
    device_id: 'dev-2',
    connectivity_state: 'error',
    last_health_check: {
      timestamp: null,
      metrics: {
        cpu_usage_percent: null,
        memory_usage_percent: null,
        network_latency_ms: null,
        error_rate: 2.5,
        transactions_today: 44,
      },
    },
  },
];

beforeEach(() => {
  for (const fn of Object.values(mocks)) fn.mockReset();
  mocks.getListAgents.mockResolvedValue({ agents: AGENTS });
  mocks.getSimulationStatus.mockResolvedValue({ is_running: false });
  mocks.startSimulation.mockResolvedValue({});
  mocks.stopSimulation.mockResolvedValue({});
});

describe('DataCollection', () => {
  it('renders agent metrics, statuses, totals, and navigates to a device', async () => {
    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText('dev-1')).toBeInTheDocument();
    expect(screen.getByText('v1.2.3')).toBeInTheDocument();
    expect(screen.getByText('vunknown')).toBeInTheDocument();
    expect(screen.getByText('1,244')).toBeInTheDocument();
    expect(screen.getByText('12.3%')).toBeInTheDocument();
    expect(screen.getByText('56.8%')).toBeInTheDocument();
    expect(screen.getByText('1.25ms')).toBeInTheDocument();
    expect(screen.getByText('2.50%')).toBeInTheDocument();
    expect(screen.getByText('online')).toBeInTheDocument();
    expect(screen.getByText('error')).toBeInTheDocument();

    await user.click(screen.getByText('dev-1'));
    expect(screen.getByText('Route: /device/dev-1')).toBeInTheDocument();
  });

  it('starts collection when idle and refreshes status after a delay', async () => {
    const user = userEvent.setup();
    mocks.getSimulationStatus
      .mockResolvedValueOnce({ is_running: false })
      .mockResolvedValueOnce({ is_running: true });
    renderPage();
    await screen.findByText('dev-1');

    const button = screen.getByRole('button', { name: /Start Collection/i });
    await user.click(button);

    expect(mocks.startSimulation).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(mocks.getSimulationStatus).toHaveBeenCalledTimes(2), {
      timeout: 1500,
    });
    expect(screen.getByRole('button', { name: /Stop Collection/i })).toBeInTheDocument();
  });

  it('stops collection when running', async () => {
    const user = userEvent.setup();
    mocks.getSimulationStatus.mockResolvedValue({ is_running: true });
    renderPage();
    await screen.findByText('dev-1');

    await user.click(screen.getByRole('button', { name: /Stop Collection/i }));

    expect(mocks.stopSimulation).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(mocks.getSimulationStatus).toHaveBeenCalledTimes(2), {
      timeout: 1500,
    });
  });

  it('shows a disabled notice when simulation returns 404', async () => {
    mocks.getSimulationStatus.mockRejectedValue({ response: { status: 404 } });
    renderPage();

    expect(
      await screen.findByText(/Agent simulation is disabled on this server/)
    ).toBeInTheDocument();
    const button = screen.getByRole('button', { name: /Simulation disabled/i });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('title', 'Agent simulation is disabled on this server');
  });

  it('logs non-404 status errors and still renders agents', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.getSimulationStatus.mockRejectedValue(new Error('status down'));
    renderPage();

    expect(await screen.findByText('dev-1')).toBeInTheDocument();
    await waitFor(() =>
      expect(errorSpy).toHaveBeenCalledWith('Failed to fetch simulation status:', expect.any(Error))
    );
    errorSpy.mockRestore();
  });

  it('logs toggle failures and restores the start button', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const user = userEvent.setup();
    mocks.startSimulation.mockRejectedValue(new Error('cannot start'));
    renderPage();
    await screen.findByText('dev-1');

    await user.click(screen.getByRole('button', { name: /Start Collection/i }));

    await waitFor(() =>
      expect(errorSpy).toHaveBeenCalledWith('Failed to toggle simulation:', expect.any(Error))
    );
    expect(screen.getByRole('button', { name: /Start Collection/i })).toBeEnabled();
    errorSpy.mockRestore();
  });

  it('navigates back to the dashboard', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText('dev-1');

    await user.click(screen.getAllByRole('button')[0]);

    expect(screen.getByText('Dashboard')).toBeInTheDocument();
  });

  it('logs agent list failures without crashing', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.getListAgents.mockRejectedValue(new Error('list failed'));
    renderPage();

    expect(await screen.findByText('Data Collection')).toBeInTheDocument();
    await waitFor(() =>
      expect(errorSpy).toHaveBeenCalledWith('Failed to fetch agents:', expect.any(Error))
    );
    errorSpy.mockRestore();
  });
});
