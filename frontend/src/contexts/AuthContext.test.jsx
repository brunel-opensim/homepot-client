import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, waitFor, act } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';

const mocks = vi.hoisted(() => {
  const state = {
    auth: {
      me: vi.fn(),
      login: vi.fn(),
      signup: vi.fn(),
      logout: vi.fn(),
    },
    responseInterceptor: null,
    eject: vi.fn(),
    use: vi.fn((_fulfilled, rejected) => {
      state.responseInterceptor = rejected;
      return 42;
    }),
  };
  return state;
});

vi.mock('@/services/api', () => ({
  default: {
    auth: mocks.auth,
    raw: {
      interceptors: {
        response: {
          use: mocks.use,
          eject: mocks.eject,
        },
      },
    },
  },
}));

import AuthProvider from './AuthContext';
import { useAuth } from '@/hooks/useAuth';

function renderAuth(initialPath = '/settings') {
  const authRef = { current: null };
  const locationRef = { current: null };

  function Capture() {
    authRef.current = useAuth();
    locationRef.current = useLocation();
    return <div>auth harness</div>;
  }

  const view = render(
    <MemoryRouter initialEntries={[initialPath]}>
      <AuthProvider>
        <Capture />
      </AuthProvider>
    </MemoryRouter>
  );

  return { authRef, locationRef, ...view };
}

const backendUser = {
  username: 'avery',
  email: 'avery@example.com',
  is_admin: true,
  full_name: 'Avery Example',
  role: 'Technician',
  tenant_id: 'tenant-1',
};

beforeEach(() => {
  mocks.auth.me.mockReset();
  mocks.auth.login.mockReset();
  mocks.auth.signup.mockReset();
  mocks.auth.logout.mockReset();
  mocks.use.mockClear();
  mocks.eject.mockClear();
  mocks.responseInterceptor = null;
});

describe('AuthProvider session check', () => {
  it('authenticates a user from /auth/me and ejects the interceptor on unmount', async () => {
    mocks.auth.me.mockResolvedValue({ success: true, data: backendUser });

    const { authRef, unmount } = renderAuth();

    await waitFor(() => expect(authRef.current.loading).toBe(false));

    expect(mocks.auth.me).toHaveBeenCalledTimes(1);
    expect(authRef.current.isAuthenticated).toBe(true);
    expect(authRef.current.user).toEqual({
      username: 'avery',
      email: 'avery@example.com',
      isAdmin: true,
      fullName: 'Avery Example',
      role: 'Technician',
      tenantId: 'tenant-1',
    });
    expect(mocks.use).toHaveBeenCalledTimes(1);

    unmount();
    expect(mocks.eject).toHaveBeenCalledWith(42);
  });

  it('falls back to Admin when role is missing and is_admin is true', async () => {
    mocks.auth.me.mockResolvedValue({
      success: true,
      data: { ...backendUser, role: null, is_admin: true },
    });

    const { authRef } = renderAuth();

    await waitFor(() => expect(authRef.current.loading).toBe(false));

    expect(authRef.current.user.role).toBe('Admin');
  });

  it('falls back to Technician when role is missing and is_admin is false', async () => {
    mocks.auth.me.mockResolvedValue({
      success: true,
      data: { ...backendUser, role: '', is_admin: false },
    });

    const { authRef } = renderAuth();

    await waitFor(() => expect(authRef.current.loading).toBe(false));

    expect(authRef.current.user.role).toBe('Technician');
  });

  it('clears the session when /auth/me returns an unsuccessful response', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });

    const { authRef } = renderAuth();

    await waitFor(() => expect(authRef.current.loading).toBe(false));

    expect(authRef.current.isAuthenticated).toBe(false);
    expect(authRef.current.user).toBeNull();
  });

  it('treats a network failure from /auth/me as unauthenticated', async () => {
    const warn = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.auth.me.mockRejectedValue(new Error('offline'));

    const { authRef } = renderAuth();

    await waitFor(() => expect(authRef.current.loading).toBe(false));

    expect(authRef.current.isAuthenticated).toBe(false);
    expect(authRef.current.user).toBeNull();
    warn.mockRestore();
  });
});

describe('AuthProvider login', () => {
  it('stores the normalized user and returns the response on success', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.login.mockResolvedValue({ success: true, data: backendUser, message: 'ok' });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.login({ email: backendUser.email, password: 'secret' });
    });

    expect(mocks.auth.login).toHaveBeenCalledWith({
      email: backendUser.email,
      password: 'secret',
    });
    expect(result).toEqual({
      success: true,
      data: { success: true, data: backendUser, message: 'ok' },
    });
    expect(authRef.current.isAuthenticated).toBe(true);
    expect(authRef.current.user).toMatchObject({
      username: 'avery',
      role: 'Technician',
      isAdmin: true,
    });
  });

  it('derives a role from is_admin during login when the backend omits it', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.login.mockResolvedValue({
      success: true,
      data: { ...backendUser, role: undefined, is_admin: false },
    });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    await act(async () => {
      await authRef.current.login({ email: backendUser.email, password: 'secret' });
    });

    expect(authRef.current.user.role).toBe('Technician');
  });

  it('returns the backend message when login is rejected without throwing', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.login.mockResolvedValue({ success: false, message: 'Account locked' });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.login({ email: backendUser.email, password: 'wrong' });
    });

    expect(result).toEqual({ success: false, error: 'Account locked' });
    expect(authRef.current.isAuthenticated).toBe(false);
  });

  it('uses the default login error when the backend provides no message', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.login.mockResolvedValue({ success: false });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.login({ email: backendUser.email, password: 'wrong' });
    });

    expect(result).toEqual({ success: false, error: 'Login failed' });
  });

  it('extracts string details from a failed login request', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.login.mockRejectedValue({
      response: { data: { detail: 'Invalid credentials' } },
      message: 'Request failed',
    });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.login({ email: backendUser.email, password: 'wrong' });
    });

    expect(result).toEqual({ success: false, error: 'Invalid credentials' });
  });

  it('falls back to the thrown message when the error detail is not a string', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.login.mockRejectedValue({
      response: { data: { detail: { code: 'invalid' } } },
      message: 'Network fault',
    });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.login({ email: backendUser.email, password: 'wrong' });
    });

    expect(result).toEqual({ success: false, error: 'Network fault' });
  });

  it('uses the final fallback login error for errors without a message', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.login.mockRejectedValue({});

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.login({ email: backendUser.email, password: 'wrong' });
    });

    expect(result).toEqual({
      success: false,
      error: 'Invalid credentials. Please try again.',
    });
  });
});

describe('AuthProvider signup', () => {
  it('returns the response on successful signup', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.signup.mockResolvedValue({ success: true, data: { id: 'user-1' } });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.signup({ email: 'new@example.com', password: 'secret' });
    });

    expect(result).toEqual({
      success: true,
      data: { success: true, data: { id: 'user-1' } },
    });
    expect(mocks.auth.signup).toHaveBeenCalledWith({
      email: 'new@example.com',
      password: 'secret',
    });
  });

  it('returns the backend signup message on failure', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.signup.mockResolvedValue({ success: false, message: 'Email already registered' });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.signup({ email: 'taken@example.com' });
    });

    expect(result).toEqual({ success: false, error: 'Email already registered' });
  });

  it('uses the default signup error when the backend omits a message', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.signup.mockResolvedValue({ success: false });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.signup({ email: 'new@example.com' });
    });

    expect(result).toEqual({ success: false, error: 'Signup failed' });
  });

  it('returns the backend detail when signup throws', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.signup.mockRejectedValue({
      response: { data: { detail: 'Weak password' } },
      message: 'Request failed',
    });

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.signup({ email: 'new@example.com', password: '123' });
    });

    expect(result).toEqual({ success: false, error: 'Weak password' });
  });

  it('returns the thrown message when signup fails without detail', async () => {
    mocks.auth.me.mockResolvedValue({ success: false });
    mocks.auth.signup.mockRejectedValue(new Error('Server unavailable'));

    const { authRef } = renderAuth();
    await waitFor(() => expect(authRef.current.loading).toBe(false));

    let result;
    await act(async () => {
      result = await authRef.current.signup({ email: 'new@example.com' });
    });

    expect(result).toEqual({ success: false, error: 'Server unavailable' });
  });
});

describe('AuthProvider logout and clearAuth', () => {
  it('logs out, clears state, and navigates to login', async () => {
    mocks.auth.me
      .mockResolvedValueOnce({ success: true, data: backendUser })
      .mockResolvedValue({ success: false });
    mocks.auth.logout.mockResolvedValue({ success: true });

    const { authRef, locationRef } = renderAuth('/settings');
    await waitFor(() => expect(authRef.current.isAuthenticated).toBe(true));

    await act(async () => {
      await authRef.current.logout();
    });

    expect(mocks.auth.logout).toHaveBeenCalledTimes(1);
    expect(authRef.current.user).toBeNull();
    expect(authRef.current.isAuthenticated).toBe(false);
    expect(locationRef.current.pathname).toBe('/login');
  });

  it('still clears the session and navigates when logout fails', async () => {
    mocks.auth.me
      .mockResolvedValueOnce({ success: true, data: backendUser })
      .mockResolvedValue({ success: false });
    mocks.auth.logout.mockRejectedValue(new Error('logout offline'));

    const { authRef, locationRef } = renderAuth('/settings');
    await waitFor(() => expect(authRef.current.isAuthenticated).toBe(true));

    await act(async () => {
      await authRef.current.logout();
    });

    expect(authRef.current.user).toBeNull();
    expect(authRef.current.isAuthenticated).toBe(false);
    expect(locationRef.current.pathname).toBe('/login');
  });

  it('clears auth state without navigating', async () => {
    mocks.auth.me.mockResolvedValue({ success: true, data: backendUser });
    mocks.auth.logout.mockResolvedValue({ success: true });

    const { authRef, locationRef } = renderAuth('/settings');
    await waitFor(() => expect(authRef.current.isAuthenticated).toBe(true));

    await act(async () => {
      await authRef.current.clearAuth();
    });

    expect(authRef.current.user).toBeNull();
    expect(authRef.current.isAuthenticated).toBe(false);
    expect(locationRef.current.pathname).toBe('/settings');
  });

  it('ignores logout failures during clearAuth', async () => {
    mocks.auth.me.mockResolvedValue({ success: true, data: backendUser });
    mocks.auth.logout.mockRejectedValue(new Error('offline'));

    const { authRef } = renderAuth('/settings');
    await waitFor(() => expect(authRef.current.isAuthenticated).toBe(true));

    await act(async () => {
      await authRef.current.clearAuth();
    });

    expect(authRef.current.isAuthenticated).toBe(false);
  });
});

describe('AuthProvider 401 interceptor', () => {
  it('expires the session on 401 responses from non-auth endpoints', async () => {
    mocks.auth.me
      .mockResolvedValueOnce({ success: true, data: backendUser })
      .mockResolvedValue({ success: false });

    const { authRef, locationRef } = renderAuth('/settings');
    await waitFor(() => expect(authRef.current.isAuthenticated).toBe(true));

    const error = { config: { url: '/devices/device' }, response: { status: 401 } };
    await act(async () => {
      await expect(mocks.responseInterceptor(error)).rejects.toBe(error);
    });

    expect(authRef.current.user).toBeNull();
    expect(authRef.current.isAuthenticated).toBe(false);
    expect(locationRef.current.pathname).toBe('/login');
    expect(locationRef.current.state).toEqual({
      message: 'Session expired. Please login again.',
    });
  });

  it('does not expire the session for 401 responses from auth endpoints', async () => {
    mocks.auth.me.mockResolvedValue({ success: true, data: backendUser });

    const { authRef, locationRef } = renderAuth('/settings');
    await waitFor(() => expect(authRef.current.isAuthenticated).toBe(true));

    const error = { config: { url: '/auth/login' }, response: { status: 401 } };
    await act(async () => {
      await expect(mocks.responseInterceptor(error)).rejects.toBe(error);
    });

    expect(authRef.current.isAuthenticated).toBe(true);
    expect(locationRef.current.pathname).toBe('/settings');
  });

  it('does not expire the session for non-401 response errors', async () => {
    mocks.auth.me.mockResolvedValue({ success: true, data: backendUser });

    const { authRef, locationRef } = renderAuth('/settings');
    await waitFor(() => expect(authRef.current.isAuthenticated).toBe(true));

    const error = { config: { url: '/devices/device' }, response: { status: 500 } };
    await act(async () => {
      await expect(mocks.responseInterceptor(error)).rejects.toBe(error);
    });

    expect(authRef.current.isAuthenticated).toBe(true);
    expect(locationRef.current.pathname).toBe('/settings');
  });
});
