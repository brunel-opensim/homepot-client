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
}
