package com.homepot.agent;

import android.content.Context;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

/** Owns Chaquopy startup inside the dedicated {@code :agent} process. */
final class AgentPython {

    private AgentPython() {}

    /** Start the embedded Python runtime at most once per process. */
    static synchronized Python ensureStarted(Context context) {
        if (!Python.isStarted()) {
            Python.start(
                new AndroidPlatform(context.getApplicationContext())
            );
        }
        return Python.getInstance();
    }

    /** Return the staged runtime verification JSON from the agent process. */
    static String runtimeInfo(Context context) {
        Python python = ensureStarted(context);
        PyObject module = python.getModule(
            "homepot.agent.android_entry"
        );
        return module.callAttr("runtime_info").toString();
    }
}
