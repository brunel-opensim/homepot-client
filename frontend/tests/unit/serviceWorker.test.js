import { describe, it, expect, vi, beforeAll, afterAll, beforeEach, afterEach } from 'vitest';

const handlers = {};
const getDeviceId = vi.fn();
let pushHandler;
let logSpy;
let errorSpy;

beforeAll(async () => {
  vi.stubGlobal('importScripts', vi.fn());
  self.__HOMEPOT_DEVICE_ID__ = getDeviceId;
  vi.spyOn(self, 'addEventListener').mockImplementation((type, handler) => {
    handlers[type] = handler;
  });
  logSpy = vi.spyOn(console, 'log').mockImplementation(() => {});
  errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
  await import('../../public/sw.js');
  pushHandler = handlers.push;
});

afterAll(() => {
  delete self.__HOMEPOT_DEVICE_ID__;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

beforeEach(() => {
  getDeviceId.mockReset();
  getDeviceId.mockResolvedValue('device-123');
  self.registration = { showNotification: vi.fn().mockResolvedValue(undefined) };
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
  logSpy.mockClear();
  errorSpy.mockClear();
});

afterEach(() => {
  delete self.registration;
});

async function runPush(event) {
  const waitUntil = vi.fn();
  pushHandler({ ...event, waitUntil });
  await Promise.all(waitUntil.mock.calls.map(([promise]) => promise));
  return waitUntil;
}

describe('public/sw.js push handler', () => {
  it('shows the default notification when the push has no data', async () => {
    const waitUntil = await runPush({ data: null });

    expect(waitUntil).toHaveBeenCalledTimes(1);
    expect(self.registration.showNotification).toHaveBeenCalledWith(
      'HOMEPOT Notification',
      expect.objectContaining({
        body: 'You have a new notification',
        icon: '/icon-192.png',
        badge: '/badge-72x72.png',
        data: {},
        vibrate: [200, 100, 200],
        timestamp: expect.any(Number),
      })
    );
  });

  it('uses payload fields and acknowledges messages with a message_id', async () => {
    const payload = {
      title: 'Device Alert',
      body: 'Device offline',
      icon: '/custom-icon.png',
      badge: '/custom-badge.png',
      image: '/image.png',
      data: { url: '/device/1' },
      tag: 'custom-tag',
      requireInteraction: true,
      actions: [{ action: 'view', title: 'View' }],
      message_id: 'msg-1',
    };
    const waitUntil = await runPush({
      data: { json: () => payload, text: () => JSON.stringify(payload) },
    });

    expect(waitUntil).toHaveBeenCalledTimes(2);
    expect(self.registration.showNotification).toHaveBeenCalledWith(
      'Device Alert',
      expect.objectContaining({
        body: 'Device offline',
        icon: '/custom-icon.png',
        badge: '/custom-badge.png',
        image: '/image.png',
        data: { url: '/device/1' },
        tag: 'custom-tag',
        requireInteraction: true,
        actions: [{ action: 'view', title: 'View' }],
      })
    );
    expect(fetch).toHaveBeenCalledWith(
      '/api/v1/push/ack',
      expect.objectContaining({
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      })
    );
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toMatchObject({
      message_id: 'msg-1',
      device_id: 'device-123',
      status: 'delivered',
      platform: 'web_push',
      received_at: expect.any(String),
    });
    expect(logSpy).toHaveBeenCalledWith('[SW] Acknowledged push:', 'msg-1');
  });

  it('falls back to payload.message and default envelope fields', async () => {
    const payload = { message: 'Only a message' };
    await runPush({
      data: { json: () => payload, text: () => JSON.stringify(payload) },
    });

    expect(self.registration.showNotification).toHaveBeenCalledWith(
      'HOMEPOT Notification',
      expect.objectContaining({
        body: 'Only a message',
        icon: '/icon-192.png',
        badge: '/badge-72x72.png',
        data: payload,
        tag: 'homepot-notification',
        requireInteraction: false,
        actions: [],
      })
    );
  });

  it('falls back to raw text when the push payload is not valid JSON', async () => {
    await runPush({
      data: {
        json: () => {
          throw new Error('bad json');
        },
        text: () => 'raw notification body',
      },
    });

    expect(errorSpy).toHaveBeenCalledWith('[SW] Error parsing push data:', expect.any(Error));
    expect(self.registration.showNotification).toHaveBeenCalledWith(
      'HOMEPOT Notification',
      expect.objectContaining({ body: 'raw notification body' })
    );
  });

  it('logs acknowledgement failures without blocking the notification', async () => {
    getDeviceId.mockRejectedValue(new Error('no device id'));
    const payload = { message_id: 'msg-fail', body: 'Offline' };

    await runPush({
      data: { json: () => payload, text: () => JSON.stringify(payload) },
    });

    expect(errorSpy).toHaveBeenCalledWith('[SW] Failed to acknowledge push:', expect.any(Error));
    expect(self.registration.showNotification).toHaveBeenCalledWith(
      'HOMEPOT Notification',
      expect.objectContaining({ body: 'Offline' })
    );
  });
});
