package com.homepot.agent;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/** Host-side tests for plugin status JSON serialization. */
public class AgentStatusTest {

    @Test
    public void serializesAllExpectedFieldsWithoutSecrets() {
        AgentStatus status = new AgentStatus(
            AgentSupervisor.STATE_RUNNING,
            true,
            "0.3.58",
            "Android 14",
            "2026-12-19T12:00:00Z",
            null,
            2,
            false,
            false,
            "unavailable",
            true,
            true,
            true,
            "device-1",
            "site-1",
            false,
            true,
            true
        );
        String json = status.toJson();
        assertTrue(json.contains("\"state\":\"running\""));
        assertTrue(json.contains("\"running\":true"));
        assertTrue(json.contains("\"runtimeVersion\":\"0.3.58\""));
        assertTrue(json.contains("\"osDetails\":\"Android 14\""));
        assertTrue(json.contains("\"lastHeartbeat\":\"2026-12-19T12:00:00Z\""));
        assertTrue(json.contains("\"lastBackendError\":null"));
        assertTrue(json.contains("\"restartCount\":2"));
        assertTrue(json.contains("\"pushTokenPresent\":false"));
        assertTrue(json.contains("\"pushAvailable\":false"));
        assertTrue(json.contains("\"pushChannel\":\"unavailable\""));
        assertTrue(json.contains("\"pollingFallback\":true"));
        assertTrue(json.contains("\"batteryOptimizationIgnored\":true"));
        assertTrue(json.contains("\"provisioned\":true"));
        assertTrue(json.contains("\"deviceId\":\"device-1\""));
        assertTrue(json.contains("\"siteId\":\"site-1\""));
        assertTrue(json.contains("\"unpaired\":false"));
        assertTrue(json.contains("\"notificationPermission\":true"));
        assertTrue(json.contains("\"rollbackSupported\":true"));
        assertFalse(json.contains("api_key"));
        assertFalse(json.contains("apiKey"));
    }

    @Test
    public void escapesSpecialCharactersInStringFields() {
        AgentStatus status = new AgentStatus(
            AgentSupervisor.STATE_ERROR,
            false,
            "0.3.58",
            "Android 14",
            null,
            "line \"one\"\nline two",
            0,
            false,
            false,
            "unavailable",
            true,
            false,
            false,
            null,
            null,
            false,
            false,
            false
        );
        String json = status.toJson();
        assertTrue(
            json.contains(
                "\"lastBackendError\":\"line \\\"one\\\"\\nline two\""
            )
        );
        assertTrue(json.contains("\"deviceId\":null"));
    }
}
