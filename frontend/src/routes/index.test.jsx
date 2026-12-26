import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  auth: { loading: false, isAuthenticated: true },
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => mocks.auth,
}));

vi.mock('../pages/Login', () => ({ default: () => <div>Login page</div> }));
vi.mock('../pages/Dashboard', () => ({ default: () => <div>Dashboard page</div> }));
vi.mock('../pages/NotFound', () => ({ default: () => <div>Not found page</div> }));
vi.mock('../layouts/Sidebar', () => ({ default: () => <div>Sidebar nav</div> }));

import RoutesIndex from './index';

function renderAt(path) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <RoutesIndex />
    </MemoryRouter>
  );
}

beforeEach(() => {
  mocks.auth = { loading: false, isAuthenticated: true };
});

describe('RoutesIndex', () => {
  it('renders the login page inside the auth layout', async () => {
    renderAt('/login');

    expect(await screen.findByText('Login page')).toBeInTheDocument();
    expect(screen.queryByText('Sidebar nav')).not.toBeInTheDocument();
  });

  it('renders protected pages inside the dashboard layout', async () => {
    renderAt('/dashboard');

    expect(await screen.findByText('Dashboard page')).toBeInTheDocument();
    expect(screen.getByText('Sidebar nav')).toBeInTheDocument();
  });

  it('redirects the protected root to the dashboard', async () => {
    renderAt('/');

    expect(await screen.findByText('Dashboard page')).toBeInTheDocument();
  });

  it('renders the not found page for unknown routes', async () => {
    renderAt('/does-not-exist');

    expect(await screen.findByText('Not found page')).toBeInTheDocument();
  });
});
