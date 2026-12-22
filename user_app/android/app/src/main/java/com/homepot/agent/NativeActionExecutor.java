package com.homepot.agent;

import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import androidx.core.content.ContextCompat;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Executes Android-specific actions requested by the embedded Python runtime.
 *
 * <p>Every action returns a JSON envelope with {@code ok=true} plus a
 * {@code result} object, or {@code ok=false} plus an explicit error message.
 * Failures never throw across the Chaquopy bridge so Python can report an
 * honest command result instead of a false success.
 */
final class NativeActionExecutor {

    private static final String TAG = "HomepotNativeAction";
    private static final String DEFAULT_NOTIFY_TITLE = "Notification from HOMEPOT";

    private NativeActionExecutor() {}

    /** Execute one action requested by Python and return a JSON result string. */
    static JSONObject execute(
        Context context,
        String action,
        String payloadJson
    ) {
        try {
            String name = action == null ? "" : action.trim();
            JSONObject payload = new JSONObject(
                payloadJson == null || payloadJson.trim().isEmpty()
                    ? "{}"
                    : payloadJson
            );
            if ("notify_user".equals(name)) {
                return notifyUser(context, payload);
            }
            if ("get_battery_status".equals(name)) {
                return ok(batteryStatus(context));
            }
            if ("lock_screen".equals(name)) {
                return lockScreen(context);
            }
            if ("reboot".equals(name)) {
                return reboot(context);
            }
            if ("list_installed_programs".equals(name)) {
                return ok(installedPrograms(context));
            }
            if ("get_system_metrics".equals(name)) {
                return ok(SystemMetricsCollector.collect(context));
            }
            if ("update_app".equals(name)) {
                return startAppUpdate(context, false, payload);
            }
            if ("rollback_app".equals(name)) {
                return startAppUpdate(context, true, payload);
            }
            return error("Unsupported native action: " + name);
        } catch (Throwable failure) {
            Log.w(
                TAG,
                "Native action failed: " + failure.getMessage()
            );
            String detail = failure.getMessage();
            AppEventLog.warning(
                context,
                "native_action",
                "Native action " +
                (action == null || action.trim().isEmpty() ? "unknown" : action.trim()) +
                " failed: " +
                (detail == null || detail.trim().isEmpty() ? "unknown error" : detail)
            );
            return error(
                "Native action failed: " +
                (
                    detail == null || detail.trim().isEmpty()
                        ? "unknown error"
                        : detail
                )
            );
        }
    }

    /** Seconds between acknowledging a reboot and performing it. */
    static final int REBOOT_DELAY_SECONDS = 5;

    /**
     * Lock the screen through DevicePolicyManager. Requires HOMEPOT Agent to
     * be an active device admin; otherwise prompts the user with a
     * notification and returns an explicit error.
     */
    private static JSONObject lockScreen(Context context) throws JSONException {
        DevicePolicyManager dpm = context.getSystemService(
            DevicePolicyManager.class
        );
        if (dpm == null) {
            return error("Device policy service is unavailable");
        }
        ComponentName admin = HomepotDeviceAdminReceiver.component(context);
        if (!dpm.isAdminActive(admin)) {
            Intent activate = new Intent(
                DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN
            );
            activate.putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, admin);
            activate.putExtra(
                DevicePolicyManager.EXTRA_ADD_EXPLANATION,
                "Lets your HOMEPOT administrator lock this device's screen."
            );
            boolean prompted =
                AgentNotifications.showDeviceAdminActivationNotification(
                    context,
                    activate
                );
            return error(
                "Screen lock needs HOMEPOT Agent to be a device admin. " +
                (
                    prompted
                        ? "Tap the HOMEPOT notification on the device to " +
                          "activate it, then send Lock Screen again."
                        : "Enable it under Settings > Security > Device " +
                          "admin apps, then send Lock Screen again."
                )
            );
        }
        dpm.lockNow();
        JSONObject result = new JSONObject();
        result.put("message", "screen locked");
        result.put("method", "DevicePolicyManager.lockNow");
        return ok(result);
    }

    /**
     * Reboot through DevicePolicyManager. Only the device owner may reboot,
     * so other devices get an explicit error. The reboot is delayed briefly
     * so the agent can report the result first.
     */
    private static JSONObject reboot(Context context) throws JSONException {
        DevicePolicyManager dpm = context.getSystemService(
            DevicePolicyManager.class
        );
        if (dpm == null) {
            return error("Device policy service is unavailable");
        }
        if (!dpm.isDeviceOwnerApp(context.getPackageName())) {
            return error(
                "Reboot needs HOMEPOT Agent to be the device owner. Provision " +
                "it with 'adb shell dpm set-device-owner " +
                "com.homepot.agent/.HomepotDeviceAdminReceiver' on a device " +
                "with no accounts."
            );
        }
        ComponentName admin = HomepotDeviceAdminReceiver.component(context);
        new Handler(Looper.getMainLooper()).postDelayed(
            () -> {
                try {
                    dpm.reboot(admin);
                } catch (RuntimeException failure) {
                    Log.w(TAG, "Reboot failed: " + failure.getMessage());
                }
            },
            REBOOT_DELAY_SECONDS * 1000L
        );
        JSONObject result = new JSONObject();
        result.put("message", "reboot scheduled");
        result.put("delay_seconds", REBOOT_DELAY_SECONDS);
        result.put("method", "DevicePolicyManager.reboot");
        return ok(result);
    }

    /**
     * List the apps a user can launch, with version and APK location.
     *
     * <p>Android 11+ hides other packages unless the app declares what it
     * needs to see. The manifest declares a {@code <queries>} entry for
     * launcher activities, so this lists every app with a launcher icon
     * without the sensitive {@code QUERY_ALL_PACKAGES} permission. Background
     * services and libraries without a launcher icon are not included.
     */
    private static JSONObject installedPrograms(Context context)
        throws JSONException {
        PackageManager pm = context.getPackageManager();
        Intent launcher = new Intent(Intent.ACTION_MAIN);
        launcher.addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> activities = pm.queryIntentActivities(launcher, 0);

        Set<String> seen = new HashSet<>();
        List<JSONObject> programs = new ArrayList<>();
        for (ResolveInfo info : activities) {
            if (info.activityInfo == null) {
                continue;
            }
            String packageName = info.activityInfo.packageName;
            if (packageName == null || !seen.add(packageName)) {
                continue;
            }
            JSONObject entry = new JSONObject();
            CharSequence label = info.loadLabel(pm);
            entry.put(
                "name",
                label == null ? packageName : label.toString()
            );
            entry.put("package", packageName);
            try {
                PackageInfo packageInfo = packageInfo(pm, packageName);
                entry.put(
                    "version",
                    packageInfo.versionName == null ? "" : packageInfo.versionName
                );
                entry.put(
                    "location",
                    packageInfo.applicationInfo == null
                        ? ""
                        : packageInfo.applicationInfo.sourceDir
                );
            } catch (PackageManager.NameNotFoundException missing) {
                entry.put("version", "");
                entry.put("location", "");
            }
            programs.add(entry);
        }
        programs.sort(
            (a, b) -> a.optString("name").toLowerCase(Locale.ROOT).compareTo(
                b.optString("name").toLowerCase(Locale.ROOT)
            )
        );

        JSONArray array = new JSONArray();
        for (JSONObject entry : programs) {
            array.put(entry);
        }
        JSONObject result = new JSONObject();
        result.put("count", programs.size());
        result.put("programs", array);
        result.put("scope", "launcher_apps");
        return result;
    }

    @SuppressWarnings("deprecation")
    private static PackageInfo packageInfo(PackageManager pm, String name)
        throws PackageManager.NameNotFoundException {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            return pm.getPackageInfo(name, PackageManager.PackageInfoFlags.of(0));
        }
        return pm.getPackageInfo(name, 0);
    }

    private static JSONObject startAppUpdate(
        Context context,
        boolean rollback,
        JSONObject payload
    ) throws JSONException {
        if (!context.getPackageManager().canRequestPackageInstalls()) {
            return error(
                "Allow Install unknown apps for HOMEPOT Agent before " +
                (rollback ? "rollback" : "updating")
            );
        }
        if (rollback) {
            String unsupported = ApkUpdateManager.rollbackUnsupportedReason(
                context
            );
            if (unsupported != null) {
                return error(unsupported);
            }
        }
        String commandId = stringValue(payload, "command_id", "");
        if (!AgentRuntimeManager.get(context).startApkUpdate(rollback, commandId)) {
            return error("An app update is already in progress");
        }
        JSONObject result = new JSONObject();
        result.put("message", rollback ? "rollback initiated" : "update initiated");
        result.put("mode", rollback ? "rollback" : "update");
        return ok(result);
    }

    private static JSONObject notifyUser(
        Context context,
        JSONObject payload
    ) throws JSONException {
        String message = stringValue(payload, "message", "").trim();
        if (message.isEmpty()) {
            return error("A 'message' value is required");
        }
        String title = stringValue(payload, "title", "").trim();
        if (title.isEmpty()) {
            title = DEFAULT_NOTIFY_TITLE;
        }
        if (!AgentNotifications.showUserNotification(context, title, message)) {
            return error(
                "Notifications are disabled or permission is not granted"
            );
        }
        JSONObject result = new JSONObject();
        result.put("message", "notification sent");
        return ok(result);
    }

    private static JSONObject batteryStatus(Context context)
        throws JSONException {
        Intent batteryIntent = null;
        try {
            batteryIntent = ContextCompat.registerReceiver(
                context,
                null,
                new IntentFilter(Intent.ACTION_BATTERY_CHANGED),
                ContextCompat.RECEIVER_NOT_EXPORTED
            );
        } catch (Throwable failure) {
            Log.w(
                TAG,
                "Battery sticky probe failed: " + failure.getMessage()
            );
        }
        BatteryManager manager = context.getSystemService(
            BatteryManager.class
        );
        return batteryStatusFromIntent(batteryIntent, manager);
    }

    static JSONObject batteryStatusFromIntent(
        Intent batteryIntent,
        BatteryManager manager
    ) throws JSONException {
        Double percent = null;
        Boolean charging = null;
        boolean present = true;
        if (batteryIntent != null) {
            if (
                batteryIntent.hasExtra(BatteryManager.EXTRA_PRESENT) &&
                !batteryIntent.getBooleanExtra(
                    BatteryManager.EXTRA_PRESENT,
                    true
                )
            ) {
                present = false;
            } else {
                int level = batteryIntent.getIntExtra(
                    BatteryManager.EXTRA_LEVEL,
                    -1
                );
                int scale = batteryIntent.getIntExtra(
                    BatteryManager.EXTRA_SCALE,
                    -1
                );
                if (level >= 0 && scale > 0) {
                    percent = Math.round((level * 1000.0) / scale) / 10.0;
                }
                int status = batteryIntent.getIntExtra(
                    BatteryManager.EXTRA_STATUS,
                    -1
                );
                if (status != -1) {
                    charging =
                        status == BatteryManager.BATTERY_STATUS_CHARGING ||
                        status == BatteryManager.BATTERY_STATUS_FULL;
                }
            }
        }
        if (present && manager != null) {
            if (percent == null) {
                int capacity = manager.getIntProperty(
                    BatteryManager.BATTERY_PROPERTY_CAPACITY
                );
                if (capacity >= 0 && capacity <= 100) {
                    percent = (double) capacity;
                }
            }
            if (charging == null) {
                try {
                    charging = manager.isCharging();
                } catch (Throwable failure) {
                    Log.w(
                        TAG,
                        "Battery charging probe failed: " +
                        failure.getMessage()
                    );
                }
            }
        }
        JSONObject result = new JSONObject();
        result.put("has_battery", present && percent != null);
        result.put(
            "percent",
            percent == null ? JSONObject.NULL : percent
        );
        result.put(
            "charging",
            charging == null ? JSONObject.NULL : charging
        );
        result.put("seconds_left", JSONObject.NULL);
        result.put("source", "android");
        return result;
    }

    private static String stringValue(
        JSONObject object,
        String key,
        String fallback
    ) {
        if (object == null || !object.has(key) || object.isNull(key)) {
            return fallback;
        }
        return object.optString(key, fallback);
    }

    private static JSONObject ok(JSONObject result) {
        JSONObject envelope = new JSONObject();
        try {
            envelope.put("ok", true);
            envelope.put("result", result);
        } catch (JSONException ignored) {
            // Fixed non-null keys cannot fail JSON encoding.
        }
        return envelope;
    }

    private static JSONObject error(String message) {
        JSONObject envelope = new JSONObject();
        try {
            envelope.put("ok", false);
            envelope.put("error", message);
        } catch (JSONException ignored) {
            // Fixed non-null keys cannot fail JSON encoding.
        }
        return envelope;
    }
}
