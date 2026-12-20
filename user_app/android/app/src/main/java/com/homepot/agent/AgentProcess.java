package com.homepot.agent;

import android.app.Application;
import android.content.Context;
import android.os.Build;
import java.io.FileInputStream;
import java.nio.charset.StandardCharsets;

/** Process-name helpers for the separate {@code :agent} process. */
final class AgentProcess {

    static final String AGENT_SUFFIX = ":agent";

    private AgentProcess() {}

    /** Return the current process name from /proc with API fallbacks. */
    static String currentProcessName(Context context) {
        // /proc/self/cmdline is the authoritative per-process name even on
        // releases where Application.getProcessName() reports the package.
        try (
            FileInputStream input = new FileInputStream("/proc/self/cmdline")
        ) {
            byte[] buffer = new byte[128];
            int read = input.read(buffer);
            if (read > 0) {
                int end = 0;
                while (end < read && buffer[end] != 0) end++;
                if (end > 0) {
                    return new String(
                        buffer,
                        0,
                        end,
                        StandardCharsets.UTF_8
                    );
                }
            }
        } catch (Throwable ignored) {
            // Fall through to the platform API.
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            try {
                String name = Application.getProcessName();
                if (name != null && !name.isEmpty()) return name;
            } catch (Throwable ignored) {
                // Fall through to the reflection fallback.
            }
        }
        try {
            Class<?> activityThread = Class.forName(
                "android.app.ActivityThread"
            );
            Object name = activityThread
                .getMethod("currentProcessName")
                .invoke(null);
            if (name instanceof String && !((String) name).isEmpty()) {
                return (String) name;
            }
        } catch (Throwable ignored) {
            // Hidden API blocked or unavailable; assume the main process.
        }
        return context.getApplicationContext().getPackageName();
    }

    /** True only in the dedicated {@code :agent} process. */
    static boolean isAgentProcess(Context context) {
        String packageName = context
            .getApplicationContext()
            .getPackageName();
        String processName = currentProcessName(context);
        return (
            processName != null &&
            processName.startsWith(packageName) &&
            processName.endsWith(AGENT_SUFFIX)
        );
    }
}
