package com.homepot.agent;

import android.content.Context;
import android.util.Log;
import com.google.firebase.FirebaseApp;
import com.google.firebase.messaging.FirebaseMessaging;
import java.util.List;

/**
 * Native FCM token bridge.
 *
 * <p>Only a build-time client Firebase configuration is used; no service
 * account or server secret lives in the app. When Firebase is not configured
 * (for example an AOSP emulator or a debug APK built without
 * google-services.json), token acquisition is skipped and status reports the
 * push channel as unavailable while HTTP polling remains the delivery path.
 */
final class AgentPushTokens {

    private static final String TAG = "HomepotAgentPush";
    static final String CHANNEL_FCM = "fcm";
    static final String CHANNEL_UNAVAILABLE = "unavailable";

    private AgentPushTokens() {}

    /** Return true when a default Firebase app is configured in this build. */
    static boolean isAvailable(Context context) {
        try {
            List<FirebaseApp> apps = FirebaseApp.getApps(
                context.getApplicationContext()
            );
            return apps != null && !apps.isEmpty();
        } catch (Throwable error) {
            Log.w(TAG, "Firebase configuration probe failed: " + error.getMessage());
            return false;
        }
    }

    /** Return the reported push channel name for the current build. */
    static String channelName(Context context) {
        return isAvailable(context) ? CHANNEL_FCM : CHANNEL_UNAVAILABLE;
    }

    /** Request an FCM registration token if Firebase is configured. */
    static void requestTokenAsync(Context context) {
        if (!isAvailable(context)) {
            Log.i(TAG, "Firebase not configured; FCM push fallback to polling");
            return;
        }
        Context appContext = context.getApplicationContext();
        try {
            FirebaseMessaging.getInstance()
                .getToken()
                .addOnCompleteListener(task -> {
                    if (!task.isSuccessful()) {
                        Throwable error = task.getException();
                        Log.w(
                            TAG,
                            "FCM token request failed: " +
                            (error != null ? error.getMessage() : "unknown")
                        );
                        return;
                    }
                    String token = task.getResult();
                    if (token != null && !token.trim().isEmpty()) {
                        persistAndNotify(appContext, token);
                    }
                });
        } catch (Throwable error) {
            Log.w(
                TAG,
                "FCM unavailable: " +
                (error != null ? error.getMessage() : "unknown")
            );
        }
    }

    /** Persist a token and forward it to any active runtime instance. */
    static void persistAndNotify(Context context, String token) {
        if (token == null || token.trim().isEmpty()) {
            return;
        }
        String value = token.trim();
        Context appContext = context.getApplicationContext();
        AgentConfigStore store = new AgentConfigStore(appContext);
        boolean changed = !value.equals(store.getPushToken());
        store.savePushToken(value);
        if (changed) {
            AgentRuntimeManager.get(appContext).onPushTokenChanged(value);
        }
    }
}
