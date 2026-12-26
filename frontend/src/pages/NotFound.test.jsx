import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  auth: { isAuthenticated: false },
  trackActivity: vi.fn(),
  trackError: vi.fn(),
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => mocks.auth,
}));

vi.mock('@/utils/analytics', () => ({
  trackActivity: (...args) => mocks.trackActivity(...args),
  trackError: (...args) => mocks.trackError(...args),
}));

import NotFound from './NotFound';

function renderNotFound(initialEntries = ['/missing']) {
  return render(
    <MemoryRouter initialEntries={initialEntries} initialIndex={initialEntries.length - 1}>
      <Routes>
        <Route path="/missing" element={<NotFound />} />
        <Route path="/before" element={<div>Before route</div>} />
        <Route path="/" element={<div>Root route</div>} />
        <Route path="/dashboard" element={<div>Dashboard route</div>} />
        <Route path="/login" element={<div>Login route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  mocks.auth.isAuthenticated = false;
  mocks.trackActivity.mockReset();
  mocks.trackError.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('NotFound', () => {
  it('tracks the 404 and navigates unauthenticated users home', () => {
    renderNotFound();

    expect(screen.getByText('404')).toBeInTheDocument();
    expect(screen.getByText('/missing')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Go to Home' })).toBeInTheDocument();
    expect(document.body.textContent).toMatch(/10\s+seconds/);
    expect(mocks.trackActivity).toHaveBeenCalledWith('page_view', '/missing');
    expect(mocks.trackError).toHaveBeenCalledWith(
      'Page not found: /missing',
      '/missing',
      'not_found'
    );

    fireEvent.click(screen.getByRole('button', { name: 'Go to Home' }));
    expect(screen.getByText('Root route')).toBeInTheDocument();
    expect(mocks.trackActivity).toHaveBeenCalledWith('click', '/missing', { action: 'go_home' });
  });

  it('sends authenticated users back to the dashboard', () => {
    mocks.auth.isAuthenticated = true;
    renderNotFound();

    fireEvent.click(screen.getByRole('button', { name: 'Go to Dashboard' }));
    expect(screen.getByText('Dashboard route')).toBeInTheDocument();
  });

  it('goes back through history when there is history to return to', () => {
    vi.spyOn(window.history, 'length', 'get').mockReturnValue(3);
    renderNotFound(['/before', '/missing']);

    fireEvent.click(screen.getByRole('button', { name: 'Go Back' }));
    expect(screen.getByText('Before route')).toBeInTheDocument();
    expect(mocks.trackActivity).toHaveBeenCalledWith('click', '/missing', {
      action: 'go_back',
    });
  });

  it('falls back to home when there is no history to go back to', () => {
    renderNotFound();

    fireEvent.click(screen.getByRole('button', { name: 'Go Back' }));
    expect(screen.getByText('Root route')).toBeInTheDocument();
  });

  it('counts down and auto-redirects to login when unauthenticated', () => {
    vi.useFakeTimers();
    const { container } = renderNotFound();

    act(() => {
      vi.advanceTimersByTime(9000);
    });
    expect(container.textContent).toMatch(/Auto redirecting in\s+1\s+second\.\.\./);

    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(screen.getByText('Login route')).toBeInTheDocument();
  });

  it('auto-redirects to the dashboard when authenticated', () => {
    vi.useFakeTimers();
    mocks.auth.isAuthenticated = true;
    renderNotFound();

    act(() => {
      vi.advanceTimersByTime(10000);
    });
    expect(screen.getByText('Dashboard route')).toBeInTheDocument();
  });
});
