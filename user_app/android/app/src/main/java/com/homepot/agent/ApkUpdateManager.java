package com.homepot.agent;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.provider.Settings;
import android.net.Uri;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.os.Build;
import android.util.Log;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ThreadFactory;

/**
 * Downloads, verifies, and starts installing an Android update or rollback APK.
 *
 * <p>Network/download work runs off the Capacitor/Python threads. The actual
 * install is committed to PackageInstaller with a user-confirmation PendingIntent
 * and verified checksum/package metadata; failures are reported explicitly to
 * the command log when a command id is available. The active installer session
 * stays tracked and busy until the receiver reports a terminal result.
 */
final class ApkUpdateManager {

    interface Listener {
        void onStatus(String status, String version, String message);
    }

    private static final String TAG = "HomepotApkUpdate";
    private static final long MAX_FEED_BYTES = 64L * 1024L;
    private static final String STATE_PREFS = "homepot_apk_update_state";
    private static final String KEY_SESSION_ID = "active_session_id";
    private static final String KEY_STARTED_AT = "active_started_at";
    private static final long ACTIVE_SESSION_MAX_AGE_MS =
        24L * 60L * 60L * 1000L;

    private final Context appContext;
    private final Object lock = new Object();
    private final ExecutorService executor = Executors.newSingleThreadExecutor(
        new ThreadFactory() {
            @Override
            public Thread newThread(Runnable runnable) {
                Thread thread = new Thread(runnable, "homepot-apk-update");
                thread.setDaemon(true);
                return thread;
            }
        }
    );
    private boolean busy = false;
    private Listener listener;

    ApkUpdateManager(Context context) {
        this.appContext = context.getApplicationContext();
        restoreActiveSession();
    }

    void setListener(Listener listener) {
        this.listener = listener;
    }

    /** Start one update or rollback attempt; returns false when busy. */
    boolean start(final boolean rollback, final String commandId) {
        synchronized (lock) {
            if (busy) return false;
            busy = true;
        }
        executor.execute(() -> {
            boolean keepBusy = false;
            try {
                keepBusy = runUpdate(rollback, commandId);
            } finally {
                if (!keepBusy) {
                    synchronized (lock) {
                        busy = false;
                    }
                }
            }
        });
        return true;
    }

    /** Clear tracked updater state when local credentials are torn down. */
    void resetAfterCleanup() {
        synchronized (lock) {
            clearActiveSessionState();
            busy = false;
        }
    }

    /** Release the active session after the receiver reports its terminal result. */
    void onSessionFinished(int sessionId) {
        synchronized (lock) {
            SharedPreferences prefs = statePrefs();
            int persisted = prefs.getInt(KEY_SESSION_ID, -1);
            if (sessionId < 0 || persisted < 0 || persisted == sessionId) {
                clearActiveSessionState();
                busy = false;
            }
        }
    }

    /** Best-effort abandon of a committed session that cannot be confirmed. */
    static void abandonSession(Context context, int sessionId) {
        if (sessionId < 0) return;
        try {
            PackageInstaller installer =
                context.getPackageManager().getPackageInstaller();
            if (installer != null) installer.abandonSession(sessionId);
        } catch (RuntimeException error) {
            Log.w(TAG, "Unable to abandon install session: " + error.getMessage());
        }
    }

    /** Non-null when this build cannot accept a lower versionCode rollback. */
    static String rollbackUnsupportedReason(Context context) {
        if (
            (context.getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE)
            != 0
        ) {
            return null;
        }
        return (
            "Rollback is not supported on release builds; use a " +
            "forward-versioned recovery APK or managed-device rollback"
        );
    }

    private void restoreActiveSession() {
        synchronized (lock) {
            SharedPreferences prefs = statePrefs();
            int sessionId = prefs.getInt(KEY_SESSION_ID, -1);
            long startedAt = prefs.getLong(KEY_STARTED_AT, 0L);
            if (sessionId < 0 || startedAt <= 0L) {
                if (prefs.getAll().size() > 0) clearActiveSessionState();
                busy = false;
                return;
            }
            if (System.currentTimeMillis() - startedAt > ACTIVE_SESSION_MAX_AGE_MS) {
                clearActiveSessionState();
                busy = false;
                return;
            }
            boolean stillPresent = true;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                try {
                    PackageInstaller installer =
                        appContext.getPackageManager().getPackageInstaller();
                    stillPresent =
                        installer != null &&
                        installer.getSessionInfo(sessionId) != null;
                } catch (RuntimeException error) {
                    Log.w(
                        TAG,
                        "Unable to inspect active install session: " +
                        error.getMessage()
                    );
                    stillPresent = true;
                }
            }
            if (stillPresent) {
                busy = true;
            } else {
                clearActiveSessionState();
                busy = false;
            }
        }
    }

    private SharedPreferences statePrefs() {
        return appContext.getSharedPreferences(
            STATE_PREFS,
            Context.MODE_PRIVATE
        );
    }

    private void persistActiveSession(
        int sessionId,
        String commandId,
        String version,
        boolean rollback
    ) {
        SharedPreferences.Editor editor = statePrefs().edit();
        editor.clear();
        editor.putInt(KEY_SESSION_ID, sessionId);
        editor.putLong(KEY_STARTED_AT, System.currentTimeMillis());
        editor.putString("active_command_id", commandId == null ? "" : commandId);
        editor.putString("active_version", version == null ? "" : version);
        editor.putBoolean("active_rollback", rollback);
        editor.commit();
    }

    private void clearActiveSessionState() {
        statePrefs().edit().clear().commit();
    }

    private boolean runUpdate(boolean rollback, String commandId) {
        String version = null;
        String mode = rollback ? "rollback" : "update";
        File downloaded = null;
        try {
            if (rollback) {
                String unsupported = rollbackUnsupportedReason(appContext);
                if (unsupported != null) {
                    throw new IllegalStateException(unsupported);
                }
            }
            AgentConfigStore store = new AgentConfigStore(appContext);
            String backendUrl = store.getBackendUrl();
            String feedUrl = ApkUpdateFeed.feedUrl(backendUrl, rollback);
            String yaml = fetchText(feedUrl);
            ApkUpdateFeed feed = ApkUpdateFeed.parse(yaml, feedUrl);
            version = feed.version;
            String current = currentVersionName(appContext);
            if (rollback) {
                if (!feed.isOlderThan(current)) {
                    throw new IllegalStateException(
                        "No previous version is available to roll back to"
                    );
                }
            } else if (!feed.isNewerThan(current)) {
                throw new IllegalStateException("Already up to date");
            }
            AppEventLog.info(
                appContext,
                "app_update",
                (rollback ? "Rollback" : "Update") +
                " started for version " + version
            );
            notifyStatus("downloading", version, "Downloading version " + version);
            File updatesDir = new File(appContext.getCacheDir(), "updates");
            if (!updatesDir.isDirectory() && !updatesDir.mkdirs()) {
                throw new IOException("Unable to create update cache directory");
            }
            downloaded = new File(updatesDir, feed.fileName);
            downloadVerified(feed, downloaded);
            verifyArchive(downloaded, feed.version);
            if (!appContext.getPackageManager().canRequestPackageInstalls()) {
                // Auto-open the system settings so the user can grant the
                // "Allow Install unknown apps" permission, mirroring the
                // "Open Anyway" flow on macOS.
                try {
                    Intent settingsIntent;
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                        settingsIntent = new Intent(
                            Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES
                        );
                        settingsIntent.setData(
                            android.net.Uri.parse(
                                "package:" + appContext.getPackageName()
                            )
                        );
                    } else {
                        settingsIntent = new Intent(
                            Settings.ACTION_SECURITY_SETTINGS
                        );
                    }
                    settingsIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    appContext.startActivity(settingsIntent);
                } catch (RuntimeException ignored) {
                    // Best-effort; fall through to the error message.
                }
                throw new IllegalStateException(
                    "Allow Install unknown apps for HOMEPOT Agent before " +
                    mode +
                    " (settings opened)"
                );
            }
            notifyStatus(
                "installing",
                version,
                "Confirm installation of version " + version
            );
            installApk(downloaded, rollback, commandId, version);
            //noinspection ResultOfMethodCallIgnored
            downloaded.delete();
            downloaded = null;
            return true;
        } catch (Throwable error) {
            if (downloaded != null) {
                //noinspection ResultOfMethodCallIgnored
                downloaded.delete();
            }
            synchronized (lock) {
                clearActiveSessionState();
            }
            String detail = error.getMessage();
            if (detail == null || detail.trim().isEmpty()) {
                detail = "Unable to " + mode + " app";
            }
            Log.w(TAG, "APK " + mode + " failed: " + detail);
            AppEventLog.error(
                appContext,
                "app_update",
                "APK " + mode + " failed: " + detail
            );
            notifyStatus("error", version, detail);
            reportResult(appContext, commandId, "failed", detail, version);
            return false;
        }
    }

    static String currentVersionName(Context context)
        throws PackageManager.NameNotFoundException {
        PackageInfo info = context
            .getPackageManager()
            .getPackageInfo(context.getPackageName(), 0);
        return info.versionName != null ? info.versionName : BuildConfig.VERSION_NAME;
    }

    static HttpURLConnection openSameOrigin(
        URL target,
        URL allowedOrigin
    ) throws IOException {
        URL current = target;
        for (int redirects = 0; redirects <= 3; redirects++) {
            HttpURLConnection connection = (HttpURLConnection) current.openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(30_000);
            connection.setReadTimeout(60_000);
            int code = connection.getResponseCode();
            if (
                code == HttpURLConnection.HTTP_MOVED_PERM ||
                code == HttpURLConnection.HTTP_MOVED_TEMP ||
                code == 307 ||
                code == 308
            ) {
                String location = connection.getHeaderField("Location");
                connection.disconnect();
                if (location == null || location.trim().isEmpty()) {
                    throw new IOException("Redirect without a Location header");
                }
                URL next = new URL(current, location.trim());
                if (!ApkUpdateFeed.sameOrigin(allowedOrigin, next)) {
                    throw new IOException(
                        "Update redirect left the configured feed origin"
                    );
                }
                if (redirects == 3) {
                    throw new IOException("Too many update request redirects");
                }
                current = next;
                continue;
            }
            return connection;
        }
        throw new IOException("Too many update request redirects");
    }

    static String fetchText(String feedUrl) throws IOException {
        HttpURLConnection connection = null;
        try {
            URL feed = new URL(feedUrl);
            connection = openSameOrigin(feed, feed);
            int code = connection.getResponseCode();
            if (code < 200 || code >= 300) {
                throw new IOException("Update feed request failed (HTTP " + code + ")");
            }
            try (
                InputStream input = connection.getInputStream();
                ByteArrayOutputStream output = new ByteArrayOutputStream()
            ) {
                byte[] buffer = new byte[4096];
                int total = 0;
                int read;
                while ((read = input.read(buffer)) != -1) {
                    total += read;
                    if (total > MAX_FEED_BYTES) {
                        throw new IOException("Update feed is too large");
                    }
                    output.write(buffer, 0, read);
                }
                return output.toString(StandardCharsets.UTF_8.name());
            }
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private void downloadVerified(ApkUpdateFeed feed, File target)
        throws IOException {
        File part = new File(target.getParentFile(), target.getName() + ".part");
        //noinspection ResultOfMethodCallIgnored
        part.delete();
        HttpURLConnection connection = null;
        try {
            connection = openSameOrigin(feed.apkUrl, feed.apkUrl);
            int code = connection.getResponseCode();
            if (code < 200 || code >= 300) {
                throw new IOException("APK download failed (HTTP " + code + ")");
            }
            try (
                InputStream input = connection.getInputStream();
                OutputStream output = new FileOutputStream(part)
            ) {
                byte[] buffer = new byte[64 * 1024];
                long total = 0L;
                int read;
                while ((read = input.read(buffer)) != -1) {
                    total += read;
                    if (total > feed.size) {
                        throw new IOException(
                            "Downloaded APK is larger than the update feed size"
                        );
                    }
                    output.write(buffer, 0, read);
                }
            }
            if (!ApkUpdateFeed.verifyFile(part, feed.size, feed.sha512)) {
                throw new IOException(
                    "Downloaded APK failed size or SHA-512 verification"
                );
            }
            if (target.exists() && !target.delete()) {
                throw new IOException("Unable to replace cached update file");
            }
            if (!part.renameTo(target)) {
                throw new IOException("Unable to finalize downloaded APK");
            }
        } finally {
            if (connection != null) connection.disconnect();
            if (part.exists()) {
                //noinspection ResultOfMethodCallIgnored
                part.delete();
            }
        }
    }

    private void verifyArchive(File apk, String expectedVersion)
        throws IOException {
        PackageManager manager = appContext.getPackageManager();
        PackageInfo info = manager.getPackageArchiveInfo(apk.getAbsolutePath(), 0);
        if (info == null) {
            throw new IOException("Downloaded file is not a valid APK");
        }
        if (!appContext.getPackageName().equals(info.packageName)) {
            throw new IOException(
                "Downloaded APK package name does not match this app"
            );
        }
        if (info.versionName == null || !info.versionName.equals(expectedVersion)) {
            throw new IOException(
                "Downloaded APK version does not match the update feed"
            );
        }
    }

    private void installApk(
        File apk,
        boolean rollback,
        String commandId,
        String version
    ) throws IOException {
        PackageManager manager = appContext.getPackageManager();
        PackageInstaller installer = manager.getPackageInstaller();
        if (installer == null) {
            throw new IOException("Package installer is unavailable");
        }
        PackageInstaller.SessionParams params =
            new PackageInstaller.SessionParams(
                PackageInstaller.SessionParams.MODE_FULL_INSTALL
            );
        params.setSize(apk.length());
        if (rollback) {
            // The downgrade hint is not exposed in the public SDK; invoke it
            // best-effort when available and let PackageInstaller report
            // whether the device accepts the rollback.
            try {
                PackageInstaller.SessionParams.class
                    .getMethod("setRequestDowngrade", boolean.class)
                    .invoke(params, true);
            } catch (Throwable error) {
                Log.w(
                    TAG,
                    "Downgrade hint unavailable: " + error.getMessage()
                );
            }
        }
        int sessionId = installer.createSession(params);
        boolean committed = false;
        try {
            try (PackageInstaller.Session session = installer.openSession(sessionId)) {
                try (
                    InputStream input = new FileInputStream(apk);
                    OutputStream output = session.openWrite(
                        "base.apk",
                        0L,
                        apk.length()
                    )
                ) {
                    byte[] buffer = new byte[64 * 1024];
                    int read;
                    while ((read = input.read(buffer)) != -1) {
                        output.write(buffer, 0, read);
                    }
                    session.fsync(output);
                }
                Intent resultIntent = new Intent(appContext, ApkInstallReceiver.class);
                resultIntent.setAction(ApkInstallReceiver.ACTION_INSTALL_RESULT);
                resultIntent.putExtra(ApkInstallReceiver.EXTRA_COMMAND_ID, commandId);
                resultIntent.putExtra(ApkInstallReceiver.EXTRA_VERSION, version);
                resultIntent.putExtra(ApkInstallReceiver.EXTRA_ROLLBACK, rollback);
                resultIntent.putExtra(ApkInstallReceiver.EXTRA_SESSION_ID, sessionId);
                PendingIntent pendingIntent = PendingIntent.getBroadcast(
                    appContext,
                    (int) (System.currentTimeMillis() & 0x7fffffff),
                    resultIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT |
                    PendingIntent.FLAG_MUTABLE
                );
                synchronized (lock) {
                    persistActiveSession(sessionId, commandId, version, rollback);
                }
                session.commit(pendingIntent.getIntentSender());
                committed = true;
            }
            return;
        } finally {
            if (!committed) {
                try {
                    installer.abandonSession(sessionId);
                } catch (RuntimeException ignored) {
                    // Best-effort cleanup of a failed install session.
                }
                synchronized (lock) {
                    clearActiveSessionState();
                }
            }
        }
    }

    private void notifyStatus(String status, String version, String message) {
        Listener current = listener;
        if (current != null) {
            try {
                current.onStatus(status, version, message);
            } catch (RuntimeException error) {
                Log.w(TAG, "Update status listener failed: " + error.getMessage());
            }
        }
    }

    /** Persist a terminal result for durable background delivery. */
    static void reportResult(
        Context context,
        String commandId,
        String status,
        String message,
        String version
    ) {
        ApkResultOutbox.enqueueAndFlush(
            context,
            commandId,
            status,
            message,
            version
        );
    }
}
