import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  auth: { loading: false, isAuthenticated: false },
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => mocks.auth,
}));

import ProtectedRoute from './ProtectedRoute';

function LoginProbe() {
  const location = useLocation();
  return <div>Login route from {location.state?.from?.pathname}</div>;
}

function renderProtected(initialPath = '/secret') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route
          path="/secret"
          element={
            <ProtectedRoute>
              <div>Secret content</div>
            </ProtectedRoute>
          }
        />
        <Route path="/login" element={<LoginProbe />} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  mocks.auth = { loading: false, isAuthenticated: false };
});

describe('ProtectedRoute', () => {
  it('shows a loading state while authentication is being checked', () => {
    mocks.auth = { loading: true, isAuthenticated: false };
    renderProtected();

    expect(screen.getByText('Loading...')).toBeInTheDocument();
    expect(screen.queryByText('Secret content')).not.toBeInTheDocument();
  });

  it('redirects unauthenticated users to login with the origin route', () => {
    renderProtected('/secret');

    expect(screen.getByText('Login route from /secret')).toBeInTheDocument();
    expect(screen.queryByText('Secret content')).not.toBeInTheDocument();
  });

  it('renders children when authenticated', () => {
    mocks.auth = { loading: false, isAuthenticated: true };
    renderProtected();

    expect(screen.getByText('Secret content')).toBeInTheDocument();
    expect(screen.queryByText(/Login route/)).not.toBeInTheDocument();
  });
});
