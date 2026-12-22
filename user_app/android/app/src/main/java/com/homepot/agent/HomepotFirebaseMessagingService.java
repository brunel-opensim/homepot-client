package com.homepot.agent;

import android.content.Context;
import android.util.Log;
import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;
import java.util.Map;

/**
 * Receives FCM token refreshes and data/notification push messages.
 *
 * <p>Data-only high-priority messages wake the command poller over the native
 * runtime bridge. User-visible notification payloads are rendered natively.
 * When FCM is unavailable, HTTP polling remains the delivery baseline.
 */
public class HomepotFirebaseMessagingService extends FirebaseMessagingService {

    private static final String TAG = "HomepotFcmService";

    @Override
    public void onNewToken(String token) {
        super.onNewToken(token);
        if (token == null || token.trim().isEmpty()) {
            return;
        }
        Log.i(TAG, "FCM token refreshed");
        AgentPushTokens.persistAndNotify(this, token);
    }

    @Override
    public void onMessageReceived(RemoteMessage message) {
        super.onMessageReceived(message);
        RemoteMessage.Notification notification = message.getNotification();
        Map<String, String> data = message.getData();
        String title = null;
        String body = null;
        if (notification != null) {
            title = notification.getTitle();
            body = notification.getBody();
        }
        if (data != null) {
            if (title == null || title.trim().isEmpty()) {
                title = data.get("title");
            }
            if (body == null || body.trim().isEmpty()) {
                body = data.get("body");
            }
        }
        handlePushPayload(this, title, body);
    }

    /**
     * Handle a push wake-up and optional visible notification payload.
     *
     * <p>Package-visible so the emulator test can exercise the same wake-up
     * path without Google Play services.
     */
    static void handlePushPayload(Context context, String title, String body) {
        Log.i(TAG, "FCM push payload received");
        AgentRuntimeManager.get(context).onPushWakeup();
        boolean hasTitle = title != null && !title.trim().isEmpty();
        boolean hasBody = body != null && !body.trim().isEmpty();
        AppEventLog.info(
            context,
            "push",
            hasTitle || hasBody
                ? "Push notification received"
                : "Push wake-up received"
        );
        if (hasTitle || hasBody) {
            AgentNotifications.showUserNotification(
                context,
                hasTitle ? title.trim() : "Notification from HOMEPOT",
                hasBody ? body.trim() : ""
            );
        }
    }
}
