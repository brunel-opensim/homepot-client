package com.homepot.agent;

/** Immutable status snapshot returned by the Android agent plugin. */
final class AgentStatus {

    static final String STATE_STOPPED = AgentSupervisor.STATE_STOPPED;
    static final String STATE_STARTING = AgentSupervisor.STATE_STARTING;
    static final String STATE_RUNNING = AgentSupervisor.STATE_RUNNING;
    static final String STATE_RECONNECTING = AgentSupervisor.STATE_RECONNECTING;
    static final String STATE_ERROR = AgentSupervisor.STATE_ERROR;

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
        boolean rollbackSupported
    ) {
        this.state = state;
        this.running = running;
        this.runtimeVersion = runtimeVersion;
        this.osDetails = osDetails;
        this.lastHeartbeat = lastHeartbeat;
        this.lastBackendError = lastBackendError;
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
