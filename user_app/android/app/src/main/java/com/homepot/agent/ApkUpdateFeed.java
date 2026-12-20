package com.homepot.agent;

import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.net.URL;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Parsed Android update feed plus pure-Java validation helpers.
 *
 * <p>The feed is the small latest-android.yml / previous-android.yml published
 * under the dashboard downloads directory. Parsing stays dependency-free so the
 * update decision and checksum verification can be unit tested on the host JVM.
 */
final class ApkUpdateFeed {

    private static final Pattern VERSION_LINE = Pattern.compile(
        "^version:\\s*['\"]?([^'\"\\s]+)['\"]?\\s*$"
    );
    private static final Pattern URL_LINE = Pattern.compile(
        "^[ \\t-]*url:\\s*['\"]?([^'\"\\s]+)['\"]?\\s*$"
    );
    private static final Pattern PATH_LINE = Pattern.compile(
        "^path:\\s*['\"]?([^'\"\\s]+)['\"]?\\s*$"
    );
    private static final Pattern SHA512_LINE = Pattern.compile(
        "^[ \\t-]*sha512:\\s*['\"]?([A-Za-z0-9+/=_-]+)['\"]?\\s*$"
    );
    private static final Pattern SIZE_LINE = Pattern.compile(
        "^[ \\t-]*size:\\s*(\\d+)\\s*$"
    );
    private static final Pattern VERSION_PATTERN = Pattern.compile(
        "^v?\\d+(?:\\.\\d+){1,3}$"
    );
    private static final Pattern APK_NAME_PATTERN = Pattern.compile(
        "^[A-Za-z0-9][A-Za-z0-9._-]*\\.apk$"
    );
    private static final long MAX_APK_BYTES = 512L * 1024L * 1024L;

    final String version;
    final URL apkUrl;
    final String fileName;
    final long size;
    final String sha512;

    private ApkUpdateFeed(
        String version,
        URL apkUrl,
        String fileName,
        long size,
        String sha512
    ) {
        this.version = version;
        this.apkUrl = apkUrl;
        this.fileName = fileName;
        this.size = size;
        this.sha512 = sha512;
    }

    static ApkUpdateFeed parse(String yaml, String feedUrl) {
        if (yaml == null || yaml.trim().isEmpty()) {
            throw new IllegalArgumentException("Update feed is empty");
        }
        String version = null;
        String url = null;
        String path = null;
        String sha512 = null;
        long size = -1L;
        for (String line : yaml.split("\\r?\\n")) {
            Matcher matcher = VERSION_LINE.matcher(line);
            if (matcher.matches()) {
                if (version == null) version = matcher.group(1);
                continue;
            }
            matcher = URL_LINE.matcher(line);
            if (matcher.matches()) {
                if (url == null) url = matcher.group(1);
                continue;
            }
            matcher = PATH_LINE.matcher(line);
            if (matcher.matches()) {
                if (path == null) path = matcher.group(1);
                continue;
            }
            matcher = SHA512_LINE.matcher(line);
            if (matcher.matches()) {
                if (sha512 == null) sha512 = decodeSha512(matcher.group(1));
                continue;
            }
            matcher = SIZE_LINE.matcher(line);
            if (matcher.matches() && size < 0L) {
                try {
                    size = Long.parseLong(matcher.group(1));
                } catch (NumberFormatException error) {
                    throw new IllegalArgumentException("Invalid APK size in update feed");
                }
            }
        }
        if (version == null || !VERSION_PATTERN.matcher(version).matches()) {
            throw new IllegalArgumentException("Update feed has an invalid version");
        }
        String assetName = url != null ? url : path;
        if (
            assetName == null ||
            !APK_NAME_PATTERN.matcher(assetName).matches()
        ) {
            throw new IllegalArgumentException(
                "Update feed has an invalid APK filename"
            );
        }
        if (sha512 == null) {
            throw new IllegalArgumentException(
                "Update feed is missing the SHA-512 checksum"
            );
        }
        if (size <= 0L || size > MAX_APK_BYTES) {
            throw new IllegalArgumentException("Update feed has an invalid APK size");
        }
        try {
            URL base = new URL(feedUrl);
            URL resolved = new URL(base, assetName);
            if (!sameOrigin(base, resolved)) {
                throw new IllegalArgumentException(
                    "Update feed APK URL must share the feed origin"
                );
            }
            return new ApkUpdateFeed(version, resolved, assetName, size, sha512);
        } catch (IllegalArgumentException error) {
            throw error;
        } catch (Exception error) {
            throw new IllegalArgumentException(
                "Update feed URL is invalid",
                error
            );
        }
    }

    private static String decodeSha512(String raw) {
        String value = raw.trim();
        if (value.matches("^[0-9a-fA-F]{128}$")) {
            return value.toLowerCase(Locale.ROOT);
        }
        byte[] decoded;
        try {
            decoded = Base64.getDecoder().decode(value);
        } catch (IllegalArgumentException standardError) {
            try {
                decoded = Base64.getUrlDecoder().decode(value);
            } catch (IllegalArgumentException urlError) {
                throw new IllegalArgumentException(
                    "Update feed has an invalid SHA-512 checksum",
                    urlError
                );
            }
        }
        if (decoded.length != 64) {
            throw new IllegalArgumentException(
                "Update feed SHA-512 checksum must decode to 64 bytes"
            );
        }
        StringBuilder hex = new StringBuilder(128);
        for (byte item : decoded) {
            hex.append(String.format(Locale.ROOT, "%02x", item & 0xff));
        }
        return hex.toString();
    }

    static boolean sameOrigin(URL left, URL right) {
        if (left == null || right == null) return false;
        return (
            left.getProtocol().equalsIgnoreCase(right.getProtocol()) &&
            equalsIgnoreCase(left.getHost(), right.getHost()) &&
            left.getPort() == right.getPort()
        );
    }

    static String feedUrl(String backendUrl, boolean rollback) {
        if (backendUrl == null || backendUrl.trim().isEmpty()) {
            throw new IllegalArgumentException("Backend URL is required");
        }
        String base = backendUrl.trim();
        while (base.endsWith("/")) {
            base = base.substring(0, base.length() - 1);
        }
        base = base.replaceFirst("/api/v\\d+$", "");
        String feedPath = rollback
            ? "/downloads/previous-android.yml"
            : "/downloads/latest-android.yml";
        try {
            URL url = new URL(base + feedPath);
            String protocol = url.getProtocol();
            if (!"https".equalsIgnoreCase(protocol) && !"http".equalsIgnoreCase(protocol)) {
                throw new IllegalArgumentException(
                    "Backend URL must use http or https"
                );
            }
            return url.toString();
        } catch (IllegalArgumentException error) {
            throw error;
        } catch (Exception error) {
            throw new IllegalArgumentException("Backend URL is invalid", error);
        }
    }

    boolean isNewerThan(String currentVersion) {
        return compareVersions(version, currentVersion) > 0;
    }

    boolean isOlderThan(String currentVersion) {
        return compareVersions(version, currentVersion) < 0;
    }

    static int compareVersions(String left, String right) {
        String[] leftParts = versionParts(left);
        String[] rightParts = versionParts(right);
        int length = Math.max(leftParts.length, rightParts.length);
        for (int i = 0; i < length; i++) {
            int leftValue = i < leftParts.length
                ? Integer.parseInt(leftParts[i])
                : 0;
            int rightValue = i < rightParts.length
                ? Integer.parseInt(rightParts[i])
                : 0;
            if (leftValue != rightValue) {
                return Integer.compare(leftValue, rightValue);
            }
        }
        return 0;
    }

    private static String[] versionParts(String value) {
        if (value == null || !VERSION_PATTERN.matcher(value.trim()).matches()) {
            throw new IllegalArgumentException("Invalid version: " + value);
        }
        String normalized = value.trim();
        if (normalized.startsWith("v")) normalized = normalized.substring(1);
        return normalized.split("\\.");
    }

    static boolean verifyFile(File file, long expectedSize, String expectedSha512) {
        if (
            file == null ||
            !file.isFile() ||
            expectedSize <= 0L ||
            expectedSha512 == null
        ) {
            return false;
        }
        if (file.length() != expectedSize) return false;
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-512");
            try (
                InputStream input = new FileInputStream(file)
            ) {
                byte[] buffer = new byte[64 * 1024];
                int read;
                while ((read = input.read(buffer)) != -1) {
                    digest.update(buffer, 0, read);
                }
            }
            byte[] hash = digest.digest();
            StringBuilder hex = new StringBuilder(hash.length * 2);
            for (byte value : hash) {
                hex.append(String.format(Locale.ROOT, "%02x", value & 0xff));
            }
            return hex.toString().equalsIgnoreCase(expectedSha512);
        } catch (Exception error) {
            return false;
        }
    }

    private static boolean equalsIgnoreCase(String left, String right) {
        if (left == null) return right == null;
        return left.equalsIgnoreCase(right);
    }
}
