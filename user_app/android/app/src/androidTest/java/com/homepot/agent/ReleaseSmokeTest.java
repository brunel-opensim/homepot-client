package com.homepot.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebView;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Assume;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;

/**
 * Black-box release-build instrumentation with production R8 rules.
 *
 * <p>Uses only public Android APIs, manifests/authorities, and JSON payloads
 * so it detects missing keeps for Capacitor/Python/providers/service entry
 * points without retaining application classes from obfuscation.
 */
@RunWith(AndroidJUnit4.class)
public class ReleaseSmokeTest {

    private static final String PACKAGE_NAME = "com.homepot.agent";
    private static final String STORE_AUTHORITY = ".agentstore";
    private static final String CONTROL_AUTHORITY = ".agentcontrol";
    private static final String TEST_DEVICE_ID = "android-release-smoke-device";
    private static final String TEST_SITE_ID = "site-android-release-smoke";
    private static final String SERVICE_CLASS =
        "com.homepot.agent.HomepotAgentService";
    private static final String ACTION_START =
        "com.homepot.agent.action.START_AGENT";

    private Context context;

    @Before
    public void setUp() {
        context = InstrumentationRegistry.getInstrumentation()
            .getTargetContext();
        stopServiceBestEffort();
        providerBestEffort(STORE_AUTHORITY, "clear", null, null);
    }

    @After
    public void tearDown() {
        stopServiceBestEffort();
        providerBestEffort(STORE_AUTHORITY, "clear", null, null);
    }

    @Test
    public void releaseBuildLoadsBundledWebAppThroughCapacitorPlugin()
        throws Exception {
        assertReleaseBuild();
        try (
            ActivityScenario<MainActivity> scenario = ActivityScenario.launch(
                MainActivity.class
            )
        ) {
            waitForWebAppLoaded(scenario);
            waitForSetupScreen(scenario);
        }
    }

    @Test
    public void releaseProvidersAndPythonRuntimeWork() throws Exception {
        assertReleaseBuild();
        try (
            ActivityScenario<MainActivity> scenario = ActivityScenario.launch(
                MainActivity.class
            )
        ) {
            waitForSetupScreen(scenario);

            assertEquals(
                false,
                providerCall(
                    STORE_AUTHORITY,
                    "isProvisioned",
                    null,
                    null
                ).getBoolean("value")
            );
            JSONObject values = new JSONObject();
            values.put("homepot_device_id", TEST_DEVICE_ID);
            values.put("homepot_api_key", "release-smoke-api-key");
            values.put("homepot_site_id", TEST_SITE_ID);
            values.put("homepot_backend_url", "http://127.0.0.1:9/api/v1");
            values.put("homepot_device_name", "Release Smoke Device");
            values.put("homepot_device_type", "pos_terminal");
            values.put("homepot_device_os", "Android 14");
            assertTrue(
                providerCall(
                    STORE_AUTHORITY,
                    "writeAllJson",
                    values.toString(),
                    null
                ).getBoolean("value")
            );
            assertTrue(
                providerCall(
                    STORE_AUTHORITY,
                    "isProvisioned",
                    null,
                    null
                ).getBoolean("value")
            );

            JSONObject initial = new JSONObject(
                providerCall(
                    CONTROL_AUTHORITY,
                    "status",
                    null,
                    null
                ).getString("status")
            );
            assertEquals("stopped", initial.optString("state"));
            assertTrue(initial.optBoolean("provisioned"));
            assertFalse(initial.optBoolean("rollbackSupported"));

            JSONObject info = new JSONObject(
                providerCall(
                    CONTROL_AUTHORITY,
                    "python_info",
                    null,
                    null
                ).getString("value")
            );
            assertTrue(info.getString("python").startsWith("3.13."));
            JSONObject modules = info.getJSONObject("modules");
            for (String name : new String[] {
                "homepot.agent.android_bridge",
                "homepot.agent.android_entry",
                "homepot.agent.real_device_agent",
                "homepot.agent.utils.command_poller",
            }) {
                assertTrue(
                    "Release runtime module failed to import: " + name,
                    modules.getJSONObject(name).optBoolean("imported")
                );
            }
            JSONObject packages = info.getJSONObject("packages");
            for (String name : new String[] {
                "httpx",
                "psutil",
                "platformdirs"
            }) {
                assertTrue(
                    "Release runtime package failed to import: " + name,
                    packages.getJSONObject(name).optBoolean("imported")
                );
            }

            assertTrue(
                providerCall(
                    CONTROL_AUTHORITY,
                    "start",
                    null,
                    null
                ).getBoolean("value")
            );
            Intent serviceIntent = new Intent();
            serviceIntent.setClassName(PACKAGE_NAME, SERVICE_CLASS);
            serviceIntent.setAction(ACTION_START);
            try {
                context.startForegroundService(serviceIntent);
                assertTrue(
                    "Release agent service did not start",
                    waitUntil(
                        () -> providerCallBool(
                            CONTROL_AUTHORITY,
                            "service_running",
                            null,
                            null
                        ),
                        10_000L
                    )
                );
                assertTrue(
                    "Release agent runtime did not reach a healthy state",
                    waitUntil(
                        () -> {
                            try {
                                JSONObject current = new JSONObject(
                                    providerCall(
                                        CONTROL_AUTHORITY,
                                        "status",
                                        null,
                                        null
                                    ).getString("status")
                                );
                                String state = current.optString("state");
                                int restarts = current.optInt(
                                    "restartCount",
                                    -1
                                );
                                return (
                                    restarts == 0 &&
                                    (
                                        "running".equals(state) ||
                                        "reconnecting".equals(state)
                                    ) &&
                                    !current.optBoolean(
                                        "rollbackSupported",
                                        true
                                    )
                                );
                            } catch (Exception error) {
                                return false;
                            }
                        },
                        20_000L
                    )
                );
            } finally {
                providerBestEffort(
                    CONTROL_AUTHORITY,
                    "stop",
                    null,
                    null
                );
                stopServiceBestEffort();
            }
        }
    }

    private void assertReleaseBuild() throws Exception {
        PackageInfo info = context
            .getPackageManager()
            .getPackageInfo(PACKAGE_NAME, 0);
        boolean debuggable =
            (info.applicationInfo.flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
        Assume.assumeFalse(
            "Release smoke runs only against the non-debuggable release variant",
            debuggable
        );
    }

    private Bundle providerCall(
        String authoritySuffix,
        String method,
        String arg,
        Bundle extras
    ) {
        Bundle result = context.getContentResolver().call(
            Uri.parse("content://" + PACKAGE_NAME + authoritySuffix),
            method,
            arg,
            extras
        );
        assertNotNull("Provider returned no response: " + method, result);
        assertNull(
            "Provider reported error: " + result.getString("error"),
            result.getString("error")
        );
        return result;
    }

    private boolean providerCallBool(
        String authoritySuffix,
        String method,
        String arg,
        Bundle extras
    ) {
        try {
            return providerCall(authoritySuffix, method, arg, extras)
                .getBoolean("value");
        } catch (RuntimeException error) {
            return false;
        }
    }

    private void providerBestEffort(
        String authoritySuffix,
        String method,
        String arg,
        Bundle extras
    ) {
        try {
            providerCall(authoritySuffix, method, arg, extras);
        } catch (RuntimeException ignored) {
            // Teardown best effort.
        }
    }

    private void stopServiceBestEffort() {
        try {
            Intent serviceIntent = new Intent();
            serviceIntent.setClassName(PACKAGE_NAME, SERVICE_CLASS);
            context.stopService(serviceIntent);
        } catch (RuntimeException ignored) {
            // Teardown best effort.
        }
        providerBestEffort(CONTROL_AUTHORITY, "stop", null, null);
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
}
