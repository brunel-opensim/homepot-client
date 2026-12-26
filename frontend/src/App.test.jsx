import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen } from '@testing-library/react';

const mocks = vi.hoisted(() => ({
  trackActivity: vi.fn(),
}));

vi.mock('@/contexts/AuthContext', () => ({
  default: ({ children }) => <>{children}</>,
}));

vi.mock('./routes', () => ({
  default: () => <div>Routes content</div>,
}));

vi.mock('@/utils/analytics', () => ({
  trackActivity: (...args) => mocks.trackActivity(...args),
}));

import App from './App';

beforeEach(() => {
  mocks.trackActivity.mockReset();
  window.history.replaceState({}, '', '/dashboard');
});

afterEach(() => {
  window.history.replaceState({}, '', '/');
});

describe('App', () => {
  it('renders the app shell and tracks page views on route changes', async () => {
    render(<App />);

    expect(screen.getByText('Routes content')).toBeInTheDocument();
    expect(mocks.trackActivity).toHaveBeenCalledWith('page_view', '/dashboard');

    act(() => {
      window.history.pushState({}, '', '/sites');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });

    expect(await screen.findByText('Routes content')).toBeInTheDocument();
    expect(mocks.trackActivity).toHaveBeenLastCalledWith('page_view', '/sites');
  });
});
