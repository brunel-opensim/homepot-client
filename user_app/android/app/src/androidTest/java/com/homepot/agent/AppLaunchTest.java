package com.homepot.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import android.Manifest;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebView;
import androidx.core.content.pm.PackageInfoCompat;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import org.junit.Test;
import org.junit.runner.RunWith;

/**
 * Instrumented smoke checks for the installed Capacitor Android shell.
 */
@RunWith(AndroidJUnit4.class)
public class AppLaunchTest {

    private static final String PACKAGE_NAME = "com.homepot.agent";

    @Test
    public void packageIdentityMatchesApp() throws Exception {
        Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        assertEquals(PACKAGE_NAME, context.getPackageName());

        PackageInfo info = context.getPackageManager().getPackageInfo(PACKAGE_NAME, 0);
        assertNotNull(info.versionName);
        assertTrue(PackageInfoCompat.getLongVersionCode(info) > 0);
    }

    @Test
    public void manifestDeclaresInternetAndLauncherActivity() {
        Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        PackageManager pm = context.getPackageManager();

        try {
            PackageInfo info = pm.getPackageInfo(PACKAGE_NAME, PackageManager.GET_PERMISSIONS);
            List<String> requested =
                info.requestedPermissions == null
                    ? new ArrayList<>()
                    : Arrays.asList(info.requestedPermissions);
            assertTrue(
                "INTERNET permission missing from APK",
                requested.contains(Manifest.permission.INTERNET)
            );
        } catch (PackageManager.NameNotFoundException e) {
            throw new AssertionError("Package not installed: " + PACKAGE_NAME, e);
        }

        Intent launch = new Intent(Intent.ACTION_MAIN)
            .addCategory(Intent.CATEGORY_LAUNCHER)
            .setPackage(PACKAGE_NAME);
        List<ResolveInfo> activities = pm.queryIntentActivities(launch, 0);
        assertFalse("No launcher activity declared", activities.isEmpty());
        assertEquals(MainActivity.class.getName(), activities.get(0).activityInfo.name);
    }

    @Test
    public void mainActivityLaunchesWithEmbeddedWebView() {
        try (ActivityScenario<MainActivity> scenario = ActivityScenario.launch(MainActivity.class)) {
            scenario.onActivity(activity -> {
                assertEquals(PACKAGE_NAME, activity.getPackageName());
                WebView webView = findWebView(activity.getWindow().getDecorView());
                assertNotNull("Embedded Capacitor WebView was not created", webView);
            });
        }
    }

    @Test
    public void mainActivityLoadsBundledWebApp() throws Exception {
        try (ActivityScenario<MainActivity> scenario = ActivityScenario.launch(MainActivity.class)) {
            String[] loadedUrl = new String[1];
            String[] loadedTitle = new String[1];
            long deadline = System.currentTimeMillis() + 20_000L;
            while (System.currentTimeMillis() < deadline) {
                scenario.onActivity(activity -> {
                    WebView webView = findWebView(activity.getWindow().getDecorView());
                    if (webView != null) {
                        loadedUrl[0] = webView.getUrl();
                        loadedTitle[0] = webView.getTitle();
                    }
                });
                if ("HOMEPOT USER APP".equals(loadedTitle[0])) {
                    break;
                }
                Thread.sleep(250L);
            }
            assertNotNull("WebView URL was not reported", loadedUrl[0]);
            assertTrue(
                "WebView did not load the bundled Capacitor app: " + loadedUrl[0],
                loadedUrl[0].startsWith("https://localhost")
            );
            assertEquals(
                "Bundled WebView did not reach the HOMEPOT title (url="
                    + loadedUrl[0]
                    + ")",
                "HOMEPOT USER APP",
                loadedTitle[0]
            );
        }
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
