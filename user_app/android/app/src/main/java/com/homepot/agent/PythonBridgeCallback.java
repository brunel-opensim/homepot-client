package com.homepot.agent;

import android.content.Context;
import org.json.JSONException;
import org.json.JSONObject;

/** Receives JSON bridge events from the Python runtime on the service thread. */
public final class PythonBridgeCallback {

    private final Context context;
    private final int generation;
    private final AgentSupervisor.RuntimeCallbacks callbacks;

    PythonBridgeCallback(
        Context context,
        int generation,
        AgentSupervisor.RuntimeCallbacks callbacks
    ) {
        this.context = context.getApplicationContext();
        this.generation = generation;
        this.callbacks = callbacks;
    }

    /** Handle one serialized bridge event from Python. */
    public void onEvent(String rawJson) {
        callbacks.onBridgeActivity(generation);
        JSONObject envelope;
        try {
            envelope = new JSONObject(rawJson == null ? "{}" : rawJson);
        } catch (JSONException error) {
            throw new IllegalArgumentException(
                "Bridge event is not valid JSON",
                error
            );
        }
        String event = envelope.optString("event", "");
        JSONObject payload = envelope.optJSONObject("payload");
        if (payload == null) {
            payload = new JSONObject();
        }
        if ("status_changed".equals(event)) {
            callbacks.onStatusEvent(
                generation,
                payload.optString("status", ""),
                optionalString(payload, "last_heartbeat"),
                optionalString(payload, "error")
            );
        } else if ("lifecycle_changed".equals(event)) {
            if ("running".equals(payload.optString("state", ""))) {
                callbacks.onRuntimeRunning(generation);
            }
        } else if ("runtime_alive".equals(event)) {
            callbacks.onRuntimeAlive(generation);
            return;
        } else if ("notify_user".equals(event)) {
            JSONObject actionResult = NativeActionExecutor.execute(
                context,
                "notify_user",
                payload.toString()
            );
            if (!actionResult.optBoolean("ok", false)) {
                throw new IllegalStateException(
                    actionResult.optString(
                        "error",
                        "Notifications are disabled or permission is not granted"
                    )
                );
            }
        }
        callbacks.onBridgeEvent(generation, event, payload.toString());
    }

    /** Snake-case alias for Python attribute access compatibility. */
    public void on_event(String rawJson) {
        onEvent(rawJson);
    }

    /** Execute a request-response native action for the Python runtime. */
    public String executeAction(String action, String payloadJson) {
        return NativeActionExecutor.execute(
            context,
            action,
            payloadJson
        ).toString();
    }

    /** Snake-case alias for Python attribute access compatibility. */
    public String execute_action(String action, String payloadJson) {
        return executeAction(action, payloadJson);
    }

    private static String optionalString(JSONObject object, String key) {
        if (!object.has(key) || object.isNull(key)) {
            return null;
        }
        return object.optString(key, null);
    }
}
