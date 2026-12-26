import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  logout: vi.fn(),
  user: {
    fullName: 'Ada Lovelace',
    username: 'ada',
    email: 'ada@example.com',
    role: 'Admin',
    isAdmin: true,
  },
  getPlanSummary: vi.fn(),
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ logout: mocks.logout, user: mocks.user }),
}));

vi.mock('@/services/api', () => ({
  default: {
    ai: {
      getPlanSummary: (...args) => mocks.getPlanSummary(...args),
    },
  },
}));

import Sidebar from './Sidebar';

function renderSidebar() {
  return render(
    <MemoryRouter>
      <Sidebar />
    </MemoryRouter>
  );
}

beforeEach(() => {
  mocks.logout.mockReset();
  mocks.getPlanSummary.mockReset();
  mocks.getPlanSummary.mockResolvedValue({ needs_approval: 2 });
  mocks.user = {
    fullName: 'Ada Lovelace',
    username: 'ada',
    email: 'ada@example.com',
    role: 'Admin',
    isAdmin: true,
  };
});

describe('Sidebar', () => {
  it('renders navigation links and calls sign out', async () => {
    const user = userEvent.setup();
    renderSidebar();

    for (const label of [
      'Dashboard',
      'Sites',
      'Devices',
      'AI Proposals',
      'Add Site',
      'Register Device',
      'Downloads',
    ]) {
      expect(screen.getByRole('link', { name: label })).toBeInTheDocument();
    }
    expect(screen.getByRole('link', { name: 'Dashboard' })).toHaveAttribute('href', '/dashboard');
    expect(screen.getByRole('link', { name: /AI Proposals/ })).toHaveAttribute(
      'href',
      '/ai-proposals'
    );

    await user.click(screen.getByRole('button', { name: /Sign Out/ }));
    expect(mocks.logout).toHaveBeenCalledTimes(1);
  });

  it('loads and renders pending proposal badges, including 99+', async () => {
    renderSidebar();

    expect(await screen.findByText('2')).toBeInTheDocument();
    expect(mocks.getPlanSummary).toHaveBeenCalledWith(30, null);

    mocks.getPlanSummary.mockResolvedValue({ by_status: { pending_approval: 120 } });
    act(() => {
      window.dispatchEvent(new CustomEvent('ai:proposal-created'));
    });
    expect(await screen.findByText('99+')).toBeInTheDocument();
  });

  it('does not render a badge when the pending lookup fails', async () => {
    mocks.getPlanSummary.mockRejectedValue(new Error('offline'));
    renderSidebar();

    await waitFor(() => expect(mocks.getPlanSummary).toHaveBeenCalled());
    expect(screen.queryByText('2')).not.toBeInTheDocument();
  });

  it('uses the pending_approval fallback shape', async () => {
    mocks.getPlanSummary.mockResolvedValue({
      by_status: { pending_approval: 4 },
    });
    renderSidebar();

    expect(await screen.findByText('4')).toBeInTheDocument();
  });

  it('opens the profile modal for the signed-in user', async () => {
    const user = userEvent.setup();
    renderSidebar();

    await user.click(screen.getByRole('button', { name: /Ada Lovelace/ }));

    expect(await screen.findByText('User Profile')).toBeInTheDocument();
    expect(screen.getAllByText('ada@example.com').length).toBeGreaterThanOrEqual(1);
  });

  it('renders viewer and default user labels and initials', () => {
    mocks.user = { username: 'vera', role: 'Viewer' };
    const view = renderSidebar();
    expect(screen.getByText('vera')).toBeInTheDocument();
    expect(screen.getByText('Viewer')).toBeInTheDocument();
    expect(screen.getByText('V')).toBeInTheDocument();
    view.unmount();

    mocks.user = { email: 'generic@example.com' };
    renderSidebar();
    expect(screen.getByText('User')).toBeInTheDocument();
    expect(screen.getByText('Technician')).toBeInTheDocument();
    expect(screen.getByText('U')).toBeInTheDocument();
  });

  it('treats an isAdmin user without a role as Admin in the display label', () => {
    mocks.user = { fullName: 'Grace', isAdmin: true };
    renderSidebar();

    expect(screen.getByText('Grace')).toBeInTheDocument();
    expect(screen.getByText('Admin')).toBeInTheDocument();
  });

  it('clears the pending polling interval and proposal listener on unmount', async () => {
    const setIntervalSpy = vi.spyOn(globalThis, 'setInterval');
    const clearIntervalSpy = vi.spyOn(globalThis, 'clearInterval');
    const addSpy = vi.spyOn(window, 'addEventListener');
    const removeSpy = vi.spyOn(window, 'removeEventListener');
    try {
      const view = renderSidebar();
      await waitFor(() => expect(mocks.getPlanSummary).toHaveBeenCalled());
      const intervalIds = setIntervalSpy.mock.results
        .filter((result) => result.type === 'return')
        .map((result) => result.value);
      const proposalListener = addSpy.mock.calls.find(([type]) => type === 'ai:proposal-created');
      expect(intervalIds.length).toBeGreaterThan(0);
      expect(proposalListener).toBeTruthy();

      view.unmount();

      for (const id of intervalIds) {
        expect(clearIntervalSpy).toHaveBeenCalledWith(id);
      }
      expect(removeSpy).toHaveBeenCalledWith('ai:proposal-created', proposalListener[1]);
    } finally {
      setIntervalSpy.mockRestore();
      clearIntervalSpy.mockRestore();
      addSpy.mockRestore();
      removeSpy.mockRestore();
    }
  });
});
