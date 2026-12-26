import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ALERT_ROTATE_MS, ALERT_SNOOZE_CHECK_MS } from '@/config/polling';

const mocks = vi.hoisted(() => ({ navigate: vi.fn() }));

vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal();
  return { ...actual, useNavigate: () => mocks.navigate };
});

import ActiveAlertsTicker from './ActiveAlertsTicker';

const ALERT = {
  id: 7,
  device_id: 'dev-1',
  message: 'High CPU: CPU usage high',
  severity: 'warning',
  timestamp: '2026-12-26T10:00:00Z',
};

const CRITICAL = {
  id: 8,
  device_id: 'mock-device',
  message: 'Disk full',
  severity: 'critical',
  timestamp: '2026-12-26T11:00:00Z',
};

beforeEach(() => {
  mocks.navigate.mockReset();
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('ActiveAlertsTicker', () => {
  it('renders the all-clear state when there are no alerts', () => {
    render(<ActiveAlertsTicker alerts={[]} />);
    expect(screen.getByText('All systems normal')).toBeInTheDocument();
  });

  it('renders compact and non-compact alert summaries', () => {
    const view = render(<ActiveAlertsTicker alerts={[ALERT]} compact />);
    expect(screen.getByText('High CPU: CPU usage high')).toBeInTheDocument();
    expect(screen.getByText('#7')).toBeInTheDocument();
    view.unmount();

    render(
      <ActiveAlertsTicker
        alerts={[{ ...ALERT, id: null, timestamp: null, message: 'Only text' }]}
      />
    );
    expect(screen.getByText('Only text')).toBeInTheDocument();
    expect(screen.queryByText('High CPU')).not.toBeInTheDocument();
  });

  it('renders non-compact split messages and fallback alert text', () => {
    const view = render(<ActiveAlertsTicker alerts={[ALERT]} />);
    expect(screen.getByText('High CPU')).toBeInTheDocument();
    expect(screen.getByText('CPU usage high')).toBeInTheDocument();
    view.unmount();

    render(<ActiveAlertsTicker alerts={[{}]} />);
    expect(screen.getByText('Alert')).toBeInTheDocument();
  });

  it('navigates to the device when a real alert is clicked', async () => {
    const user = userEvent.setup();
    render(<ActiveAlertsTicker alerts={[ALERT]} />);

    await user.click(screen.getByText('High CPU'));

    expect(mocks.navigate).toHaveBeenCalledWith('/device/dev-1');
  });

  it('does not navigate for mock-device or device-less alerts', async () => {
    const user = userEvent.setup();
    const view = render(<ActiveAlertsTicker alerts={[CRITICAL]} />);
    await user.click(screen.getByText('Disk full'));
    expect(mocks.navigate).not.toHaveBeenCalled();
    view.unmount();

    render(<ActiveAlertsTicker alerts={[{ id: 1, message: 'No device' }]} />);
    await user.click(screen.getByText('No device'));
    expect(mocks.navigate).not.toHaveBeenCalled();
  });

  it('snoozes an alert via the menu and persists the expiry', async () => {
    const user = userEvent.setup();
    const { container } = render(<ActiveAlertsTicker alerts={[ALERT]} />);
    fireEvent.click(container.querySelector('.lucide-maximize-2').closest('button'));

    await user.click(await screen.findByTitle('Snooze...'));
    expect(screen.getByRole('button', { name: '1m' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '2m' }));

    const saved = JSON.parse(localStorage.getItem('snoozedAlerts'));
    const keys = Object.keys(saved);
    expect(keys).toEqual(['dev-1-2026-12-26T10:00:00Z']);
    expect(saved[keys[0]]).toBeGreaterThan(Date.now());
    expect(screen.getByText('All systems normal')).toBeInTheDocument();
  });

  it('restores active snoozes and ignores malformed or expired snooze data', () => {
    localStorage.setItem('snoozedAlerts', 'not json');
    const first = render(<ActiveAlertsTicker alerts={[ALERT]} />);
    expect(screen.getByText('High CPU')).toBeInTheDocument();
    first.unmount();

    localStorage.setItem('snoozedAlerts', '[]');
    const second = render(<ActiveAlertsTicker alerts={[ALERT]} />);
    expect(screen.getByText('High CPU')).toBeInTheDocument();
    second.unmount();

    localStorage.setItem(
      'snoozedAlerts',
      JSON.stringify({ 'dev-1-2026-12-26T10:00:00Z': Date.now() + 60_000 })
    );
    render(<ActiveAlertsTicker alerts={[ALERT]} />);
    expect(screen.getByText('All systems normal')).toBeInTheDocument();
  });

  it('prunes expired snoozes on the snooze-check interval', () => {
    vi.useFakeTimers();
    localStorage.setItem(
      'snoozedAlerts',
      JSON.stringify({ 'dev-1-2026-12-26T10:00:00Z': Date.now() - 1000 })
    );
    render(<ActiveAlertsTicker alerts={[ALERT]} />);

    act(() => {
      vi.advanceTimersByTime(ALERT_SNOOZE_CHECK_MS + 10);
    });

    expect(JSON.parse(localStorage.getItem('snoozedAlerts'))).toEqual({});
  });

  it('rotates alerts and pauses while hovered', () => {
    vi.useFakeTimers();
    const { container } = render(<ActiveAlertsTicker alerts={[ALERT, CRITICAL]} />);
    expect(screen.getByText('High CPU')).toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(ALERT_ROTATE_MS + 10);
    });
    expect(screen.getByText('Disk full')).toBeInTheDocument();

    const root = container.firstChild;
    fireEvent.mouseEnter(root);
    act(() => {
      vi.advanceTimersByTime(ALERT_ROTATE_MS * 2);
    });
    expect(screen.getByText('Disk full')).toBeInTheDocument();
    fireEvent.mouseLeave(root);
  });

  it('moves between alerts with next and previous controls', () => {
    const { container } = render(<ActiveAlertsTicker alerts={[ALERT, CRITICAL]} />);
    const next = container.querySelector('.lucide-chevron-right').closest('button');
    const prev = container.querySelector('.lucide-chevron-left').closest('button');

    fireEvent.click(next);
    expect(screen.getByText('Disk full')).toBeInTheDocument();
    fireEvent.click(prev);
    expect(screen.getByText('High CPU')).toBeInTheDocument();
  });

  it('opens the active-alerts dialog, lists all alerts, and handles clicks inside it', async () => {
    const user = userEvent.setup();
    const { container } = render(<ActiveAlertsTicker alerts={[ALERT, CRITICAL]} />);
    const expand = container.querySelector('.lucide-maximize-2').closest('button');
    fireEvent.click(expand);

    expect(await screen.findByText('Active Alerts (2)')).toBeInTheDocument();
    expect(screen.getByText(/Disk full/)).toBeInTheDocument();
    expect(screen.getByText(/#8/)).toBeInTheDocument();

    const dialog = screen.getByRole('dialog');
    const alertRow = Array.from(dialog.querySelectorAll('div')).find(
      (node) =>
        node.textContent.includes('High CPU: CPU usage high') &&
        node.className.includes('rounded-lg border')
    );
    await user.click(alertRow);
    expect(mocks.navigate).toHaveBeenCalledWith('/device/dev-1');

    const snoozeButton = dialog.querySelector('[title="Snooze..."]');
    fireEvent.click(snoozeButton);
    expect(await screen.findByRole('button', { name: '5m' })).toBeInTheDocument();
  });

  it('toggles the snooze menu open and closed', async () => {
    const user = userEvent.setup();
    const { container } = render(<ActiveAlertsTicker alerts={[ALERT]} />);
    fireEvent.click(container.querySelector('.lucide-maximize-2').closest('button'));

    await user.click(await screen.findByTitle('Snooze...'));
    expect(screen.getByRole('button', { name: '1m' })).toBeInTheDocument();
    const closeMenu = screen
      .getAllByRole('button')
      .find((button) => button.querySelector('.lucide-x') && button.className.includes('h-6'));
    await user.click(closeMenu);
    expect(screen.queryByRole('button', { name: '1m' })).not.toBeInTheDocument();
  });

  it('does not persist snoozes for alerts without a usable snooze id', async () => {
    const { container } = render(
      <ActiveAlertsTicker alerts={[{ message: 'No id alert', severity: 'critical' }]} />
    );
    fireEvent.click(container.querySelector('.lucide-maximize-2').closest('button'));

    expect(await screen.findByRole('button', { name: '1m' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '1m' }));

    expect(localStorage.getItem('snoozedAlerts')).toBeNull();
  });
});
