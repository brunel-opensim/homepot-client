package com.homepot.agent;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import com.chaquo.python.Python;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;

/**
 * Instrumented checks that the APK ships the staged embedded agent runtime.
 */
@RunWith(AndroidJUnit4.class)
public class PythonRuntimeTest {

    @Test
    public void embeddedPythonRuntimeReportsStagedModulesAndPackages() throws Exception {
        Python python = HomepotAgentPlugin.ensureStarted(
            InstrumentationRegistry.getInstrumentation()
                .getTargetContext()
                .getApplicationContext()
        );
        String raw = python
            .getModule("homepot.agent.android_entry")
            .callAttr("runtime_info")
            .toString();
        JSONObject info = new JSONObject(raw);

        assertTrue(
            "Unexpected Python version: " + info.getString("python"),
            info.getString("python").startsWith("3.13.")
        );
        assertEquals("CPython", info.getString("implementation"));
        assertFalse("ABI was not reported", info.getString("abi").isEmpty());

        JSONObject packages = info.getJSONObject("packages");
        for (String name : new String[] {"httpx", "psutil", "platformdirs"}) {
            JSONObject entry = packages.optJSONObject(name);
            assertNotNull("Package status missing: " + name, entry);
            assertTrue(
                "Packaged module failed to import: " + name + " -> " + entry,
                entry.optBoolean("imported")
            );
            assertFalse(
                "Package did not report a version: " + name + " -> " + entry,
                entry.optString("version").isEmpty()
            );
        }

        JSONObject modules = info.getJSONObject("modules");
        for (String name : new String[] {
            "homepot.agent.android_bridge",
            "homepot.agent.android_entry",
            "homepot.agent.credential_storage",
            "homepot.agent.identity",
            "homepot.agent.real_device_agent",
            "homepot.agent.utils.command_poller",
            "homepot.agent.utils.local_ipc",
            "homepot.agent.utils.os_identity",
            "homepot.agent.utils.push_listener"
        }) {
            JSONObject entry = modules.optJSONObject(name);
            assertNotNull("Staged module status missing: " + name, entry);
            assertTrue(
                "Staged runtime module failed to import: " + name + " -> " + entry,
                entry.optBoolean("imported")
            );
        }

        assertFalse(
            "Local IPC must stay disabled when FastAPI is not packaged",
            info.optBoolean("local_ipc_available")
        );

        JSONObject excluded = info.getJSONObject("excluded_packages_absent");
        for (String name : new String[] {
            "fastapi",
            "uvicorn",
            "pydantic",
            "homepot.app",
            "homepot.models",
            "homepot.database",
            "homepot.agent.agent_api",
            "homepot.agent.cli"
        }) {
            assertTrue(
                "Excluded module must not be packaged in the APK: " + name,
                excluded.optBoolean(name)
            );
        }
    }
}
