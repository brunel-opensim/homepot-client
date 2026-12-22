package com.homepot.agent;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import androidx.core.app.NotificationCompat;
import androidx.core.content.ContextCompat;
import java.util.concurrent.atomic.AtomicInteger;

/** Notification channels and native user notifications for the Android agent. */
final class AgentNotifications {

    static final String RUNTIME_CHANNEL_ID = "homepot_agent_runtime";
    static final String USER_CHANNEL_ID = "homepot_agent_notifications";
    static final int INSTALL_CONFIRMATION_NOTIFICATION_ID = 4200;
    static final int DEVICE_ADMIN_NOTIFICATION_ID = 4210;
    private static final String RUNTIME_CHANNEL_NAME = "Agent runtime";
    private static final String USER_CHANNEL_NAME = "Agent notifications";
    private static final AtomicInteger USER_NOTIFICATION_COUNTER =
        new AtomicInteger(5000);

    private AgentNotifications() {}

    /** Create or update both notification channels (idempotent). */
    static void ensureChannels(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            return;
        }
        NotificationManager manager = context.getSystemService(
            NotificationManager.class
        );
        if (manager == null) {
            return;
        }
        NotificationChannel runtimeChannel = new NotificationChannel(
            RUNTIME_CHANNEL_ID,
            RUNTIME_CHANNEL_NAME,
            NotificationManager.IMPORTANCE_LOW
        );
        runtimeChannel.setDescription(
            "Shows the embedded HOMEPOT agent runtime state"
        );
        runtimeChannel.setShowBadge(false);
        manager.createNotificationChannel(runtimeChannel);

        NotificationChannel userChannel = new NotificationChannel(
            USER_CHANNEL_ID,
            USER_CHANNEL_NAME,
            NotificationManager.IMPORTANCE_DEFAULT
        );
        userChannel.setDescription(
            "Operator notifications delivered to this device"
        );
        manager.createNotificationChannel(userChannel);
    }

    static boolean canPostNotifications(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            return true;
        }
        return (
            ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.POST_NOTIFICATIONS
            ) ==
            PackageManager.PERMISSION_GRANTED
        );
    }

    /** Render an operator-to-user notification; returns false if unavailable. */
    @SuppressLint("MissingPermission")
    static boolean showUserNotification(
        Context context,
        String title,
        String message
    ) {
        ensureChannels(context);
        if (!canPostNotifications(context)) {
            return false;
        }
        NotificationManager manager = context.getSystemService(
            NotificationManager.class
        );
        if (manager == null) {
            return false;
        }
        if (!manager.areNotificationsEnabled()) {
            return false;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel userChannel = manager.getNotificationChannel(
                USER_CHANNEL_ID
            );
            if (
                userChannel == null ||
                userChannel.getImportance() == NotificationManager.IMPORTANCE_NONE
            ) {
                return false;
            }
        }
        Intent launch = new Intent(context, MainActivity.class);
        launch.setFlags(
            Intent.FLAG_ACTIVITY_SINGLE_TOP |
            Intent.FLAG_ACTIVITY_CLEAR_TOP
        );
        PendingIntent contentIntent = PendingIntent.getActivity(
            context,
            0,
            launch,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        Notification notification = new NotificationCompat.Builder(
            context,
            USER_CHANNEL_ID
        )
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(message)
            .setStyle(new NotificationCompat.BigTextStyle().bigText(message))
            .setContentIntent(contentIntent)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .build();
        int notificationId = USER_NOTIFICATION_COUNTER.incrementAndGet();
        manager.notify(notificationId, notification);
        return true;
    }

    /**
     * Surface a pending PackageInstaller confirmation when no activity is
     * visible. The PendingIntent launches the system confirmation screen.
     */
    @SuppressLint("MissingPermission")
    static boolean showInstallConfirmationNotification(
        Context context,
        Intent confirmIntent,
        String version
    ) {
        if (confirmIntent == null) return false;
        ensureChannels(context);
        if (!canPostNotifications(context)) {
            return false;
        }
        NotificationManager manager = context.getSystemService(
            NotificationManager.class
        );
        if (manager == null) {
            return false;
        }
        if (!manager.areNotificationsEnabled()) {
            return false;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel userChannel = manager.getNotificationChannel(
                USER_CHANNEL_ID
            );
            if (
                userChannel == null ||
                userChannel.getImportance() == NotificationManager.IMPORTANCE_NONE
            ) {
                return false;
            }
        }
        Intent launch = new Intent(confirmIntent);
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent confirmPending = PendingIntent.getActivity(
            context,
            4300,
            launch,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        String message = (
            version == null || version.trim().isEmpty()
                ? "Tap to confirm the app installation"
                : "Tap to confirm installation of version " + version.trim()
        );
        Notification notification = new NotificationCompat.Builder(
            context,
            USER_CHANNEL_ID
        )
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("HOMEPOT Agent update")
            .setContentText(message)
            .setContentIntent(confirmPending)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .build();
        manager.notify(INSTALL_CONFIRMATION_NOTIFICATION_ID, notification);
        return true;
    }

    /**
     * Ask the user to activate HOMEPOT Agent as a device admin. Tapping the
     * notification opens the system "Activate device admin app" screen.
     */
    @SuppressLint("MissingPermission")
    static boolean showDeviceAdminActivationNotification(
        Context context,
        Intent activationIntent
    ) {
        if (activationIntent == null) return false;
        ensureChannels(context);
        if (!canPostNotifications(context)) {
            return false;
        }
        NotificationManager manager = context.getSystemService(
            NotificationManager.class
        );
        if (manager == null || !manager.areNotificationsEnabled()) {
            return false;
        }
        Intent launch = new Intent(activationIntent);
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent pending = PendingIntent.getActivity(
            context,
            4400,
            launch,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        Notification notification = new NotificationCompat.Builder(
            context,
            USER_CHANNEL_ID
        )
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("Allow HOMEPOT to lock the screen")
            .setContentText("Tap to activate HOMEPOT Agent as a device admin")
            .setContentIntent(pending)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .build();
        manager.notify(DEVICE_ADMIN_NOTIFICATION_ID, notification);
        return true;
    }

    /** Clear a pending install-confirmation notification after a result. */
    static void cancelInstallConfirmationNotification(Context context) {
        try {
            NotificationManager manager = context.getSystemService(
                NotificationManager.class
            );
            if (manager != null) {
                manager.cancel(INSTALL_CONFIRMATION_NOTIFICATION_ID);
            }
        } catch (RuntimeException ignored) {
            // Best-effort notification cleanup.
        }
    }
}
