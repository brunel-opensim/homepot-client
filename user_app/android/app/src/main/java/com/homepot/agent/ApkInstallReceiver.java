package com.homepot.agent;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;
import android.util.Log;

/** Receives PackageInstaller session results and reports terminal outcomes. */
public class ApkInstallReceiver extends BroadcastReceiver {

    static final String ACTION_INSTALL_RESULT =
        "com.homepot.agent.action.INSTALL_RESULT";
    static final String EXTRA_COMMAND_ID = "command_id";
    static final String EXTRA_VERSION = "version";
    static final String EXTRA_ROLLBACK = "rollback";
    private static final String TAG = "HomepotApkInstall";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) return;
        int status = intent.getIntExtra(
            PackageInstaller.EXTRA_STATUS,
            PackageInstaller.STATUS_FAILURE
        );
        String commandId = intent.getStringExtra(EXTRA_COMMAND_ID);
        String version = intent.getStringExtra(EXTRA_VERSION);
        boolean rollback = intent.getBooleanExtra(EXTRA_ROLLBACK, false);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            AgentRuntimeManager.get(context).dispatchAppUpdateStatus(
                "awaiting_confirmation",
                version,
                "Confirm installation of version " + version
            );
            Intent confirm = parcelableIntent(intent);
            if (confirm == null) {
                ApkUpdateManager.reportResult(
                    context,
                    commandId,
                    "failed",
                    "Install confirmation intent is missing",
                    version
                );
                return;
            }
            confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            try {
                context.startActivity(confirm);
            } catch (RuntimeException error) {
                Log.w(
                    TAG,
                    "Unable to open install confirmation: " + error.getMessage()
                );
                ApkUpdateManager.reportResult(
                    context,
                    commandId,
                    "failed",
                    "Unable to open install confirmation: " + error.getMessage(),
                    version
                );
            }
            return;
        }
        String statusMessage = intent.getStringExtra(
            PackageInstaller.EXTRA_STATUS_MESSAGE
        );
        if (status == PackageInstaller.STATUS_SUCCESS) {
            String label = rollback ? "Rollback installed" : "Update installed";
            ApkUpdateManager.reportResult(
                context,
                commandId,
                "completed",
                version == null ? label : label + " " + version,
                version
            );
            AgentRuntimeManager.get(context).dispatchAppUpdateStatus(
                "installed",
                version,
                label
            );
            return;
        }
        String detail = (
            statusMessage == null || statusMessage.trim().isEmpty()
                ? "Install failed (status " + status + ")"
                : statusMessage.trim()
        );
        ApkUpdateManager.reportResult(
            context,
            commandId,
            "failed",
            detail,
            version
        );
        AgentRuntimeManager.get(context).dispatchAppUpdateStatus(
            "error",
            version,
            detail
        );
    }

    private static Intent parcelableIntent(Intent intent) {
        if (Build.VERSION.SDK_INT >= 33) {
            return intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent.class);
        }
        @SuppressWarnings("deprecation")
        Intent value = intent.getParcelableExtra(Intent.EXTRA_INTENT);
        return value;
    }
}
