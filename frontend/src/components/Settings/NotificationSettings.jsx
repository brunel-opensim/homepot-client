/**
 * Notification Settings Component
 *
 * Allows users to manage push notification preferences
 */

import React, { useState, useEffect, useCallback } from 'react';
import { Card, CardContent } from '../ui/card';
import { Button } from '../ui/button';
import { Bell, BellOff, CheckCircle2, XCircle, AlertCircle, Send } from 'lucide-react';
import pushManager from '../../services/pushNotifications';
import api from '../../services/api';

const PERMISSION_BADGES = {
  granted: {
    Icon: CheckCircle2,
    label: 'Granted',
    className: 'bg-green-100 text-green-800',
  },
  denied: {
    Icon: XCircle,
    label: 'Denied',
    className: 'bg-red-100 text-red-800',
  },
  default: {
    Icon: AlertCircle,
    label: 'Not Set',
    className: 'bg-gray-100 text-gray-800',
  },
};

const MESSAGE_STYLES = {
  success: { container: 'bg-green-50 border border-green-200', text: 'text-green-800' },
  error: { container: 'bg-red-50 border border-red-200', text: 'text-red-800' },
  default: { container: 'bg-blue-50 border border-blue-200', text: 'text-blue-800' },
};

function useNotificationSettings() {
  const [isSupported, setIsSupported] = useState(false);
  const [permission, setPermission] = useState('default');
  const [isSubscribed, setIsSubscribed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState(null);
  const [subscriptionInfo, setSubscriptionInfo] = useState(null);
  const [platforms, setPlatforms] = useState([]);

  const loadPlatforms = useCallback(async () => {
    try {
      const response = await api.push.listPlatforms();
      setPlatforms(response.platforms || []);
    } catch (error) {
      console.error('Failed to load platforms:', error);
    }
  }, []);

  const initializeSettings = useCallback(async () => {
    setIsSupported(pushManager.isSupported);
    if (!pushManager.isSupported) {
      setMessage({ type: 'error', text: 'Push notifications are not supported in your browser' });
      return;
    }

    await pushManager.initialize();
    setPermission(pushManager.getPermissionStatus());
    setIsSubscribed(pushManager.isSubscribed());
    setSubscriptionInfo(pushManager.getSubscriptionInfo());
    loadPlatforms();
  }, [loadPlatforms]);

  useEffect(() => {
    initializeSettings();
  }, [initializeSettings]);

  const handleSubscribe = async () => {
    setLoading(true);
    setMessage(null);
    try {
      await pushManager.subscribe();
      setPermission(pushManager.getPermissionStatus());
      setIsSubscribed(true);
      setSubscriptionInfo(pushManager.getSubscriptionInfo());
      setMessage({ type: 'success', text: 'Successfully subscribed to push notifications!' });
    } catch (error) {
      setMessage({ type: 'error', text: `Failed to subscribe: ${error.message}` });
    } finally {
      setLoading(false);
    }
  };

  const handleUnsubscribe = async () => {
    setLoading(true);
    setMessage(null);
    try {
      await pushManager.unsubscribe();
      setIsSubscribed(false);
      setSubscriptionInfo(null);
      setMessage({ type: 'success', text: 'Successfully unsubscribed from push notifications' });
    } catch (error) {
      setMessage({ type: 'error', text: `Failed to unsubscribe: ${error.message}` });
    } finally {
      setLoading(false);
    }
  };

  const handleTestNotification = async () => {
    setLoading(true);
    setMessage(null);
    try {
      await pushManager.sendTestNotification();
      setMessage({ type: 'success', text: 'Test notification sent! Check your notifications.' });
    } catch (error) {
      // Fallback to local notification
      try {
        await pushManager.showNotification('HOMEPOT Test Notification', {
          body: 'This is a local test notification',
          icon: '/icon-192.png',
          tag: 'test-notification',
        });
        setMessage({ type: 'success', text: 'Local test notification displayed!' });
      } catch {
        setMessage({ type: 'error', text: `Failed to send test notification: ${error.message}` });
      }
    } finally {
      setLoading(false);
    }
  };

  return {
    isSupported,
    permission,
    isSubscribed,
    loading,
    message,
    subscriptionInfo,
    platforms,
    handleSubscribe,
    handleUnsubscribe,
    handleTestNotification,
  };
}

function PermissionBadge({ permission }) {
  const config = PERMISSION_BADGES[permission] || PERMISSION_BADGES.default;
  const Icon = config.Icon;
  return (
    <span
      className={`inline-flex items-center px-3 py-1 rounded-full text-xs font-medium ${config.className}`}
    >
      <Icon className="w-4 h-4 mr-1" />
      {config.label}
    </span>
  );
}

function MessageBanner({ message }) {
  if (!message) return null;
  const styles = MESSAGE_STYLES[message.type] || MESSAGE_STYLES.default;
  return (
    <div className={`mb-4 p-4 rounded-lg ${styles.container}`}>
      <p className={`text-sm ${styles.text}`}>{message.text}</p>
    </div>
  );
}

function SubscriptionStatus({ isSubscribed, subscriptionInfo }) {
  return (
    <div className="mb-6">
      <h3 className="font-medium mb-3">Subscription Status</h3>
      <div className="bg-gray-50 rounded-lg p-4">
        <div className="flex items-center justify-between mb-3">
          <span className="text-sm text-gray-600">Status:</span>
          <span
            className={`text-sm font-medium ${isSubscribed ? 'text-green-600' : 'text-gray-400'}`}
          >
            {isSubscribed ? 'Subscribed' : 'Not Subscribed'}
          </span>
        </div>

        {subscriptionInfo && (
          <>
            <div className="flex items-center justify-between mb-3">
              <span className="text-sm text-gray-600">Endpoint:</span>
              <span className="text-xs text-gray-500 truncate max-w-xs">
                {subscriptionInfo.endpoint.substring(0, 40)}...
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-sm text-gray-600">Expiration:</span>
              <span className="text-xs text-gray-500">
                {subscriptionInfo.expirationTime
                  ? new Date(subscriptionInfo.expirationTime).toLocaleDateString()
                  : 'Never'}
              </span>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function NotificationActions({
  isSubscribed,
  loading,
  permission,
  onSubscribe,
  onTest,
  onUnsubscribe,
}) {
  if (!isSubscribed) {
    return (
      <div className="flex flex-col gap-3">
        <Button
          onClick={onSubscribe}
          disabled={loading || permission === 'denied'}
          className="w-full"
        >
          {loading ? 'Subscribing...' : 'Enable Push Notifications'}
        </Button>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-3">
      <Button onClick={onTest} disabled={loading} variant="outline" className="w-full">
        <Send className="w-4 h-4 mr-2" />
        {loading ? 'Sending...' : 'Send Test Notification'}
      </Button>
      <Button onClick={onUnsubscribe} disabled={loading} variant="destructive" className="w-full">
        {loading ? 'Unsubscribing...' : 'Disable Push Notifications'}
      </Button>
    </div>
  );
}

function PlatformStatus({ platforms }) {
  if (!platforms.length) return null;
  return (
    <div className="mt-6 pt-6 border-t">
      <h3 className="font-medium mb-3">Available Platforms</h3>
      <div className="space-y-2">
        {platforms.map((platform) => (
          <div
            key={platform.platform}
            className="flex items-center justify-between bg-gray-50 rounded p-3"
          >
            <span className="text-sm font-medium capitalize">
              {platform.platform.replace('_', ' ')}
            </span>
            <span
              className={`text-xs px-2 py-1 rounded ${
                platform.available ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'
              }`}
            >
              {platform.available ? 'Available' : 'Unavailable'}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

function DeniedHelp() {
  return (
    <div className="mt-4 p-4 bg-red-50 border border-red-200 rounded-lg">
      <p className="text-sm text-red-800">
        <strong>Permission Denied:</strong> You have blocked notifications for this site. To enable
        them, please update your browser settings.
      </p>
    </div>
  );
}

function UnsupportedCard() {
  return (
    <Card>
      <CardContent className="p-6">
        <div className="flex items-center gap-3 mb-4">
          <BellOff className="w-6 h-6 text-gray-400" />
          <h2 className="text-xl font-semibold">Push Notifications</h2>
        </div>
        <div className="bg-yellow-50 border border-yellow-200 rounded-lg p-4">
          <p className="text-yellow-800">
            Push notifications are not supported in your browser. Please try using a modern browser
            like Chrome, Firefox, or Edge.
          </p>
        </div>
      </CardContent>
    </Card>
  );
}

export default function NotificationSettings() {
  const {
    isSupported,
    permission,
    isSubscribed,
    loading,
    message,
    subscriptionInfo,
    platforms,
    handleSubscribe,
    handleUnsubscribe,
    handleTestNotification,
  } = useNotificationSettings();

  if (!isSupported) {
    return <UnsupportedCard />;
  }

  return (
    <Card>
      <CardContent className="p-6">
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center gap-3">
            <Bell className="w-6 h-6 text-blue-600" />
            <h2 className="text-xl font-semibold">Push Notifications</h2>
          </div>
          <PermissionBadge permission={permission} />
        </div>

        <MessageBanner message={message} />
        <SubscriptionStatus isSubscribed={isSubscribed} subscriptionInfo={subscriptionInfo} />
        <NotificationActions
          isSubscribed={isSubscribed}
          loading={loading}
          permission={permission}
          onSubscribe={handleSubscribe}
          onTest={handleTestNotification}
          onUnsubscribe={handleUnsubscribe}
        />
        <PlatformStatus platforms={platforms} />
        {permission === 'denied' && <DeniedHelp />}
      </CardContent>
    </Card>
  );
}
