package com.homepot.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/**
 * Host-side (JVM) checks for the generated Android build configuration.
 */
public class AppConfigTest {

    @Test
    public void applicationIdMatchesAndroidProject() {
        assertEquals("com.homepot.agent", BuildConfig.APPLICATION_ID);
    }

    @Test
    public void versionNameFollowsPackageJsonSemver() {
        assertTrue(
            "Unexpected versionName: " + BuildConfig.VERSION_NAME,
            BuildConfig.VERSION_NAME.matches("\\d+\\.\\d+\\.\\d+.*")
        );
    }

    @Test
    public void versionCodeIsPositive() {
        assertTrue(BuildConfig.VERSION_CODE > 0);
    }

    @Test
    public void versionCodeFollowsSemverMapping() {
        String[] parts = BuildConfig.VERSION_NAME.split("\\.");
        int expected = 0;
        for (int i = 0; i < 3; i++) {
            expected = expected * 100 + Integer.parseInt(parts[i]);
        }
        assertEquals(expected, BuildConfig.VERSION_CODE);
    }
}
