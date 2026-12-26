import { describe, it, expect, vi, beforeEach } from 'vitest';

const mocks = vi.hoisted(() => {
  const handlers = {};
  const client = {
    interceptors: {
      response: {
        use: vi.fn((onFulfilled, onRejected) => {
          handlers.fulfilled = onFulfilled;
          handlers.rejected = onRejected;
        }),
      },
    },
    get: vi.fn(),
    post: vi.fn(),
  };
  return { client, handlers };
});

vi.mock('axios', () => ({
  default: { create: vi.fn(() => mocks.client) },
}));

import api, { apiHelpers } from './api';
import { AI_QUERY_TIMEOUT_MS } from '@/utils/aiTimeouts';

beforeEach(() => {
  vi.clearAllMocks();
});

describe('api response interceptor', () => {
  it('passes through successful responses', () => {
    const response = { status: 200, data: { ok: true } };
    expect(mocks.handlers.fulfilled(response)).toBe(response);
  });

  it('logs each server error status and keeps rejecting', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const cases = [
      [{ response: { status: 401, data: {} } }, null],
      [{ response: { status: 403, data: { detail: 'Denied' } } }, ['Forbidden:', 'Denied']],
      [{ response: { status: 403, data: {} } }, ['Forbidden:', 'Access denied']],
      [{ response: { status: 404, data: { detail: 'Missing' } } }, ['Not Found:', 'Missing']],
      [{ response: { status: 404, data: {} } }, ['Not Found:', 'Resource not found']],
      [{ response: { status: 500, data: { detail: 'Boom' } } }, ['Server Error:', 'Boom']],
      [{ response: { status: 500, data: {} } }, ['Server Error:', 'Internal server error']],
      [{ response: { status: 418, data: { detail: 'Teapot' } } }, ['API Error:', 'Teapot']],
      [{ response: { status: 418, data: {} }, message: 'Tea' }, ['API Error:', 'Tea']],
    ];

    for (const [input, expected] of cases) {
      errorSpy.mockClear();
      await expect(mocks.handlers.rejected(input)).rejects.toBe(input);
      if (expected) {
        expect(errorSpy).toHaveBeenCalledWith(...expected);
      } else {
        expect(errorSpy).not.toHaveBeenCalled();
      }
    }
    errorSpy.mockRestore();
  });

  it('logs network and request setup failures', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const networkError = { request: {} };
    const setupError = { message: 'Invalid config' };

    await expect(mocks.handlers.rejected(networkError)).rejects.toBe(networkError);
    expect(errorSpy).toHaveBeenCalledWith('Network Error: No response from server');

    errorSpy.mockClear();
    await expect(mocks.handlers.rejected(setupError)).rejects.toBe(setupError);
    expect(errorSpy).toHaveBeenCalledWith('Request Error:', 'Invalid config');
    errorSpy.mockRestore();
  });
});

describe('api.ai.query', () => {
  it('sends all optional fields when provided', async () => {
    mocks.client.post.mockResolvedValue({ data: { response: 'answer' } });
    const controller = new AbortController();
    const history = [{ role: 'user', content: 'previous' }];

    const result = await api.ai.query(
      'Why is the POS offline?',
      'dev-1',
      'Admin',
      'diagnostic',
      controller.signal,
      'query-1',
      history,
      'session-1',
      'run-1',
      true
    );

    expect(result).toEqual({ response: 'answer' });
    expect(mocks.client.post).toHaveBeenCalledWith(
      '/ai/query',
      {
        query: 'Why is the POS offline?',
        device_id: 'dev-1',
        role: 'Admin',
        mode: 'diagnostic',
        query_id: 'query-1',
        history,
        session_id: 'session-1',
        run_id: 'run-1',
        agentic: true,
      },
      { timeout: AI_QUERY_TIMEOUT_MS, signal: controller.signal }
    );
  });

  it('omits unset optional fields and empty history', async () => {
    mocks.client.post.mockResolvedValue({ data: { response: 'plain' } });

    await api.ai.query('Status', null, null, null, undefined, null, []);

    expect(mocks.client.post).toHaveBeenCalledWith(
      '/ai/query',
      { query: 'Status' },
      { timeout: AI_QUERY_TIMEOUT_MS, signal: undefined }
    );
  });
});

describe('apiHelpers', () => {
  it('formats API details, plain messages, and unknown errors', () => {
    expect(apiHelpers.formatError({ response: { data: { detail: 'Nope' } } })).toBe('Nope');
    expect(apiHelpers.formatError({ message: 'Boom' })).toBe('Boom');
    expect(apiHelpers.formatError({})).toBe('An unknown error occurred');
  });

  it('decodes base64 URL-safe VAPID keys to a Uint8Array', () => {
    expect(Array.from(apiHelpers.urlBase64ToUint8Array('AQID'))).toEqual([1, 2, 3]);
  });
});
