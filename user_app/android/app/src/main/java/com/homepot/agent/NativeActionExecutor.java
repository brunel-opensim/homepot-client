package com.homepot.agent;

import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.media.AudioManager;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.net.Uri;
import android.util.Log;
import androidx.core.content.ContextCompat;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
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
            if ("set_volume".equals(name)) {
                return setVolume(context, payload);
            }
            if ("set_brightness".equals(name)) {
                return setBrightness(context, payload);
            }
            if ("set_screen_lock_policy".equals(name)) {
                return setScreenLockPolicy(context, payload);
            }
            if ("set_app_policy".equals(name)) {
                return setAppPolicy(context, payload);
            }
            if ("start_program".equals(name)) {
                return startProgram(context, payload);
            }
            if ("stop_program".equals(name)) {
                return stopProgram(context, payload);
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
    private static String requireDeviceAdmin(
        Context context,
        DevicePolicyManager dpm,
        ComponentName admin,
        String label,
        String explanationAction
    ) {
        if (dpm.isAdminActive(admin)) {
            return null;
        }
        Intent activate = new Intent(
            DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN
        );
        activate.putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, admin);
        activate.putExtra(
            DevicePolicyManager.EXTRA_ADD_EXPLANATION,
            "Lets your HOMEPOT administrator " + explanationAction + "."
        );
        boolean prompted =
            AgentNotifications.showDeviceAdminActivationNotification(
                context,
                activate
            );
        return (
            label +
            " needs HOMEPOT Agent to be a device admin. " +
            (
                prompted
                    ? "Tap the HOMEPOT notification on the device to " +
                      "activate it, then try again."
                    : "Enable it under Settings > Security > Device " +
                      "admin apps, then try again."
            )
        );
    }

    private static String requireDeviceOwner(
        Context context,
        DevicePolicyManager dpm,
        String actionLabel
    ) {
        if (
            dpm != null && dpm.isDeviceOwnerApp(context.getPackageName())
        ) {
            return null;
        }
        return (
            actionLabel +
            " needs HOMEPOT Agent to be the device owner. Provision it with " +
            "'adb shell dpm set-device-owner " +
            "com.homepot.agent/.HomepotDeviceAdminReceiver' on a device " +
            "with no accounts."
        );
    }

    private static JSONObject lockScreen(Context context) throws JSONException {
        DevicePolicyManager dpm = context.getSystemService(
            DevicePolicyManager.class
        );
        if (dpm == null) {
            return error("Device policy service is unavailable");
        }
        ComponentName admin = HomepotDeviceAdminReceiver.component(context);
        String adminError = requireDeviceAdmin(
            context,
            dpm,
            admin,
            "Screen lock",
            "lock this device's screen"
        );
        if (adminError != null) {
            return error(adminError);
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

    private static int requirePercent(JSONObject payload, String key) {
        if (payload == null || !payload.has(key) || payload.isNull(key)) {
            return -1;
        }
        Object raw = payload.opt(key);
        if (!(raw instanceof Number)) {
            return -1;
        }
        int value = ((Number) raw).intValue();
        if (value < 0 || value > 100) {
            return -1;
        }
        return value;
    }

    private static int levelToPercent(int level) {
        if (level < 0) {
            return -1;
        }
        return Math.round((level * 100.0f) / 255.0f);
    }

    private static JSONObject setVolume(
        Context context,
        JSONObject payload
    ) throws JSONException {
        int pct = requirePercent(payload, "percent");
        if (pct < 0) {
            return error("'percent' must be an integer between 0 and 100");
        }
        AudioManager audio = context.getSystemService(AudioManager.class);
        if (audio == null) {
            return error("Audio service is unavailable");
        }
        try {
            int max = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
            if (max <= 0) {
                return error("Media audio stream is unavailable");
            }
            int beforeIndex = audio.getStreamVolume(AudioManager.STREAM_MUSIC);
            int targetIndex = Math.min(
                max,
                Math.max(0, Math.round((pct * max) / 100.0f))
            );
            audio.setStreamVolume(AudioManager.STREAM_MUSIC, targetIndex, 0);
            int afterIndex = audio.getStreamVolume(AudioManager.STREAM_MUSIC);
            int beforePct = Math.min(
                100,
                Math.round((beforeIndex * 100.0f) / max)
            );
            int afterPct = Math.min(
                100,
                Math.round((afterIndex * 100.0f) / max)
            );
            boolean verified = afterIndex == targetIndex;
            JSONObject result = new JSONObject();
            result.put("status", verified ? "applied" : "failed");
            result.put(
                "message",
                verified
                    ? "volume set to " + pct + "%"
                    : "volume set API returned " +
                      afterPct +
                      "% (target " +
                      pct +
                      "%)"
            );
            result.put("method", "AudioManager.setStreamVolume");
            JSONObject verification = new JSONObject();
            verification.put("before", beforePct);
            verification.put("after", afterPct);
            verification.put("target", pct);
            verification.put("verified", verified);
            result.put("verification", verification);
            return ok(result);
        } catch (RuntimeException failure) {
            return error("Volume update failed: " + failure.getMessage());
        }
    }

    private static JSONObject setBrightness(
        Context context,
        JSONObject payload
    ) throws JSONException {
        int pct = requirePercent(payload, "percent");
        if (pct < 0) {
            return error("'percent' must be an integer between 0 and 100");
        }
        int level = Math.max(
            1,
            Math.min(255, Math.round((pct * 255.0f) / 100.0f))
        );
        int beforeLevel = Settings.System.getInt(
            context.getContentResolver(),
            Settings.System.SCREEN_BRIGHTNESS,
            -1
        );
        DevicePolicyManager dpm = context.getSystemService(
            DevicePolicyManager.class
        );
        ComponentName admin = HomepotDeviceAdminReceiver.component(context);
        boolean deviceOwner =
            dpm != null && dpm.isDeviceOwnerApp(context.getPackageName());
        String method;
        try {
            if (
                deviceOwner &&
                Build.VERSION.SDK_INT >= Build.VERSION_CODES.P
            ) {
                dpm.setSystemSetting(
                    admin,
                    Settings.System.SCREEN_BRIGHTNESS_MODE,
                    String.valueOf(Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL)
                );
                dpm.setSystemSetting(
                    admin,
                    Settings.System.SCREEN_BRIGHTNESS,
                    String.valueOf(level)
                );
                method = "DevicePolicyManager.setSystemSetting";
            } else if (Settings.System.canWrite(context)) {
                Settings.System.putInt(
                    context.getContentResolver(),
                    Settings.System.SCREEN_BRIGHTNESS_MODE,
                    Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL
                );
                boolean written = Settings.System.putInt(
                    context.getContentResolver(),
                    Settings.System.SCREEN_BRIGHTNESS,
                    level
                );
                if (!written) {
                    return error("Brightness update was rejected");
                }
                method = "Settings.System.putInt";
            } else if (deviceOwner) {
                return error(
                    "Brightness needs Android 9 or newer for the device " +
                    "owner setting API, or 'Modify system settings' access."
                );
            } else {
                return error(
                    "Brightness needs HOMEPOT Agent to be the device owner " +
                    "or have 'Modify system settings' access."
                );
            }
        } catch (SecurityException failure) {
            return error("Brightness update failed: " + failure.getMessage());
        }
        int afterLevel = Settings.System.getInt(
            context.getContentResolver(),
            Settings.System.SCREEN_BRIGHTNESS,
            -1
        );
        int beforePct = levelToPercent(beforeLevel);
        int afterPct = levelToPercent(afterLevel);
        boolean verified = afterLevel == level;
        JSONObject result = new JSONObject();
        result.put("status", verified ? "applied" : "failed");
        result.put(
            "message",
            verified
                ? "brightness set to " + pct + "%"
                : "brightness set API returned " +
                  afterPct +
                  "% (target " +
                  pct +
                  "%)"
        );
        result.put("method", method);
        JSONObject verification = new JSONObject();
        verification.put(
            "before",
            beforePct < 0 ? JSONObject.NULL : beforePct
        );
        verification.put(
            "after",
            afterPct < 0 ? JSONObject.NULL : afterPct
        );
        verification.put("target", pct);
        verification.put("verified", verified);
        result.put("verification", verification);
        return ok(result);
    }

    private static JSONObject setScreenLockPolicy(
        Context context,
        JSONObject payload
    ) throws JSONException {
        DevicePolicyManager dpm = context.getSystemService(
            DevicePolicyManager.class
        );
        if (dpm == null) {
            return error("Device policy service is unavailable");
        }
        boolean hasTimeout =
            payload.has("timeout_minutes") &&
            !payload.isNull("timeout_minutes");
        boolean hasPassword =
            payload.has("require_password") &&
            !payload.isNull("require_password");
        if (!hasTimeout && !hasPassword) {
            return error(
                "at least one of timeout_minutes or require_password must " +
                "be provided"
            );
        }
        int timeoutMinutes = -1;
        if (hasTimeout) {
            Object raw = payload.opt("timeout_minutes");
            if (!(raw instanceof Number)) {
                return error("timeout_minutes must be an integer");
            }
            timeoutMinutes = ((Number) raw).intValue();
            if (timeoutMinutes < 0 || timeoutMinutes > 1440) {
                return error(
                    "timeout_minutes must be between 0 and 1440"
                );
            }
        }
        boolean requirePassword =
            hasPassword && payload.optBoolean("require_password", false);
        ComponentName admin = HomepotDeviceAdminReceiver.component(context);
        String adminError = requireDeviceAdmin(
            context,
            dpm,
            admin,
            "Screen lock policy",
            "apply screen-lock policies"
        );
        if (adminError != null) {
            return error(adminError);
        }
        if (hasPassword) {
            String ownerError = requireDeviceOwner(
                context,
                dpm,
                "Screen lock password policy"
            );
            if (ownerError != null) {
                return error(ownerError);
            }
        }
        try {
            JSONObject result = new JSONObject();
            if (hasTimeout) {
                long timeMs = timeoutMinutes * 60_000L;
                dpm.setMaximumTimeToLock(admin, timeMs);
                result.put("timeout_minutes", timeoutMinutes);
                result.put(
                    "maximum_time_to_lock_ms",
                    dpm.getMaximumTimeToLock(admin)
                );
                result.put(
                    "timeout_method",
                    "DevicePolicyManager.setMaximumTimeToLock"
                );
            }
            if (hasPassword) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    int complexity = requirePassword
                        ? DevicePolicyManager.PASSWORD_COMPLEXITY_LOW
                        : DevicePolicyManager.PASSWORD_COMPLEXITY_NONE;
                    dpm.setRequiredPasswordComplexity(complexity);
                    result.put(
                        "password_complexity",
                        dpm.getRequiredPasswordComplexity()
                    );
                    result.put(
                        "password_method",
                        "DevicePolicyManager.setRequiredPasswordComplexity"
                    );
                } else {
                    int quality = requirePassword
                        ? DevicePolicyManager.PASSWORD_QUALITY_SOMETHING
                        : DevicePolicyManager.PASSWORD_QUALITY_UNSPECIFIED;
                    dpm.setPasswordQuality(admin, quality);
                    result.put(
                        "password_quality",
                        dpm.getPasswordQuality(admin)
                    );
                    result.put(
                        "password_method",
                        "DevicePolicyManager.setPasswordQuality"
                    );
                }
                result.put("require_password", requirePassword);
            }
            result.put(
                "method",
                "DevicePolicyManager screen lock policy"
            );
            return ok(result);
        } catch (SecurityException failure) {
            return error(
                "Screen lock policy failed: " + failure.getMessage()
            );
        }
    }

    private static Map<String, String> launchableApps(Context context) {
        Map<String, String> apps = new LinkedHashMap<>();
        PackageManager pm = context.getPackageManager();
        Intent launcher = new Intent(Intent.ACTION_MAIN);
        launcher.addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> activities = pm.queryIntentActivities(launcher, 0);
        for (ResolveInfo info : activities) {
            if (info.activityInfo == null) {
                continue;
            }
            String packageName = info.activityInfo.packageName;
            if (packageName == null || apps.containsKey(packageName)) {
                continue;
            }
            CharSequence label = info.loadLabel(pm);
            apps.put(
                packageName,
                label == null ? packageName : label.toString()
            );
        }
        return apps;
    }

    private static boolean looksLikePackageName(String value) {
        return value != null && value.matches("[A-Za-z0-9_]+(\\.[A-Za-z0-9_]+)+");
    }

    private static String resolvePackage(
        Context context,
        Map<String, String> launchable,
        String requested
    ) {
        if (requested == null) {
            return null;
        }
        String value = requested.trim();
        if (value.isEmpty()) {
            return null;
        }
        for (String pkg : launchable.keySet()) {
            if (pkg.equalsIgnoreCase(value)) {
                return pkg;
            }
        }
        if (looksLikePackageName(value)) {
            return value;
        }
        for (Map.Entry<String, String> entry : launchable.entrySet()) {
            if (entry.getValue().equalsIgnoreCase(value)) {
                return entry.getKey();
            }
        }
        return null;
    }

    private static String firstNonEmpty(JSONObject obj, String... keys) {
        if (obj == null) {
            return null;
        }
        for (String key : keys) {
            String value = stringValue(obj, key, "").trim();
            if (!value.isEmpty()) {
                return value;
            }
        }
        return null;
    }

    private static Set<String> protectedPackages(Context context) {
        Set<String> packages = new HashSet<>();
        packages.add(context.getPackageName());
        packages.add("com.android.systemui");
        try {
            PackageManager pm = context.getPackageManager();
            Intent home = new Intent(Intent.ACTION_MAIN);
            home.addCategory(Intent.CATEGORY_HOME);
            ResolveInfo resolve = pm.resolveActivity(
                home,
                PackageManager.MATCH_DEFAULT_ONLY
            );
            if (
                resolve != null &&
                resolve.activityInfo != null &&
                resolve.activityInfo.packageName != null
            ) {
                packages.add(resolve.activityInfo.packageName);
            }
        } catch (RuntimeException ignored) {
            // Best-effort protection list; own package is always protected.
        }
        return packages;
    }

    private static String joinPackages(Iterable<String> packages) {
        StringBuilder builder = new StringBuilder();
        for (String pkg : packages) {
            if (builder.length() > 0) {
                builder.append(", ");
            }
            builder.append(pkg);
        }
        return builder.toString();
    }

    private static Set<String> readManagedHidden(Context context) {
        SharedPreferences prefs = context.getSharedPreferences(
            "homepot_device_policy",
            Context.MODE_PRIVATE
        );
        Set<String> stored = prefs.getStringSet(
            "hidden_packages",
            null
        );
        return stored == null
            ? new HashSet<String>()
            : new HashSet<String>(stored);
    }

    private static void writeManagedHidden(
        Context context,
        Set<String> packages
    ) {
        SharedPreferences prefs = context.getSharedPreferences(
            "homepot_device_policy",
            Context.MODE_PRIVATE
        );
        prefs
            .edit()
            .putStringSet(
                "hidden_packages",
                new HashSet<String>(packages)
            )
            .apply();
    }

    private static boolean isHidden(
        DevicePolicyManager dpm,
        ComponentName admin,
        String packageName
    ) {
        try {
            return dpm.isApplicationHidden(admin, packageName);
        } catch (RuntimeException ignored) {
            return false;
        }
    }

    private static JSONObject setAppPolicy(
        Context context,
        JSONObject payload
    ) throws JSONException {
        DevicePolicyManager dpm = context.getSystemService(
            DevicePolicyManager.class
        );
        if (dpm == null) {
            return error("Device policy service is unavailable");
        }
        String ownerError = requireDeviceOwner(
            context,
            dpm,
            "App policy"
        );
        if (ownerError != null) {
            return error(ownerError);
        }
        String mode = payload
            .optString("mode", "blocklist")
            .trim()
            .toLowerCase(Locale.ROOT);
        if (!"blocklist".equals(mode) && !"allowlist".equals(mode)) {
            return error(
                "mode must be 'blocklist' or 'allowlist', got '" + mode + "'"
            );
        }
        JSONArray apps = payload.optJSONArray("apps");
        if (apps == null || apps.length() == 0) {
            return error("apps must be a non-empty list");
        }
        Map<String, String> launchable = launchableApps(context);
        Set<String> requested = new LinkedHashSet<>();
        List<String> unresolved = new ArrayList<>();
        for (int i = 0; i < apps.length(); i++) {
            Object entry = apps.get(i);
            String packageName = null;
            String requestedName = null;
            if (entry instanceof JSONObject) {
                JSONObject obj = (JSONObject) entry;
                packageName = firstNonEmpty(obj, "package");
                if (packageName == null) {
                    requestedName = firstNonEmpty(
                        obj,
                        "name",
                        "process"
                    );
                }
            } else if (entry instanceof String) {
                requestedName = ((String) entry).trim();
                if (requestedName.isEmpty()) {
                    requestedName = null;
                }
            }
            if (packageName != null) {
                String resolved = resolvePackage(
                    context,
                    launchable,
                    packageName
                );
                if (resolved == null) {
                    unresolved.add(packageName);
                } else {
                    requested.add(resolved);
                }
            } else if (requestedName != null) {
                String resolved = resolvePackage(
                    context,
                    launchable,
                    requestedName
                );
                if (resolved == null) {
                    unresolved.add(requestedName);
                } else {
                    requested.add(resolved);
                }
            } else {
                unresolved.add("(empty app entry)");
            }
        }
        if (!unresolved.isEmpty()) {
            return error(
                "Unknown Android app(s): " +
                joinPackages(unresolved) +
                ". Use package names from List Installed Programs."
            );
        }

        Set<String> desired = new LinkedHashSet<>();
        if ("blocklist".equals(mode)) {
            desired.addAll(requested);
        } else {
            Set<String> allowed = new HashSet<>(requested);
            PackageManager pm = context.getPackageManager();
            for (String pkg : launchable.keySet()) {
                if (allowed.contains(pkg)) {
                    continue;
                }
                if (pkg.equals(context.getPackageName())) {
                    continue;
                }
                try {
                    ApplicationInfo info = pm.getApplicationInfo(pkg, 0);
                    if ((info.flags & ApplicationInfo.FLAG_SYSTEM) != 0) {
                        continue;
                    }
                } catch (PackageManager.NameNotFoundException missing) {
                    continue;
                }
                desired.add(pkg);
            }
        }
        Set<String> protectedSet = protectedPackages(context);
        Set<String> refused = new LinkedHashSet<>();
        for (String pkg : desired) {
            if (protectedSet.contains(pkg)) {
                refused.add(pkg);
            }
        }
        if (!refused.isEmpty()) {
            return error(
                "Refusing to hide protected package(s): " +
                joinPackages(refused)
            );
        }

        ComponentName admin = HomepotDeviceAdminReceiver.component(context);
        Set<String> previouslyHidden = readManagedHidden(context);
        Set<String> failed = new LinkedHashSet<>();
        List<String> hidden = new ArrayList<>();
        List<String> unhidden = new ArrayList<>();
        Set<String> managedNow = new HashSet<>();

        for (String pkg : previouslyHidden) {
            if (desired.contains(pkg)) {
                continue;
            }
            try {
                dpm.setApplicationHidden(admin, pkg, false);
            } catch (RuntimeException failure) {
                Log.w(
                    TAG,
                    "Unhide " + pkg + " failed: " + failure.getMessage()
                );
            }
            if (isHidden(dpm, admin, pkg)) {
                failed.add(pkg);
                managedNow.add(pkg);
            } else {
                unhidden.add(pkg);
            }
        }

        for (String pkg : desired) {
            if (!isHidden(dpm, admin, pkg)) {
                try {
                    dpm.setApplicationHidden(admin, pkg, true);
                } catch (RuntimeException failure) {
                    Log.w(
                        TAG,
                        "Hide " + pkg + " failed: " + failure.getMessage()
                    );
                }
            }
            if (isHidden(dpm, admin, pkg)) {
                hidden.add(pkg);
                managedNow.add(pkg);
            } else {
                failed.add(pkg);
            }
        }
        writeManagedHidden(context, managedNow);

        JSONObject result = new JSONObject();
        result.put("mode", mode);
        result.put("hidden", toJsonArray(hidden));
        result.put("unhidden", toJsonArray(unhidden));
        result.put("failed", toJsonArray(failed));
        result.put("hidden_count", hidden.size());
        result.put("managed_count", managedNow.size());
        result.put(
            "scope",
            "allowlist".equals(mode)
                ? "non_system_user_apps"
                : "requested_packages"
        );
        result.put(
            "method",
            "DevicePolicyManager.setApplicationHidden"
        );
        return ok(result);
    }

    private static JSONArray toJsonArray(Iterable<String> values) {
        JSONArray array = new JSONArray();
        for (String value : values) {
            array.put(value);
        }
        return array;
    }

    private static JSONObject startProgram(
        Context context,
        JSONObject payload
    ) throws JSONException {
        String target = stringValue(payload, "package", "").trim();
        if (target.isEmpty()) {
            return error("'package' is required on Android");
        }
        DevicePolicyManager dpm = context.getSystemService(
            DevicePolicyManager.class
        );
        String ownerError = requireDeviceOwner(
            context,
            dpm,
            "Starting apps remotely"
        );
        if (ownerError != null) {
            return error(ownerError);
        }
        Map<String, String> launchable = launchableApps(context);
        String pkg = resolvePackage(context, launchable, target);
        if (pkg == null) {
            return error("Android app not found: " + target);
        }
        ComponentName admin = HomepotDeviceAdminReceiver.component(context);
        try {
            if (dpm.isPackageSuspended(admin, pkg)) {
                dpm.setPackagesSuspended(
                    admin,
                    new String[] { pkg },
                    false
                );
            }
        } catch (Exception ignored) {
            // Package was not suspended or is not visible to this app.
        }
        PackageManager pm = context.getPackageManager();
        Intent launch = pm.getLaunchIntentForPackage(pkg);
        if (launch == null) {
            return error("App has no launchable activity: " + pkg);
        }
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            context.startActivity(launch);
        } catch (RuntimeException failure) {
            return error(
                "Unable to launch " + pkg + ": " + failure.getMessage()
            );
        }
        JSONObject result = new JSONObject();
        result.put("message", "application launched");
        result.put("package", pkg);
        result.put("method", "PackageManager launch intent");
        return ok(result);
    }

    private static JSONObject stopProgram(
        Context context,
        JSONObject payload
    ) throws JSONException {
        String target = stringValue(payload, "package", "").trim();
        if (target.isEmpty()) {
            return error("'package' is required on Android");
        }
        DevicePolicyManager dpm = context.getSystemService(
            DevicePolicyManager.class
        );
        String ownerError = requireDeviceOwner(
            context,
            dpm,
            "Stopping apps remotely"
        );
        if (ownerError != null) {
            return error(ownerError);
        }
        Map<String, String> launchable = launchableApps(context);
        String pkg = resolvePackage(context, launchable, target);
        if (pkg == null) {
            return error("Android app not found: " + target);
        }
        if (pkg.equals(context.getPackageName())) {
            return error(
                "Refusing to stop HOMEPOT Agent itself; use Restart Agent."
            );
        }
        ComponentName admin = HomepotDeviceAdminReceiver.component(context);
        try {
            String[] failed = dpm.setPackagesSuspended(
                admin,
                new String[] { pkg },
                true
            );
            if (failed != null && failed.length > 0) {
                return error(
                    "Android refused to suspend " +
                    pkg +
                    " (the OS protects this app or it is already stopped)."
                );
            }
        } catch (RuntimeException failure) {
            return error(
                "Unable to stop " + pkg + ": " + failure.getMessage()
            );
        }
        JSONObject result = new JSONObject();
        result.put("message", "application suspended");
        result.put("package", pkg);
        result.put(
            "method",
            "DevicePolicyManager.setPackagesSuspended"
        );
        result.put("suspended", true);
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
            // Auto-open the system settings so the user can grant the
            // "Allow Install unknown apps" permission.
            try {
                Intent settingsIntent;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    settingsIntent = new Intent(
                        Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES
                    );
                    settingsIntent.setData(
                        Uri.parse("package:" + context.getPackageName())
                    );
                } else {
                    settingsIntent = new Intent(Settings.ACTION_SECURITY_SETTINGS);
                }
                settingsIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                context.startActivity(settingsIntent);
            } catch (RuntimeException ignored) {
                // Best-effort; fall through to the error message.
            }
            return error(
                "Allow Install unknown apps for HOMEPOT Agent before " +
                (rollback ? "rollback" : "updating") +
                " (settings opened)"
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
