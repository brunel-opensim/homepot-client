package com.homepot.agent;

import android.content.Context;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Capacitor bridge for the embedded Python agent runtime.
 *
 * <p>The runtime-seams slice exposes {@code pythonInfo} so the web layer and
 * emulator tests can confirm Chaquopy started and packaged the staged runtime
 * modules without the FastAPI backend stack. Start, stop, status, and cleanup
 * arrive with the foreground-service slice described in
 * docs/android-embedded-agent.md.
 */
@CapacitorPlugin(name = "HomepotAgent")
public class HomepotAgentPlugin extends Plugin {

    /** Returns runtime verification JSON from the embedded Python runtime. */
    @PluginMethod
    public void pythonInfo(PluginCall call) {
        try {
            Context context = getContext();
            if (context == null) {
                call.reject("Capacitor context is not available");
                return;
            }
            Python python = ensureStarted(context);
            PyObject module = python.getModule("homepot.agent.android_entry");
            String info = module.callAttr("runtime_info").toString();
            call.resolve(new JSObject().put("info", info));
        } catch (RuntimeException error) {
            call.reject("Embedded Python runtime verification failed", error);
        }
    }

    /**
     * Returns the embedded Python runtime, starting it at most once per process.
     *
     * @param context an Activity, Service, or Application context from this app
     */
    static synchronized Python ensureStarted(Context context) {
        if (!Python.isStarted()) {
            Python.start(new AndroidPlatform(context));
        }
        return Python.getInstance();
    }
}
