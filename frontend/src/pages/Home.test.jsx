import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  auth: { loading: false, isAuthenticated: false },
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => mocks.auth,
}));

import Home from './Home';

function renderHome() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/dashboard" element={<div>Dashboard route</div>} />
        <Route path="/login" element={<div>Login route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  mocks.auth = { loading: false, isAuthenticated: false };
});

describe('Home', () => {
  it('shows the loading view while authentication is pending', () => {
    mocks.auth = { loading: true, isAuthenticated: true };
    renderHome();

    expect(screen.getByText('Loading...')).toBeInTheDocument();
    expect(screen.queryByText('Dashboard route')).not.toBeInTheDocument();
  });

  it('redirects authenticated users to the dashboard', async () => {
    mocks.auth = { loading: false, isAuthenticated: true };
    renderHome();

    expect(await screen.findByText('Dashboard route')).toBeInTheDocument();
  });

  it('redirects unauthenticated users to login', async () => {
    renderHome();

    expect(await screen.findByText('Login route')).toBeInTheDocument();
  });
});
