import { describe, it, expect, vi, afterEach } from 'vitest';
import api from './api';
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
  delete self.__HOMEPOT_DEVICE_ID__;
  delete navigator.serviceWorker;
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

describe('PushNotificationManager lifecycle helpers', () => {
  it('initializes by registering, loading the key, and checking the subscription', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    pushManager.isSupported = false;
    await expect(pushManager.initialize()).resolves.toBe(false);
    expect(warnSpy).toHaveBeenCalledWith('Push notifications are not supported in this browser');

    pushManager.isSupported = true;
    const register = vi.spyOn(pushManager, 'registerServiceWorker').mockResolvedValue({});
    const vapid = vi.spyOn(pushManager, 'getVapidKey').mockResolvedValue('AQID');
    const check = vi.spyOn(pushManager, 'checkSubscription').mockResolvedValue(null);
    await expect(pushManager.initialize()).resolves.toBe(true);
    expect(register).toHaveBeenCalledTimes(1);
    expect(vapid).toHaveBeenCalledTimes(1);
    expect(check).toHaveBeenCalledTimes(1);

    register.mockRejectedValueOnce(new Error('sw failed'));
    await expect(pushManager.initialize()).resolves.toBe(false);
    expect(errorSpy).toHaveBeenCalledWith(
      'Failed to initialize push notifications:',
      expect.any(Error)
    );
  });

  it('registers the service worker and waits until it is ready', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const registration = { pushManager: {} };
    Object.defineProperty(navigator, 'serviceWorker', {
      value: {
        register: vi.fn().mockResolvedValue(registration),
        ready: Promise.resolve(registration),
      },
      configurable: true,
    });

    await expect(pushManager.registerServiceWorker()).resolves.toBe(registration);
    expect(navigator.serviceWorker.register).toHaveBeenCalledWith('/sw.js', { scope: '/' });
    expect(pushManager.swRegistration).toBe(registration);

    navigator.serviceWorker.register.mockRejectedValueOnce(new Error('register failed'));
    await expect(pushManager.registerServiceWorker()).rejects.toThrow('register failed');
    expect(errorSpy).toHaveBeenCalledWith('Service Worker registration failed:', expect.any(Error));
  });

  it('loads the VAPID public key and logs failures', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const keySpy = vi.spyOn(api.push, 'getVapidKey').mockResolvedValue({ publicKey: 'KEY-1' });

    await expect(pushManager.getVapidKey()).resolves.toBe('KEY-1');
    expect(pushManager.vapidPublicKey).toBe('KEY-1');
    expect(keySpy).toHaveBeenCalledTimes(1);

    keySpy.mockRejectedValueOnce(new Error('key failed'));
    await expect(pushManager.getVapidKey()).rejects.toThrow('key failed');
    expect(errorSpy).toHaveBeenCalledWith('Failed to get VAPID key:', expect.any(Error));
  });

  it('checks existing subscriptions and tolerates errors', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    pushManager.swRegistration = null;
    await expect(pushManager.checkSubscription()).resolves.toBeNull();
    expect(errorSpy).toHaveBeenCalledWith('Failed to check subscription:', expect.any(Error));

    const existing = { endpoint: 'https://push.example/existing' };
    pushManager.swRegistration = {
      pushManager: { getSubscription: vi.fn().mockResolvedValue(existing) },
    };
    await expect(pushManager.checkSubscription()).resolves.toBe(existing);
    expect(pushManager.subscription).toBe(existing);

    pushManager.swRegistration.pushManager.getSubscription.mockResolvedValueOnce(null);
    await expect(pushManager.checkSubscription()).resolves.toBeNull();

    pushManager.swRegistration.pushManager.getSubscription.mockRejectedValueOnce(
      new Error('lookup failed')
    );
    await expect(pushManager.checkSubscription()).resolves.toBeNull();
  });

  it('requests notification permission only when supported', async () => {
    pushManager.isSupported = false;
    await expect(pushManager.requestPermission()).rejects.toThrow(
      'Push notifications not supported'
    );

    pushManager.isSupported = true;
    const requestPermission = vi
      .fn()
      .mockResolvedValueOnce('granted')
      .mockResolvedValueOnce('denied');
    vi.stubGlobal('Notification', { permission: 'default', requestPermission });

    await expect(pushManager.requestPermission()).resolves.toBe(true);
    await expect(pushManager.requestPermission()).resolves.toBe(false);
    expect(requestPermission).toHaveBeenCalledTimes(2);
  });

  it('unsubscribes, keeps failed subscriptions, and handles errors', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    pushManager.subscription = null;
    await expect(pushManager.unsubscribe()).resolves.toBe(true);

    const unsubscribe = vi.fn().mockResolvedValue(true);
    pushManager.subscription = { unsubscribe };
    await expect(pushManager.unsubscribe()).resolves.toBe(true);
    expect(pushManager.subscription).toBeNull();

    const keep = vi.fn().mockResolvedValue(false);
    pushManager.subscription = { unsubscribe: keep };
    await expect(pushManager.unsubscribe()).resolves.toBe(false);
    expect(pushManager.subscription).not.toBeNull();

    const fail = vi.fn().mockRejectedValue(new Error('unsubscribe failed'));
    pushManager.subscription = { unsubscribe: fail };
    await expect(pushManager.unsubscribe()).rejects.toThrow('unsubscribe failed');
    expect(errorSpy).toHaveBeenCalledWith('Failed to unsubscribe:', expect.any(Error));
  });

  it('reads the shared device id and stores subscriptions on the server', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    await expect(pushManager.getDeviceId()).rejects.toThrow(
      'Shared device_id helper (/deviceId.js) not loaded'
    );

    const helper = vi.fn().mockResolvedValue('device-123');
    self.__HOMEPOT_DEVICE_ID__ = helper;
    await expect(pushManager.getDeviceId()).resolves.toBe('device-123');

    localStorage.setItem('user_id', 'user-1');
    const subscribeSpy = vi.spyOn(api.push, 'subscribe').mockResolvedValue({ ok: true });
    const subscription = {
      endpoint: 'https://push.example/abc',
      toJSON: () => ({
        endpoint: 'https://push.example/abc',
        keys: { p256dh: 'p256dh', auth: 'auth' },
      }),
    };

    await expect(pushManager.sendSubscriptionToServer(subscription)).resolves.toEqual({ ok: true });
    expect(subscribeSpy).toHaveBeenCalledWith({
      platform: 'web_push',
      device_token: JSON.stringify(subscription.toJSON()),
      device_id: 'device-123',
      device_info: {
        userAgent: navigator.userAgent,
        platform: navigator.platform,
        language: navigator.language,
      },
      user_id: 'user-1',
    });
    expect(JSON.parse(localStorage.getItem('push_subscription'))).toEqual(subscription.toJSON());

    subscribeSpy.mockRejectedValueOnce(new Error('server down'));
    await expect(pushManager.sendSubscriptionToServer(subscription)).rejects.toThrow('server down');
    expect(errorSpy).toHaveBeenCalledWith(
      'Failed to send subscription to server:',
      expect.any(Error)
    );
  });

  it('sends test notifications only while subscribed', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    pushManager.subscription = null;
    await expect(pushManager.sendTestNotification()).rejects.toThrow(
      'Not subscribed to push notifications'
    );

    pushManager.subscription = {
      toJSON: () => ({ endpoint: 'https://push.example/test' }),
    };
    const sendSpy = vi.spyOn(api.push, 'sendTest').mockResolvedValue({ ok: true });
    await expect(pushManager.sendTestNotification()).resolves.toEqual({ ok: true });
    expect(sendSpy).toHaveBeenCalledWith(
      'web_push',
      JSON.stringify({ endpoint: 'https://push.example/test' })
    );

    sendSpy.mockRejectedValueOnce(new Error('test failed'));
    await expect(pushManager.sendTestNotification()).rejects.toThrow('test failed');
    expect(errorSpy).toHaveBeenCalledWith('Failed to send test notification:', expect.any(Error));
  });
});
