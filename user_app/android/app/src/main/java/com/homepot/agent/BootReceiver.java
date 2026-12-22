package com.homepot.agent;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;

/**
 * Starts the foreground agent after boot only for an already provisioned,
 * operator-enabled device.
 *
 * <p>The receiver never starts after an intentional stop or unpair because
 * those paths clear the persisted enabled flag and credentials. Starting a
 * foreground service from {@code BOOT_COMPLETED} can still be blocked by
 * Android or an OEM; failures are logged and the user can open the app.
 */
public class BootReceiver extends BroadcastReceiver {

    private static final String TAG = "HomepotBootReceiver";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) {
            return;
        }
        if (!Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())) {
            return;
        }
        startIfEnabled(context);
    }

    static boolean shouldStart(Context context) {
        try {
            AgentConfigStore store = new AgentConfigStore(
                context.getApplicationContext()
            );
            return store.isProvisioned() && store.isAgentEnabled();
        } catch (RuntimeException error) {
            Log.w(TAG, "Boot start check failed: " + error.getMessage());
            return false;
        }
    }

    static boolean startIfEnabled(Context context) {
        if (!shouldStart(context)) {
            return false;
        }
        try {
            HomepotAgentService.start(context.getApplicationContext());
            AppEventLog.info(
                context,
                "boot",
                "Boot start requested agent service"
            );
            return true;
        } catch (RuntimeException error) {
            Log.w(TAG, "Boot start unavailable: " + error.getMessage());
            AppEventLog.warning(
                context,
                "boot",
                "Boot start unavailable: " + error.getMessage()
            );
            return false;
        }
    }
}
