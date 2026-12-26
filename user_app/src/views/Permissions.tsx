import { useState, useEffect, useRef, useCallback } from "react";
import AppFrame, { CenterScreen } from "../components/AppFrame";
import { credentialStorage } from "../services/credentialStorage";
import { PERMISSIONS_PAGE_POLL_MS } from "../config/polling";
import {
  onPermissionsChanged,
  MANAGE_KEY,
  MANAGE_ACCESS_KEY,
  MONITOR_KEYS,
  resolveManageKey,
} from "../services/permissionsEvents";
import {
  fetchPermissions as fetchPermissionsApi,
  fetchDeviceStatus,
} from "../services/api";
import { recordAndroidAppEvent } from "../services/androidAgentEvents";
import { applyPermissionsWithElevation } from "../utils/elevation";

interface PermissionEntry {
  key: string;
  label: string;
  description: string;
  enabled: boolean;
  supported: boolean;
}

const PERMISSION_DEFS: { key: string; label: string; description: string }[] = [
  {
    key: "root_access",
    label: "Root / Full Access",
    description: "Allow approved commands and scripts to use sudo",
  },
  {
    key: "manage_access",
    label: "Device Management",
    description:
      "Allow app updates/rollback, configuration, policies, app control, and reboot through Android device administration",
  },
  {
    key: "command_execution",
    label: "Command & Script Execution",
    description: "Allow Dashboard technicians to run commands and scripts",
  },
  {
    key: "process_monitoring",
    label: "Process Monitoring",
    description: "View running processes",
  },
  {
    key: "filesystem_access",
    label: "File System Access",
    description: "Scan files & folders",
  },
  {
    key: "network_monitoring",
    label: "Network Monitoring",
    description: "Track network connections",
  },
];

function buildPermissionEntries(data: {
  permissions?: Record<string, boolean>;
  capabilities?: Record<string, boolean>;
}): PermissionEntry[] {
  const perms = data.permissions || {};
  const caps = data.capabilities || {};
  return PERMISSION_DEFS.map((def) => ({
    ...def,
    enabled: perms[def.key] ?? false,
    supported: caps[def.key] ?? false,
  }));
}

function tierState(list: PermissionEntry[]) {
  return {
    monitor: MONITOR_KEYS.filter((key) => list.find((p) => p.key === key)?.supported).every(
      (key) => list.find((p) => p.key === key)?.enabled,
    ),
    manage:
      list.find(
        (p) =>
          p.key ===
          resolveManageKey(
            Object.fromEntries(list.map((entry) => [entry.key, entry.supported])),
          ),
      )?.enabled ?? false,
  };
}

function detectOverrideChange(
  current: PermissionEntry[],
  next: PermissionEntry[],
): { monitor: boolean; manage: boolean } | null {
  if (current.length === 0) return null;
  const prev = tierState(current);
  const nextTier = tierState(next);
  const changed = {
    monitor: prev.monitor !== nextTier.monitor,
    manage: prev.manage !== nextTier.manage,
  };
  return changed.monitor || changed.manage ? changed : null;
}

function overrideDescription(change: { monitor: boolean; manage: boolean }): string {
  if (change.monitor && change.manage) return " (Monitor and Manage access)";
  if (change.monitor) return " (Monitor access)";
  if (change.manage) return " (Manage access)";
  return "";
}

function manageDescription(manageSupported: boolean, manageKey: string): string {
  if (!manageSupported) return "Not supported on this OS";
  if (manageKey === MANAGE_ACCESS_KEY) {
    return "Update/roll back the HOMEPOT app, apply configuration and screen-lock/app policies, start/stop apps, restart the agent, allow the app-sandbox shell, and reboot with device owner. Android does not grant root access.";
  }
  return "Run commands & scripts with elevated privileges, scan the filesystem, update configuration & firmware, and reboot or shut down the system.";
}

async function applyGroupSync({
  deviceId,
  apiKey,
  keys,
  enabled,
  group,
}: {
  deviceId: string;
  apiKey: string;
  keys: string[];
  enabled: boolean;
  group: string;
}): Promise<void> {
  const patch: Record<string, boolean> = {};
  for (const key of keys) patch[key] = enabled;
  const isManage =
    group === "manage" || keys.some((key) => key === MANAGE_KEY || key === MANAGE_ACCESS_KEY);
  const clearsRootAccess = !enabled && keys.includes(MANAGE_KEY);
  const isRealDevice =
    (await credentialStorage.getMetadata("enrollment_method")) !== "emulated";

  await applyPermissionsWithElevation({
    deviceId,
    apiKey,
    patch,
    installElevation: isManage && enabled && keys.includes(MANAGE_KEY) && isRealDevice,
    failureMessage: "Elevation setup failed — Manage access was not enabled",
  });

  if (clearsRootAccess && isRealDevice && window.electronAPI?.elevation) {
    const res = await window.electronAPI.elevation.deprovision();
    if (res && res.deprovisioned === false) {
      console.warn("Managed elevation deprovision on toggle-off failed:", res.reason);
    }
  }

  const groupLabel = group === "monitor" ? "Monitor" : "Manage";
  void recordAndroidAppEvent(
    "info",
    "permissions",
    `${groupLabel} access ${enabled ? "enabled" : "disabled"}`,
  );
}

function Toggle({
  enabled,
  disabled,
  saving,
  onChange,
}: {
  enabled: boolean;
  disabled: boolean;
  saving: boolean;
  onChange: () => void;
}) {
  return (
    <button
      onClick={onChange}
      disabled={disabled || saving}
      className={`relative w-12 h-6 rounded-full p-1 transition-colors duration-200 flex-shrink-0 focus:outline-none ${
        saving
          ? "bg-slate-600 cursor-wait"
          : enabled
            ? "bg-emerald-500"
            : "bg-slate-600"
      } ${disabled ? "opacity-40 cursor-not-allowed" : ""}`}
    >
      {saving ? (
        <span className="block w-4 h-4 mx-auto border-2 border-slate-300 border-t-transparent rounded-full animate-spin" />
      ) : (
        <span
          className={`block w-4 h-4 bg-white rounded-full shadow-md transition-transform duration-200 ${
            enabled ? "translate-x-6" : "translate-x-0"
          }`}
        />
      )}
    </button>
  );
}

export default function Permissions() {
  const [permissions, setPermissions] = useState<PermissionEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [savingGroup, setSavingGroup] = useState<string | null>(null);
  const [overrideChange, setOverrideChange] = useState<{
    monitor: boolean;
    manage: boolean;
  } | null>(null);
  const [lifecycle, setLifecycle] = useState<string>("unknown");

  const isSuspended = lifecycle === "suspended";

  const deviceIdRef = useRef<string | null>(null);
  const apiKeyRef = useRef<string | null>(null);
  const latestPermissionsRef = useRef<PermissionEntry[]>([]);

  useEffect(() => {
    Promise.all([
      credentialStorage.getDeviceId(),
      credentialStorage.getApiKey(),
    ]).then(([did, key]) => {
      if (did) deviceIdRef.current = did;
      if (key) apiKeyRef.current = key;
    });
  }, []);

  const fetchPermissions = useCallback(async (silent = false) => {
    const dId = deviceIdRef.current;
    const aKey = apiKeyRef.current;
    if (!dId || !aKey) return;

    if (!silent) {
      setLoading(true);
      setError("");
    }
    try {
      const data = await fetchPermissionsApi(dId, aKey);
      const entries = buildPermissionEntries(data);
      if (silent) {
        const changed = detectOverrideChange(latestPermissionsRef.current, entries);
        if (changed) setOverrideChange(changed);
      }
      setPermissions(entries);
      latestPermissionsRef.current = entries;
    } catch (err) {
      if (!silent) {
        setError(
          err instanceof Error ? err.message : "Failed to load permissions",
        );
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  const fetchLifecycle = useCallback(async () => {
    const dId = deviceIdRef.current;
    const aKey = apiKeyRef.current;
    if (!dId || !aKey) return;
    try {
      const fresh = await fetchDeviceStatus(dId, aKey);
      setLifecycle(fresh.lifecycle_state || "unknown");
    } catch {
      // silently degrade — keep last known lifecycle
    }
  }, []);

  useEffect(() => {
    const credsReady = setInterval(() => {
      if (deviceIdRef.current && apiKeyRef.current) {
        clearInterval(credsReady);
        fetchPermissions();
        fetchLifecycle();
      }
    }, 100);
    const refresh = setInterval(() => {
      fetchPermissions(true);
      fetchLifecycle();
    }, PERMISSIONS_PAGE_POLL_MS);
    // Re-fetch immediately when a permission decision is made elsewhere (e.g.
    // the consent prompt accepts/denies a request) instead of waiting for the
    // next poll.
    const offPermissionsChanged = onPermissionsChanged(() => {
      fetchPermissions(true);
    });
    return () => {
      clearInterval(credsReady);
      clearInterval(refresh);
      offPermissionsChanged();
    };
  }, [fetchPermissions, fetchLifecycle]);

  // --- Grouped (owner-facing) toggles ----------------------------------------

  const monitorSupported = MONITOR_KEYS.filter(
    (key) => permissions.find((p) => p.key === key)?.supported,
  );
  const monitorEnabled =
    monitorSupported.length > 0 &&
    monitorSupported.every(
      (key) => permissions.find((p) => p.key === key)?.enabled,
    );
  const manageKey = resolveManageKey(
    Object.fromEntries(permissions.map((entry) => [entry.key, entry.supported])),
  );
  const manageSupported =
    permissions.find((p) => p.key === manageKey)?.supported ?? false;
  const manageEnabled =
    permissions.find((p) => p.key === manageKey)?.enabled ?? false;

  const syncGroup = useCallback(
    async (keys: string[], enabled: boolean, group: string) => {
      const dId = deviceIdRef.current;
      const aKey = apiKeyRef.current;
      if (!dId || !aKey || keys.length === 0) return;

      setSavingGroup(group);
      try {
        await applyGroupSync({ deviceId: dId, apiKey: aKey, keys, enabled, group });
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Sync failed";
        setError(msg);
        const reverted = latestPermissionsRef.current.map((p) =>
          keys.includes(p.key) ? { ...p, enabled: !enabled } : p,
        );
        setPermissions(reverted);
        latestPermissionsRef.current = reverted;
      } finally {
        setSavingGroup(null);
      }
    },
    [],
  );

  function handleMonitorToggle() {
    setOverrideChange(null);
    const nextEnabled = !monitorEnabled;
    const supportedKeys = monitorSupported;
    // Turning monitoring OFF also clears manage (manage depends on it).
    const keys = nextEnabled
      ? supportedKeys
      : [...supportedKeys, manageKey].filter(
          (k) => permissions.find((p) => p.key === k)?.supported,
        );
    setPermissions((prev) => {
      const next = prev.map((p) =>
        keys.includes(p.key) ? { ...p, enabled: nextEnabled } : p,
      );
      latestPermissionsRef.current = next;
      return next;
    });
    syncGroup(keys, nextEnabled, "monitor");
  }

  function handleManageToggle() {
    setOverrideChange(null);
    const nextEnabled = !manageEnabled;
    setPermissions((prev) => {
      const next = prev.map((p) =>
        p.key === manageKey ? { ...p, enabled: nextEnabled } : p,
      );
      latestPermissionsRef.current = next;
      return next;
    });
    syncGroup([manageKey], nextEnabled, "manage");
  }

  if (loading) {
    return (
      <CenterScreen cardClassName="flex flex-col items-center gap-4">
        <span className="w-8 h-8 border-4 border-emerald-500 border-t-transparent rounded-full animate-spin" />
        <p className="text-slate-400 text-sm">Loading permissions…</p>
      </CenterScreen>
    );
  }

  return (
    <AppFrame subtitle="Permissions & Access Control" icon="lock">
        <div className="flex-1 overflow-y-auto min-h-0 logs-scroll">
        {/* Description */}
        <div className="px-5 pt-4">
          <p className="text-slate-400 text-sm">
            Control what the Admin Dashboard can access on this device.
          </p>
        </div>

        {/* Operator/admin override notice */}
        {overrideChange && (
          <div className="px-5 pt-3">
            <div className="bg-amber-950 border border-amber-800 rounded-lg px-4 py-2.5 flex items-start gap-2">
              <span className="text-amber-400 text-sm shrink-0">!</span>
              <p className="text-xs text-amber-300">
                An operator or administrator has updated this device's
                permissions{overrideDescription(overrideChange)}. Review and adjust if needed.
              </p>
            </div>
          </div>
        )}

        {/* Error banner */}
        {error && (
          <div className="px-5 pt-3">
            <div className="bg-red-950 border border-red-800 rounded-lg px-4 py-2.5 flex items-center gap-2">
              <span className="text-red-400 text-sm shrink-0">!</span>
              <p className="text-xs text-red-300">{error}</p>
            </div>
          </div>
        )}

        {/* Suspended banner */}
        {isSuspended && (
          <div className="px-5 pt-3">
            <div className="bg-orange-950 border border-orange-800 rounded-xl p-3 text-center">
              <p className="text-orange-400 text-xs font-medium">DEVICE SUSPENDED</p>
              <p className="text-orange-300 text-xs mt-1">Contact your administrator to resume service.</p>
            </div>
          </div>
        )}

        {/* Permission Toggles */}
        <div className="px-5 pt-4 flex flex-col">
          {/* Monitor device */}
          <div className="flex items-center justify-between py-3.5">
            <div className="flex flex-col gap-0.5 flex-1 mr-4">
              <span className="text-sm font-medium text-slate-200">
                Allow Dashboard to monitor this device
              </span>
              <span className="text-slate-500 text-xs">
                Run diagnostics, and view processes &amp; network connections.
              </span>
            </div>
            <Toggle
              enabled={monitorEnabled}
              disabled={monitorSupported.length === 0 || isSuspended}
              saving={savingGroup === "monitor"}
              onChange={handleMonitorToggle}
            />
          </div>
          <div className="border-t border-slate-700" />

          {/* Manage device */}
          <div className="flex items-center justify-between py-3.5">
            <div className="flex flex-col gap-0.5 flex-1 mr-4">
              <span
                className={`text-sm font-medium ${manageSupported ? "text-slate-200" : "text-slate-500"}`}
              >
                Allow Dashboard to manage this device
              </span>
              <span className="text-slate-500 text-xs">
                {manageDescription(manageSupported, manageKey)}
              </span>
            </div>
            <Toggle
              enabled={manageEnabled}
              disabled={!manageSupported || !monitorEnabled || isSuspended}
              saving={savingGroup === "manage"}
              onChange={handleManageToggle}
            />
          </div>
        </div>

        {/* Sync status */}
        <div className="px-5 pt-3 pb-5">
          <div
            className={`w-full rounded-lg px-4 py-2.5 flex items-center gap-2 transition-all duration-300 ${
              savingGroup
                ? "bg-amber-950 border border-amber-800"
                : "bg-slate-700 border border-slate-600"
            }`}
          >
            <p className="text-xs text-slate-300">
              {savingGroup
                ? `Syncing ${savingGroup === "monitor" ? "monitoring" : "management"}…`
                : "All changes synced to the server."}
            </p>
          </div>
        </div>

        </div>
    </AppFrame>
  );
}
