package com.homepot.agent;

import java.util.regex.Pattern;

/** Immutable status snapshot returned by the Android agent plugin. */
final class AgentStatus {

    static final String STATE_STOPPED = AgentSupervisor.STATE_STOPPED;
    static final String STATE_STARTING = AgentSupervisor.STATE_STARTING;
    static final String STATE_RUNNING = AgentSupervisor.STATE_RUNNING;
    static final String STATE_RECONNECTING = AgentSupervisor.STATE_RECONNECTING;
    static final String STATE_ERROR = AgentSupervisor.STATE_ERROR;

    static final String LOCAL_HEALTH_HEALTHY = "healthy";
    static final String LOCAL_HEALTH_STARTING = "starting";
    static final String LOCAL_HEALTH_RESTARTING = "restarting";
    static final String LOCAL_HEALTH_ERROR = "error";
    static final String LOCAL_HEALTH_STOPPED = "stopped";
    static final String LOCAL_HEALTH_UNKNOWN = "unknown";

    static final String BACKEND_ONLINE = "online";
    static final String BACKEND_UNREACHABLE = "unreachable";
    static final String BACKEND_UNKNOWN = "unknown";

    private static final Pattern SECRET_PAIR_PATTERN = Pattern.compile(
        "(?i)((?:api[_-]?key|token|authorization|password|secret|device_token)\\s*[:=]\\s*)(\\S+)"
    );
    private static final Pattern BEARER_PATTERN = Pattern.compile(
        "(?i)(bearer\\s+)(\\S+)"
    );
    private static final int MAX_DETAIL_CHARS = 300;

    final String state;
    final boolean running;
    final String runtimeVersion;
    final String osDetails;
    final String lastHeartbeat;
    final String lastBackendError;
    final int restartCount;
    final boolean pushTokenPresent;
    final boolean pushAvailable;
    final String pushChannel;
    final boolean pollingFallback;
    final boolean batteryOptimizationIgnored;
    final boolean provisioned;
    final String deviceId;
    final String siteId;
    final boolean unpaired;
    final boolean notificationPermission;
    final boolean rollbackSupported;
    final String localHealth;
    final String backendReachability;
    final String lastRuntimeError;

    AgentStatus(
        String state,
        boolean running,
        String runtimeVersion,
        String osDetails,
        String lastHeartbeat,
        String lastBackendError,
        int restartCount,
        boolean pushTokenPresent,
        boolean pushAvailable,
        String pushChannel,
        boolean pollingFallback,
        boolean batteryOptimizationIgnored,
        boolean provisioned,
        String deviceId,
        String siteId,
        boolean unpaired,
        boolean notificationPermission,
        boolean rollbackSupported,
        String localHealth,
        String backendReachability,
        String lastRuntimeError
    ) {
        this.state = state;
        this.running = running;
        this.runtimeVersion = runtimeVersion;
        this.osDetails = osDetails;
        this.lastHeartbeat = lastHeartbeat;
        this.lastBackendError = sanitizeDetail(lastBackendError);
        this.restartCount = restartCount;
        this.pushTokenPresent = pushTokenPresent;
        this.pushAvailable = pushAvailable;
        this.pushChannel = pushChannel;
        this.pollingFallback = pollingFallback;
        this.batteryOptimizationIgnored = batteryOptimizationIgnored;
        this.provisioned = provisioned;
        this.deviceId = deviceId;
        this.siteId = siteId;
        this.unpaired = unpaired;
        this.notificationPermission = notificationPermission;
        this.rollbackSupported = rollbackSupported;
        this.lastRuntimeError = sanitizeDetail(lastRuntimeError);
        this.localHealth =
            localHealth == null || localHealth.trim().isEmpty()
                ? localHealth(state, this.lastRuntimeError)
                : localHealth;
        this.backendReachability =
            backendReachability == null ||
            backendReachability.trim().isEmpty()
                ? backendReachability(
                    state,
                    this.lastBackendError,
                    lastHeartbeat
                )
                : backendReachability;
    }

    /** Compute local runtime health independently from backend reachability. */
    static String localHealth(String state, String lastRuntimeError) {
        if (STATE_STOPPED.equals(state)) {
            return LOCAL_HEALTH_STOPPED;
        }
        if (STATE_ERROR.equals(state)) {
            return LOCAL_HEALTH_ERROR;
        }
        if (STATE_STARTING.equals(state)) {
            return LOCAL_HEALTH_STARTING;
        }
        if (STATE_RUNNING.equals(state)) {
            return LOCAL_HEALTH_HEALTHY;
        }
        if (STATE_RECONNECTING.equals(state)) {
            return (
                    lastRuntimeError == null ||
                    lastRuntimeError.trim().isEmpty()
                )
                ? LOCAL_HEALTH_HEALTHY
                : LOCAL_HEALTH_RESTARTING;
        }
        return LOCAL_HEALTH_UNKNOWN;
    }

    /** Compute backend reachability without conflating it with local errors. */
    static String backendReachability(
        String state,
        String lastBackendError,
        String lastHeartbeat
    ) {
        if (STATE_STOPPED.equals(state) || STATE_ERROR.equals(state)) {
            return BACKEND_UNKNOWN;
        }
        if (
            lastBackendError != null && !lastBackendError.trim().isEmpty()
        ) {
            return BACKEND_UNREACHABLE;
        }
        if (lastHeartbeat != null && !lastHeartbeat.trim().isEmpty()) {
            return BACKEND_ONLINE;
        }
        return BACKEND_UNKNOWN;
    }

    /** Bound error details and redact common credential/token patterns. */
    static String sanitizeDetail(String value) {
        if (value == null) {
            return null;
        }
        String cleaned = value.trim();
        if (cleaned.isEmpty()) {
            return cleaned;
        }
        cleaned = BEARER_PATTERN.matcher(cleaned).replaceAll("$1[REDACTED]");
        cleaned = SECRET_PAIR_PATTERN.matcher(cleaned).replaceAll("$1[REDACTED]");
        if (cleaned.length() > MAX_DETAIL_CHARS) {
            cleaned = cleaned.substring(0, MAX_DETAIL_CHARS) + "...";
        }
        return cleaned;
    }

    /** Build a deterministic JSON representation without Android dependencies. */
    String toJson() {
        StringBuilder out = new StringBuilder(256);
        out.append('{');
        appendString(out, "state", state, true);
        appendBoolean(out, "running", running, false);
        appendString(out, "runtimeVersion", runtimeVersion, false);
        appendString(out, "osDetails", osDetails, false);
        appendString(out, "lastHeartbeat", lastHeartbeat, false);
        appendString(out, "lastBackendError", lastBackendError, false);
        appendString(out, "localHealth", localHealth, false);
        appendString(out, "backendReachability", backendReachability, false);
        appendString(out, "lastRuntimeError", lastRuntimeError, false);
        appendInt(out, "restartCount", restartCount, false);
        appendBoolean(out, "pushTokenPresent", pushTokenPresent, false);
        appendBoolean(out, "pushAvailable", pushAvailable, false);
        appendString(out, "pushChannel", pushChannel, false);
        appendBoolean(out, "pollingFallback", pollingFallback, false);
        appendBoolean(
            out,
            "batteryOptimizationIgnored",
            batteryOptimizationIgnored,
            false
        );
        appendBoolean(out, "provisioned", provisioned, false);
        appendString(out, "deviceId", deviceId, false);
        appendString(out, "siteId", siteId, false);
        appendBoolean(out, "unpaired", unpaired, false);
        appendBoolean(
            out,
            "notificationPermission",
            notificationPermission,
            false
        );
        appendBoolean(
            out,
            "rollbackSupported",
            rollbackSupported,
            false
        );
        out.append('}');
        return out.toString();
    }

    private static void appendString(
        StringBuilder out,
        String name,
        String value,
        boolean first
    ) {
        appendName(out, name, first);
        if (value == null) {
            out.append("null");
        } else {
            out.append('"').append(escape(value)).append('"');
        }
    }

    private static void appendBoolean(
        StringBuilder out,
        String name,
        boolean value,
        boolean first
    ) {
        appendName(out, name, first);
        out.append(value);
    }

    private static void appendInt(
        StringBuilder out,
        String name,
        int value,
        boolean first
    ) {
        appendName(out, name, first);
        out.append(value);
    }

    private static void appendName(
        StringBuilder out,
        String name,
        boolean first
    ) {
        if (!first) {
            out.append(',');
        }
        out.append('"').append(name).append("\":");
    }

    static String escape(String value) {
        StringBuilder escaped = new StringBuilder(value.length() + 16);
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            switch (ch) {
                case '"':
                    escaped.append("\\\"");
                    break;
                case '\\':
                    escaped.append("\\\\");
                    break;
                case '\b':
                    escaped.append("\\b");
                    break;
                case '\f':
                    escaped.append("\\f");
                    break;
                case '\n':
                    escaped.append("\\n");
                    break;
                case '\r':
                    escaped.append("\\r");
                    break;
                case '\t':
                    escaped.append("\\t");
                    break;
                default:
                    if (ch < 0x20) {
                        escaped.append(
                            String.format(
                                java.util.Locale.ROOT,
                                "\\u%04x",
                                (int) ch
                            )
                        );
                    } else {
                        escaped.append(ch);
                    }
            }
        }
        return escaped.toString();
    }
}
