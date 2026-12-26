import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  login: vi.fn(),
  auth: { isAuthenticated: false, loading: false, authLoading: false },
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({
    login: mocks.login,
    isAuthenticated: mocks.auth.isAuthenticated,
    loading: mocks.auth.loading,
    authLoading: mocks.auth.authLoading,
  }),
}));

import Login from './Login';

function LocationProbe() {
  const location = useLocation();
  return <div>Route: {location.pathname}</div>;
}

function renderLogin(entry = '/login') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="*" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>
  );
}

function inputs(container) {
  return {
    email: container.querySelector('input[name="email"]'),
    password: container.querySelector('input[name="password"]'),
    form: container.querySelector('form'),
  };
}

beforeEach(() => {
  mocks.login.mockReset();
  mocks.auth = { isAuthenticated: false, loading: false, authLoading: false };
});

describe('Login', () => {
  it('validates required credentials before calling login', async () => {
    const { container } = renderLogin();
    const { form } = inputs(container);

    fireEvent.submit(form);

    expect(await screen.findByText('Please provide both email and password.')).toBeInTheDocument();
    expect(mocks.login).not.toHaveBeenCalled();
  });

  it('logs in successfully and redirects after the success delay', async () => {
    mocks.login.mockResolvedValue({ success: true });
    const { container } = renderLogin();
    const { email, password, form } = inputs(container);

    fireEvent.change(email, { target: { value: 'tech@example.com' } });
    fireEvent.change(password, { target: { value: 'secret' } });
    fireEvent.submit(form);

    expect(await screen.findByText('Login successful! Redirecting...')).toBeInTheDocument();
    expect(mocks.login).toHaveBeenCalledWith({
      email: 'tech@example.com',
      password: 'secret',
    });
    await waitFor(() => expect(screen.getByText('Route: /dashboard')).toBeInTheDocument(), {
      timeout: 1500,
    });
  });

  it('shows string, fallback, and thrown login errors', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const { container, unmount } = renderLogin();
    let fields = inputs(container);
    mocks.login.mockResolvedValueOnce({ success: false, error: 'Wrong password' });
    fireEvent.change(fields.email, { target: { value: 'a@example.com' } });
    fireEvent.change(fields.password, { target: { value: 'bad' } });
    fireEvent.submit(fields.form);
    expect(await screen.findByText('Wrong password')).toBeInTheDocument();
    unmount();

    const second = renderLogin();
    fields = inputs(second.container);
    mocks.login.mockResolvedValueOnce({ success: false, error: 42 });
    fireEvent.change(fields.email, { target: { value: 'a@example.com' } });
    fireEvent.change(fields.password, { target: { value: 'bad' } });
    fireEvent.submit(fields.form);
    expect(await screen.findByText('Failed to login. Please try again.')).toBeInTheDocument();
    second.unmount();

    const third = renderLogin();
    fields = inputs(third.container);
    mocks.login.mockRejectedValueOnce(new Error('Backend offline'));
    fireEvent.change(fields.email, { target: { value: 'a@example.com' } });
    fireEvent.change(fields.password, { target: { value: 'bad' } });
    fireEvent.submit(fields.form);
    expect(await screen.findByText('Backend offline')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Login error:', expect.any(Error));
    third.unmount();

    const fourth = renderLogin();
    fields = inputs(fourth.container);
    mocks.login.mockRejectedValueOnce({});
    fireEvent.change(fields.email, { target: { value: 'a@example.com' } });
    fireEvent.change(fields.password, { target: { value: 'bad' } });
    fireEvent.submit(fields.form);
    expect(await screen.findByText('An unexpected error occurred.')).toBeInTheDocument();
    errorSpy.mockRestore();
  });

  it('redirects an already-authenticated user to the intended path', async () => {
    mocks.auth.isAuthenticated = true;
    renderLogin({
      pathname: '/login',
      state: { from: { pathname: '/sites' } },
    });

    expect(await screen.findByText('Route: /sites')).toBeInTheDocument();
  });

  it('does not redirect while auth is still loading', () => {
    mocks.auth.isAuthenticated = true;
    mocks.auth.loading = true;
    renderLogin();

    expect(screen.getByText('HOMEPOT')).toBeInTheDocument();
    expect(screen.queryByText('Route: /dashboard')).not.toBeInTheDocument();
  });

  it('shows a session message from navigation state', () => {
    renderLogin({ pathname: '/login', state: { message: 'Session expired.' } });

    expect(screen.getByText('Session expired.')).toBeInTheDocument();
  });
});
