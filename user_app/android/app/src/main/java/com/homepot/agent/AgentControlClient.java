package com.homepot.agent;

import android.content.Context;
import android.os.Bundle;
import android.util.Log;

/** Synchronous ContentProvider client for the {@code :agent} control API. */
final class AgentControlClient {

    private static final String TAG = "HomepotAgentControl";

    private AgentControlClient() {}

    static Bundle call(
        Context context,
        String method,
        String arg,
        Bundle extras
    ) {
        return AgentProviderClient.call(
            context,
            AgentControlProvider.AUTHORITY_SUFFIX,
            "Agent control",
            method,
            arg,
            extras
        );
    }

    static Bundle callBestEffort(
        Context context,
        String method,
        String arg,
        Bundle extras
    ) {
        try {
            return call(context, method, arg, extras);
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Agent control call failed (" + method + "): " +
                error.getMessage()
            );
            return null;
        }
    }

    static boolean booleanCall(
        Context context,
        String method,
        String arg,
        Bundle extras
    ) {
        return call(context, method, arg, extras).getBoolean(
            AgentControlProvider.KEY_VALUE,
            false
        );
    }

    static boolean booleanBestEffort(
        Context context,
        String method,
        String arg,
        Bundle extras
    ) {
        Bundle result = callBestEffort(context, method, arg, extras);
        return (
            result != null &&
            result.getBoolean(AgentControlProvider.KEY_VALUE, false)
        );
    }
}
