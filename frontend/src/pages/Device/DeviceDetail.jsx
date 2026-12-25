import { Button } from '@/components/ui/button';
import { Toast } from '@/components/ui/Toast';
import api from '@/services/api';
import { apiUrl } from '@/config/api';
import { trackActivity } from '@/utils/analytics';
import { DEVICE_POLL_MS, DEVICE_STATUS_POLL_MS } from '@/config/polling';
import { buildStatsFromMetrics } from './deviceStats';
import { buildRemoteShellRequest, localTerminalCommand } from './terminalCommand';
import { commandEcho, deviceOsFamily, hasDirectConnectAccess, shellPrompt } from './devicePrompt';
import { Loader2, Activity } from 'lucide-react';
import React, { useEffect, useState, useRef, useCallback } from 'react';
import { useParams, useNavigate, useLocation } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import {
  DeviceActionsWidget,
  DeviceInfoWidget,
  DirectConnectWidget,
  PeripheralsWidget,
} from './DeviceWidgets';
import {
  ConfirmDeviceModal,
  DeviceActivityPanel,
  DeviceHeader,
  DeviceMetricsGrid,
  PushNotificationModal,
} from './deviceDetailSections';
import { buildDeviceActions, buildStatCards } from './deviceDetailHelpers';

/* === Helpers === */

// Poll cadences for the Device Detail page. Telemetry and log tabs move every
// few seconds; posture does not: the agent posts one snapshot per security
// cycle (about 15 minutes), so the Posture tab refreshes on a minute cadence
// rather than on every telemetry tick.
// Posture history moves on the agent's security cycle, not on the telemetry
// cadence, so it refreshes once a minute: a new check still appears within a
// minute of landing, without re-reading 50 rows every few seconds.
export const POSTURE_POLL_INTERVAL_MS = 60000;
// Endpoint window for posture history. The widget renders the newest 10 rows
// and names the total, so ask for the wider window.
export const POSTURE_HISTORY_LIMIT = 50;

function mergeDeviceAlerts(alertsData, anomalyData, deviceId) {
  let combinedAlerts = [];

  // 1. Standard Monitor Alerts
  if (alertsData && Array.isArray(alertsData)) {
    combinedAlerts = combinedAlerts.concat(
      alertsData.map((a) => ({
        id: a.id,
        message: `${a.title}: ${a.description}`,
        severity: a.severity,
        timestamp: a.timestamp,
        source: 'Monitor',
      }))
    );
  }

  // 2. AI Anomalies
  if (anomalyData && anomalyData.anomalies) {
    const deviceAnomalies = anomalyData.anomalies.filter((a) => a.device_id === deviceId);

    // Create a set of "signatures" from existing alerts to avoid duplicates
    const existingSignatures = new Set(combinedAlerts.map((a) => a.message.toLowerCase()));

    const newAnomalies = deviceAnomalies.filter((anom) => {
      if (!anom.reasons || anom.reasons.length === 0) return true;

      // Check if any reason is already covered by an existing alert
      // Anomaly Reason: "High CPU: 92%"
      // DB Alert Message: "[DEMO] High CPU: 92%..."
      const isCovered = anom.reasons.some((r) => {
        const reasonKey = r.split(':')[0].toLowerCase(); // "high cpu"
        // Check if any existing alert contains this key phrase
        for (let sig of existingSignatures) {
          if (sig.includes(reasonKey)) return true;
        }
        return false;
      });

      return !isCovered;
    });

    combinedAlerts = combinedAlerts.concat(
      newAnomalies.map((a) => ({
        id: null, // AI Anomalies are transient, so no ID
        message:
          a.reasons && a.reasons.length > 0
            ? `Anomaly: ${a.reasons[0]}`
            : `Anomaly Detected (Score: ${a.score})`,
        severity: a.severity === 'critical' ? 'critical' : 'warning',
        timestamp: a.timestamp,
        source: 'AI Analysis',
      }))
    );
  }

  // Sort by timestamp descending
  combinedAlerts.sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));

  return combinedAlerts;
}

export default function Device() {
  const { id } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const { user } = useAuth();

  const [device, setDevice] = useState(null);
  const [alerts, setAlerts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [activeTab, setActiveTab] = useState('logs');

  // Real Data States
  const [errorLogs, setErrorLogs] = useState([]);
  const [postureEvents, setPostureEvents] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [jobHistory, setJobHistory] = useState([]);
  const [pushHistory, setPushHistory] = useState([]);
  const [stats, setStats] = useState({
    cpu: { label: 'CPU', value: '0%', subtitle: 'avg 0%', data: [] },
    memory: { label: 'Memory', value: '0GB', subtitle: 'used 0GB', data: [] },
    disk: { label: 'Disk', value: '0%', subtitle: 'last check', data: [] },
    network: { label: 'Network', value: '0ms', subtitle: 'latency', data: [] },
    uptime: { label: 'Uptime', value: '0s', subtitle: 'system up', data: [] },
  });

  const [showPushModal, setShowPushModal] = useState(false);
  const [pushMessage, setPushMessage] = useState('');
  const [actionLoading, setActionLoading] = useState(null);
  const [toast, setToast] = useState(null);
  const [copiedDeviceId, setCopiedDeviceId] = useState(null);

  const [showSuspendModal, setShowSuspendModal] = useState(false);
  const [suspendReason, setSuspendReason] = useState('');

  const [showUnpairModal, setShowUnpairModal] = useState(false);
  const [unpairReason, setUnpairReason] = useState('');

  const handleToastClose = useCallback(() => {
    setToast(null);
  }, []);

  const navigateBackOrToSite = useCallback(() => {
    if (location.state?.from === 'site' && location.state?.siteId) {
      navigate(`/sites/${location.state.siteId}`);
    } else if (device?.site_id) {
      navigate(`/sites/${device.site_id}`);
    } else {
      navigate('/device');
    }
  }, [location.state, device?.site_id, navigate]);

  // Terminal State
  const [isTerminalOpen, setIsTerminalOpen] = useState(false);
  const [terminalOutput, setTerminalOutput] = useState([]);
  const [terminalInput, setTerminalInput] = useState('');
  const [terminalBusy, setTerminalBusy] = useState(false);
  const terminalEndRef = useRef(null);

  useEffect(() => {
    const fetchDevice = async () => {
      try {
        const deviceData = await api.devices.getDeviceById(id);
        if (!deviceData) {
          setError('Device not found.');
        } else {
          setDevice(deviceData);

          // Fetch related data in parallel
          try {
            const [metricsData, auditData, jobsData, errorData, historyData, postureData] =
              await Promise.all([
                api.devices.getMetrics(id, 20),
                api.devices.getAuditLogs(id, 10),
                api.devices.getJobs(id, 10),
                api.devices.getErrorLogs(id, 10),
                api.devices.getCommands(id, 10),
                api.devices.getPostureEvents(id, POSTURE_HISTORY_LIMIT),
              ]);

            setAuditLogs(auditData);
            setJobHistory(jobsData);
            setErrorLogs(errorData);
            setPushHistory(historyData || []);
            setPostureEvents(postureData || []);

            // Process Stats
            const stats = buildStatsFromMetrics(metricsData);
            if (stats) setStats(stats);
          } catch (relatedErr) {
            console.warn('Failed to fetch related device data', relatedErr);
            // Don't fail the whole page load
          }

          // Fetch persistent alerts AND AI anomalies
          try {
            const [alertsData, anomalyData] = await Promise.all([
              api.devices.getAlerts(id),
              api.ai.getAnomalies().catch(() => ({ anomalies: [] })), // Fail gracefully
            ]);

            setAlerts(mergeDeviceAlerts(alertsData, anomalyData, id));
          } catch (alertsErr) {
            console.warn('Failed to fetch device alerts:', alertsErr);
          }
        }
      } catch (err) {
        console.error('Failed to fetch device:', err);
        setError('Failed to load device details.');
      } finally {
        setLoading(false);
      }
    };

    fetchDevice();

    // Poll for live telemetry, logs and command history. The agent loop is
    // seconds-scale, so this stays short; posture has its own slower timer
    // below.
    const pollInterval = setInterval(() => {
      // 0. Re-fetch device record (agent version may change after an update)
      api.devices
        .getDeviceById(id)
        .then((freshDevice) => {
          if (freshDevice) setDevice(freshDevice);
        })
        .catch((err) => console.debug('Device poll skipped', err));

      // 1. Fetch Metrics
      api.devices
        .getMetrics(id, 20)
        .then((metricsData) => {
          const stats = buildStatsFromMetrics(metricsData);
          if (stats) setStats(stats);
        })
        .catch((err) => console.debug('Metric poll skipped', err));

      // 2. Fetch Logs (if tab is active)
      // We check activeTab inside the effect, but activeTab state might be stale in closure.
      // However, fetching these small JSONs is cheap enough to do always for "Live" feel.
      // Limit to latest 50 entries to prevent memory growth (the "overwrite" behavior)
      api.devices
        .getErrorLogs(id, 50)
        .then((errorData) => {
          setErrorLogs(errorData);
        })
        .catch((err) => console.debug('Log poll skipped', err));

      // 3. Fetch Audit Logs (if tab is active or just always for consistency)
      // Limit to 50 for consistency with other tabs
      api.devices
        .getAuditLogs(id, 50)
        .then((auditData) => {
          setAuditLogs(auditData);
        })
        .catch((err) => console.debug('Audit poll skipped', err));

      // 4. Fetch Job History
      api.devices
        .getJobs(id, 50)
        .then((jobsData) => {
          setJobHistory(jobsData);
        })
        .catch((err) => console.debug('Job poll skipped', err));

      // 5. Fetch Command History — status_request results land here
      api.devices
        .getCommands(id, 50)
        .then((historyData) => {
          setPushHistory(historyData || []);
        })
        .catch((err) => console.debug('Command poll skipped', err));

      // 6. Fetch Alerts - Live
      // We must fetch from DB alerts AND AI to maintain the unified list.
      // Currently, the polling only updates from DB, and overwrites the initial merged list!
      // This is why IDs disappear after the first render (polling overwrites merged state).

      Promise.all([
        api.devices.getAlerts(id),
        api.ai.getAnomalies().catch(() => ({ anomalies: [] })),
      ])
        .then(([alertsData, anomalyData]) => {
          setAlerts(mergeDeviceAlerts(alertsData, anomalyData, id));
        })
        .catch((err) => console.debug('Alerts poll skipped', err));
    }, DEVICE_POLL_MS);

    // Refresh the device status fields (connectivity / lifecycle / health /
    // credential) periodically so the DEVICE INFO panel stays in sync when the
    // device starts or stops (e.g. the emulator). The emulator heartbeats every
    // 10s and the backend flips connectivity to offline ~120s after the last
    // heartbeat, so a 10s refresh keeps it timely without heavy polling.
    const devicePoll = setInterval(async () => {
      try {
        const fresh = await api.devices.getDeviceById(id);
        if (fresh) setDevice((prev) => ({ ...prev, ...fresh }));
      } catch (err) {
        console.debug('Device status poll skipped', err);
      }
    }, DEVICE_STATUS_POLL_MS);

    // Posture history moves on the agent's security cycle, not on the telemetry
    // cadence, so it refreshes once a minute: a new check still appears within a
    // minute of landing, without re-reading 50 rows every few seconds.
    const posturePoll = setInterval(() => {
      api.devices
        .getPostureEvents(id, POSTURE_HISTORY_LIMIT)
        .then((postureData) => {
          setPostureEvents(postureData || []);
        })
        .catch((err) => console.debug('Posture poll skipped', err));
    }, POSTURE_POLL_INTERVAL_MS);

    return () => {
      clearInterval(pollInterval);
      clearInterval(devicePoll);
      clearInterval(posturePoll);
    };
  }, [id]);

  useEffect(() => {
    trackActivity('page_view', `/devices/${id}`, { device_id: id });
  }, [id]);

  // Auto-scroll terminal
  useEffect(() => {
    terminalEndRef.current?.scrollIntoView?.({ behavior: 'smooth' });
  }, [terminalOutput, isTerminalOpen]);

  const handleToggleMonitor = async () => {
    try {
      const updatedDevice = await api.devices.toggleMonitor(id, !device.monitoring_active);
      setDevice((prev) => ({
        ...prev,
        is_monitored: updatedDevice.is_monitored,
        monitor_dismissed_until: updatedDevice.monitor_dismissed_until,
        monitoring_active: updatedDevice.monitoring_active,
      }));
    } catch (err) {
      console.error('Failed to toggle monitor:', err);
    }
  };

  const handleSuspendConfirm = async () => {
    try {
      await api.devices.suspend(id, { reason: suspendReason || undefined });
      const deviceData = await api.devices.getDeviceById(id);
      setDevice(deviceData);
      setShowSuspendModal(false);
      setSuspendReason('');
      setToast({ message: 'Device suspended successfully', type: 'success' });
    } catch (err) {
      console.error('Failed to suspend device:', err);
      const msg =
        err?.response?.data?.detail?.message || err?.response?.data?.detail || err.message;
      setToast({ message: `Failed to suspend device: ${msg}`, type: 'error' });
    } finally {
      setActionLoading(null);
    }
  };

  const handleUnpairConfirm = async () => {
    try {
      setActionLoading('unpair');
      await api.devices.retire(id, { reason: unpairReason || undefined });
      setShowUnpairModal(false);
      setUnpairReason('');
      setToast({
        message: 'Device unpaired. It is hidden from the Dashboard until it is re-enrolled.',
        type: 'success',
      });
      // The device is now inactive/unpaired, so it drops out of the active
      // list; leave the detail page once the toast has been seen.
      setTimeout(navigateBackOrToSite, 1200);
    } catch (err) {
      console.error('Failed to unpair device:', err);
      const msg =
        err?.response?.data?.detail?.message || err?.response?.data?.detail || err.message;
      setToast({ message: `Failed to unpair device: ${msg}`, type: 'error' });
      setActionLoading(null);
    }
  };

  const handleActionClick = async (actionKey) => {
    try {
      setActionLoading(actionKey);
      await trackActivity('click', `/devices/${id}`, {
        action: 'device_action',
        command: actionKey,
        device_id: id,
      });

      console.log(`Triggering action: ${actionKey} for device ${id}`);

      // Compose Command opens the payload builder — no backend command to queue
      if (actionKey === 'update_settings') {
        navigate(`/device/${id}/push-review`);
        return;
      }

      // Suspend opens the confirmation modal
      if (actionKey === 'suspend') {
        setShowSuspendModal(true);
        return;
      }

      // Unpair opens the confirmation modal; the request only fires on confirm.
      if (actionKey === 'unpair') {
        setActionLoading(null);
        setShowUnpairModal(true);
        return;
      }

      // Resume calls the resume endpoint directly
      if (actionKey === 'resume') {
        await api.devices.resume(id);
        const deviceData = await api.devices.getDeviceById(id);
        setDevice(deviceData);
        setToast({ message: 'Device resumed successfully', type: 'success' });
        return;
      }

      // Queue the command. Actions are tracked as device commands (Commands
      // tab) — not as orchestrated Jobs; creating a Job here would also fire a
      // spurious configuration-update push through the POS config pipeline.
      await api.devices.triggerAction(id, actionKey, {}, user?.email);

      // Handle specific actions
      if (actionKey === 'status_request') {
        const deviceData = await api.devices.getDeviceById(id);
        setDevice(deviceData);

        // Show the queued command straight away; the 2s poll picks up the
        // completed result once the device reports back.
        api.devices
          .getCommands(id, 50)
          .then((historyData) => setPushHistory(historyData || []))
          .catch((err) => console.debug('Command refresh skipped', err));

        setToast({
          message: 'Status request sent — see Live Logs and Commands for the report.',
          type: 'success',
        });
      } else {
        setToast({
          message: `Action ${actionKey.replace('_', ' ')} triggered successfully`,
          type: 'success',
        });
      }
    } catch (err) {
      console.error('Failed to trigger action:', err);
      setToast({
        message: `Failed to trigger action: ${err.message}`,
        type: 'error',
      });

      // Log failure
      // NOTE: We rely on server-side logging for errors now.
      // Re-fetch logs if needed, or just show toast.
      /*
      const errorLogItem = {
        message: `Action ${actionKey} failed: ${err.message}`,
        timestamp: new Date().toLocaleString(),
      };
      setLogs((prev) => [errorLogItem, ...prev]);
      */
    } finally {
      setActionLoading(null);
    }
  };

  const handleDirectConnect = async () => {
    try {
      await trackActivity('click', `/devices/${id}`, {
        action: 'direct_connect',
        device_id: id,
      });

      const osFamily = deviceOsFamily(device);
      const hasAccess = hasDirectConnectAccess(device);
      const elevated = osFamily !== 'android' && device?.device_permissions?.root_access === true;

      setIsTerminalOpen(true);
      if (!hasAccess) {
        setTerminalOutput([
          { type: 'error', text: 'No shell access granted.' },
          {
            type: 'info',
            text:
              osFamily === 'android'
                ? 'Ask the device owner to grant Manage access on Android.'
                : 'Ask the device owner to grant Manage device access.',
          },
        ]);
      } else if (osFamily === 'android') {
        setTerminalOutput([
          {
            type: 'info',
            text: `Connected to ${device?.name || id} — Android app shell (Manage access).`,
          },
          {
            type: 'info',
            text: 'Commands run as the HOMEPOT app UID via /system/bin/sh. No root or system privileges. Type "help" for available commands.',
          },
        ]);
      } else if (elevated) {
        setTerminalOutput([
          {
            type: 'info',
            text: `Connected to ${device?.name || id} — elevated shell (Manage device).`,
          },
          {
            type: 'info',
            text: 'Commands run with SYSTEM privileges. Type "help" for available commands.',
          },
        ]);
      } else {
        setTerminalOutput([
          {
            type: 'info',
            text: `Connected to ${device?.name || id} — shell (Manage device).`,
          },
          {
            type: 'info',
            text: 'Commands run as the device user. Type "help" for available commands.',
          },
        ]);
      }
    } catch (err) {
      console.error('Failed to initiate connection:', err);
    }
  };

  const handleCopyDeviceId = async (e) => {
    if (e) e.stopPropagation();
    const deviceId = device?.device_id;
    if (!deviceId) return;
    try {
      await navigator.clipboard.writeText(deviceId);
      setCopiedDeviceId(deviceId);
      setTimeout(() => setCopiedDeviceId(null), 2000);
    } catch {
      console.error('Failed to copy device ID');
    }
  };

  const handleTerminalSubmit = async (e) => {
    e.preventDefault();
    if (!terminalInput.trim() || terminalBusy) return;

    const cmd = terminalInput.trim();
    const osFamily = deviceOsFamily(device);
    const hasAccess = hasDirectConnectAccess(device);
    const elevated = osFamily !== 'android' && device?.device_permissions?.root_access === true;

    // Echo the command the way a shell does: the same prompt as the input line,
    // with the command on the line under it.
    const promptText = commandEcho(shellPrompt(device?.name, { elevated, osFamily }), cmd);
    setTerminalOutput((prev) => [...prev, { type: 'input', text: promptText }]);
    setTerminalInput('');
    setTerminalBusy(true);

    // Client-side commands handled locally. Multi-line input is never a
    // built-in: a script that starts with "help" is still a script for the
    // device, so localTerminalCommand() returns null for it.
    const local = localTerminalCommand(cmd);
    if (local === 'exit') {
      setTerminalBusy(false);
      setIsTerminalOpen(false);
      return;
    }
    if (local === 'clear') {
      setTerminalOutput([]);
      setTerminalBusy(false);
      return;
    }
    if (local === 'help') {
      const helpText =
        osFamily === 'android'
          ? 'Android app-sandbox shell (/system/bin/sh). Fresh process per command;\nno root or system elevation. Requires Manage access.\nState such as cd and exported variables does not persist between commands.\nExamples: id, uname -a, getprop ro.build.version.release,\nls /data/user/0/com.homepot.agent/files\nBuilt-in commands: status, help, clear, exit'
          : 'Available commands: status, help, clear, exit\nAny other command is sent to the device as a remote shell command.\nMulti-line input runs as a script (Shift+Enter adds a line).';
      setTerminalOutput((prev) => [...prev, { type: 'output', text: helpText }]);
      setTerminalBusy(false);
      return;
    }
    if (local === 'status') {
      // Route through the status_request command so the device reports live health
      try {
        await api.devices.triggerAction(id, 'status_request', {}, user?.email);
        setTerminalOutput((prev) => [
          ...prev,
          {
            type: 'output',
            text: 'Status request sent — see Live Logs and Commands for the report.',
          },
        ]);
      } catch (err) {
        setTerminalOutput((prev) => [
          ...prev,
          { type: 'error', text: `Failed to request status: ${err.message}` },
        ]);
      } finally {
        setTerminalBusy(false);
      }
      return;
    }

    // Remote shell command via the device command pipeline. Direct Connect is
    // part of the Manage grant: root_access on desktop, manage_access on
    // Android. Monitor-only devices get diagnostics, not a shell.
    if (!hasAccess) {
      setTerminalOutput((prev) => [...prev, { type: 'error', text: 'No shell access granted.' }]);
      setTerminalBusy(false);
      return;
    }
    const request = buildRemoteShellRequest(cmd, { elevated, osFamily });
    if (!request) {
      setTerminalBusy(false);
      return;
    }
    try {
      const cmdResp = await api.devices.triggerAction(
        id,
        request.commandType,
        {
          title: 'Remote Shell',
          data: request.data,
        },
        user?.email
      );
      const commandId = cmdResp.command_id;
      setTerminalOutput((prev) => [
        ...prev,
        {
          type: 'output',
          text: `Command queued (${commandId}) as ${request.commandType} — waiting for device response...`,
        },
      ]);

      // Stream the result via SSE instead of polling command history.
      const streamUrl = apiUrl(`/devices/device/${id}/commands/${commandId}/stream`);
      await new Promise((resolve) => {
        let settled = false;
        let timeout;
        const es = new EventSource(streamUrl);
        const finish = () => {
          if (settled) return;
          settled = true;
          if (timeout) clearTimeout(timeout);
          es.close();
          resolve();
        };
        timeout = setTimeout(() => {
          setTerminalOutput((prev) => [
            ...prev,
            {
              type: 'error',
              text: 'Timed out waiting for the device to respond (5 min). The command may still be running on the device; check Command History for the result.',
            },
          ]);
          finish();
        }, 300000);
        es.addEventListener('result', (event) => {
          const data = JSON.parse(event.data);
          const res = data.result || {};
          let text =
            res.error ||
            res.stderr ||
            res.stdout ||
            res.message ||
            (typeof res === 'string' ? res : JSON.stringify(res, null, 2));
          if (res.truncated) {
            text = `${text}\n… (output truncated to ${Math.round((64 * 1024) / 1024)} KB)`;
          }
          setTerminalOutput((prev) => [
            ...prev,
            { type: data.status === 'completed' ? 'success' : 'error', text: String(text) },
          ]);
          finish();
        });
        es.onerror = () => {
          setTerminalOutput((prev) => [
            ...prev,
            { type: 'error', text: 'Connection to the command stream was lost.' },
          ]);
          finish();
        };
      });
    } catch (err) {
      console.error('Failed to run remote command:', err);
      setTerminalOutput((prev) => [
        ...prev,
        { type: 'error', text: `Failed to send command: ${err.message}` },
      ]);
    } finally {
      setTerminalBusy(false);
    }
  };

  const handleSendPush = async () => {
    if (!pushMessage.trim()) return;

    try {
      await api.agents.sendPush(id, {
        title: 'Message from Admin',
        body: pushMessage,
        priority: 'high',
      });
      setShowPushModal(false);
      setPushMessage('');
      setToast({ message: 'Push notification sent successfully!', type: 'success' });
    } catch (err) {
      console.error('Failed to send push:', err);
      setToast({ message: 'Failed to send push notification', type: 'error' });
    }
  };

  if (loading) {
    return (
      <div className="flex justify-center items-center h-64">
        <Loader2 className="h-8 w-8 animate-spin text-teal-400" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="p-10 text-center text-red-400">
        {error}
        <br />
        <Button onClick={() => window.history.back()}>Go Back</Button>
      </div>
    );
  }

  // Mock Data (In a real app, this would come from the API or a store)
  // Removed static stats definition as it is now defined above with state variables
  // const stats = { ... };

  // Removed static commandHistory definition
  // const commandHistory = [ ... ];

  // Removed static connections definition
  // const connections = [ ... ];

  // Removed static audit definition
  // const audit = [ ... ];

  // Removed static logs definition
  // const logs = [ ... ];

  const sparkData = {
    small: [6, 3, 5, 4, 7, 6, 8],
    medium: [10, 14, 9, 12, 18, 16, 20, 18, 22],
  };
  const statCards = buildStatCards(stats, alerts, sparkData);
  const actions = buildDeviceActions(device);

  const refreshCommandHistory = async () => {
    try {
      const historyData = await api.devices.getCommands(id, 10);
      setPushHistory(historyData || []);
    } catch (err) {
      console.debug('History refresh skipped', err);
    }
  };

  return (
    <>
      {toast && <Toast message={toast.message} type={toast.type} onClose={handleToastClose} />}

      {showPushModal && (
        <PushNotificationModal
          message={pushMessage}
          onMessageChange={setPushMessage}
          onCancel={() => setShowPushModal(false)}
          onSend={handleSendPush}
        />
      )}

      {showSuspendModal && (
        <ConfirmDeviceModal
          tone="warn"
          title="Suspend Device"
          description="This will immediately stop telemetry collection and mark the device as offline. Only an authorized operator or administrator can resume this device."
          reason={suspendReason}
          onReasonChange={setSuspendReason}
          onCancel={() => {
            setShowSuspendModal(false);
            setSuspendReason('');
            setActionLoading(null);
          }}
          onConfirm={handleSuspendConfirm}
          confirmLabel="Suspend Device"
          busyLabel="Suspending..."
        />
      )}

      {showUnpairModal && (
        <ConfirmDeviceModal
          tone="danger"
          title="Unpair Device"
          description="This revokes the device's credentials, expires pending commands and hides it from the Dashboard. Its history is retained. Re-enrollment through the User App is required to bring it back."
          reason={unpairReason}
          onReasonChange={setUnpairReason}
          onCancel={() => {
            setShowUnpairModal(false);
            setUnpairReason('');
            setActionLoading(null);
          }}
          onConfirm={handleUnpairConfirm}
          confirmLabel="Unpair Device"
          busyLabel="Unpairing..."
          busy={actionLoading === 'unpair'}
        />
      )}

      <div className="h-full bg-gradient-to-b from-[#041014] to-[#03121a] text-slate-200 p-2 font-sans flex flex-col overflow-hidden">
        <div className="max-w-content mx-auto w-full h-full flex flex-col">
          <DeviceHeader
            device={device}
            location={location}
            copiedDeviceId={copiedDeviceId}
            onBack={navigateBackOrToSite}
            onCopyDeviceId={handleCopyDeviceId}
            onToggleMonitor={handleToggleMonitor}
            directConnectAllowed={hasDirectConnectAccess(device)}
            onDirectConnect={handleDirectConnect}
            onExit={() => navigate('/dashboard')}
          />

          {/* Main Layout: Right Actions (Sidebar) + Left Content */}
          <div className="flex flex-col lg:flex-row gap-4 items-stretch flex-1 min-h-0 overflow-hidden">
            {/* Main Column: Context & History */}
            <div className="w-full lg:w-3/4 flex flex-col gap-4 h-full overflow-hidden">
              <DeviceMetricsGrid statCards={statCards} />
              <DeviceActivityPanel
                activeTab={activeTab}
                onTabChange={setActiveTab}
                device={device}
                alerts={alerts}
                errorLogs={errorLogs}
                auditLogs={auditLogs}
                jobHistory={jobHistory}
                postureEvents={postureEvents}
                pushHistory={pushHistory}
                onRefreshCommands={refreshCommandHistory}
              />
            </div>

            {/* Sidebar Column: Identity & Actions */}
            <div className="w-full lg:w-1/4 space-y-4 overflow-y-auto pr-1">
              <DeviceInfoWidget device={device} />

              {actions.length > 0 && (
                <DeviceActionsWidget
                  actions={actions}
                  onActionClick={handleActionClick}
                  loadingAction={actionLoading}
                />
              )}

              <DirectConnectWidget
                isOpen={isTerminalOpen}
                onClose={() => setIsTerminalOpen(false)}
                terminalOutput={terminalOutput}
                terminalInput={terminalInput}
                setTerminalInput={setTerminalInput}
                handleTerminalSubmit={handleTerminalSubmit}
                terminalEndRef={terminalEndRef}
                terminalBusy={terminalBusy}
                deviceName={device?.name}
                elevated={
                  deviceOsFamily(device) !== 'android' &&
                  device?.device_permissions?.root_access === true
                }
                osFamily={deviceOsFamily(device)}
              />

              <PeripheralsWidget peripherals={device?.peripherals} />
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
