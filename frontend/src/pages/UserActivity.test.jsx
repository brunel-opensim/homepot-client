import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const mocks = vi.hoisted(() => ({ getUserActivities: vi.fn() }));

vi.mock('@/utils/analytics', () => ({
  getUserActivities: (...args) => mocks.getUserActivities(...args),
}));

import UserActivityDashboard from './UserActivity';

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/useractivity']}>
      <Routes>
        <Route path="/useractivity" element={<UserActivityDashboard />} />
        <Route path="/dashboard" element={<div>Dashboard route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

const ACTIVITIES = [
  {
    activity_type: 'page_view',
    user_id: 'user-1',
    page_url: '/dashboard',
    timestamp: '2026-12-26T10:00:00Z',
  },
  {
    activity_type: 'click',
    user_id: 'user-2',
    page_url: '/sites',
    timestamp: '2026-12-26T10:01:00Z',
  },
  {
    activity_type: 'search',
    user_id: 'user-1',
    page_url: '/sites',
    timestamp: '2026-12-26T10:02:00Z',
  },
  {
    activity_type: 'error',
    user_id: 'user-3',
    page_url: '/device/dev-1',
    timestamp: '2026-12-26T10:03:00Z',
  },
  {
    activity_type: 'mystery',
    user_id: null,
    page_url: '',
    timestamp: '2026-12-26T10:04:00Z',
  },
];

beforeEach(() => {
  mocks.getUserActivities.mockReset();
  mocks.getUserActivities.mockResolvedValue({ activities: ACTIVITIES });
});

describe('UserActivityDashboard', () => {
  it('renders stats, recent activities with icons/badges, and most visited pages', async () => {
    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText('User Activity')).toBeInTheDocument();
    expect(mocks.getUserActivities).toHaveBeenCalledWith(100);
    expect(screen.getByText('5')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getAllByText('/sites').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('page view')).toBeInTheDocument();
    expect(screen.getByText('click')).toBeInTheDocument();
    expect(screen.getByText('search')).toBeInTheDocument();
    expect(screen.getByText('error')).toBeInTheDocument();
    expect(screen.getByText('mystery')).toBeInTheDocument();
    expect(screen.getByText('Anonymous')).toBeInTheDocument();
    expect(screen.getAllByText('/device/dev-1').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('2 visits')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Back to Dashboard/i }));
    expect(screen.getByText('Dashboard route')).toBeInTheDocument();
  });

  it('renders empty states when no activity data exists', async () => {
    mocks.getUserActivities.mockResolvedValue({ activities: [] });
    renderPage();

    expect(await screen.findByText('No activity data recorded yet.')).toBeInTheDocument();
    expect(screen.getByText('No page visit data available.')).toBeInTheDocument();
    expect(screen.getByText('N/A')).toBeInTheDocument();
  });

  it('shows loading then logs fetch failures while clearing loading', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.getUserActivities.mockRejectedValue(new Error('analytics down'));
    renderPage();

    expect(await screen.findByText('No activity data recorded yet.')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to load analytics:', expect.any(Error));
    errorSpy.mockRestore();
  });

  it('handles activities where page_url is missing in stats', async () => {
    mocks.getUserActivities.mockResolvedValue({
      activities: [
        { activity_type: 'page_view', user_id: 'u1', timestamp: '2026-12-26T10:00:00Z' },
        {
          activity_type: 'click',
          user_id: 'u1',
          page_url: '/sites',
          timestamp: '2026-12-26T10:01:00Z',
        },
      ],
    });
    renderPage();

    await waitFor(() => expect(screen.getByText('2')).toBeInTheDocument());
    expect(screen.getByText('1')).toBeInTheDocument();
    expect(screen.getAllByText('/sites').length).toBeGreaterThanOrEqual(1);
  });
});
