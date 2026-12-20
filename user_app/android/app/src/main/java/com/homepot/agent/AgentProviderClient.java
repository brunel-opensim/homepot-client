package com.homepot.agent;

import android.content.ContentProviderClient;
import android.content.ContentResolver;
import android.content.Context;
import android.net.Uri;
import android.os.Bundle;
import android.os.RemoteException;

/**
 * Unstable ContentProvider client helper for cross-process app IPC.
 *
 * <p>Unstable clients do not create a stable binding that would let Android
 * kill the caller when the remote provider process crashes during a call.
 * Caller and provider death are returned as explicit failures to the caller.
 */
final class AgentProviderClient {

    private static final String KEY_ERROR = "error";

    private AgentProviderClient() {}

    static Bundle call(
        Context context,
        String authoritySuffix,
        String label,
        String method,
        String arg,
        Bundle extras
    ) {
        Context appContext = context.getApplicationContext();
        ContentResolver resolver = appContext.getContentResolver();
        Uri uri = Uri.parse(
            "content://" + appContext.getPackageName() + authoritySuffix
        );
        ContentProviderClient client = null;
        Bundle result;
        try {
            client = resolver.acquireUnstableContentProviderClient(uri);
            if (client == null) {
                throw new IllegalStateException(
                    label + " provider is unavailable"
                );
            }
            result = client.call(method, arg, extras);
        } catch (RemoteException error) {
            throw new IllegalStateException(
                label + " provider died or became unavailable: " +
                (
                    error.getMessage() == null
                        ? error.getClass().getSimpleName()
                        : error.getMessage()
                ),
                error
            );
        } finally {
            if (client != null) client.close();
        }
        if (result == null) {
            throw new IllegalStateException(
                label + " provider returned no response"
            );
        }
        String error = result.getString(KEY_ERROR);
        if (error != null) {
            throw new IllegalStateException(error);
        }
        return result;
    }
}
