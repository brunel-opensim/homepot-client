import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const mocks = vi.hoisted(() => ({
  push: {
    isSupported: true,
    initialize: vi.fn(),
    getPermissionStatus: vi.fn(),
    isSubscribed: vi.fn(),
    getSubscriptionInfo: vi.fn(),
    subscribe: vi.fn(),
    unsubscribe: vi.fn(),
    sendTestNotification: vi.fn(),
    showNotification: vi.fn(),
  },
  listPlatforms: vi.fn(),
}));

vi.mock('@/services/pushNotifications', () => ({ default: mocks.push }));
vi.mock('@/services/api', () => ({
  default: { push: { listPlatforms: (...args) => mocks.listPlatforms(...args) } },
}));

import NotificationSettings from './NotificationSettings';

const ENDPOINT = 'https://push.example/very-long-endpoint-12345678901234567890';

beforeEach(() => {
  mocks.push.isSupported = true;
  mocks.push.initialize.mockReset().mockResolvedValue(undefined);
  mocks.push.getPermissionStatus.mockReset().mockReturnValue('default');
  mocks.push.isSubscribed.mockReset().mockReturnValue(false);
  mocks.push.getSubscriptionInfo.mockReset().mockReturnValue(null);
  mocks.push.subscribe.mockReset().mockResolvedValue(undefined);
  mocks.push.unsubscribe.mockReset().mockResolvedValue(undefined);
  mocks.push.sendTestNotification.mockReset().mockResolvedValue(undefined);
  mocks.push.showNotification.mockReset().mockResolvedValue(undefined);
  mocks.listPlatforms.mockReset().mockResolvedValue({ platforms: [] });
});

describe('NotificationSettings', () => {
  it('shows the unsupported card when push is unavailable', async () => {
    mocks.push.isSupported = false;
    render(<NotificationSettings />);

    expect(
      await screen.findByText(/Push notifications are not supported in your browser/i)
    ).toBeInTheDocument();
    expect(mocks.push.initialize).not.toHaveBeenCalled();
  });

  it('initializes supported settings and shows default state', async () => {
    render(<NotificationSettings />);

    expect(await screen.findByRole('button', { name: 'Enable Push Notifications' })).toBeEnabled();
    expect(mocks.push.initialize).toHaveBeenCalledTimes(1);
    expect(mocks.listPlatforms).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Not Set')).toBeInTheDocument();
    expect(screen.getByText('Not Subscribed')).toBeInTheDocument();
  });

  it('disables enabling and explains blocked permission', async () => {
    mocks.push.getPermissionStatus.mockReturnValue('denied');
    render(<NotificationSettings />);

    const button = await screen.findByRole('button', { name: 'Enable Push Notifications' });
    expect(button).toBeDisabled();
    expect(screen.getByText('Denied')).toBeInTheDocument();
    expect(screen.getByText(/Permission Denied:/)).toBeInTheDocument();
  });

  it('shows subscription details, expiration, permission badge, and platforms', async () => {
    mocks.push.isSubscribed.mockReturnValue(true);
    mocks.push.getPermissionStatus.mockReturnValue('granted');
    mocks.push.getSubscriptionInfo.mockReturnValue({
      endpoint: ENDPOINT,
      expirationTime: '2027-01-01T00:00:00Z',
    });
    mocks.listPlatforms.mockResolvedValue({
      platforms: [
        { platform: 'fcm_android', available: true },
        { platform: 'wns', available: false },
      ],
    });
    render(<NotificationSettings />);

    expect(await screen.findByText('Subscribed')).toBeInTheDocument();
    expect(screen.getByText('Granted')).toBeInTheDocument();
    expect(screen.getByText(`${ENDPOINT.substring(0, 40)}...`)).toBeInTheDocument();
    expect(
      screen.getByText(new Date('2027-01-01T00:00:00Z').toLocaleDateString())
    ).toBeInTheDocument();
    expect(screen.getByText('fcm android')).toBeInTheDocument();
    expect(screen.getByText('Available')).toBeInTheDocument();
    expect(screen.getByText('Unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Send Test Notification/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Disable Push Notifications/ })).toBeInTheDocument();
  });

  it('subscribes and shows success feedback', async () => {
    const user = userEvent.setup();
    mocks.push.getPermissionStatus.mockReturnValue('granted');
    mocks.push.getSubscriptionInfo.mockReturnValue({ endpoint: ENDPOINT, expirationTime: null });
    render(<NotificationSettings />);
    await screen.findByRole('button', { name: 'Enable Push Notifications' });

    await user.click(screen.getByRole('button', { name: 'Enable Push Notifications' }));

    expect(
      await screen.findByText('Successfully subscribed to push notifications!')
    ).toBeInTheDocument();
    expect(mocks.push.subscribe).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Subscribed')).toBeInTheDocument();
    expect(screen.getByText('Never')).toBeInTheDocument();
  });

  it('shows subscribe failures', async () => {
    const user = userEvent.setup();
    mocks.push.subscribe.mockRejectedValue(new Error('permission blocked'));
    render(<NotificationSettings />);
    await screen.findByRole('button', { name: 'Enable Push Notifications' });

    await user.click(screen.getByRole('button', { name: 'Enable Push Notifications' }));

    expect(await screen.findByText('Failed to subscribe: permission blocked')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Enable Push Notifications' })).toBeEnabled();
  });

  it('unsubscribes and handles unsubscribe failures', async () => {
    const user = userEvent.setup();
    mocks.push.isSubscribed.mockReturnValue(true);
    render(<NotificationSettings />);
    await screen.findByRole('button', { name: /Disable Push Notifications/ });

    await user.click(screen.getByRole('button', { name: /Disable Push Notifications/ }));
    expect(
      await screen.findByText('Successfully unsubscribed from push notifications')
    ).toBeInTheDocument();
    expect(screen.getByText('Not Subscribed')).toBeInTheDocument();

    mocks.push.subscribe.mockResolvedValue(undefined);
    await user.click(screen.getByRole('button', { name: 'Enable Push Notifications' }));
    await screen.findByText('Subscribed');

    mocks.push.unsubscribe.mockRejectedValue(new Error('offline'));
    await user.click(screen.getByRole('button', { name: /Disable Push Notifications/ }));
    expect(await screen.findByText('Failed to unsubscribe: offline')).toBeInTheDocument();
  });

  it('sends a server test notification', async () => {
    const user = userEvent.setup();
    mocks.push.isSubscribed.mockReturnValue(true);
    render(<NotificationSettings />);
    await screen.findByRole('button', { name: /Send Test Notification/ });

    await user.click(screen.getByRole('button', { name: /Send Test Notification/ }));

    expect(
      await screen.findByText('Test notification sent! Check your notifications.')
    ).toBeInTheDocument();
    expect(mocks.push.sendTestNotification).toHaveBeenCalledTimes(1);
  });

  it('falls back to a local notification when the server test fails', async () => {
    const user = userEvent.setup();
    mocks.push.isSubscribed.mockReturnValue(true);
    mocks.push.sendTestNotification.mockRejectedValue(new Error('server down'));
    render(<NotificationSettings />);
    await screen.findByRole('button', { name: /Send Test Notification/ });

    await user.click(screen.getByRole('button', { name: /Send Test Notification/ }));

    expect(await screen.findByText('Local test notification displayed!')).toBeInTheDocument();
    expect(mocks.push.showNotification).toHaveBeenCalledWith(
      'HOMEPOT Test Notification',
      expect.objectContaining({ tag: 'test-notification' })
    );
  });

  it('reports an error when both test notification paths fail', async () => {
    const user = userEvent.setup();
    mocks.push.isSubscribed.mockReturnValue(true);
    mocks.push.sendTestNotification.mockRejectedValue(new Error('server down'));
    mocks.push.showNotification.mockRejectedValue(new Error('blocked'));
    render(<NotificationSettings />);
    await screen.findByRole('button', { name: /Send Test Notification/ });

    await user.click(screen.getByRole('button', { name: /Send Test Notification/ }));

    expect(
      await screen.findByText('Failed to send test notification: server down')
    ).toBeInTheDocument();
  });

  it('logs platform lookup failures without crashing', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.listPlatforms.mockRejectedValue(new Error('platform failure'));
    render(<NotificationSettings />);

    await screen.findByRole('button', { name: 'Enable Push Notifications' });
    await waitFor(() =>
      expect(errorSpy).toHaveBeenCalledWith('Failed to load platforms:', expect.any(Error))
    );
    errorSpy.mockRestore();
  });
});
