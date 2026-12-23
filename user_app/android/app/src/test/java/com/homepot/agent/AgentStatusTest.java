package com.homepot.agent;

import static org.junit.Assert.assertEquals;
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
            true,
            AgentStatus.LOCAL_HEALTH_HEALTHY,
            AgentStatus.BACKEND_ONLINE,
            null
        );
        String json = status.toJson();
        assertTrue(json.contains("\"state\":\"running\""));
        assertTrue(json.contains("\"running\":true"));
        assertTrue(json.contains("\"runtimeVersion\":\"0.3.58\""));
        assertTrue(json.contains("\"osDetails\":\"Android 14\""));
        assertTrue(json.contains("\"lastHeartbeat\":\"2026-12-19T12:00:00Z\""));
        assertTrue(json.contains("\"lastBackendError\":null"));
        assertTrue(json.contains("\"localHealth\":\"healthy\""));
        assertTrue(json.contains("\"backendReachability\":\"online\""));
        assertTrue(json.contains("\"lastRuntimeError\":null"));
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
            false,
            null,
            null,
            null
        );
        String json = status.toJson();
        assertTrue(
            json.contains(
                "\"lastBackendError\":\"line \\\"one\\\"\\nline two\""
            )
        );
        assertTrue(json.contains("\"deviceId\":null"));
        assertTrue(json.contains("\"localHealth\":\"error\""));
        assertTrue(json.contains("\"backendReachability\":\"unknown\""));
    }

    @Test
    public void distinguishesLocalHealthFromBackendReachability() {
        assertEquals(
            AgentStatus.LOCAL_HEALTH_HEALTHY,
            AgentStatus.localHealth(
                AgentSupervisor.STATE_RECONNECTING,
                null
            )
        );
        assertEquals(
            AgentStatus.BACKEND_UNREACHABLE,
            AgentStatus.backendReachability(
                AgentSupervisor.STATE_RECONNECTING,
                "heartbeat_failed",
                "2026-12-19T12:00:00Z"
            )
        );
        assertEquals(
            AgentStatus.LOCAL_HEALTH_RESTARTING,
            AgentStatus.localHealth(
                AgentSupervisor.STATE_RECONNECTING,
                "Agent runtime hung"
            )
        );
        assertEquals(
            AgentStatus.LOCAL_HEALTH_ERROR,
            AgentStatus.localHealth(
                AgentSupervisor.STATE_ERROR,
                "crash loop"
            )
        );
        assertEquals(
            AgentStatus.BACKEND_UNKNOWN,
            AgentStatus.backendReachability(
                AgentSupervisor.STATE_ERROR,
                "heartbeat_failed",
                "2026-12-19T12:00:00Z"
            )
        );
    }

    @Test
    public void redactsCredentialsFromErrorDetails() {
        AgentStatus status = new AgentStatus(
            AgentSupervisor.STATE_RECONNECTING,
            true,
            "0.3.58",
            "Android 14",
            "2026-12-19T12:00:00Z",
            "api_key=secret-value heartbeat_failed",
            1,
            false,
            false,
            "unavailable",
            true,
            false,
            true,
            "device-1",
            "site-1",
            false,
            true,
            true,
            null,
            null,
            "token=abc123 Authorization: Bearer xyz987"
        );
        String json = status.toJson();
        assertFalse(json.contains("secret-value"));
        assertFalse(json.contains("abc123"));
        assertFalse(json.contains("xyz987"));
        assertTrue(json.contains("[REDACTED]"));
        assertEquals(
            "api_key=[REDACTED] heartbeat_failed",
            status.lastBackendError
        );
    }
}
