package com.homepot.agent;

import android.content.Context;
import android.util.Log;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.UUID;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Bounded native application event log shared with the User App Logs page.
 *
 * <p>This is the Android counterpart to the desktop Electron
 * {@code app-events.json}: small JSON-lines records for lifecycle and
 * diagnostics events (service start/stop, FCM, updates, unpair, setup, etc.)
 * stored under the app-private {@code files/logs/} directory. The log rotates
 * so it cannot grow without bound; credentials and tokens are never written.
 */
final class AppEventLog {

    static final String LOG_DIR = "logs";
    static final String LOG_FILE = "app-events.jsonl";
    static final int DEFAULT_LIMIT = 15;
    static final int MAX_LIMIT = 200;

    private static final String TAG = "HomepotAppLog";
    private static final long MAX_BYTES = 1024L * 1024L;
    private static final int BACKUP_COUNT = 2;
    private static final int MAX_CATEGORY_CHARS = 64;
    private static final int MAX_MESSAGE_CHARS = 2000;
    private static final Object LOCK = new Object();

    private AppEventLog() {}

    static void info(Context context, String category, String message) {
        record(context, "info", category, message);
    }

    static void warning(Context context, String category, String message) {
        record(context, "warning", category, message);
    }

    static void error(Context context, String category, String message) {
        record(context, "error", category, message);
    }

    /** Append one bounded JSON line; failures are logged and swallowed. */
    static void record(
        Context context,
        String level,
        String category,
        String message
    ) {
        if (context == null) {
            return;
        }
        try {
            Context appContext = context.getApplicationContext();
            File dir = new File(appContext.getFilesDir(), LOG_DIR);
            if (!dir.isDirectory() && !dir.mkdirs()) {
                Log.w(TAG, "Unable to create app event log directory");
                return;
            }
            JSONObject entry = new JSONObject();
            entry.put("id", UUID.randomUUID().toString());
            entry.put("timestamp", Instant.now().toString());
            entry.put("level", normalizeLevel(level));
            entry.put(
                "category",
                truncate(
                    normalizeText(category, "application"),
                    MAX_CATEGORY_CHARS
                )
            );
            entry.put(
                "message",
                truncate(normalizeText(message, ""), MAX_MESSAGE_CHARS)
            );
            byte[] line = (entry.toString() + "\n").getBytes(
                StandardCharsets.UTF_8
            );
            synchronized (LOCK) {
                File logFile = new File(dir, LOG_FILE);
                rotateIfNeeded(logFile, line.length);
                try (FileOutputStream output = new FileOutputStream(logFile, true)) {
                    output.write(line);
                }
            }
        } catch (Throwable error) {
            Log.w(
                TAG,
                "Unable to persist app event: " + error.getMessage()
            );
        }
    }

    /** Return up to {@code requestedLimit} recent entries, newest first. */
    static List<JSONObject> readRecent(Context context, int requestedLimit) {
        int limit = requestedLimit;
        if (limit <= 0) {
            limit = DEFAULT_LIMIT;
        }
        limit = Math.min(limit, MAX_LIMIT);
        List<JSONObject> result = new ArrayList<>();
        if (context == null) {
            return result;
        }
        File dir = new File(
            context.getApplicationContext().getFilesDir(),
            LOG_DIR
        );
        File base = new File(dir, LOG_FILE);
        List<File> files = new ArrayList<>();
        for (int index = BACKUP_COUNT; index >= 1; index--) {
            files.add(new File(base.getPath() + "." + index));
        }
        files.add(base);

        Deque<JSONObject> recent = new ArrayDeque<>();
        for (File file : files) {
            if (!file.isFile()) {
                continue;
            }
            try (
                BufferedReader reader = new BufferedReader(
                    new InputStreamReader(
                        new FileInputStream(file),
                        StandardCharsets.UTF_8
                    )
                )
            ) {
                String line;
                while ((line = reader.readLine()) != null) {
                    if (line.trim().isEmpty()) {
                        continue;
                    }
                    try {
                        recent.addLast(new JSONObject(line));
                        if (recent.size() > limit) {
                            recent.removeFirst();
                        }
                    } catch (JSONException ignored) {
                        // Skip a torn or malformed line without failing the page.
                    }
                }
            } catch (Throwable error) {
                Log.w(
                    TAG,
                    "Unable to read app event log: " + error.getMessage()
                );
            }
        }
        while (!recent.isEmpty()) {
            result.add(recent.removeLast());
        }
        return result;
    }

    private static void rotateIfNeeded(File logFile, int incomingBytes) {
        if (
            !logFile.exists() ||
            logFile.length() + incomingBytes <= MAX_BYTES
        ) {
            return;
        }
        deleteQuietly(new File(logFile.getPath() + "." + BACKUP_COUNT));
        for (int index = BACKUP_COUNT - 1; index >= 1; index--) {
            File source = new File(logFile.getPath() + "." + index);
            File target = new File(logFile.getPath() + "." + (index + 1));
            if (source.exists()) {
                deleteQuietly(target);
                if (!source.renameTo(target)) {
                    Log.w(
                        TAG,
                        "Unable to rotate app event log backup " + index
                    );
                }
            }
        }
        File first = new File(logFile.getPath() + ".1");
        deleteQuietly(first);
        if (!logFile.renameTo(first)) {
            // Keep the log bounded even if rotation rename is unavailable.
            deleteQuietly(logFile);
        }
    }

    private static void deleteQuietly(File file) {
        if (file.exists() && !file.delete()) {
            Log.w(TAG, "Unable to delete app event log " + file.getName());
        }
    }

    private static String normalizeLevel(String level) {
        String value = level == null ? "" : level.trim().toLowerCase();
        if ("warning".equals(value) || "warn".equals(value)) {
            return "warning";
        }
        if ("error".equals(value) || "critical".equals(value)) {
            return "error";
        }
        return "info";
    }

    private static String normalizeText(String value, String fallback) {
        if (value == null) {
            return fallback;
        }
        String trimmed = value.trim();
        return trimmed.isEmpty() ? fallback : trimmed;
    }

    private static String truncate(String value, int maxChars) {
        if (value.length() <= maxChars) {
            return value;
        }
        return value.substring(0, maxChars);
    }
}
