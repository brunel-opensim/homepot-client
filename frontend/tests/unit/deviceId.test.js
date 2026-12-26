import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import '../../public/deviceId.js';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

let store;

function makeFakeIndexedDB(overrides = {}) {
  let created = false;
  const db = {
    objectStoreNames: {
      contains: (name) => created && name === 'settings',
    },
    createObjectStore: vi.fn(() => {
      created = true;
    }),
    transaction: vi.fn(() => ({
      objectStore: () => ({
        get: (key) => {
          const request = {};
          queueMicrotask(() => {
            request.result = store.get(key);
            request.onsuccess?.();
          });
          return request;
        },
        put: (value, key) => {
          store.set(key, value);
        },
      }),
    })),
  };

  return {
    open: vi.fn(() => {
      const request = {};
      queueMicrotask(() => {
        request.onupgradeneeded?.({
          target: { result: db },
        });
        if (overrides.openError) {
          request.error = overrides.openError;
          request.onerror?.();
          return;
        }
        request.onsuccess?.({ target: { result: db } });
      });
      return request;
    }),
  };
}

beforeEach(() => {
  store = new Map();
  vi.stubGlobal('indexedDB', makeFakeIndexedDB());
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('public/deviceId.js', () => {
  it('returns an existing stored device id', async () => {
    store.set('device_id', 'stored-device-id');
    const getOrCreateDeviceId = self.__HOMEPOT_DEVICE_ID__;
    const randomUuid = vi.fn(() => 'should-not-be-used');
    vi.stubGlobal('crypto', { randomUUID: randomUuid });

    await expect(getOrCreateDeviceId()).resolves.toBe('stored-device-id');
    expect(randomUuid).not.toHaveBeenCalled();
  });

  it('creates and persists a UUID using crypto.randomUUID when available', async () => {
    const randomUuid = vi.fn(() => 'uuid-from-crypto');
    vi.stubGlobal('crypto', { randomUUID: randomUuid });

    await expect(self.__HOMEPOT_DEVICE_ID__()).resolves.toBe('uuid-from-crypto');
    expect(store.get('device_id')).toBe('uuid-from-crypto');

    await expect(self.__HOMEPOT_DEVICE_ID__()).resolves.toBe('uuid-from-crypto');
    expect(randomUuid).toHaveBeenCalledTimes(1);
  });

  it('builds an RFC 4122 UUID from getRandomValues when randomUUID is unavailable', async () => {
    vi.stubGlobal('crypto', {
      getRandomValues: (bytes) => {
        for (let index = 0; index < bytes.length; index += 1) bytes[index] = index;
        return bytes;
      },
    });

    await expect(self.__HOMEPOT_DEVICE_ID__()).resolves.toBe(
      '00010203-0405-4607-8809-0a0b0c0d0e0f'
    );
  });

  it('falls back to Math.random when crypto is unavailable', async () => {
    vi.stubGlobal('crypto', undefined);

    const deviceId = await self.__HOMEPOT_DEVICE_ID__();

    expect(deviceId).toMatch(UUID_RE);
    expect(store.get('device_id')).toBe(deviceId);
  });

  it('rejects when IndexedDB open fails', async () => {
    const error = new Error('open failed');
    vi.stubGlobal('indexedDB', makeFakeIndexedDB({ openError: error }));

    await expect(self.__HOMEPOT_DEVICE_ID__()).rejects.toBe(error);
  });
});
