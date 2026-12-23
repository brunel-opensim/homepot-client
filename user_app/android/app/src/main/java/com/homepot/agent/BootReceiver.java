package com.homepot.agent;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;

/**
 * Starts the foreground agent after boot or package replacement only for an
 * already provisioned, operator-enabled device.
 *
 * <p>The receiver never starts after an intentional stop or unpair because
 * those paths clear the persisted enabled flag and credentials. Starting a
 * foreground service from {@code BOOT_COMPLETED} or
 * {@code MY_PACKAGE_REPLACED} can still be blocked by Android or an OEM;
 * failures are logged and the user can open the app. The app is not
 * direct-boot aware, so these broadcasts arrive after the first unlock.
 */
public class BootReceiver extends BroadcastReceiver {

    private static final String TAG = "HomepotBootReceiver";
    private static final String CATEGORY_BOOT = "boot";
    private static final String CATEGORY_PACKAGE_REPLACED = "app_update";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) {
            return;
        }
        String action = intent.getAction();
        if (!isStartAction(action)) {
            return;
        }
        startIfEnabled(context, action);
    }

    static boolean isStartAction(String action) {
        return (
            Intent.ACTION_BOOT_COMPLETED.equals(action) ||
            Intent.ACTION_MY_PACKAGE_REPLACED.equals(action)
        );
    }

    static boolean shouldStart(Context context) {
        try {
            AgentConfigStore store = new AgentConfigStore(
                context.getApplicationContext()
            );
            return store.isProvisioned() && store.isAgentEnabled();
        } catch (RuntimeException error) {
            Log.w(TAG, "Start check failed: " + error.getMessage());
            return false;
        }
    }

    static boolean startIfEnabled(Context context) {
        return startIfEnabled(context, Intent.ACTION_BOOT_COMPLETED);
    }

    static boolean startIfEnabled(Context context, String action) {
        if (!isStartAction(action) || !shouldStart(context)) {
            return false;
        }
        boolean packageReplaced = Intent.ACTION_MY_PACKAGE_REPLACED.equals(
            action
        );
        String label = packageReplaced ? "Package replacement" : "Boot";
        String category = packageReplaced
            ? CATEGORY_PACKAGE_REPLACED
            : CATEGORY_BOOT;
        try {
            HomepotAgentService.start(context.getApplicationContext());
            AppEventLog.info(
                context,
                category,
                label + " start requested agent service"
            );
            return true;
        } catch (RuntimeException error) {
            Log.w(TAG, label + " start unavailable: " + error.getMessage());
            AppEventLog.warning(
                context,
                category,
                label + " start unavailable: " + error.getMessage()
            );
            return false;
        }
    }
}
