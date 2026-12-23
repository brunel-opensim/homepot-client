package com.homepot.agent;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Non-exported control API hosted in the {@code :agent} process.
 *
 * <p>The main process plugin, FCM receiver, and tests call this provider to
 * start/stop/query the isolated runtime and forward push updates. Synchronous
 * provider calls avoid a persistent bound-service connection that would keep
 * the foreground service alive after an intentional stop.
 */
public class AgentControlProvider extends ContentProvider {

    static final String AUTHORITY_SUFFIX = ".agentcontrol";
    static final String KEY_VALUE = "value";
    static final String KEY_ERROR = "error";
    static final String KEY_STATUS = "status";
    static final String METHOD_STATUS = "status";
    static final String METHOD_START = "start";
    static final String METHOD_STOP = "stop";
    static final String METHOD_CLEANUP = "cleanup";
    static final String METHOD_RUNTIME_ALIVE = "runtime_alive";
    static final String METHOD_SERVICE_RUNNING = "service_running";
    static final String METHOD_WAKE = "wake";
    static final String METHOD_PUSH_TOKEN_CHANGED = "push_token_changed";
    static final String METHOD_START_APK_UPDATE = "start_apk_update";
    static final String METHOD_ON_APK_FINISHED = "on_apk_finished";
    static final String METHOD_SET_FOREGROUND = "set_foreground";
    static final String METHOD_PYTHON_INFO = "python_info";

    @Override
    public boolean onCreate() {
        return true;
    }

    private AgentRuntimeManager manager() {
        Context context = getContext();
        if (context == null) {
            throw new IllegalStateException("Agent control context unavailable");
        }
        AgentRuntimeManager current = AgentRuntimeManager.get(context);
        if (!current.isLocalProcess()) {
            // The provider is declared in :agent; a remote manager here would
            // recurse back into this provider via ContentResolver.
            throw new IllegalStateException(
                "Agent control provider must run in the :agent process"
            );
        }
        return current;
    }

    @Override
    public Bundle call(String method, String arg, Bundle extras) {
        Bundle result = new Bundle();
        try {
            dispatch(result, method, arg, extras);
        } catch (Throwable error) {
            String message = error.getMessage();
            result.putString(
                KEY_ERROR,
                message == null || message.trim().isEmpty()
                    ? error.getClass().getSimpleName()
                    : message
            );
        }
        return result;
    }

    private void dispatch(
        Bundle result,
        String method,
        String arg,
        Bundle extras
    ) throws Exception {
        String name = method == null ? "" : method;
        switch (name) {
            case METHOD_STATUS:
                result.putString(
                    KEY_STATUS,
                    manager().getStatus().toJson()
                );
                break;
            case METHOD_START:
                result.putBoolean(KEY_VALUE, manager().start());
                break;
            case METHOD_STOP:
                manager().stop();
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_CLEANUP:
                runCleanup(result);
                break;
            case METHOD_RUNTIME_ALIVE:
                result.putBoolean(
                    KEY_VALUE,
                    manager().isRuntimeThreadAlive()
                );
                break;
            case METHOD_SERVICE_RUNNING:
                result.putBoolean(
                    KEY_VALUE,
                    HomepotAgentService.isServiceRunning()
                );
                break;
            case METHOD_WAKE:
                manager().wake();
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_PUSH_TOKEN_CHANGED:
                manager().onPushTokenChanged(arg);
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_START_APK_UPDATE:
                boolean rollback =
                    extras != null && extras.getBoolean("rollback", false);
                String commandId =
                    extras == null
                        ? ""
                        : extras.getString("command_id", "");
                result.putBoolean(
                    KEY_VALUE,
                    manager().startApkUpdate(rollback, commandId)
                );
                break;
            case METHOD_ON_APK_FINISHED:
                int sessionId =
                    extras == null
                        ? -1
                        : extras.getInt("session_id", -1);
                manager().onApkInstallFinished(sessionId);
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_SET_FOREGROUND:
                manager().setAppForeground(
                    extras != null && extras.getBoolean("visible", false)
                );
                result.putBoolean(KEY_VALUE, true);
                break;
            case METHOD_PYTHON_INFO:
                result.putString(
                    KEY_VALUE,
                    AgentPython.runtimeInfo(getContext())
                );
                break;
            default:
                result.putString(
                    KEY_ERROR,
                    "Unsupported agent control method: " + name
                );
        }
    }

    private void runCleanup(Bundle result) throws InterruptedException {
        AgentRuntimeManager current = manager();
        final boolean[] success = new boolean[] { false };
        final String[] errorMessage = new String[] { null };
        final CountDownLatch latch = new CountDownLatch(1);
        current.cleanup((cleaned, message) -> {
            success[0] = cleaned;
            errorMessage[0] = message;
            latch.countDown();
        });
        if (
            !latch.await(
                current.cleanupResponseTimeoutMs(),
                TimeUnit.MILLISECONDS
            )
        ) {
            throw new IllegalStateException("Agent cleanup timed out");
        }
        if (!success[0]) {
            throw new IllegalStateException(
                errorMessage[0] != null
                    ? errorMessage[0]
                    : "Agent cleanup failed"
            );
        }
        result.putBoolean(KEY_VALUE, true);
    }

    @Override
    public Cursor query(
        Uri uri,
        String[] projection,
        String selection,
        String[] selectionArgs,
        String sortOrder
    ) {
        return null;
    }

    @Override
    public String getType(Uri uri) {
        return null;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public int update(
        Uri uri,
        ContentValues values,
        String selection,
        String[] selectionArgs
    ) {
        return 0;
    }
}
