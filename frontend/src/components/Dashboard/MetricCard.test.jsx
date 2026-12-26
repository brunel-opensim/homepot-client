import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import MetricCard from './MetricCard';

describe('MetricCard', () => {
  it('renders site and device cards with online status and OS icons', () => {
    const onItemClick = vi.fn();
    const sites = [
      {
        type: 'site',
        site: 'North Site',
        id: 'site-1',
        online: 3,
        alert: '5m ago',
        osList: ['windows', 'linux'],
      },
      {
        type: 'device',
        site: 'Alpha POS',
        id: 'dev-1',
        online: 1,
        alert: '—',
        osList: ['android'],
      },
      {
        type: 'device',
        site: 'Beta POS',
        id: 'dev-2',
        online: 0,
        alert: '—',
        osList: [],
        icon: <span>Custom icon</span>,
      },
      {
        type: 'device',
        site: 'Gamma POS',
        id: 'dev-3',
        online: 0,
        alert: '—',
        osList: [],
      },
    ];

    render(<MetricCard sites={sites} onItemClick={onItemClick} />);

    expect(screen.getByText('North Site')).toBeInTheDocument();
    expect(screen.getByText('3 Online')).toBeInTheDocument();
    expect(screen.getByText('Alpha POS')).toBeInTheDocument();
    expect(screen.getByText('Online')).toBeInTheDocument();
    expect(screen.getByText('Beta POS')).toBeInTheDocument();
    expect(screen.getAllByText('Offline').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Custom icon')).toBeInTheDocument();
    expect(screen.getByText('Gamma POS')).toBeInTheDocument();
    expect(screen.getByText('Last Alert: 5m ago')).toBeInTheDocument();

    fireEvent.click(screen.getByText('North Site'));
    expect(onItemClick).toHaveBeenCalledWith(sites[0]);
  });

  it('renders without a click handler', () => {
    render(
      <MetricCard sites={[{ type: 'device', site: 'Solo', id: 'd1', online: 0, alert: '—' }]} />
    );

    fireEvent.click(screen.getByText('Solo'));
    expect(screen.getByText('Solo')).toBeInTheDocument();
  });
});
