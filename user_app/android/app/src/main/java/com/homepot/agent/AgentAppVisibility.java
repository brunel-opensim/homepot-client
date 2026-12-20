package com.homepot.agent;

import android.content.Context;
import android.os.Bundle;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Main-process app visibility plus an agent-process query for the same state.
 *
 * <p>The main process owns the resumed activity flag. If {@code :agent} is
 * recreated while the activity stays resumed, it queries this main-process
 * provider state before falling back to its cached flag.
 */
final class AgentAppVisibility {

    private static final AtomicBoolean MAIN_FOREGROUND =
        new AtomicBoolean(false);

    private AgentAppVisibility() {}

    static void setMainForeground(boolean visible) {
        MAIN_FOREGROUND.set(visible);
    }

    static boolean isMainForeground() {
        return MAIN_FOREGROUND.get();
    }

    /** Query main-process visibility from {@code :agent}; null on failure. */
    static Boolean queryMainForeground(Context context) {
        try {
            Bundle result = AgentProviderClient.call(
                context,
                AgentStoreProvider.AUTHORITY_SUFFIX,
                "Credential storage",
                AgentStoreProvider.METHOD_IS_APP_FOREGROUND,
                null,
                null
            );
            return result.getBoolean(
                AgentStoreProvider.KEY_VALUE,
                false
            );
        } catch (RuntimeException error) {
            return null;
        }
    }
}
