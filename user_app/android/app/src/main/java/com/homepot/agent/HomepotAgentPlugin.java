package com.homepot.agent;

import android.Manifest;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Capacitor bridge for the embedded Python agent runtime.
 *
 * <p>Exposes start, stop, status, and cleanup for the foreground-service-owned
 * runtime. Status payloads never include the API key or push token.
 */
@CapacitorPlugin(
    name = "HomepotAgent",
    permissions = {
        @Permission(
            alias = "notifications",
            strings = { Manifest.permission.POST_NOTIFICATIONS }
        )
    }
)
public class HomepotAgentPlugin extends Plugin {

    private AgentRuntimeManager.Listener runtimeListener;
    private AgentRuntimeManager listenerManager;

    @Override
    public void load() {
        super.load();
        registerRuntimeListener();
    }

    @Override
    protected void handleOnDestroy() {
        if (listenerManager != null && runtimeListener != null) {
            listenerManager.removeListener(runtimeListener);
        }
        listenerManager = null;
        runtimeListener = null;
        super.handleOnDestroy();
    }

    @Override
    protected void handleOnResume() {
        super.handleOnResume();
        Context context = getContext();
        if (context != null) {
            AgentRuntimeManager.get(context).setAppForeground(true);
        }
    }

    @Override
    protected void handleOnPause() {
        Context context = getContext();
        if (context != null) {
            AgentRuntimeManager.get(context).setAppForeground(false);
        }
        super.handleOnPause();
    }

    private void registerRuntimeListener() {
        Context context = getContext();
        if (context == null) {
            return;
        }
        AgentRuntimeManager manager = AgentRuntimeManager.get(context);
        if (runtimeListener == null) {
            runtimeListener = new AgentRuntimeManager.Listener() {
                @Override
                public void onStatusChanged(AgentStatus status) {
                    notifyListeners("statusChanged", statusToJSObject(status));
                }

                @Override
                public void onEvent(String event, String payloadJson) {
                    notifyBridgeEvent(event, payloadJson);
                }

                @Override
                public void onUnpaired() {
                    JSObject data = new JSObject();
                    data.put("unpaired", true);
                    notifyListeners("deviceUnpaired", data);
                }
            };
        }
        listenerManager = manager;
        manager.addListener(runtimeListener);
    }

    /** Start the foreground service and embedded runtime (provisioned only). */
    @PluginMethod
    public void start(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        if (
            Build.VERSION.SDK_INT >= 33 &&
            getPermissionState("notifications") != PermissionState.GRANTED
        ) {
            requestPermissionForAlias(
                "notifications",
                call,
                "notificationPermissionCallback"
            );
            return;
        }
        resolveStart(call, context);
    }

    @PermissionCallback
    private void notificationPermissionCallback(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        resolveStart(call, context);
    }

    private void resolveStart(PluginCall call, Context context) {
        try {
            registerRuntimeListener();
            call.resolve(startAgent(context));
        } catch (RuntimeException error) {
            call.reject("Unable to start embedded agent", error);
        }
    }

    /** Stop the runtime without clearing credentials. */
    @PluginMethod
    public void stop(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        try {
            call.resolve(stopAgent(context));
        } catch (RuntimeException error) {
            call.reject("Unable to stop embedded agent", error);
        }
    }

    /** Return the current runtime status. */
    @PluginMethod
    public void status(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        call.resolve(statusAgent(context));
    }

    /** Stop the runtime and clear credentials/local state (local unpair). */
    @PluginMethod
    public void cleanup(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        AgentRuntimeManager manager = AgentRuntimeManager.get(context);
        Handler mainHandler = new Handler(Looper.getMainLooper());
        manager.cleanup((success, errorMessage) -> {
            mainHandler.post(() -> {
                if (success) {
                    AppEventLog.info(
                        context,
                        "unpair",
                        "Local credentials and agent state cleared"
                    );
                    call.resolve(statusToJSObject(manager.getStatus()));
                } else {
                    AppEventLog.warning(
                        context,
                        "unpair",
                        "Local cleanup failed: " +
                        (errorMessage != null
                            ? errorMessage
                            : "unknown error")
                    );
                    call.reject(
                        errorMessage != null
                            ? errorMessage
                            : "Unable to clean up embedded agent"
                    );
                }
            });
        });
    }

    /** Return recent native application events for the User App Logs page. */
    @PluginMethod
    public void getRecentLogs(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        int limit = call.getInt("limit", AppEventLog.DEFAULT_LIMIT);
        JSArray logs = new JSArray();
        for (JSONObject entry : AppEventLog.readRecent(context, limit)) {
            JSObject item = new JSObject();
            item.put("id", entry.optString("id", ""));
            item.put("timestamp", entry.optString("timestamp", ""));
            item.put("level", entry.optString("level", "info"));
            item.put("category", entry.optString("category", "application"));
            item.put("message", entry.optString("message", ""));
            logs.put(item);
        }
        JSObject result = new JSObject();
        result.put("logs", logs);
        call.resolve(result);
    }

    /** Record one native application event from the WebView UI. */
    @PluginMethod
    public void recordAppEvent(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        AppEventLog.record(
            context,
            call.getString("level", "info"),
            call.getString("category", "application"),
            call.getString("message", "")
        );
        JSObject result = new JSObject();
        result.put("recorded", true);
        call.resolve(result);
    }

    /** Read one decrypted value from the Keystore-backed native store. */
    @PluginMethod
    public void secureGet(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        String key = call.getString("key");
        if (key == null || key.trim().isEmpty()) {
            call.reject("key is required");
            return;
        }
        try {
            String value = new AgentConfigStore(context).getValue(key);
            JSObject result = new JSObject();
            result.put("value", value == null ? JSONObject.NULL : value);
            call.resolve(result);
        } catch (RuntimeException error) {
            call.reject("Unable to read secure storage", error);
        }
    }

    /** Write one or more plaintext values; native storage encrypts at rest. */
    @PluginMethod
    public void secureSetMany(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        JSObject values = call.getObject("values");
        if (values == null) {
            call.reject("values is required");
            return;
        }
        try {
            new AgentConfigStore(context).setValues(values);
            call.resolve();
        } catch (RuntimeException error) {
            call.reject("Unable to write secure storage", error);
        }
    }

    /** Remove stored keys from the Keystore-backed native store. */
    @PluginMethod
    public void secureRemove(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        JSArray keysArray = call.getArray("keys");
        if (keysArray == null) {
            call.reject("keys is required");
            return;
        }
        List<String> keys = new ArrayList<>();
        for (int i = 0; i < keysArray.length(); i++) {
            Object item = keysArray.opt(i);
            if (item instanceof String && !((String) item).isEmpty()) {
                keys.add((String) item);
            }
        }
        try {
            new AgentConfigStore(context).removeKeys(keys);
            call.resolve();
        } catch (RuntimeException error) {
            call.reject("Unable to remove secure storage keys", error);
        }
    }

    /** Return every key name persisted in the native store. */
    @PluginMethod
    public void secureKeys(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        try {
            JSArray keysArray = new JSArray();
            for (String key : new AgentConfigStore(context).getKeys()) {
                keysArray.put(key);
            }
            JSObject result = new JSObject();
            result.put("keys", keysArray);
            call.resolve(result);
        } catch (RuntimeException error) {
            call.reject("Unable to list secure storage keys", error);
        }
    }

    /** Check the update feed without downloading or installing an APK. */
    @PluginMethod
    public void checkAppUpdate(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        final Context appContext = context.getApplicationContext();
        Thread worker = new Thread(() -> {
            JSObject result = new JSObject();
            String version = null;
            try {
                String current = ApkUpdateManager.currentVersionName(appContext);
                result.put("currentVersion", current);
                AgentConfigStore store = new AgentConfigStore(appContext);
                String feedUrl = ApkUpdateFeed.feedUrl(
                    store.getBackendUrl(),
                    false
                );
                String yaml = ApkUpdateManager.fetchText(feedUrl);
                ApkUpdateFeed feed = ApkUpdateFeed.parse(yaml, feedUrl);
                version = feed.version;
                if (feed.isNewerThan(current)) {
                    result.put("status", "available");
                    result.put("version", version);
                    result.put("message", "");
                } else {
                    result.put("status", "up-to-date");
                    result.put("version", JSONObject.NULL);
                    result.put("message", "");
                }
            } catch (Throwable error) {
                String detail = error.getMessage();
                if (detail == null || detail.trim().isEmpty()) {
                    detail = "Unable to check for updates";
                }
                result.put("status", "error");
                result.put(
                    "version",
                    version == null ? JSONObject.NULL : version
                );
                result.put("message", detail);
            }
            new Handler(Looper.getMainLooper()).post(() -> call.resolve(result));
        }, "homepot-update-check");
        worker.setDaemon(true);
        worker.start();
    }

    /** Start a native Android APK update (download, verify, confirm install). */
    @PluginMethod
    public void startAppUpdate(PluginCall call) {
        startNativeAppUpdate(call);
    }

    private void startNativeAppUpdate(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        if (!context.getPackageManager().canRequestPackageInstalls()) {
            // Auto-open the system settings so the user can grant the
            // "Allow Install unknown apps" permission.
            try {
                context.startActivity(unknownAppsSettingsIntent(context));
            } catch (RuntimeException ignored) {
                // Best-effort; fall through to the rejection.
            }
            call.reject(
                "Allow Install unknown apps for HOMEPOT Agent before updating " +
                "(settings opened)"
            );
            return;
        }
        if (!AgentRuntimeManager.get(context).startApkUpdate(false, "")) {
            call.reject("An app update is already in progress");
            return;
        }
        JSObject result = new JSObject();
        result.put("started", true);
        result.put("mode", "update");
        call.resolve(result);
    }

    /** Open the system battery-optimization settings list for user choice. */
    @PluginMethod
    public void openBatteryOptimizationSettings(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        try {
            context.startActivity(batteryOptimizationSettingsIntent());
            JSObject result = new JSObject();
            result.put("opened", true);
            call.resolve(result);
        } catch (RuntimeException error) {
            call.reject("Unable to open battery optimization settings", error);
        }
    }

    /** Open the system "Allow Install unknown apps" settings for HOMEPOT Agent. */
    @PluginMethod
    public void openUnknownAppsSettings(PluginCall call) {
        Context context = getContext();
        if (context == null) {
            call.reject("Capacitor context is not available");
            return;
        }
        try {
            context.startActivity(unknownAppsSettingsIntent(context));
            JSObject result = new JSObject();
            result.put("opened", true);
            call.resolve(result);
        } catch (RuntimeException error) {
            call.reject("Unable to open unknown apps settings", error);
        }
    }

    static Intent unknownAppsSettingsIntent(Context context) {
        Intent intent;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            intent = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES);
            intent.setData(Uri.parse("package:" + context.getPackageName()));
        } else {
            intent = new Intent(Settings.ACTION_SECURITY_SETTINGS);
        }
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return intent;
    }

    static Intent batteryOptimizationSettingsIntent() {
        Intent intent = new Intent(
            Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS
        );
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return intent;
    }

    /** Returns runtime verification JSON from the embedded Python runtime. */
    @PluginMethod
    public void pythonInfo(PluginCall call) {
        try {
            Context context = getContext();
            if (context == null) {
                call.reject("Capacitor context is not available");
                return;
            }
            String info = AgentRuntimeManager.get(context).pythonInfo();
            call.resolve(new JSObject().put("info", info));
        } catch (RuntimeException error) {
            call.reject("Embedded Python runtime verification failed", error);
        }
    }

    /** Runtime verification JSON for tests/status without loading Python in the UI process. */
    static String pythonInfoJson(Context context) {
        return AgentRuntimeManager.get(context).pythonInfo();
    }

    static JSObject startAgent(Context context) {
        AgentRuntimeManager manager = AgentRuntimeManager.get(context);
        if (!manager.start()) {
            throw new IllegalStateException("Device is not provisioned");
        }
        try {
            manager.setAgentEnabled(true);
            HomepotAgentService.start(context);
        } catch (RuntimeException error) {
            manager.setAgentEnabledBestEffort(false);
            manager.stop();
            throw error;
        }
        return statusToJSObject(manager.getStatus());
    }

    static JSObject stopAgent(Context context) {
        AgentRuntimeManager manager = AgentRuntimeManager.get(context);
        RuntimeException persistenceError = null;
        try {
            manager.setAgentEnabled(false);
        } catch (RuntimeException error) {
            persistenceError = error;
        }
        manager.stop();
        HomepotAgentService.stop(context);
        if (persistenceError != null) {
            throw new IllegalStateException(
                "Unable to persist agent stop state",
                persistenceError
            );
        }
        return statusToJSObject(manager.getStatus());
    }

    static JSObject statusAgent(Context context) {
        return statusToJSObject(AgentRuntimeManager.get(context).getStatus());
    }

    static JSObject cleanupAgent(Context context) {
        AgentRuntimeManager manager = AgentRuntimeManager.get(context);
        CountDownLatch latch = new CountDownLatch(1);
        boolean[] success = new boolean[] { false };
        String[] errorMessage = new String[] { null };
        manager.cleanup((cleaned, message) -> {
            success[0] = cleaned;
            errorMessage[0] = message;
            latch.countDown();
        });
        try {
            if (
                !latch.await(
                    manager.cleanupResponseTimeoutMs(),
                    TimeUnit.MILLISECONDS
                )
            ) {
                throw new IllegalStateException("Agent cleanup timed out");
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(
                "Agent cleanup was interrupted",
                interrupted
            );
        }
        if (!success[0]) {
            throw new IllegalStateException(
                errorMessage[0] != null
                    ? errorMessage[0]
                    : "Agent cleanup failed"
            );
        }
        long deadline = System.currentTimeMillis() + 5_000L;
        while (
            HomepotAgentService.isServiceRunning(context) &&
            System.currentTimeMillis() < deadline
        ) {
            try {
                Thread.sleep(50L);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                break;
            }
        }
        return statusToJSObject(manager.getStatus());
    }

    static JSObject statusToJSObject(AgentStatus status) {
        JSObject data = new JSObject();
        data.put("state", status.state);
        data.put("running", status.running);
        data.put("runtimeVersion", status.runtimeVersion);
        data.put("osDetails", status.osDetails);
        data.put(
            "lastHeartbeat",
            status.lastHeartbeat == null ? JSONObject.NULL : status.lastHeartbeat
        );
        data.put(
            "lastBackendError",
            status.lastBackendError == null
                ? JSONObject.NULL
                : status.lastBackendError
        );
        data.put("localHealth", status.localHealth);
        data.put("backendReachability", status.backendReachability);
        data.put(
            "lastRuntimeError",
            status.lastRuntimeError == null
                ? JSONObject.NULL
                : status.lastRuntimeError
        );
        data.put("restartCount", status.restartCount);
        data.put("pushTokenPresent", status.pushTokenPresent);
        data.put("pushAvailable", status.pushAvailable);
        data.put("pushChannel", status.pushChannel);
        data.put("pollingFallback", status.pollingFallback);
        data.put(
            "batteryOptimizationIgnored",
            status.batteryOptimizationIgnored
        );
        data.put("provisioned", status.provisioned);
        data.put(
            "deviceId",
            status.deviceId == null ? JSONObject.NULL : status.deviceId
        );
        data.put(
            "siteId",
            status.siteId == null ? JSONObject.NULL : status.siteId
        );
        data.put("unpaired", status.unpaired);
        data.put("notificationPermission", status.notificationPermission);
        data.put("rollbackSupported", status.rollbackSupported);
        return data;
    }

    private void notifyBridgeEvent(String event, String payloadJson) {
        if ("status_changed".equals(event)) {
            return;
        }
        String pluginEvent = "agentEvent";
        if ("lifecycle_changed".equals(event)) {
            pluginEvent = "lifecycleChanged";
        } else if ("notify_user".equals(event)) {
            pluginEvent = "notifyUser";
        } else if (
            "update_app_requested".equals(event) ||
            "rollback_app_requested".equals(event)
        ) {
            pluginEvent = "appActionRequested";
        } else if ("token_refresh_needed".equals(event)) {
            pluginEvent = "tokenRefreshNeeded";
        } else if ("agentError".equals(event)) {
            pluginEvent = "agentError";
        } else if ("pushWakeup".equals(event)) {
            pluginEvent = "pushWakeup";
        } else if ("appUpdateStatus".equals(event)) {
            pluginEvent = "appUpdateStatus";
        }
        JSObject data = new JSObject();
        data.put("event", event);
        if (payloadJson != null && !payloadJson.isEmpty()) {
            try {
                data.put("payload", new JSONObject(payloadJson));
            } catch (JSONException error) {
                data.put("payload", payloadJson);
            }
        }
        notifyListeners(pluginEvent, data);
    }

}
