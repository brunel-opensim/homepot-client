package com.homepot.agent;

import android.content.Context;
import android.util.Log;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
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
        // Read newest file first so the Logs page does not parse the full
        // rotated history on every poll; only read older backups if needed.
        File[] files = new File[] {
            base,
            new File(base.getPath() + ".1"),
            new File(base.getPath() + ".2"),
        };
        int maxLines = Math.min(MAX_LIMIT, limit * 2);
        for (File file : files) {
            if (result.size() >= limit) {
                break;
            }
            if (!file.isFile()) {
                continue;
            }
            try {
                List<String> lines = readFileTailLines(file, maxLines);
                for (
                    int index = lines.size() - 1;
                    index >= 0 && result.size() < limit;
                    index--
                ) {
                    String line = lines.get(index);
                    if (line.trim().isEmpty()) {
                        continue;
                    }
                    try {
                        result.add(new JSONObject(line));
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
        return result;
    }

    /**
     * Return the last {@code maxLines} non-empty lines of a file.
     *
     * <p>Reads chunks backwards from the end (doubling if the chunk does not
     * contain enough complete lines) instead of parsing the entire rotated log
     * on every UI poll.
     */
    private static List<String> readFileTailLines(File file, int maxLines)
        throws IOException {
        long length = file.length();
        List<String> empty = new ArrayList<>();
        if (length <= 0 || maxLines <= 0) {
            return empty;
        }
        int readSize = (int) Math.min(length, 64L * 1024L);
        while (true) {
            byte[] data = new byte[readSize];
            try (RandomAccessFile random = new RandomAccessFile(file, "r")) {
                random.seek(length - readSize);
                random.readFully(data);
            }
            int start = 0;
            if (length - readSize > 0) {
                int newline = -1;
                for (int index = 0; index < data.length; index++) {
                    if (data[index] == '\n') {
                        newline = index;
                        break;
                    }
                }
                if (newline < 0) {
                    if (readSize >= length) {
                        return empty;
                    }
                    readSize = (int) Math.min(length, (long) readSize * 2);
                    continue;
                }
                // Discard the partial line crossing the chunk boundary.
                start = newline + 1;
            }
            String text = new String(
                data,
                start,
                data.length - start,
                StandardCharsets.UTF_8
            );
            List<String> lines = new ArrayList<>();
            for (String line : text.split("\n", -1)) {
                if (!line.trim().isEmpty()) {
                    lines.add(line);
                }
            }
            if (lines.size() >= maxLines || readSize >= length) {
                int from = Math.max(0, lines.size() - maxLines);
                return new ArrayList<>(lines.subList(from, lines.size()));
            }
            readSize = (int) Math.min(length, (long) readSize * 2);
        }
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
