package com.homepot.agent;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.util.Log;

/**
 * Watches the default Android network and wakes the agent on connectivity gain.
 *
 * <p>Wi-Fi/mobile handoffs and Doze resume can leave the Python runtime's HTTP
 * keep-alive pool pointing at the old transport. {@link AgentRuntimeManager}
 * forwards {@link Listener#onNetworkAvailable()} to the embedded runtime, which
 * resets its HTTP connections and wakes heartbeat/command polling immediately.
 */
final class AgentNetworkMonitor {

    private static final String TAG = "HomepotNetworkMonitor";
    private static final long MIN_WAKE_INTERVAL_MS = 1_000L;

    interface Listener {
        void onNetworkAvailable();
    }

    private final Listener listener;
    private final ConnectivityManager connectivityManager;
    private final ConnectivityManager.NetworkCallback callback;
    private boolean registered = false;
    private long lastWakeAtMs = 0L;

    AgentNetworkMonitor(Context context, Listener listener) {
        Context appContext = context.getApplicationContext();
        this.listener = listener;
        this.connectivityManager = (ConnectivityManager) appContext.getSystemService(
            Context.CONNECTIVITY_SERVICE
        );
        this.callback = new ConnectivityManager.NetworkCallback() {
            @Override
            public void onAvailable(Network network) {
                notifyIfUsable(network, null);
            }

            @Override
            public void onCapabilitiesChanged(
                Network network,
                NetworkCapabilities networkCapabilities
            ) {
                notifyIfUsable(network, networkCapabilities);
            }
        };
    }

    /** Register the default-network callback (idempotent and fail-safe). */
    void start() {
        synchronized (this) {
            if (registered || connectivityManager == null) {
                return;
            }
            try {
                connectivityManager.registerDefaultNetworkCallback(callback);
                registered = true;
            } catch (RuntimeException error) {
                Log.w(
                    TAG,
                    "Unable to register network callback: " + error.getMessage()
                );
            }
        }
    }

    /** Unregister the default-network callback. */
    void stop() {
        synchronized (this) {
            if (!registered || connectivityManager == null) {
                return;
            }
            try {
                connectivityManager.unregisterNetworkCallback(callback);
            } catch (RuntimeException error) {
                Log.w(
                    TAG,
                    "Unable to unregister network callback: " + error.getMessage()
                );
            }
            registered = false;
        }
    }

    private void notifyIfUsable(
        Network network,
        NetworkCapabilities networkCapabilities
    ) {
        NetworkCapabilities effective = networkCapabilities;
        if (effective == null && connectivityManager != null) {
            try {
                effective = connectivityManager.getNetworkCapabilities(network);
            } catch (RuntimeException ignored) {
                // Treat missing capabilities as not yet validated.
            }
        }
        if (
            effective == null ||
            !effective.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) ||
            !effective.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
        ) {
            return;
        }
        long now = System.currentTimeMillis();
        synchronized (this) {
            if (now - lastWakeAtMs < MIN_WAKE_INTERVAL_MS) {
                return;
            }
            lastWakeAtMs = now;
        }
        try {
            listener.onNetworkAvailable();
        } catch (RuntimeException error) {
            Log.w(
                TAG,
                "Network wake listener failed: " + error.getMessage()
            );
        }
    }
}
