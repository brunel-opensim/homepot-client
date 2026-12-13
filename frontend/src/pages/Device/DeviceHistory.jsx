import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  Loader2,
  Clock,
  FileJson,
  CheckCircle2,
  XCircle,
  RefreshCw,
  Eye,
  AlertCircle,
  Ban,
  UserRound,
  Bot,
} from 'lucide-react';
import api from '@/services/api';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from '@/components/ui/dialog';
import { Toast } from '@/components/ui/Toast';
import CancelCommandDialog from '@/components/Devices/CancelCommandDialog';
import { useAuth } from '@/hooks/useAuth';
import {
  isOwnCommand,
  lastActorLabel,
  newForeignCommands,
  isAiCommand,
  aiActorLabel,
} from '@/utils/deviceActivity';
import {
  lifecycleStages,
  formatCommandType,
  resultMessage,
  getStatusMeta,
} from '@/utils/commandLifecycle';
import { DEVICE_HISTORY_MAX_LIMIT, DEVICE_POLL_MS } from '@/config/polling';

// Map a command_type back to the Push Review template key. Deriving the
// template from command_type (instead of payload.data.command) matters for
// Run Command, where data.command is the shell command ("systeminfo"), not the
// template key — using it as the key made reuse fall back to Apply
// Configuration and dropped the actual command.
const HISTORY_PAGE_SIZE = 50;
const HISTORY_MAX_LIMIT = DEVICE_HISTORY_MAX_LIMIT;

const NESTED_PASS_STATUSES = ['applied', 'pass', 'ok', 'completed', 'verified'];
const NESTED_FAIL_STATUSES = ['failed', 'fail', 'error'];

function nestedStatusClass(status) {
  if (NESTED_PASS_STATUSES.includes(status)) {
    return 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30';
  }
  if (NESTED_FAIL_STATUSES.includes(status)) {
    return 'bg-red-500/20 text-red-400 border-red-500/30';
  }
  return 'bg-slate-500/20 text-slate-400 border-slate-500/30';
}

function normalizeOutput(value) {
  return String(value ?? '')
    .replace(/\r\n/g, '\n')
    .replace(/\r/g, '\n');
}

function formatBytes(bytes) {
  if (bytes == null) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let v = Number(bytes);
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

// A small generic table for list-style command results (processes, connections,
// filesystem scans) that would otherwise render as an unreadable JSON blob.
function DataTable({ columns, rows }) {
  return (
    <div className="overflow-auto max-h-64">
      <table className="w-full text-xs font-mono text-left">
        <thead className="text-slate-500 sticky top-0 bg-[#0a0a0a]">
          <tr>
            {columns.map((c) => (
              <th
                key={c.key}
                className={`px-2 py-1 font-semibold ${c.align === 'right' ? 'text-right' : ''}`}
              >
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-t border-[#1f2735]">
              {columns.map((c) => (
                <td
                  key={c.key}
                  className={`px-2 py-1 ${c.align === 'right' ? 'text-right' : ''} ${c.color || 'text-slate-300'}`}
                >
                  {c.render ? c.render(row) : (row[c.key] ?? '—')}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// Render a list-style command result (processes / connections / filesystem)
// as a table. Returns null when the result is not one of these shapes.
function renderStructuredResult(result) {
  if (result?.processes) {
    return (
      <DataTable
        columns={[
          { key: 'pid', label: 'PID' },
          { key: 'name', label: 'Name' },
          { key: 'cpu', label: 'CPU %', align: 'right', color: 'text-blue-300' },
          {
            key: 'memory',
            label: 'Mem %',
            align: 'right',
            color: 'text-blue-300',
            render: (r) => r.memory ?? '—',
          },
        ]}
        rows={result.processes}
      />
    );
  }
  if (result?.connections) {
    return (
      <DataTable
        columns={[
          { key: 'pid', label: 'PID' },
          { key: 'status', label: 'State' },
          { key: 'laddr', label: 'Local', color: 'text-emerald-300' },
          { key: 'raddr', label: 'Remote', color: 'text-amber-300' },
        ]}
        rows={result.connections}
      />
    );
  }
  if (result?.drives) {
    return (
      <DataTable
        columns={[
          { key: 'mountpoint', label: 'Mount', color: 'text-slate-200' },
          { key: 'device', label: 'Device', color: 'text-slate-300' },
          { key: 'fstype', label: 'Type' },
          {
            key: 'total',
            label: 'Total',
            align: 'right',
            render: (r) => formatBytes(r.total),
          },
          {
            key: 'free',
            label: 'Free',
            align: 'right',
            color: 'text-emerald-300',
            render: (r) => formatBytes(r.free),
          },
          {
            key: 'percent',
            label: 'Used %',
            align: 'right',
            color: 'text-amber-300',
            render: (r) => (r.percent == null ? '—' : `${r.percent}%`),
          },
        ]}
        rows={result.drives}
      />
    );
  }
  if (result?.sessions) {
    return (
      <DataTable
        columns={[
          { key: 'user', label: 'User', color: 'text-slate-200' },
          { key: 'terminal', label: 'Terminal', color: 'text-slate-300' },
          { key: 'host', label: 'Host' },
          { key: 'started', label: 'Started', color: 'text-slate-400' },
        ]}
        rows={result.sessions}
      />
    );
  }
  if (result?.entries) {
    return (
      <DataTable
        columns={[
          { key: 'type', label: 'Type' },
          { key: 'path', label: 'Path', color: 'text-slate-200' },
          {
            key: 'size',
            label: 'Size',
            align: 'right',
            render: (r) => (r.size == null ? '—' : r.size),
          },
        ]}
        rows={result.entries}
      />
    );
  }
  if (result?.programs) {
    return (
      <DataTable
        columns={[
          { key: 'name', label: 'Name', color: 'text-slate-200' },
          { key: 'version', label: 'Version', color: 'text-blue-300' },
          { key: 'publisher', label: 'Publisher', color: 'text-slate-300' },
          { key: 'location', label: 'Location', color: 'text-emerald-300' },
        ]}
        rows={result.programs}
      />
    );
  }
  return null;
}

// A flat, scalar-only result dict (e.g. status_request) is rendered as a
// key/value list rather than a raw JSON blob.
function isFlatResult(result) {
  return (
    result &&
    typeof result === 'object' &&
    !Array.isArray(result) &&
    Object.keys(result).length > 0 &&
    Object.values(result).every((v) => v == null || typeof v !== 'object')
  );
}

function renderKeyValue(result) {
  if (!isFlatResult(result)) return null;
  return (
    <div className="text-xs font-mono">
      {Object.entries(result).map(([key, value]) => (
        <div
          key={key}
          className="flex justify-between gap-4 py-0.5 border-b border-[#1f2735]/50 last:border-0"
        >
          <span className="text-slate-500 shrink-0">{key}</span>
          <span className="text-slate-200 break-all text-right">
            {value == null ? '—' : String(value)}
          </span>
        </div>
      ))}
    </div>
  );
}

function logLevelColor(level) {
  const l = String(level || '').toLowerCase();
  if (['error', 'critical', 'fault', 'emerg', 'alert', 'crit', 'err'].includes(l)) {
    return 'text-red-400';
  }
  if (['warning', 'warn'].includes(l)) {
    return 'text-amber-400';
  }
  return 'text-slate-400';
}

// Render a list of log events (e.g. tail_system_log) as a scrollable log view.
function renderLogEvents(events) {
  if (!events || events.length === 0) return null;
  return (
    <div className="space-y-1 max-h-64 overflow-auto text-xs font-mono">
      {events.map((event, i) => (
        <div key={i} className="border border-[#1f2735] rounded p-2">
          <div className="flex items-center gap-2 text-[10px]">
            <span className={`font-semibold uppercase ${logLevelColor(event.level)}`}>
              {event.level || 'info'}
            </span>
            <span className="text-slate-500">{event.source}</span>
            <span className="text-slate-500 ml-auto">{event.time}</span>
          </div>
          <div className="text-slate-200 whitespace-pre-wrap break-words mt-1">{event.message}</div>
        </div>
      ))}
    </div>
  );
}

const COMMAND_TYPE_TO_TEMPLATE = {
  run_command: 'RUN_COMMAND',
  run_script: 'RUN_SCRIPT',
  install_program: 'INSTALL_PROGRAM',
  uninstall_program: 'UNINSTALL_PROGRAM',
  start_program: 'START_PROGRAM',
  stop_program: 'STOP_PROGRAM',
  update_program: 'UPDATE_PROGRAM',
  upgrade_all_programs: 'UPGRADE_ALL_PROGRAMS',
  list_installed_programs: 'LIST_INSTALLED_PROGRAMS',
  list_processes: 'LIST_PROCESSES',
  list_connections: 'LIST_CONNECTIONS',
  scan_filesystem: 'SCAN_FILESYSTEM',
  health_check: 'HEALTH_CHECK',
  restart: 'REBOOT_SYSTEM',
  shutdown: 'SHUT_DOWN',
};

// Prefer the template label (payload.title, e.g. "Apply Configuration") over the
// raw command_type, so commands that share a command_type ("update_config" →
// "Update Config") keep their distinct titles.
function commandTitle(cmd) {
  return cmd?.payload?.title || formatCommandType(cmd?.command_type);
}

function StatusBadge({ status }) {
  const meta = getStatusMeta(status);
  return (
    <span
      className={`inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full border font-medium whitespace-nowrap ${meta.color} ${meta.bg} ${meta.border}`}
    >
      {meta.label.toUpperCase()}
    </span>
  );
}

function StageStamp({ label, time }) {
  return (
    <div className="flex items-center gap-1.5">
      <span className="text-slate-500 text-[10px]">{label}</span>
      <span className="font-mono text-[10px] text-slate-300">
        {time ? new Date(time).toLocaleTimeString() : '—'}
      </span>
    </div>
  );
}

function ActorLine({ email, time }) {
  if (!email) return null;
  return (
    <div className="flex items-center gap-1.5 text-[10px] text-amber-200/80">
      <UserRound className="h-3 w-3 shrink-0" />
      <span className="truncate">{email}</span>
      {time ? (
        <span className="text-slate-600">&middot; {new Date(time).toLocaleString()}</span>
      ) : null}
    </div>
  );
}

export default function DeviceHistory() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(true);
  const [device, setDevice] = useState(null);
  const [selectedCommand, setSelectedCommand] = useState(null);
  const [isDetailsModalOpen, setIsDetailsModalOpen] = useState(false);
  const [detailsLoading, setDetailsLoading] = useState(false);
  const [historyLimit, setHistoryLimit] = useState(Math.min(HISTORY_PAGE_SIZE, HISTORY_MAX_LIMIT));
  const [toast, setToast] = useState(null);
  const [cancellingId, setCancellingId] = useState(null);
  const [cancelTarget, setCancelTarget] = useState(null);
  const [colleagueAlert, setColleagueAlert] = useState(null);

  const { user } = useAuth();
  const currentUserEmail = user?.email || null;
  const seenCommandIds = useRef(new Set());
  const [cancelError, setCancelError] = useState(null);

  const fetchData = useCallback(async () => {
    try {
      const [deviceData, commandData] = await Promise.all([
        api.devices.getDeviceById(id),
        api.devices.getCommands(id, historyLimit),
      ]);
      setDevice(deviceData);

      // A colleague may have acted on this device while it was open. Warn once
      // per command rather than on every poll.
      const incoming = newForeignCommands(
        commandData || [],
        seenCommandIds.current,
        currentUserEmail
      );
      if (incoming.length > 0) {
        const newest = incoming[0];
        setColleagueAlert({
          commandId: newest.command_id,
          issuedBy: newest.issued_by,
          commandType: newest.command_type,
        });
      }
      seenCommandIds.current = new Set((commandData || []).map((c) => c.command_id));
      setHistory(commandData || []);
    } catch (err) {
      console.error('Failed to load command history:', err);
      setToast({ title: 'Error', message: 'Failed to load command history', type: 'error' });
    } finally {
      setLoading(false);
    }
  }, [id, currentUserEmail, historyLimit]);

  useEffect(() => {
    fetchData();
    const interval = setInterval(fetchData, DEVICE_POLL_MS);
    return () => clearInterval(interval);
  }, [fetchData]);

  const openDetails = async (cmd) => {
    // The list only carries a compact result summary, so show it immediately
    // and fetch the full stdout/stderr for the modal on demand.
    setSelectedCommand(cmd);
    setDetailsLoading(true);
    setIsDetailsModalOpen(true);
    try {
      const full = await api.devices.getCommand(id, cmd.command_id);
      setSelectedCommand((current) => (current?.command_id === cmd.command_id ? full : current));
    } catch (err) {
      console.error('Failed to load full command result:', err);
      setToast({
        title: 'Error',
        message: 'Failed to load the full command result',
        type: 'error',
      });
    } finally {
      setDetailsLoading(false);
    }
  };

  const handleReuse = (cmd) => {
    const data = cmd.payload?.data;
    if (!data || typeof data !== 'object') return;

    // Preserve the original template identity. Both APPLY_CONFIG and
    // UPDATE_FIRMWARE share the action "update_config", so falling back to
    // command_type alone collapses every reuse to one of them (previously
    // UPDATE_FIRMWARE), mismatching the data and the title. Derive the key from
    // command_type, then split the two update_config templates from their data.
    let templateKey = COMMAND_TYPE_TO_TEMPLATE[cmd.command_type];
    if (cmd.command_type === 'update_config') {
      const title = (cmd.payload?.title || '').toLowerCase();
      if (
        title.includes('firmware') ||
        data.version != null ||
        data.url != null ||
        data.checksum != null
      ) {
        templateKey = 'UPDATE_FIRMWARE';
      } else {
        templateKey = 'APPLY_CONFIG';
      }
    }

    const reuseData = { ...data };
    delete reuseData.timestamp;
    delete reuseData.config_url;
    delete reuseData.config_version;
    // For Run Command, data.command is the shell command to run, not the
    // template key, so keep it for the reused form.
    if (cmd.command_type !== 'run_command') delete reuseData.command;
    navigate(`/device/${id}/push-review`, {
      state: {
        initialCommand: templateKey || cmd.command_type,
        initialData: reuseData,
      },
    });
  };

  const openCancelDialog = (cmd) => {
    setCancelError(null);
    setCancelTarget(cmd);
  };

  const closeCancelDialog = () => {
    if (cancellingId) return;
    setCancelTarget(null);
    setCancelError(null);
  };

  const confirmCancel = async () => {
    if (!cancelTarget) return;
    setCancellingId(cancelTarget.command_id);
    try {
      await api.devices.cancelCommand(id, cancelTarget.command_id);
      setCancelTarget(null);
      setToast({ title: 'Cancelled', message: 'Command cancelled', type: 'success' });
      fetchData();
    } catch (err) {
      setCancelError(err?.message || 'Unknown error');
    } finally {
      setCancellingId(null);
    }
  };

  const lastActor = useMemo(() => {
    const actor = lastActorLabel(history);
    return actor ? { email: actor, created_at: history[0]?.created_at } : null;
  }, [history]);

  if (loading) {
    return (
      <div className="flex justify-center items-center h-full">
        <Loader2 className="h-8 w-8 animate-spin text-primary" />
      </div>
    );
  }

  return (
    <div className="h-full bg-gradient-to-b from-[#041014] to-[#03121a] text-slate-200 p-2 font-sans flex flex-col overflow-hidden">
      <div className="max-w-4xl mx-auto w-full h-full flex flex-col">
        {toast && <Toast {...toast} onClose={() => setToast(null)} />}

        <div className="shrink-0 mb-4">
          <Button
            variant="ghost"
            onClick={() => navigate(`/device/${id}`)}
            className="mb-4 pl-0 hover:pl-1 transition-all text-gray-400 hover:text-white hover:bg-transparent"
          >
            <ArrowLeft className="h-4 w-4 mr-2" />
            Back to Device
          </Button>

          <div className="flex justify-between items-end">
            <div>
              <h1 className="text-xl font-bold tracking-tight text-white">Push History</h1>
              <p className="text-sm text-gray-400">
                Command lifecycle for <span className="text-teal-400">{device?.name}</span>
                <span className="ml-2 text-[10px] text-slate-500 font-mono">
                  auto-refreshing every 5s
                </span>
              </p>
            </div>
            <Button
              onClick={() => navigate(`/device/${id}/push-review`)}
              className="bg-teal-600 hover:bg-teal-500 text-white h-9"
            >
              Compose New
            </Button>
          </div>
        </div>

        {(colleagueAlert || lastActor) && (
          <div
            className={
              'mb-3 rounded-lg border px-3 py-2 text-xs flex items-start gap-2 ' +
              (colleagueAlert
                ? 'bg-amber-500/10 border-amber-500/40 text-amber-200'
                : 'bg-[#06181c] border-[#0e2f37] text-slate-400')
            }
          >
            <AlertCircle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
            <div className="min-w-0">
              {colleagueAlert ? (
                <span>
                  <span className="font-medium text-amber-100">{colleagueAlert.issuedBy}</span> sent
                  a <span className="font-mono">{colleagueAlert.commandType}</span> command to this
                  device.
                </span>
              ) : (
                <span>
                  Last commanded by{' '}
                  <span className="font-medium text-slate-200">{lastActor.email}</span>
                  {lastActor.created_at ? (
                    <span className="text-slate-600">
                      {' · '}
                      {new Date(lastActor.created_at).toLocaleString()}
                    </span>
                  ) : null}
                </span>
              )}
            </div>
          </div>
        )}

        <div className="flex-1 overflow-y-auto pr-1 space-y-2">
          {history.length === 0 ? (
            <Card className="p-8 text-center bg-[#06181c] border-[#0e2f37] text-gray-400">
              <Clock className="h-12 w-12 mx-auto mb-4 opacity-20" />
              <p>No commands have been sent to this device yet.</p>
            </Card>
          ) : (
            history.map((cmd) => {
              const { meta } = lifecycleStages(cmd);
              const done =
                cmd.status === 'completed' ||
                cmd.status === 'failed' ||
                cmd.status === 'expired' ||
                cmd.status === 'cancelled';
              const message = resultMessage(cmd.result);
              const mine = isOwnCommand(cmd, currentUserEmail);
              const fromColleague = Boolean(cmd.issued_by && !mine);
              return (
                <Card
                  key={cmd.command_id}
                  className={`p-3 bg-[#06181c] transition-colors group ${
                    fromColleague
                      ? 'border-amber-500/40 hover:border-amber-400/60'
                      : 'border-[#0e2f37] hover:border-teal-500/50'
                  }`}
                >
                  <div className="flex items-start justify-between gap-4">
                    <div className="flex items-start gap-3 flex-1 min-w-0">
                      <div className="mt-1 shrink-0">
                        {done ? (
                          cmd.status === 'completed' ? (
                            <CheckCircle2 className="h-4 w-4 text-green-500" />
                          ) : cmd.status === 'cancelled' ? (
                            <Ban className="h-4 w-4 text-orange-400" />
                          ) : (
                            <XCircle className="h-4 w-4 text-red-500" />
                          )
                        ) : cmd.status === 'sent' ? (
                          <Loader2 className="h-4 w-4 text-blue-400 animate-spin" />
                        ) : (
                          <Clock className="h-4 w-4 text-amber-400" />
                        )}
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2 min-w-0 flex-wrap">
                          <h3 className="text-sm font-medium text-white truncate min-w-0">
                            {commandTitle(cmd)}
                          </h3>
                          {isAiCommand(cmd) && (
                            <span className="inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 font-medium">
                              <Bot className="h-3 w-3" />
                              AI
                            </span>
                          )}
                          <StatusBadge status={cmd.status} />
                          <span className="font-mono text-[10px] text-slate-500">
                            {cmd.command_id.substring(0, 8)}
                          </span>
                        </div>

                        <div className="flex items-center gap-3 mt-1.5 flex-wrap">
                          <StageStamp label="Queued" time={cmd.created_at} />
                          <StageStamp label="Acknowledged" time={cmd.sent_at} />
                          <StageStamp label="Executed" time={cmd.executed_at} />
                        </div>

                        {fromColleague && (
                          <div className="mt-1.5">
                            <ActorLine email={cmd.issued_by} time={cmd.created_at} />
                          </div>
                        )}
                        {isAiCommand(cmd) && (
                          <div className="mt-1.5">
                            <ActorLine email={`AI (${aiActorLabel(cmd)})`} time={cmd.created_at} />
                          </div>
                        )}

                        {message && (
                          <div className="mt-1.5 text-[11px] font-mono text-slate-400 truncate max-w-lg">
                            {message}
                          </div>
                        )}
                        {!done && (
                          <div className="mt-1 text-[10px] text-amber-400/90">
                            {meta.description}
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-1 shrink-0 opacity-0 group-hover:opacity-100 transition-opacity">
                      {(cmd.status === 'pending' || cmd.status === 'sent') && (
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => openCancelDialog(cmd)}
                          className="h-7 px-2 border-red-800/60 bg-transparent text-red-300 hover:text-white hover:bg-red-900/30 text-xs"
                          title="Cancel this in-flight command"
                        >
                          <Ban className="h-3 w-3 mr-1" />
                          Cancel
                        </Button>
                      )}
                      {cmd.payload && (
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => handleReuse(cmd)}
                          className="h-7 px-2 border-gray-700 bg-transparent text-gray-300 hover:text-white hover:bg-gray-800 text-xs"
                          title="Reuse Command"
                        >
                          <RefreshCw className="h-3 w-3 mr-1" />
                          Reuse
                        </Button>
                      )}
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => openDetails(cmd)}
                        className="h-7 px-2 border-gray-700 bg-transparent text-gray-300 hover:text-white hover:bg-gray-800 text-xs"
                        title="View Details"
                      >
                        <Eye className="h-3 w-3 mr-1" />
                        Details
                      </Button>
                    </div>
                  </div>
                </Card>
              );
            })
          )}
        </div>

        {!loading && history.length >= historyLimit && historyLimit < HISTORY_MAX_LIMIT && (
          <div className="mt-3 flex justify-center">
            <Button
              variant="outline"
              size="sm"
              onClick={() =>
                setHistoryLimit((n) => Math.min(n + HISTORY_PAGE_SIZE, HISTORY_MAX_LIMIT))
              }
              className="border-gray-700 bg-transparent text-gray-300 hover:text-white hover:bg-gray-800 text-xs"
            >
              Load older commands
            </Button>
          </div>
        )}

        {/* Details Modal */}
        <Dialog open={isDetailsModalOpen} onOpenChange={setIsDetailsModalOpen}>
          <DialogContent className="max-w-2xl max-h-[85vh] flex flex-col overflow-hidden bg-card border-gray-800 text-white">
            <DialogHeader>
              <DialogTitle>Command Details</DialogTitle>
              <DialogDescription>
                Full payload, lifecycle timestamps, and execution result.
              </DialogDescription>
            </DialogHeader>

            {selectedCommand && (
              <div className="mt-4 space-y-4 overflow-y-auto min-h-0">
                <div className="grid grid-cols-2 gap-4 text-sm">
                  <div>
                    <span className="text-gray-500 block">Status</span>
                    <StatusBadge status={selectedCommand.status} />
                  </div>
                  <div>
                    <span className="text-gray-500 block">Command Type</span>
                    <span className="text-gray-300">{commandTitle(selectedCommand)}</span>
                  </div>
                  <div>
                    <span className="text-gray-500 block">Queued</span>
                    <span className="text-gray-300">
                      {new Date(selectedCommand.created_at).toLocaleString()}
                    </span>
                  </div>
                  <div>
                    <span className="text-gray-500 block">Acknowledged</span>
                    <span className="text-gray-300">
                      {selectedCommand.sent_at
                        ? new Date(selectedCommand.sent_at).toLocaleString()
                        : '—'}
                    </span>
                  </div>
                  <div>
                    <span className="text-gray-500 block">Executed</span>
                    <span className="text-gray-300">
                      {selectedCommand.executed_at
                        ? new Date(selectedCommand.executed_at).toLocaleString()
                        : '—'}
                    </span>
                  </div>
                  <div>
                    <span className="text-gray-500 block">Command ID</span>
                    <span className="text-gray-300 font-mono text-xs">
                      {selectedCommand.command_id}
                    </span>
                  </div>
                </div>

                {selectedCommand.payload && (
                  <div>
                    <span className="text-gray-500 block mb-2 text-sm">Payload</span>
                    <div className="bg-black/50 rounded-md p-4 overflow-auto max-h-[200px]">
                      <pre className="text-xs font-mono text-green-400 whitespace-pre-wrap break-words">
                        {JSON.stringify(selectedCommand.payload, null, 2)}
                      </pre>
                    </div>
                  </div>
                )}

                {selectedCommand.result?.command_executed && (
                  <div>
                    <span className="text-gray-500 block mb-1 text-sm">Command executed</span>
                    <code className="block bg-black/50 rounded-md p-3 text-xs font-mono text-amber-300 whitespace-pre-wrap break-words">
                      {selectedCommand.result.command_executed}
                    </code>
                  </div>
                )}

                {selectedCommand.result && (
                  <div>
                    <span className="text-gray-500 block mb-2 text-sm">Result</span>
                    <div className="bg-black/50 rounded-md p-4 overflow-auto max-h-[300px] space-y-2">
                      {detailsLoading && (
                        <div className="flex items-center gap-2 text-xs text-slate-400">
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          Loading full output...
                        </div>
                      )}
                      {selectedCommand.result.error && (
                        <div>
                          <span className="text-[10px] uppercase tracking-wide text-red-400">
                            Error
                          </span>
                          <pre className="text-xs font-mono text-red-300 whitespace-pre-wrap break-words">
                            {normalizeOutput(selectedCommand.result.error)}
                          </pre>
                        </div>
                      )}
                      {selectedCommand.result.exit_code != null && (
                        <div className="text-xs text-slate-400">
                          Exit code:{' '}
                          <span
                            className={
                              selectedCommand.result.exit_code === 0
                                ? 'text-green-400'
                                : 'text-red-400'
                            }
                          >
                            {selectedCommand.result.exit_code}
                          </span>
                        </div>
                      )}
                      {selectedCommand.result.truncated && (
                        <div className="text-[11px] text-amber-400">
                          (truncated — only part of the output is available)
                        </div>
                      )}
                      {selectedCommand.result.message && (
                        <pre className="text-xs font-mono text-slate-200 whitespace-pre-wrap break-words">
                          {normalizeOutput(selectedCommand.result.message)}
                        </pre>
                      )}
                      {selectedCommand.result.download_url && (
                        <div className="mt-2">
                          <a
                            href={selectedCommand.result.download_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-2 px-3 py-1.5 text-xs font-medium text-white bg-teal-600 hover:bg-teal-500 rounded-md transition-colors"
                          >
                            Download Support Bundle
                          </a>
                          {selectedCommand.result.bundle_id && (
                            <span className="ml-2 text-[10px] text-slate-500 font-mono">
                              {selectedCommand.result.bundle_id}
                            </span>
                          )}
                        </div>
                      )}
                      {selectedCommand.result.stdout && (
                        <pre className="text-xs font-mono text-blue-300 whitespace-pre-wrap break-words">
                          {normalizeOutput(selectedCommand.result.stdout)}
                        </pre>
                      )}
                      {selectedCommand.result.stderr && (
                        <pre className="text-xs font-mono text-red-400 whitespace-pre-wrap break-words">
                          {normalizeOutput(selectedCommand.result.stderr)}
                        </pre>
                      )}
                      {selectedCommand.result.results && (
                        <div className="mt-2 space-y-2">
                          {Object.entries(selectedCommand.result.results).map(([key, val]) => {
                            const extraKeys =
                              val && typeof val === 'object'
                                ? Object.keys(val).filter(
                                    (k) =>
                                      ![
                                        'status',
                                        'message',
                                        'verification',
                                        'stdout',
                                        'stderr',
                                        'error',
                                        'value',
                                      ].includes(k)
                                  )
                                : [];
                            return (
                              <div key={key} className="border border-[#1f2735] rounded p-2">
                                <div className="flex items-center gap-2 mb-1">
                                  <span className="text-xs font-semibold text-slate-300 uppercase">
                                    {key}
                                  </span>
                                  <span
                                    className={`text-[10px] uppercase font-bold px-1.5 py-0.5 rounded border ${nestedStatusClass(
                                      val?.status
                                    )}`}
                                  >
                                    {val?.status || 'unknown'}
                                  </span>
                                </div>
                                {val?.value != null && (
                                  <div className="text-xs text-slate-300">
                                    Value: <span className="font-mono">{String(val.value)}</span>
                                  </div>
                                )}
                                {val?.message && (
                                  <div className="text-xs text-slate-400">{val.message}</div>
                                )}
                                {val?.verification && (
                                  <div className="text-[10px] text-slate-500 font-mono mt-1">
                                    before: {val.verification.before ?? 'N/A'} → after:{' '}
                                    {val.verification.after ?? 'N/A'} (target:{' '}
                                    {val.verification.target})
                                    {val.verification.verified ? ' Yes' : ' No'}
                                  </div>
                                )}
                                {val?.error && (
                                  <pre className="text-xs font-mono text-red-400 whitespace-pre-wrap break-words mt-1">
                                    {normalizeOutput(val.error)}
                                  </pre>
                                )}
                                {val?.stdout && (
                                  <pre className="text-xs font-mono text-blue-300 whitespace-pre-wrap break-words mt-1">
                                    {normalizeOutput(val.stdout)}
                                  </pre>
                                )}
                                {val?.stderr && (
                                  <pre className="text-xs font-mono text-red-400 whitespace-pre-wrap break-words mt-1">
                                    {normalizeOutput(val.stderr)}
                                  </pre>
                                )}
                                {extraKeys.map((extraKey) => (
                                  <div
                                    key={extraKey}
                                    className="text-[11px] text-slate-400 font-mono mt-1"
                                  >
                                    {extraKey}:{' '}
                                    {typeof val[extraKey] === 'object'
                                      ? JSON.stringify(val[extraKey])
                                      : String(val[extraKey])}
                                  </div>
                                ))}
                              </div>
                            );
                          })}
                        </div>
                      )}
                      {renderStructuredResult(selectedCommand.result)}
                      {renderKeyValue(selectedCommand.result)}
                      {renderLogEvents(selectedCommand.result.events)}
                      {!selectedCommand.result.stdout &&
                        !selectedCommand.result.stderr &&
                        !selectedCommand.result.message &&
                        !selectedCommand.result.error &&
                        !selectedCommand.result.results &&
                        !selectedCommand.result.processes &&
                        !selectedCommand.result.connections &&
                        !selectedCommand.result.entries &&
                        !selectedCommand.result.programs &&
                        !selectedCommand.result.drives &&
                        !selectedCommand.result.events &&
                        !selectedCommand.result.sessions &&
                        !isFlatResult(selectedCommand.result) && (
                          <pre className="text-xs font-mono text-blue-300 whitespace-pre-wrap break-words">
                            {JSON.stringify(selectedCommand.result, null, 2)}
                          </pre>
                        )}
                    </div>
                  </div>
                )}

                {!selectedCommand.result &&
                  !['completed', 'failed', 'expired', 'cancelled'].includes(
                    selectedCommand.status
                  ) && (
                    <div className="flex items-center gap-2 text-xs text-amber-400">
                      <AlertCircle className="h-4 w-4 shrink-0" />
                      {getStatusMeta(selectedCommand.status).description}
                    </div>
                  )}
              </div>
            )}
          </DialogContent>
        </Dialog>

        <CancelCommandDialog
          command={cancelTarget}
          isOpen={!!cancelTarget}
          onClose={closeCancelDialog}
          onConfirm={confirmCancel}
          isCancelling={!!cancellingId}
          error={cancelError}
        />
      </div>
    </div>
  );
}
