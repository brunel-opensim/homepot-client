package com.homepot.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import com.chaquo.python.Python;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;

/**
 * Instrumented checks that the APK carries a working embedded Python runtime.
 */
@RunWith(AndroidJUnit4.class)
public class PythonRuntimeProbeTest {

    @Test
    public void embeddedPythonProbeReportsRuntimeAndPackages() throws Exception {
        Python python = HomepotAgentPlugin.ensureStarted(
            InstrumentationRegistry.getInstrumentation()
                .getTargetContext()
                .getApplicationContext()
        );
        String raw = python.getModule("homepot_probe").callAttr("probe").toString();
        JSONObject info = new JSONObject(raw);

        assertTrue(
            "Unexpected Python version: " + info.getString("python"),
            info.getString("python").startsWith("3.13.")
        );
        assertEquals("CPython", info.getString("implementation"));
        assertFalse("ABI was not reported", info.getString("abi").isEmpty());

        JSONObject packages = info.getJSONObject("packages");
        for (String name : new String[] {"httpx", "psutil", "platformdirs"}) {
            assertTrue(
                "Packaged module missing: " + name,
                packages.has(name) && !"missing".equals(packages.optString(name))
            );
        }
    }
}
