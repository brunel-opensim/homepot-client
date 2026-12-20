package com.homepot.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.io.File;
import java.io.FileOutputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.Locale;
import org.junit.Test;

/** Host-side tests for Android APK update feed parsing and verification. */
public class ApkUpdateFeedTest {

    private static final String BASED64_SHA512 = Base64.getEncoder()
        .encodeToString(new byte[64]);

    private static final String FEED =
        "version: 0.3.59\n" +
        "files:\n" +
        "  - url: homepot-agent-0.3.59-android.apk\n" +
        "    sha512: " +
        BASED64_SHA512 +
        "\n" +
        "    size: 12345\n" +
        "path: homepot-agent-0.3.59-android.apk\n" +
        "sha512: " +
        BASED64_SHA512 +
        "\n" +
        "releaseDate: '2026-12-20T00:00:00Z'\n";

    @Test
    public void parsesPublishedAndroidFeedAndResolvesSameOriginUrl() {
        ApkUpdateFeed feed = ApkUpdateFeed.parse(
            FEED,
            "https://homepot.cabera.com/downloads/latest-android.yml"
        );
        assertEquals("0.3.59", feed.version);
        assertEquals("homepot-agent-0.3.59-android.apk", feed.fileName);
        assertEquals(12345L, feed.size);
        assertEquals(
            "https://homepot.cabera.com/downloads/homepot-agent-0.3.59-android.apk",
            feed.apkUrl.toString()
        );
        assertTrue(feed.isNewerThan("0.3.58"));
        assertFalse(feed.isNewerThan("0.3.59"));
        assertTrue(feed.isOlderThan("0.3.60"));
        assertFalse(feed.isOlderThan("0.3.59"));
    }

    @Test
    public void buildsLatestAndPreviousFeedUrlsFromBackendOrigins() {
        assertEquals(
            "https://homepot.cabera.com/downloads/latest-android.yml",
            ApkUpdateFeed.feedUrl("https://homepot.cabera.com/", false)
        );
        assertEquals(
            "https://homepot.cabera.com/downloads/previous-android.yml",
            ApkUpdateFeed.feedUrl("https://homepot.cabera.com/api/v1", true)
        );
    }

    @Test
    public void rejectsUnsafeFilenameAndInvalidFeedFields() {
        String unsafe = FEED.replace(
            "homepot-agent-0.3.59-android.apk",
            "../homepot-agent-0.3.59-android.apk"
        );
        try {
            ApkUpdateFeed.parse(
                unsafe,
                "https://homepot.cabera.com/downloads/latest-android.yml"
            );
            throw new AssertionError("Expected unsafe URL rejection");
        } catch (IllegalArgumentException expected) {
            assertTrue(expected.getMessage().contains("filename"));
        }
        try {
            ApkUpdateFeed.parse(
                FEED.replace("0.3.59", "not-a-version"),
                "https://homepot.cabera.com/downloads/latest-android.yml"
            );
            throw new AssertionError("Expected invalid version rejection");
        } catch (IllegalArgumentException expected) {
            assertTrue(expected.getMessage().contains("version"));
        }
        try {
            ApkUpdateFeed.feedUrl("file:///tmp/backend", false);
            throw new AssertionError("Expected scheme rejection");
        } catch (IllegalArgumentException expected) {
            assertTrue(expected.getMessage().contains("http"));
        }
        try {
            ApkUpdateFeed.parse(
                FEED.replace(BASED64_SHA512, "not-valid-sha"),
                "https://homepot.cabera.com/downloads/latest-android.yml"
            );
            throw new AssertionError("Expected invalid checksum rejection");
        } catch (IllegalArgumentException expected) {
            assertTrue(expected.getMessage().contains("SHA-512"));
        }
    }

    @Test
    public void comparesVersionsNumerically() {
        assertEquals(0, ApkUpdateFeed.compareVersions("0.3.58", "v0.3.58"));
        assertTrue(ApkUpdateFeed.compareVersions("0.10.0", "0.9.9") > 0);
        assertTrue(ApkUpdateFeed.compareVersions("0.3.5", "0.3.58") < 0);
        assertTrue(ApkUpdateFeed.compareVersions("1.0", "0.9.9") > 0);
    }

    @Test
    public void checksSameOriginForFeedAndDownloadUrls() throws Exception {
        URL feed = new URL(
            "https://homepot.cabera.com/downloads/latest-android.yml"
        );
        assertTrue(
            ApkUpdateFeed.sameOrigin(
                feed,
                new URL(
                    "https://homepot.cabera.com/downloads/homepot-agent-0.3.59-android.apk"
                )
            )
        );
        assertFalse(
            ApkUpdateFeed.sameOrigin(
                feed,
                new URL(
                    "http://homepot.cabera.com/downloads/homepot-agent-0.3.59-android.apk"
                )
            )
        );
        assertFalse(
            ApkUpdateFeed.sameOrigin(
                feed,
                new URL(
                    "https://evil.example/downloads/homepot-agent-0.3.59-android.apk"
                )
            )
        );
        assertFalse(
            ApkUpdateFeed.sameOrigin(
                feed,
                new URL(
                    "https://homepot.cabera.com:8443/downloads/homepot-agent-0.3.59-android.apk"
                )
            )
        );
    }

    @Test
    public void verifiesFileSizeAndBase64Sha512Checksum() throws Exception {
        File file = File.createTempFile("homepot-apk-test", ".apk");
        try {
            byte[] data = "fake apk bytes".getBytes(StandardCharsets.UTF_8);
            try (FileOutputStream output = new FileOutputStream(file)) {
                output.write(data);
            }
            MessageDigest digest = MessageDigest.getInstance("SHA-512");
            byte[] hash = digest.digest(data);
            StringBuilder hex = new StringBuilder(hash.length * 2);
            for (byte value : hash) {
                hex.append(String.format(Locale.ROOT, "%02x", value & 0xff));
            }
            assertTrue(
                ApkUpdateFeed.verifyFile(file, data.length, hex.toString())
            );
            assertFalse(
                ApkUpdateFeed.verifyFile(file, data.length + 1, hex.toString())
            );
            assertFalse(
                ApkUpdateFeed.verifyFile(file, data.length, "0".repeat(128))
            );

            String base64 = Base64.getEncoder().encodeToString(hash);
            String feedYaml = FEED
                .replace(BASED64_SHA512, base64)
                .replace("12345", String.valueOf(data.length));
            ApkUpdateFeed parsed = ApkUpdateFeed.parse(
                feedYaml,
                "https://homepot.cabera.com/downloads/latest-android.yml"
            );
            assertEquals(hex.toString(), parsed.sha512);
            assertTrue(
                ApkUpdateFeed.verifyFile(file, data.length, parsed.sha512)
            );
        } finally {
            //noinspection ResultOfMethodCallIgnored
            file.delete();
        }
    }
}
