package com.homepot.agent;

import android.content.Context;
import android.util.Log;
import com.google.android.gms.common.ConnectionResult;
import com.google.android.gms.common.GoogleApiAvailability;
import com.google.firebase.FirebaseApp;
import com.google.firebase.messaging.FirebaseMessaging;
import java.util.List;

/**
 * Native FCM token bridge.
 *
 * <p>Only a build-time client Firebase configuration is used; no service
 * account or server secret lives in the app. When Firebase is not configured
 * or Play services cannot deliver FCM (for example an AOSP emulator or a
 * debug APK built without google-services.json), token acquisition is skipped
 * and status reports the push channel as unavailable while HTTP polling
 * remains the delivery path.
 */
final class AgentPushTokens {

    private static final String TAG = "HomepotAgentPush";
    static final String CHANNEL_FCM = "fcm";
    static final String CHANNEL_UNAVAILABLE = "unavailable";

    private AgentPushTokens() {}

    /**
     * Return true when default Firebase is configured and Play services can
     * deliver FCM.
     */
    static boolean isAvailable(Context context) {
        Context appContext = context.getApplicationContext();
        try {
            List<FirebaseApp> apps = FirebaseApp.getApps(appContext);
            if (apps == null || apps.isEmpty()) {
                return false;
            }
            FirebaseApp defaultApp = FirebaseApp.getInstance();
            if (defaultApp == null || defaultApp.getOptions() == null) {
                return false;
            }
            int status = GoogleApiAvailability.getInstance()
                .isGooglePlayServicesAvailable(appContext);
            return status == ConnectionResult.SUCCESS;
        } catch (Throwable error) {
            Log.w(
                TAG,
                "FCM availability probe failed: " + error.getMessage()
            );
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
            AppEventLog.info(
                context,
                "push",
                "Firebase not configured; FCM fallback to polling"
            );
            return;
        }
        Context appContext = context.getApplicationContext();
        try {
            FirebaseMessaging.getInstance()
                .getToken()
                .addOnCompleteListener(task -> {
                    if (!task.isSuccessful()) {
                        Throwable error = task.getException();
                        String detail = error != null
                            ? error.getMessage()
                            : "unknown";
                        Log.w(
                            TAG,
                            "FCM token request failed: " + detail
                        );
                        AppEventLog.warning(
                            appContext,
                            "push",
                            "FCM token request failed: " + detail
                        );
                        return;
                    }
                    String token = task.getResult();
                    if (token != null && !token.trim().isEmpty()) {
                        persistAndNotify(appContext, token);
                    }
                });
        } catch (Throwable error) {
            String detail = error != null ? error.getMessage() : "unknown";
            Log.w(TAG, "FCM unavailable: " + detail);
            AppEventLog.warning(
                context,
                "push",
                "FCM unavailable: " + detail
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
        try {
            AgentConfigStore store = new AgentConfigStore(appContext);
            boolean changed = !value.equals(store.getPushToken());
            store.savePushToken(value);
            if (changed) {
                AppEventLog.info(
                    appContext,
                    "push",
                    "FCM registration token refreshed"
                );
                AgentRuntimeManager.get(appContext).onPushTokenChanged(value);
            }
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Unable to persist FCM token: " + error.getMessage()
            );
            AppEventLog.warning(
                appContext,
                "push",
                "Unable to persist FCM token: " + error.getMessage()
            );
        }
    }
}
