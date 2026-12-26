import { describe, it, expect, vi, afterEach } from 'vitest';
import pushManager from './pushNotifications';

const original = {
  isSupported: pushManager.isSupported,
  swRegistration: pushManager.swRegistration,
  subscription: pushManager.subscription,
  vapidPublicKey: pushManager.vapidPublicKey,
  requestPermission: pushManager.requestPermission,
  registerServiceWorker: pushManager.registerServiceWorker,
  getVapidKey: pushManager.getVapidKey,
  sendSubscriptionToServer: pushManager.sendSubscriptionToServer,
};

afterEach(() => {
  Object.assign(pushManager, original);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('PushNotificationManager.showNotification', () => {
  it('rejects when notifications are unsupported or not permitted', async () => {
    pushManager.isSupported = false;
    await expect(pushManager.showNotification('Hello')).rejects.toThrow(
      'Notifications not supported'
    );

    pushManager.isSupported = true;
    vi.stubGlobal('Notification', { permission: 'denied' });
    await expect(pushManager.showNotification('Hello')).rejects.toThrow(
      'Notification permission not granted'
    );
  });

  it('rejects when no service worker is registered', async () => {
    pushManager.isSupported = true;
    pushManager.swRegistration = null;
    vi.stubGlobal('Notification', { permission: 'granted' });

    await expect(pushManager.showNotification('Hello')).rejects.toThrow(
      'Service Worker not registered'
    );
  });

  it('shows default and custom local notifications', async () => {
    pushManager.isSupported = true;
    vi.stubGlobal('Notification', { permission: 'granted' });
    const showNotification = vi.fn().mockResolvedValue(undefined);
    pushManager.swRegistration = { showNotification };

    await pushManager.showNotification('Hello');

    expect(showNotification).toHaveBeenLastCalledWith(
      'Hello',
      expect.objectContaining({
        body: '',
        icon: '/icon-192.png',
        badge: '/badge-72x72.png',
        data: {},
        tag: 'homepot-notification',
        requireInteraction: false,
        vibrate: [200, 100, 200],
        timestamp: expect.any(Number),
      })
    );

    await pushManager.showNotification('Custom', {
      body: 'Body',
      icon: '/custom.png',
      badge: '/badge.png',
      image: '/image.png',
      data: { url: '/device/1' },
      tag: 'custom-tag',
      requireInteraction: true,
      extra: 'kept',
    });

    expect(showNotification).toHaveBeenLastCalledWith(
      'Custom',
      expect.objectContaining({
        body: 'Body',
        icon: '/custom.png',
        badge: '/badge.png',
        image: '/image.png',
        data: { url: '/device/1' },
        tag: 'custom-tag',
        requireInteraction: true,
        extra: 'kept',
      })
    );
  });

  it('reports permission and subscription state consistently', () => {
    pushManager.isSupported = false;
    expect(pushManager.getPermissionStatus()).toBe('unsupported');

    pushManager.isSupported = true;
    vi.stubGlobal('Notification', { permission: 'granted' });
    expect(pushManager.getPermissionStatus()).toBe('granted');

    pushManager.subscription = null;
    expect(pushManager.isSubscribed()).toBe(false);
    expect(pushManager.getSubscriptionInfo()).toBeNull();

    pushManager.subscription = {
      endpoint: 'https://push.example/abc',
      expirationTime: null,
      toJSON: () => ({ keys: { p256dh: 'key', auth: 'auth' } }),
    };
    expect(pushManager.isSubscribed()).toBe(true);
    expect(pushManager.getSubscriptionInfo()).toEqual({
      endpoint: 'https://push.example/abc',
      expirationTime: null,
      keys: { p256dh: 'key', auth: 'auth' },
    });
  });
});

describe('PushNotificationManager.subscribe', () => {
  it('rejects when notification permission is denied', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.stubGlobal('Notification', { permission: 'default' });
    pushManager.requestPermission = vi.fn().mockResolvedValue(false);

    await expect(pushManager.subscribe()).rejects.toThrow('Notification permission denied');
    expect(errorSpy).toHaveBeenCalledWith('Push subscription failed:', expect.any(Error));
    errorSpy.mockRestore();
  });

  it('uses a permission prompt plus registration and VAPID helpers when missing', async () => {
    vi.stubGlobal('Notification', { permission: 'default' });
    pushManager.vapidPublicKey = null;
    pushManager.swRegistration = null;
    const subscription = {
      endpoint: 'https://push.example/abc',
      toJSON: () => ({ endpoint: 'https://push.example/abc', keys: {} }),
    };
    pushManager.requestPermission = vi.fn().mockResolvedValue(true);
    pushManager.getVapidKey = vi.fn().mockImplementation(async () => {
      pushManager.vapidPublicKey = 'AQID';
      return 'AQID';
    });
    pushManager.registerServiceWorker = vi.fn().mockImplementation(async () => {
      pushManager.swRegistration = {
        pushManager: { subscribe: vi.fn().mockResolvedValue(subscription) },
      };
    });
    pushManager.sendSubscriptionToServer = vi.fn().mockResolvedValue({ ok: true });

    await expect(pushManager.subscribe()).resolves.toBe(subscription);
    expect(pushManager.requestPermission).toHaveBeenCalledTimes(1);
    expect(pushManager.getVapidKey).toHaveBeenCalledTimes(1);
    expect(pushManager.registerServiceWorker).toHaveBeenCalledTimes(1);
    expect(pushManager.swRegistration.pushManager.subscribe).toHaveBeenCalledWith({
      userVisibleOnly: true,
      applicationServerKey: expect.any(Uint8Array),
    });
    expect(pushManager.sendSubscriptionToServer).toHaveBeenCalledWith(subscription);
  });

  it('subscribes directly when permission, worker, and key are already present', async () => {
    vi.stubGlobal('Notification', { permission: 'granted' });
    const subscription = {
      endpoint: 'https://push.example/direct',
      toJSON: () => ({ endpoint: 'https://push.example/direct', keys: {} }),
    };
    pushManager.vapidPublicKey = 'AQID';
    pushManager.swRegistration = {
      pushManager: { subscribe: vi.fn().mockResolvedValue(subscription) },
    };
    pushManager.sendSubscriptionToServer = vi.fn().mockResolvedValue({ ok: true });

    await expect(pushManager.subscribe()).resolves.toBe(subscription);
    expect(pushManager.swRegistration.pushManager.subscribe).toHaveBeenCalledTimes(1);
  });
});
