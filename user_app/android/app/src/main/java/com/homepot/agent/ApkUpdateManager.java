package com.homepot.agent;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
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
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ThreadFactory;
import org.json.JSONObject;

/**
 * Downloads, verifies, and starts installing an Android update or rollback APK.
 *
 * <p>Network/download work runs off the Capacitor/Python threads. The actual
 * install is committed to PackageInstaller with a user-confirmation PendingIntent
 * and verified checksum/package metadata; failures are reported explicitly to
 * the command log when a command id is available.
 */
final class ApkUpdateManager {

    interface Listener {
        void onStatus(String status, String version, String message);
    }

    private static final String TAG = "HomepotApkUpdate";
    private static final long MAX_FEED_BYTES = 64L * 1024L;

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
            try {
                runUpdate(rollback, commandId);
            } finally {
                synchronized (lock) {
                    busy = false;
                }
            }
        });
        return true;
    }

    private void runUpdate(boolean rollback, String commandId) {
        String version = null;
        String mode = rollback ? "rollback" : "update";
        File downloaded = null;
        try {
            AgentConfigStore store = new AgentConfigStore(appContext);
            String backendUrl = store.getBackendUrl();
            String feedUrl = ApkUpdateFeed.feedUrl(backendUrl, rollback);
            String yaml = fetchText(feedUrl);
            ApkUpdateFeed feed = ApkUpdateFeed.parse(yaml, feedUrl);
            version = feed.version;
            String current = currentVersionName();
            if (rollback) {
                if (!feed.isOlderThan(current)) {
                    throw new IllegalStateException(
                        "No previous version is available to roll back to"
                    );
                }
            } else if (!feed.isNewerThan(current)) {
                throw new IllegalStateException("Already up to date");
            }
            notifyStatus("downloading", version, "Downloading version " + version);
            File updatesDir = new File(appContext.getCacheDir(), "updates");
            if (!updatesDir.isDirectory() && !updatesDir.mkdirs()) {
                throw new IOException("Unable to create update cache directory");
            }
            downloaded = new File(updatesDir, feed.fileName);
            downloadVerified(feed, downloaded);
            verifyArchive(downloaded, feed.version);
            if (!appContext.getPackageManager().canRequestPackageInstalls()) {
                throw new IllegalStateException(
                    "Allow Install unknown apps for HOMEPOT Agent before " + mode
                );
            }
            notifyStatus(
                "installing",
                version,
                "Confirm installation of version " + version
            );
            installApk(downloaded, rollback, commandId, version);
            downloaded.delete();
            downloaded = null;
        } catch (Throwable error) {
            if (downloaded != null) {
                //noinspection ResultOfMethodCallIgnored
                downloaded.delete();
            }
            String detail = error.getMessage();
            if (detail == null || detail.trim().isEmpty()) {
                detail = "Unable to " + mode + " app";
            }
            Log.w(TAG, "APK " + mode + " failed: " + detail);
            notifyStatus("error", version, detail);
            reportResult(appContext, commandId, "failed", detail, version);
        }
    }

    private String currentVersionName() throws PackageManager.NameNotFoundException {
        PackageInfo info = appContext
            .getPackageManager()
            .getPackageInfo(appContext.getPackageName(), 0);
        return info.versionName != null ? info.versionName : BuildConfig.VERSION_NAME;
    }

    private static HttpURLConnection openSameOrigin(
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
                if (
                    !allowedOrigin.getProtocol().equalsIgnoreCase(next.getProtocol()) ||
                    !allowedOrigin.getHost().equalsIgnoreCase(next.getHost()) ||
                    allowedOrigin.getPort() != next.getPort()
                ) {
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

    private String fetchText(String feedUrl) throws IOException {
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
                PendingIntent pendingIntent = PendingIntent.getBroadcast(
                    appContext,
                    (int) (System.currentTimeMillis() & 0x7fffffff),
                    resultIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT |
                    PendingIntent.FLAG_MUTABLE
                );
                session.commit(pendingIntent.getIntentSender());
                committed = true;
            }
        } finally {
            if (!committed) {
                try {
                    installer.abandonSession(sessionId);
                } catch (RuntimeException ignored) {
                    // Best-effort cleanup of a failed install session.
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

    static void reportResult(
        Context context,
        String commandId,
        String status,
        String message,
        String version
    ) {
        if (commandId == null || commandId.trim().isEmpty()) return;
        Context appContext = context.getApplicationContext();
        Thread reporter = new Thread(
            () -> reportResultBlocking(appContext, commandId, status, message, version),
            "homepot-update-result"
        );
        reporter.setDaemon(true);
        reporter.start();
    }

    private static void reportResultBlocking(
        Context context,
        String commandId,
        String status,
        String message,
        String version
    ) {
        HttpURLConnection connection = null;
        try {
            AgentConfigStore store = new AgentConfigStore(context);
            String backendUrl = store.getBackendUrl();
            String deviceId = store.getDeviceId();
            String apiKey = store.getApiKey();
            if (
                backendUrl == null ||
                backendUrl.trim().isEmpty() ||
                deviceId == null ||
                apiKey == null
            ) {
                return;
            }
            String encodedId = URLEncoder.encode(commandId.trim(), "UTF-8");
            String url = (
                backendUrl.trim().replaceAll("/+$", "") +
                "/api/v1/devices/" +
                encodedId +
                "/status"
            );
            JSONObject result = new JSONObject();
            result.put("message", message == null ? "" : message);
            if (version != null) result.put("version", version);
            JSONObject body = new JSONObject();
            body.put("status", status);
            body.put("result", result);
            byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
            connection = (HttpURLConnection) new URL(url).openConnection();
            connection.setRequestMethod("PUT");
            connection.setDoOutput(true);
            connection.setConnectTimeout(15_000);
            connection.setReadTimeout(15_000);
            connection.setRequestProperty("Content-Type", "application/json");
            connection.setRequestProperty("X-Device-ID", deviceId);
            connection.setRequestProperty("X-API-Key", apiKey);
            connection.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream output = connection.getOutputStream()) {
                output.write(bytes);
            }
            int code = connection.getResponseCode();
            if (code < 200 || code >= 300) {
                Log.w(TAG, "Update result report failed (HTTP " + code + ")");
            }
        } catch (Exception error) {
            Log.w(TAG, "Update result report failed: " + error.getMessage());
        } finally {
            if (connection != null) connection.disconnect();
        }
    }
}
