package com.homepot.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.os.BatteryManager;
import android.os.Build;
import android.os.ParcelFileDescriptor;
import android.provider.Settings;
import android.service.notification.StatusBarNotification;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebView;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import com.getcapacitor.JSObject;
import java.io.File;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;

/** Instrumented lifecycle checks for the embedded Android agent service. */
@RunWith(AndroidJUnit4.class)
public class AgentLifecycleTest {

    private static final String PACKAGE_NAME = "com.homepot.agent";
    private static final String PREFS_NAME = "CapacitorStorage";
    private static final String TEST_DEVICE_ID = "android-device-test-1";
    private static final String TEST_SITE_ID = "site-android-test-1";

    private Context context;

    @Before
    public void setUp() throws Exception {
        context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        stopAndWait();
        clearAllPrefs();
        grantNotificationPermission();
    }

    @After
    public void tearDown() throws Exception {
        stopAndWait();
        clearAllPrefs();
    }

    @Test
    public void manifestDeclaresForegroundServiceAndPermissions() throws Exception {
        PackageManager pm = context.getPackageManager();
        PackageInfo info = pm.getPackageInfo(
            PACKAGE_NAME,
            PackageManager.GET_PERMISSIONS |
            PackageManager.GET_SERVICES |
            PackageManager.GET_RECEIVERS |
            PackageManager.GET_PROVIDERS
        );
        List<String> requested = Arrays.asList(info.requestedPermissions);
        for (String permission : new String[] {
            Manifest.permission.INTERNET,
            Manifest.permission.ACCESS_NETWORK_STATE,
            Manifest.permission.MODIFY_AUDIO_SETTINGS,
            Manifest.permission.FOREGROUND_SERVICE,
            Manifest.permission.FOREGROUND_SERVICE_SPECIAL_USE,
            Manifest.permission.POST_NOTIFICATIONS,
            Manifest.permission.RECEIVE_BOOT_COMPLETED,
            Manifest.permission.REQUEST_INSTALL_PACKAGES,
            Manifest.permission.WAKE_LOCK,
            "com.google.android.c2dm.permission.RECEIVE",
        }) {
            assertTrue(
                "Missing permission: " + permission,
                requested.contains(permission)
            );
        }
        ServiceInfo service = null;
        ServiceInfo messagingService = null;
        ServiceInfo retryService = null;
        if (info.services != null) {
            for (ServiceInfo candidate : info.services) {
                if (HomepotAgentService.class.getName().equals(candidate.name)) {
                    service = candidate;
                }
                if (
                    HomepotFirebaseMessagingService.class
                        .getName()
                        .equals(candidate.name)
                ) {
                    messagingService = candidate;
                }
                if (
                    ApkResultRetryService.class
                        .getName()
                        .equals(candidate.name)
                ) {
                    retryService = candidate;
                }
            }
        }
        assertNotNull("HomepotAgentService not declared", service);
        assertFalse("Agent service must not be exported", service.exported);
        assertEquals(
            "Agent service must run in the :agent process",
            PACKAGE_NAME + ":agent",
            service.processName
        );
        assertNotNull(
            "HomepotFirebaseMessagingService not declared",
            messagingService
        );
        assertFalse(
            "FCM service must not be exported",
            messagingService.exported
        );
        assertNotNull(
            "ApkResultRetryService not declared",
            retryService
        );
        assertEquals(
            "JobService must be protected by BIND_JOB_SERVICE",
            "android.permission.BIND_JOB_SERVICE",
            retryService.permission
        );
        assertEquals(
            "ApkResultRetryService must run in the :agent process",
            PACKAGE_NAME + ":agent",
            retryService.processName
        );
        ActivityInfo bootReceiver = null;
        ActivityInfo installReceiver = null;
        if (info.receivers != null) {
            for (ActivityInfo candidate : info.receivers) {
                if (BootReceiver.class.getName().equals(candidate.name)) {
                    bootReceiver = candidate;
                }
                if (ApkInstallReceiver.class.getName().equals(candidate.name)) {
                    installReceiver = candidate;
                }
            }
        }
        assertNotNull("BootReceiver not declared", bootReceiver);
        assertTrue(
            "BootReceiver must be exported for the system boot broadcast",
            bootReceiver.exported
        );
        assertEquals(
            Manifest.permission.RECEIVE_BOOT_COMPLETED,
            bootReceiver.permission
        );
        assertFalse(
            "BootReceiver must not claim direct-boot support",
            bootReceiver.directBootAware
        );
        assertTrue(
            "BootReceiver must handle BOOT_COMPLETED",
            receiverMatchesAction(Intent.ACTION_BOOT_COMPLETED)
        );
        assertTrue(
            "BootReceiver must handle MY_PACKAGE_REPLACED",
            receiverMatchesAction(Intent.ACTION_MY_PACKAGE_REPLACED)
        );
        assertNotNull("ApkInstallReceiver not declared", installReceiver);
        assertFalse(
            "ApkInstallReceiver must not be exported",
            installReceiver.exported
        );
        assertEquals(
            "ApkInstallReceiver must run in the :agent process",
            PACKAGE_NAME + ":agent",
            installReceiver.processName
        );
        assertNotNull("Providers not declared", info.providers);
        boolean storeProvider = false;
        boolean controlProvider = false;
        for (android.content.pm.ProviderInfo provider : info.providers) {
            if (
                AgentStoreProvider.class.getName().equals(provider.name)
            ) {
                storeProvider = true;
                assertEquals(
                    PACKAGE_NAME,
                    provider.processName
                );
            }
            if (
                AgentControlProvider.class.getName().equals(provider.name)
            ) {
                controlProvider = true;
                assertEquals(
                    PACKAGE_NAME + ":agent",
                    provider.processName
                );
            }
        }
        assertTrue(
            "AgentStoreProvider not declared",
            storeProvider
        );
        assertTrue(
            "AgentControlProvider not declared",
            controlProvider
        );
        if (Build.VERSION.SDK_INT >= 34) {
            assertTrue(
                "Agent service must declare specialUse foreground type",
                (
                    service.getForegroundServiceType() &
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
                ) !=
                0
            );
        }
    }

    @Test
    public void unprovisionedDeviceReportsStoppedAndRejectsStart()
        throws Exception {
        JSObject status = HomepotAgentPlugin.statusAgent(context);
        assertFalse(status.getBoolean("provisioned"));
        assertEquals(AgentSupervisor.STATE_STOPPED, status.getString("state"));
        assertFalse(status.getBoolean("running"));
        try {
            HomepotAgentPlugin.startAgent(context);
            fail("Expected unprovisioned start to be rejected");
        } catch (IllegalStateException expected) {
            assertTrue(expected.getMessage().contains("not provisioned"));
        }
        assertFalse(HomepotAgentService.isServiceRunning(context));
    }

    @Test
    public void bootReceiverRequiresProvisionedEnabledAgent() throws Exception {
        assertTrue(
            BootReceiver.isStartAction(Intent.ACTION_BOOT_COMPLETED)
        );
        assertTrue(
            BootReceiver.isStartAction(Intent.ACTION_MY_PACKAGE_REPLACED)
        );
        assertFalse(
            BootReceiver.isStartAction(Intent.ACTION_PACKAGE_REPLACED)
        );
        assertFalse(BootReceiver.shouldStart(context));
        assertFalse(BootReceiver.startIfEnabled(context));
        assertFalse(
            BootReceiver.startIfEnabled(
                context,
                Intent.ACTION_MY_PACKAGE_REPLACED
            )
        );
        provisionTestDevice();
        assertFalse(BootReceiver.shouldStart(context));

        AgentConfigStore store = new AgentConfigStore(context);
        store.setAgentEnabled(true);
        assertTrue(store.isAgentEnabled());
        assertTrue(BootReceiver.shouldStart(context));

        store.setAgentEnabled(false);
        assertFalse(store.isAgentEnabled());
        assertFalse(BootReceiver.shouldStart(context));
        assertFalse(BootReceiver.startIfEnabled(context));
        assertFalse(
            BootReceiver.startIfEnabled(
                context,
                Intent.ACTION_MY_PACKAGE_REPLACED
            )
        );
        assertFalse(
            BootReceiver.startIfEnabled(context, "com.example.NOT_A_START")
        );
    }

    @Test
    public void packageReplacementStartsEnabledAgent() throws Exception {
        try (
            ActivityScenario<MainActivity> scenario = ActivityScenario.launch(
                MainActivity.class
            )
        ) {
            scenario.onActivity(activity -> assertNotNull(activity));
            waitForWebAppLoaded(scenario);
            waitForSetupScreen(scenario);
            provisionTestDevice();
            AgentConfigStore store = new AgentConfigStore(context);
            store.setAgentEnabled(true);

            new BootReceiver().onReceive(
                context,
                new Intent(Intent.ACTION_MY_PACKAGE_REPLACED)
            );

            assertTrue(
                "Package replacement did not start the agent service",
                waitUntil(
                    () -> HomepotAgentService.isServiceRunning(context),
                    10_000L
                )
            );
            assertTrue(store.isAgentEnabled());
            assertTrue(
                "Package replacement start was not recorded",
                waitUntil(
                    () -> {
                        for (
                            JSONObject event : AppEventLog.readRecent(
                                context,
                                25
                            )
                        ) {
                            if (
                                "app_update".equals(
                                    event.optString("category")
                                ) &&
                                "Package replacement start requested agent service"
                                    .equals(event.optString("message"))
                            ) {
                                return true;
                            }
                        }
                        return false;
                    },
                    5_000L
                )
            );

            stopAndWait();
            store.setAgentEnabled(false);
            new BootReceiver().onReceive(
                context,
                new Intent(Intent.ACTION_MY_PACKAGE_REPLACED)
            );
            assertFalse(
                "Disabled agent must not start after package replacement",
                HomepotAgentService.isServiceRunning(context)
            );
        }
    }

    @Test
    public void backgroundInstallConfirmationPostsNotification() throws Exception {
        NotificationManager manager = context.getSystemService(
            NotificationManager.class
        );
        if (manager != null) {
            manager.cancelAll();
            if (
                Build.VERSION.SDK_INT >= 33 &&
                !AgentNotifications.canPostNotifications(context)
            ) {
                return;
            }
        }
        Intent confirm = new Intent(context, MainActivity.class);
        Intent result = new Intent(ApkInstallReceiver.ACTION_INSTALL_RESULT);
        result.putExtra(
            PackageInstaller.EXTRA_STATUS,
            PackageInstaller.STATUS_PENDING_USER_ACTION
        );
        result.putExtra(Intent.EXTRA_INTENT, confirm);
        result.putExtra(
            ApkInstallReceiver.EXTRA_COMMAND_ID,
            "cmd-install-confirmation-test"
        );
        result.putExtra(ApkInstallReceiver.EXTRA_VERSION, "0.3.59");
        result.putExtra(ApkInstallReceiver.EXTRA_SESSION_ID, 99999);
        new ApkInstallReceiver().onReceive(context, result);
        assertTrue(
            "Background install confirmation did not post a notification",
            waitUntil(
                () -> hasNotificationTitle(context, "HOMEPOT Agent update"),
                5_000L
            )
        );
        AgentNotifications.cancelInstallConfirmationNotification(context);
    }

    @Test
    public void batteryOptimizationSettingsIntentTargetsSystemList() {
        Intent intent = HomepotAgentPlugin.batteryOptimizationSettingsIntent();
        assertEquals(
            Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS,
            intent.getAction()
        );
        assertTrue(
            (intent.getFlags() & Intent.FLAG_ACTIVITY_NEW_TASK) != 0
        );
    }

    @Test
    public void keystoreEncryptsCredentialsAndMigratesLegacyPlaintext()
        throws Exception {
        SharedPreferences prefs = context.getSharedPreferences(
            PREFS_NAME,
            Context.MODE_PRIVATE
        );
        prefs
            .edit()
            .clear()
            .putString("homepot_device_id", TEST_DEVICE_ID)
            .putString("homepot_api_key", "plaintext-api-key")
            .putString("homepot_site_id", TEST_SITE_ID)
            .putString("homepot_backend_url", "https://api.example.com")
            .putString("homepot_device_name", "enc:v1:Counter 1")
            .putString("homepot_push_token", "plaintext-push-token")
            .putString("agent_identity", "enc:v1:device-existing-identity")
            .putString("unrelated_pref", "enc:v1:keep")
            .commit();

        AgentConfigStore store = new AgentConfigStore(context);
        assertTrue(
            "Device ID must be encrypted at rest",
            prefs.getString("homepot_device_id", "").startsWith(
                AgentConfigStore.CIPHER_PREFIX
            )
        );
        assertTrue(
            "API key must be encrypted at rest",
            prefs.getString("homepot_api_key", "").startsWith(
                AgentConfigStore.CIPHER_PREFIX
            )
        );
        assertTrue(
            "Push token must be encrypted at rest",
            prefs.getString("homepot_push_token", "").startsWith(
                AgentConfigStore.CIPHER_PREFIX
            )
        );
        assertFalse(
            prefs.getString("homepot_api_key", "").contains(
                "plaintext-api-key"
            )
        );
        assertFalse(
            "enc:v1:Counter 1".equals(
                prefs.getString("homepot_device_name", null)
            )
        );
        assertEquals(
            "enc:v1:device-existing-identity",
            prefs.getString("agent_identity", null)
        );
        assertEquals(
            "enc:v1:keep",
            prefs.getString("unrelated_pref", null)
        );
        assertEquals(TEST_DEVICE_ID, store.getDeviceId());
        assertEquals("plaintext-api-key", store.getApiKey());
        assertEquals("plaintext-push-token", store.getPushToken());
        assertEquals("enc:v1:Counter 1", store.getDeviceName());
        assertEquals("enc:v1:keep", store.getValue("unrelated_pref"));
        String snapshot = store.readAllJson();
        assertTrue(snapshot.contains("enc:v1:Counter 1"));
        assertTrue(snapshot.contains("enc:v1:keep"));
        assertTrue(snapshot.contains("enc:v1:device-existing-identity"));
        assertEquals(
            "plaintext-api-key",
            new AgentConfigStore(context).getApiKey()
        );
        assertTrue(
            prefs.contains(AgentConfigStore.MIGRATION_VERSION_KEY)
        );

        JSONObject update = new JSONObject();
        update.put("homepot_site_id", "site-updated");
        store.setValues(update);
        assertTrue(
            prefs.getString("homepot_site_id", "").startsWith(
                AgentConfigStore.CIPHER_PREFIX
            )
        );
        assertEquals("site-updated", store.getSiteId());
    }

    @Test
    public void pushFallbackAndFakeWakeupAreReported() throws Exception {
        JSObject status = HomepotAgentPlugin.statusAgent(context);
        assertFalse(status.getBoolean("pushAvailable"));
        assertEquals("unavailable", status.getString("pushChannel"));
        assertTrue(status.getBoolean("pollingFallback"));
        assertFalse(status.getBoolean("pushTokenPresent"));

        String fakeToken = "fcm-test-token-not-logged";
        SharedPreferences prefs = context.getSharedPreferences(
            PREFS_NAME,
            Context.MODE_PRIVATE
        );
        prefs
            .edit()
            .putString("homepot_push_token", "legacy-token")
            .commit();
        AgentPushTokens.persistAndNotify(context, fakeToken);
        assertEquals(
            fakeToken,
            new AgentConfigStore(context).getPushToken()
        );
        String storedToken = prefs.getString("homepot_push_token", null);
        assertNotNull(storedToken);
        assertTrue(storedToken.startsWith(AgentConfigStore.CIPHER_PREFIX));
        assertFalse(storedToken.contains(fakeToken));
        assertNull(prefs.getString("homepot_device_token", null));
        JSObject withToken = HomepotAgentPlugin.statusAgent(context);
        assertTrue(withToken.getBoolean("pushTokenPresent"));
        assertFalse(withToken.toString().contains(fakeToken));

        AgentRuntimeManager manager = AgentRuntimeManager.get(context);
        final String[] receivedEvent = new String[1];
        AgentRuntimeManager.Listener listener = new AgentRuntimeManager.Listener() {
            @Override
            public void onStatusChanged(AgentStatus ignored) {}

            @Override
            public void onEvent(String event, String payloadJson) {
                if ("pushWakeup".equals(event)) {
                    receivedEvent[0] = event;
                }
            }

            @Override
            public void onUnpaired() {}
        };
        manager.addListener(listener);
        try {
            HomepotFirebaseMessagingService.handlePushPayload(
                context,
                null,
                null
            );
        } finally {
            manager.removeListener(listener);
        }
        assertEquals("pushWakeup", receivedEvent[0]);

        HomepotFirebaseMessagingService.handlePushPayload(
            context,
            "Operator notice",
            "Please check this terminal"
        );
        assertTrue(
            "Visible push payload did not post a native notification",
            waitUntil(
                () -> hasNotificationTitle(context, "Operator notice"),
                5_000L
            )
        );
        NotificationManager notificationManager = context.getSystemService(
            NotificationManager.class
        );
        if (notificationManager != null) {
            notificationManager.cancelAll();
        }
    }

    @Test
    public void nativeActionExecutorReportsBatteryAndPostsNotifications()
        throws Exception {
        JSONObject unknown = NativeActionExecutor.execute(
            context,
            "missing_action",
            "{}"
        );
        assertFalse(unknown.getBoolean("ok"));
        assertTrue(
            unknown.getString("error").contains("Unsupported native action")
        );

        JSONObject battery = NativeActionExecutor.execute(
            context,
            "get_battery_status",
            "{}"
        );
        assertTrue(battery.getBoolean("ok"));
        JSONObject batteryResult = battery.getJSONObject("result");
        assertTrue(batteryResult.has("percent"));
        assertTrue(batteryResult.has("charging"));
        assertTrue(batteryResult.has("seconds_left"));
        assertTrue(
            "Emulator should expose battery capacity",
            batteryResult.getBoolean("has_battery")
        );
        double percent = batteryResult.getDouble("percent");
        assertTrue(percent >= 0.0 && percent <= 100.0);
        assertEquals("android", batteryResult.getString("source"));

        Intent absentBattery = new Intent(Intent.ACTION_BATTERY_CHANGED);
        absentBattery.putExtra(BatteryManager.EXTRA_PRESENT, false);
        absentBattery.putExtra(BatteryManager.EXTRA_LEVEL, 88);
        absentBattery.putExtra(BatteryManager.EXTRA_SCALE, 100);
        JSONObject absentResult =
            NativeActionExecutor.batteryStatusFromIntent(absentBattery, null);
        assertFalse(absentResult.getBoolean("has_battery"));
        assertTrue(absentResult.isNull("percent"));
        assertTrue(absentResult.isNull("charging"));

        PythonBridgeCallback bridgeCallback = new PythonBridgeCallback(
            context,
            1,
            null
        );
        JSONObject viaCallback = new JSONObject(
            bridgeCallback.executeAction("get_battery_status", "{}")
        );
        assertTrue(viaCallback.getBoolean("ok"));

        JSONObject metrics = NativeActionExecutor.execute(
            context,
            "get_system_metrics",
            "{}"
        );
        assertTrue(metrics.getBoolean("ok"));
        JSONObject metricsResult = metrics.getJSONObject("result");
        assertTrue(metricsResult.has("cpu_usage"));
        assertTrue(metricsResult.has("memory_usage"));
        assertTrue(metricsResult.has("disk_usage"));
        assertTrue(metricsResult.has("uptime_seconds"));
        assertTrue(metricsResult.has("network_connection_type"));
        assertTrue(metricsResult.has("network_interface"));
        assertTrue(metricsResult.has("network_ssid"));
        assertTrue(metricsResult.has("network_download_bytes_s"));
        assertTrue(metricsResult.has("network_upload_bytes_s"));
        assertEquals("android", metricsResult.getString("source"));
        assertFalse(metricsResult.isNull("cpu_usage"));
        double cpu = metricsResult.getDouble("cpu_usage");
        assertTrue(cpu >= 0.0 && cpu <= 100.0);
        double memory = metricsResult.getDouble("memory_usage");
        assertTrue(memory >= 0.0 && memory <= 100.0);
        double disk = metricsResult.getDouble("disk_usage");
        assertTrue(disk >= 0.0 && disk <= 100.0);
        assertTrue(metricsResult.getLong("uptime_seconds") > 0L);

        JSONObject metricsViaCallback = new JSONObject(
            bridgeCallback.executeAction("get_system_metrics", "{}")
        );
        assertTrue(metricsViaCallback.getBoolean("ok"));

        JSONObject emptyNotify = NativeActionExecutor.execute(
            context,
            "notify_user",
            "{}"
        );
        assertFalse(emptyNotify.getBoolean("ok"));

        JSONObject notify = NativeActionExecutor.execute(
            context,
            "notify_user",
            "{\"title\":\"Native action notice\",\"message\":\"Hello from the agent\"}"
        );
        assertTrue(notify.getBoolean("ok"));
        assertTrue(
            "Native action notification was not posted",
            waitUntil(
                () -> hasNotificationTitle(context, "Native action notice"),
                5_000L
            )
        );
        NotificationManager notificationManager = context.getSystemService(
            NotificationManager.class
        );
        if (notificationManager != null) {
            notificationManager.cancelAll();
        }
    }

    @Test
    public void startShowsForegroundNotificationAndTypedPluginStatus() throws Exception {
        try (
            ActivityScenario<MainActivity> scenario = ActivityScenario.launch(
                MainActivity.class
            )
        ) {
            scenario.onActivity(activity -> {
                // Keep the app foreground while starting the on-device service.
                assertNotNull(activity);
            });
            waitForWebAppLoaded(scenario);
            // Wait for AppProvider's initial credential check to render the
            // Setup screen while prefs are empty, so it cannot clear the test
            // credentials after we seed them (important on slow ARM
            // translation emulators).
            waitForSetupScreen(scenario);
            provisionTestDevice();
            JSObject started = HomepotAgentPlugin.startAgent(context);
            assertTrue(started.getBoolean("provisioned"));
            assertTrue(started.getBoolean("running"));
            assertTrue(new AgentConfigStore(context).isAgentEnabled());
            assertTrue(BootReceiver.shouldStart(context));

            assertTrue(
                "Agent service did not start",
                waitUntil(() -> HomepotAgentService.isServiceRunning(context), 10_000L)
            );
            AgentRuntimeManager manager = AgentRuntimeManager.get(context);
            assertTrue(
                "Embedded Python runtime thread did not start",
                waitUntil(manager::isRuntimeThreadAlive, 15_000L)
            );
            assertTrue(
                "Foreground notification was not posted",
                waitUntil(
                    () -> hasAgentNotification(context),
                    // Android 12+ can defer the foreground notification for
                    // up to 10 seconds while the app is visible.
                    20_000L
                )
            );
            assertTrue(
                "Agent runtime did not reach a healthy state",
                waitUntil(
                    () -> {
                        JSObject current = HomepotAgentPlugin.statusAgent(
                            context
                        );
                        String state = current.getString("state");
                        Integer restarts = current.getInteger("restartCount");
                        return (
                            (restarts == null || restarts == 0) &&
                            (
                                AgentSupervisor.STATE_RUNNING.equals(state) ||
                                AgentSupervisor.STATE_RECONNECTING.equals(
                                    state
                                )
                            )
                        );
                    },
                    15_000L
                )
            );

            JSObject status = HomepotAgentPlugin.statusAgent(context);
            assertEquals(
                BuildConfig.VERSION_NAME,
                status.getString("runtimeVersion")
            );
            assertTrue(
                status.getString("osDetails").startsWith("Android ")
            );
            assertEquals(TEST_DEVICE_ID, status.getString("deviceId"));
            assertEquals(TEST_SITE_ID, status.getString("siteId"));
            assertFalse(status.getBoolean("pushTokenPresent"));
            assertEquals(0, status.getInt("restartCount"));
            assertTrue(status.getBoolean("notificationPermission"));
            boolean appDebuggable =
                (context.getApplicationInfo().flags &
                    ApplicationInfo.FLAG_DEBUGGABLE) != 0;
            assertEquals(
                "rollbackSupported must follow the build debuggable flag",
                appDebuggable,
                status.getBoolean("rollbackSupported")
            );
            assertTrue(status.has("batteryOptimizationIgnored"));
            assertTrue(status.has("lastBackendError"));
            assertTrue(status.has("localHealth"));
            assertTrue(status.has("backendReachability"));
            assertTrue(status.has("lastRuntimeError"));
            assertEquals(
                AgentStatus.LOCAL_HEALTH_HEALTHY,
                status.getString("localHealth")
            );

            JSObject stopped = HomepotAgentPlugin.stopAgent(context);
            assertEquals(AgentSupervisor.STATE_STOPPED, stopped.getString("state"));
            assertFalse(stopped.getBoolean("running"));
            assertFalse(new AgentConfigStore(context).isAgentEnabled());
            assertFalse(BootReceiver.shouldStart(context));
            assertTrue(
                "Intentional stop must preserve credentials",
                AgentRuntimeManager.get(context).getStore().isProvisioned()
            );
            assertTrue(
                "Agent service did not stop",
                waitUntil(() -> !HomepotAgentService.isServiceRunning(context), 10_000L)
            );
            assertTrue(
                "Foreground notification was not removed",
                waitUntil(() -> !hasAgentNotification(context), 10_000L)
            );
            assertTrue(
                "Python runtime thread did not stop",
                waitUntil(() -> !manager.isRuntimeThreadAlive(), 15_000L)
            );
        }
    }

    @Test
    public void configOverlayIncludesInstalledAppVersion() throws Exception {
        JSONObject config = new JSONObject(
            AgentConfigStore.withAppVersion("{\"site_id\":\"site-1\"}")
        );
        assertEquals("site-1", config.getString("site_id"));
        assertEquals(
            BuildConfig.VERSION_NAME,
            config.getString("app_version")
        );

        JSONObject empty = new JSONObject(
            AgentConfigStore.withAppVersion("   ")
        );
        assertEquals(
            BuildConfig.VERSION_NAME,
            empty.getString("app_version")
        );
        assertEquals(1, empty.length());
    }

    @Test
    public void cleanupClearsCredentialsAndStateButPreservesIdentity()
        throws Exception {
        provisionTestDevice();
        new AgentConfigStore(context).setAgentEnabled(true);
        SharedPreferences prefs = context.getSharedPreferences(
            PREFS_NAME,
            Context.MODE_PRIVATE
        );
        prefs
            .edit()
            .putString("agent_identity", "device-existing-identity")
            .commit();
        File filesDir = context.getFilesDir();
        File retry = new File(filesDir, ".agent_retry_queue.json");
        File marker = new File(filesDir, "clean-shutdown.marker");
        File logs = new File(filesDir, "logs");
        logs.mkdirs();
        File logFile = new File(logs, "agent.log");
        writeText(retry, "[]");
        writeText(marker, "stamp");
        writeText(logFile, "log");

        JSObject cleaned = HomepotAgentPlugin.cleanupAgent(context);
        assertEquals(AgentSupervisor.STATE_STOPPED, cleaned.getString("state"));
        assertFalse(cleaned.getBoolean("running"));
        assertFalse(cleaned.getBoolean("provisioned"));
        assertFalse(HomepotAgentService.isServiceRunning(context));
        assertFalse(retry.exists());
        assertFalse(marker.exists());
        assertFalse(logFile.exists());
        assertEquals(
            "device-existing-identity",
            prefs.getString("agent_identity", null)
        );
        assertNull(prefs.getString("homepot_device_id", null));
        assertNull(prefs.getString("homepot_api_key", null));
        assertFalse(new AgentConfigStore(context).isAgentEnabled());
        assertFalse(AgentRuntimeManager.get(context).getStore().isProvisioned());
    }

    @Test
    public void appEventLogPersistsNativeEventsNewestFirst() throws Exception {
        AppEventLog.info(context, "test", "first native event");
        AppEventLog.warning(context, "test", "second native event");

        List<JSONObject> events = AppEventLog.readRecent(context, 15);

        assertTrue(events.size() >= 2);
        assertEquals("second native event", events.get(0).getString("message"));
        assertEquals("warning", events.get(0).getString("level"));
        assertEquals("test", events.get(0).getString("category"));
        assertNotNull(events.get(0).getString("timestamp"));
        assertNotNull(events.get(0).getString("id"));
        assertEquals("first native event", events.get(1).getString("message"));
        assertEquals("info", events.get(1).getString("level"));
    }

    @Test
    public void appEventLogReturnsNewestRequestedLimit() throws Exception {
        for (int index = 0; index < 20; index++) {
            AppEventLog.info(context, "test", "event-" + index);
        }

        List<JSONObject> events = AppEventLog.readRecent(context, 15);

        assertEquals(15, events.size());
        assertEquals("event-19", events.get(0).getString("message"));
        assertEquals("event-5", events.get(14).getString("message"));
    }

    private boolean receiverMatchesAction(String action) {
        Intent intent = new Intent(action);
        intent.setPackage(PACKAGE_NAME);
        List<ResolveInfo> matches = context
            .getPackageManager()
            .queryBroadcastReceivers(intent, 0);
        if (matches == null) {
            return false;
        }
        for (ResolveInfo match : matches) {
            if (
                match.activityInfo != null &&
                BootReceiver.class.getName().equals(match.activityInfo.name)
            ) {
                return true;
            }
        }
        return false;
    }

    private void provisionTestDevice() throws Exception {
        JSONObject values = new JSONObject();
        values.put("homepot_device_id", TEST_DEVICE_ID);
        values.put("homepot_api_key", "test-api-key-not-logged");
        values.put("homepot_site_id", TEST_SITE_ID);
        values.put("homepot_backend_url", "http://127.0.0.1:9/api/v1");
        values.put("homepot_device_name", "Test Android POS");
        values.put("homepot_device_type", "pos_terminal");
        values.put("homepot_device_os", "Android 14");
        new AgentConfigStore(context).writeAllJson(values.toString());
    }

    private void clearAllPrefs() {
        AgentRuntimeManager.get(context).getStore().clear();
    }

    private void grantNotificationPermission() {
        if (Build.VERSION.SDK_INT < 33) {
            return;
        }
        if (AgentNotifications.canPostNotifications(context)) return;
        try {
            InstrumentationRegistry.getInstrumentation()
                .getUiAutomation()
                .grantRuntimePermission(
                    PACKAGE_NAME,
                    Manifest.permission.POST_NOTIFICATIONS
                );
        } catch (RuntimeException ignored) {
            // Some emulator images deny shell-side grants; fall back to pm.
        }
        if (AgentNotifications.canPostNotifications(context)) return;
        try (
            ParcelFileDescriptor descriptor = InstrumentationRegistry
                .getInstrumentation()
                .getUiAutomation()
                .executeShellCommand(
                    "pm grant " +
                    PACKAGE_NAME +
                    " " +
                    Manifest.permission.POST_NOTIFICATIONS
                )
        ) {
            if (descriptor != null) {
                // Wait for the shell command to be accepted by the framework.
                Thread.sleep(200L);
            }
        } catch (Exception ignored) {
            // Some emulator images deny shell-side grants; start still works
            // and status reports notificationPermission=false.
        }
    }

    private void writeText(File file, String text) throws Exception {
        try (java.io.FileOutputStream out = new java.io.FileOutputStream(file)) {
            out.write(text.getBytes("UTF-8"));
        }
    }

    private void stopAndWait() throws Exception {
        HomepotAgentPlugin.stopAgent(context);
        waitUntil(() -> !HomepotAgentService.isServiceRunning(context), 5_000L);
        waitUntil(
            () -> !AgentRuntimeManager.get(context).isRuntimeThreadAlive(),
            10_000L
        );
    }

    private static boolean hasAgentNotification(Context context) {
        NotificationManager manager = context.getSystemService(
            NotificationManager.class
        );
        if (manager == null) {
            return false;
        }
        StatusBarNotification[] notifications = manager.getActiveNotifications();
        if (notifications == null) {
            return false;
        }
        for (StatusBarNotification item : notifications) {
            if (
                item.getId() == HomepotAgentService.NOTIFICATION_ID &&
                PACKAGE_NAME.equals(item.getPackageName())
            ) {
                Notification notification = item.getNotification();
                if (notification != null && notification.extras != null) {
                    CharSequence title = notification.extras.getCharSequence(
                        Notification.EXTRA_TITLE
                    );
                    return title != null && "HOMEPOT Agent".contentEquals(title);
                }
                return true;
            }
        }
        return false;
    }

    private static boolean hasNotificationTitle(Context context, String title) {
        NotificationManager manager = context.getSystemService(
            NotificationManager.class
        );
        if (manager == null) {
            return false;
        }
        StatusBarNotification[] notifications = manager.getActiveNotifications();
        if (notifications == null) {
            return false;
        }
        for (StatusBarNotification item : notifications) {
            if (!PACKAGE_NAME.equals(item.getPackageName())) {
                continue;
            }
            Notification notification = item.getNotification();
            if (notification != null && notification.extras != null) {
                CharSequence actual = notification.extras.getCharSequence(
                    Notification.EXTRA_TITLE
                );
                if (actual != null && title.contentEquals(actual)) {
                    return true;
                }
            }
        }
        return false;
    }

    private static boolean waitUntil(
        BooleanSupplier condition,
        long timeoutMs
    ) throws InterruptedException {
        long deadline = System.currentTimeMillis() + timeoutMs;
        while (System.currentTimeMillis() < deadline) {
            if (condition.getAsBoolean()) {
                return true;
            }
            Thread.sleep(100L);
        }
        return condition.getAsBoolean();
    }

    private static void waitForWebAppLoaded(
        ActivityScenario<MainActivity> scenario
    ) throws Exception {
        long deadline = System.currentTimeMillis() + 20_000L;
        while (System.currentTimeMillis() < deadline) {
            String[] title = new String[1];
            scenario.onActivity(activity -> {
                WebView webView = findWebView(
                    activity.getWindow().getDecorView()
                );
                if (webView != null) {
                    title[0] = webView.getTitle();
                }
            });
            if ("HOMEPOT USER APP".equals(title[0])) {
                return;
            }
            Thread.sleep(200L);
        }
        throw new AssertionError("Bundled WebView app did not finish loading");
    }

    private static void waitForSetupScreen(
        ActivityScenario<MainActivity> scenario
    ) throws Exception {
        long deadline = System.currentTimeMillis() + 20_000L;
        while (System.currentTimeMillis() < deadline) {
            String[] text = new String[1];
            CountDownLatch latch = new CountDownLatch(1);
            scenario.onActivity(activity -> {
                WebView webView = findWebView(
                    activity.getWindow().getDecorView()
                );
                if (webView == null) {
                    latch.countDown();
                    return;
                }
                webView.evaluateJavascript(
                    "(document.body && document.body.innerText) || ''",
                    value -> {
                        text[0] = value;
                        latch.countDown();
                    }
                );
            });
            if (latch.await(2, TimeUnit.SECONDS)) {
                if (text[0] != null && text[0].contains("Site ID")) {
                    return;
                }
            }
            Thread.sleep(200L);
        }
        throw new AssertionError("Setup screen did not finish rendering");
    }

    private static WebView findWebView(View root) {
        if (root instanceof WebView) {
            return (WebView) root;
        }
        if (root instanceof ViewGroup) {
            ViewGroup group = (ViewGroup) root;
            for (int i = 0; i < group.getChildCount(); i++) {
                WebView found = findWebView(group.getChildAt(i));
                if (found != null) {
                    return found;
                }
            }
        }
        return null;
    }
}
