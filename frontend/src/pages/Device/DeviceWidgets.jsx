import { useNavigate } from 'react-router-dom';
import {
  Loader2,
  Terminal,
  X,
  AlertTriangle,
  AlertCircle,
  CheckCircle2,
  XCircle,
  Shield,
  FileText,
  Activity,
  Power,
  RefreshCcw,
  Settings,
  Ban,
  Bot,
} from 'lucide-react';
import React, { useState } from 'react';
import OsIcon from '@/components/common/OsIcon';
import RoleIcon from '@/components/common/RoleIcon';
import api from '@/services/api';
import CancelCommandDialog from '@/components/Devices/CancelCommandDialog';
import useDeviceCatalog from '@/hooks/useDeviceCatalog';
import { roleLabelFor, resolveRoleKey } from '@/utils/deviceTaxonomy';
import { formatCommandType, getStatusMeta } from '@/utils/commandLifecycle';

/* === Reusable UI Components === */
export function Card({ children, className = '' }) {
  return (
    <div
      className={`border border-[#0e2f37] rounded-2xl p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.02)] ${className}`}
    >
      {children}
    </div>
  );
}

export function LargeCard({ children, className = '' }) {
  return (
    <div
      className={`border border-[#103237] rounded-2xl p-4 shadow-[0_8px_30px_rgba(2,136,153,0.06)] ${className}`}
    >
      {children}
    </div>
  );
}

export function ActionButton({ children, onClick, className }) {
  return (
    <button
      onClick={onClick}
      className={`px-4 py-2 rounded-md text-sm font-medium border backdrop-blur-sm border-[#0b3b3f] text-teal-200 hover:brightness-105 ${className || ''}`}
    >
      {children}
    </button>
  );
}

export function StatBlock({ title, value, subtitle, data = [] }) {
  return (
    <div className="border border-[#0d2b2f] rounded-lg p-3 flex flex-col gap-2 text-left">
      <div className="w-full h-10">
        <Sparkline data={data} height={40} animated />
      </div>
      <div className="mt-2">
        <div className="text-xs text-slate-400">{title}</div>
        <div className="text-sm font-semibold tracking-tight">{value}</div>
        <div className="text-xs text-slate-400">{subtitle}</div>
      </div>
    </div>
  );
}

export function Sparkline({ data = [4, 6, 5, 7, 6, 8, 9], height = 40, animated = false }) {
  const width = 144;
  const samples = data.filter((d) => typeof d === 'number' && Number.isFinite(d));
  if (samples.length === 0) {
    return (
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className={`w-full h-full ${animated ? 'animate-pulse' : ''}`}
        preserveAspectRatio="none"
      />
    );
  }
  const max = Math.max(...samples);
  const min = Math.min(...samples);
  const span = max - min;
  const points = samples
    .map((d, i) => {
      const x = (i / (samples.length - 1 || 1)) * width;
      const y = span === 0 ? height / 2 : height - ((d - min) / span) * height;
      return `${x},${y}`;
    })
    .join(' ');

  const pathD = `M${points.split(' ').join(' L ')}`;
  const areaD = span === 0 ? null : `${pathD} L ${width},${height} L 0,${height} Z`;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className={`w-full h-full ${animated ? 'animate-pulse' : ''}`}
      preserveAspectRatio="none"
    >
      <defs>
        <linearGradient id="gStroke" x1="0" x2="1">
          <stop offset="0%" stopColor="#34d399" />
          <stop offset="100%" stopColor="#06b6d4" />
        </linearGradient>
        <linearGradient id="gFill" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor="#06b6d4" stopOpacity="0.28" />
          <stop offset="100%" stopColor="#06b6d4" stopOpacity="0.02" />
        </linearGradient>
      </defs>

      {areaD && <path d={areaD} fill="url(#gFill)" />}
      <path
        d={pathD}
        fill="none"
        stroke="url(#gStroke)"
        strokeWidth={2.2}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/* === Feature Widgets === */

export const AlertsWidget = ({ alerts = [] }) => {
  // Limit to 5 alerts as per requirement to avoid clutter and staleness
  const displayedAlerts = alerts.slice(0, 5);

  if (!alerts || alerts.length === 0) {
    return (
      <Card>
        <h3 className="text-sm text-slate-300 font-medium mb-3">AI ALERTS</h3>
        <div className="border-t border-[#1f2735] mb-2"></div>
        <div className="flex items-center gap-2 text-emerald-400 text-sm p-4 bg-emerald-500/5 rounded border border-emerald-500/20 justify-center">
          <CheckCircle2 className="w-4 h-4" />
          <span>No active anomalies detected</span>
        </div>
      </Card>
    );
  }

  return (
    <Card>
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm text-slate-300 font-medium">AI ALERTS</h3>
        <span className="text-[10px] text-slate-500 font-mono">
          LATEST {displayedAlerts.length} ISSUES
        </span>
      </div>
      <div className="border-t border-[#1f2735] mb-2"></div>
      <div className="space-y-2 max-h-[300px] overflow-y-auto custom-scrollbar pr-2">
        {displayedAlerts.map((alert, idx) => {
          const isCritical = alert.severity === 'critical';
          return (
            <div
              key={idx}
              className={`flex items-start gap-3 p-3 rounded border ${
                isCritical
                  ? 'bg-red-500/10 border-red-500/30'
                  : 'bg-orange-500/10 border-orange-500/30'
              }`}
            >
              {isCritical ? (
                <AlertCircle className="w-5 h-5 text-red-500 mt-0.5 shrink-0" />
              ) : (
                <AlertTriangle className="w-5 h-5 text-orange-400 mt-0.5 shrink-0" />
              )}
              <div className="flex-1 min-w-0">
                <div
                  className={`text-sm font-medium ${isCritical ? 'text-red-400' : 'text-orange-300'}`}
                >
                  {alert.id !== undefined && alert.id !== null && (
                    <span className="inline-block mr-2 px-1.5 py-0.5 text-[10px] border border-current rounded font-mono bg-black/20">
                      #{alert.id}
                    </span>
                  )}
                  {alert.message}
                </div>
                <div className="flex items-center gap-2 mt-1">
                  <div className="text-xs text-slate-500">
                    {alert.timestamp ? new Date(alert.timestamp).toLocaleTimeString() : 'Just now'}
                  </div>
                  <div className="text-[10px] text-slate-600 bg-slate-900/50 px-1 rounded uppercase tracking-wider font-mono">
                    {alert.source || 'SYSTEM'}
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
};

export const HealthWidget = ({ stats, sparkData }) => (
  <LargeCard className="md:col-span-2">
    <h3 className="text-sm text-slate-300 font-medium mb-4">HEALTH & STATUS</h3>
    <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
      {['cpu', 'memory', 'disk'].map((key) => (
        <div key={key} className="flex flex-col gap-1">
          <StatBlock
            data={sparkData.small}
            title={stats[key].label}
            value={stats[key].value}
            subtitle={stats[key].subtitle}
          />
        </div>
      ))}
    </div>
  </LargeCard>
);

export const SettingsWidget = ({ commandInput, setCommandInput, handleCommandSubmit }) => (
  <Card className="text-left">
    <h3 className="text-sm text-slate-300 font-medium">SETTINGS</h3>
    <div className="border-t border-[#1f2735] mt-2"></div>
    <div className="mt-3">
      <input
        className="w-full bg-[#051a1d] border border-[#0e2f37] rounded px-3 py-2 text-sm outline-none placeholder:text-slate-500"
        placeholder="Enter command"
        value={commandInput}
        onChange={(e) => setCommandInput(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && handleCommandSubmit()}
      />
      <div className="mt-3 text-sm text-slate-200">restart POS</div>
      <div className="mt-1 text-xs text-slate-400">restart POS</div>
    </div>
  </Card>
);

export const JobHistoryWidget = ({ jobs }) => {
  if (!jobs || jobs.length === 0) {
    return (
      <Card>
        <h3 className="text-sm text-slate-300 font-medium mb-3">JOB HISTORY</h3>
        <div className="border-t border-[#1f2735] mb-2"></div>
        <div className="text-slate-500 text-xs italic text-center py-4">
          No jobs executed recently
        </div>
      </Card>
    );
  }

  return (
    <Card className="text-left">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm text-slate-300 font-medium">JOB HISTORY</h3>
        <span className="text-[10px] text-slate-500 font-mono">LATEST {jobs.length} TASKS</span>
      </div>
      <div className="border-t border-[#1f2735] mb-2"></div>
      <div className="space-y-3 text-sm max-h-[300px] overflow-y-auto custom-scrollbar pr-2">
        {jobs.map((job, i) => {
          let statusColor = 'text-slate-400';
          let StatusIcon = Activity;

          if (job.status === 'completed' || job.status === 'success') {
            statusColor = 'text-emerald-400';
            StatusIcon = CheckCircle2;
          } else if (job.status === 'failed' || job.status === 'error') {
            statusColor = 'text-red-400';
            StatusIcon = AlertCircle;
          } else if (job.status === 'pending' || job.status === 'running') {
            statusColor = 'text-blue-400';
            StatusIcon = Loader2;
          }

          return (
            <div
              key={i}
              className="flex items-center justify-between p-2 rounded bg-[#0b2024]/50 border border-[#1f2735]/50"
            >
              <div className="flex items-center gap-3">
                <StatusIcon
                  className={`w-4 h-4 ${statusColor} ${job.status === 'running' ? 'animate-spin' : ''}`}
                />
                <div className="flex flex-col">
                  <span className="text-slate-200 font-medium">{job.action || 'Unknown Task'}</span>
                  <span className="text-xs text-slate-500">
                    ID: {job.job_id?.substring(0, 8) || 'N/A'}
                  </span>
                </div>
              </div>
              <div className="flex flex-col items-end">
                <span className={`text-xs uppercase font-bold ${statusColor}`}>{job.status}</span>
                <span className="text-xs text-slate-500">
                  {job.created_at ? new Date(job.created_at).toLocaleString() : ''}
                </span>
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
};

export const ConnectionsWidget = ({ connections, sparkData }) => (
  <Card>
    <h3 className="text-sm text-slate-300 font-medium">CONNECTIONS</h3>
    <div className="border-t border-[#1f2735] mt-2"></div>
    <ul className="mt-4 space-y-3 text-sm">
      {connections.map((c) => (
        <li key={c.name} className="flex items-center justify-between">
          <span className="font-medium">{c.name}</span>
          <div
            className={`w-3 h-3 rounded-full ${
              c.status === 'online' ? 'bg-emerald-400 shadow-[0_0_8px_rgba(34,197,94,0.12)]' : ''
            }`}
          />
        </li>
      ))}
    </ul>
    <div className="border-t border-[#1f2735] mt-4"></div>
    <div className="mt-4">
      <div className="text-xs text-slate-400 mb-2">Network</div>
      <div className="w-full h-12">
        <Sparkline data={sparkData.medium} height={48} animated />
      </div>
    </div>
  </Card>
);

export const CommandInputWidget = ({ cmdInput, handleCmdInputChange, handleSendCommand }) => (
  <Card>
    <h3 className="text-sm text-slate-300 font-medium mb-3">COMMAND</h3>
    <div className="border-t border-[#1f2735] mb-2"></div>
    <div className="flex flex-col gap-3">
      <div className="relative">
        <input
          className="w-full bg-[#051a1d] border border-[#0e2f37] rounded px-3 py-2 text-sm outline-none placeholder:text-slate-500 pr-10"
          placeholder="Enter command"
          value={cmdInput}
          onChange={handleCmdInputChange}
          onKeyDown={(e) => e.key === 'Enter' && handleSendCommand()}
        />
        <button
          onClick={handleSendCommand}
          className="absolute right-1 top-1/2 -translate-y-1/2 px-2 py-1 rounded text-teal-300 text-sm hover:bg-teal-500/30"
        >
          &gt;
        </button>
      </div>
      <div className="text-sm text-slate-200 mt-2">restart POS</div>
      <div className="border-t border-[#1f2735] mb-2"></div>
      <div className="text-xs text-slate-400">Logs</div>
      <div className="text-sm text-slate-200 mt-3">restart POS</div>
      <div className="text-xs text-slate-400">Logs</div>
    </div>
  </Card>
);

export const AuditWidget = ({ audit }) => {
  if (!audit || audit.length === 0) {
    return (
      <Card>
        <h3 className="text-sm text-slate-300 font-medium mb-3">AUDIT TRAIL</h3>
        <div className="border-t border-[#1f2735] mb-2"></div>
        <div className="text-slate-500 text-xs italic text-center py-4">No audit records found</div>
      </Card>
    );
  }

  return (
    <Card>
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm text-slate-300 font-medium">AUDIT TRAIL</h3>
        <span className="text-[10px] text-slate-500 font-mono">LATEST {audit.length} EVENTS</span>
      </div>
      <div className="border-t border-[#1f2735] mb-2"></div>
      <div className="space-y-4 text-sm max-h-[300px] overflow-y-auto custom-scrollbar pr-2">
        {audit.map((a, i) => {
          let Icon = FileText;
          let color = 'text-slate-400';

          if (a.event_type?.includes('error')) {
            Icon = AlertTriangle;
            color = 'text-red-400';
          } else if (a.event_type?.includes('startup')) {
            Icon = Power;
            color = 'text-green-400';
          } else if (a.event_type?.includes('update')) {
            Icon = RefreshCcw;
            color = 'text-blue-400';
          } else if (a.event_type?.includes('user')) {
            Icon = Shield;
            color = 'text-indigo-400';
          } else if (a.event_type?.includes('config')) {
            Icon = Settings;
            color = 'text-purple-400';
          }

          return (
            <div key={i} className="flex gap-3 relative">
              {/* Timeline line */}
              {i !== audit.length - 1 && (
                <div className="absolute left-[9px] top-6 bottom-[-20px] w-px bg-[#1f2735]" />
              )}

              <div className={`mt-0.5 shrink-0 ${color}`}>
                <Icon className="w-4 h-4" />
              </div>
              <div className="flex-1 min-w-0">
                <div className="text-slate-200 font-medium">{a.description || a.title}</div>
                <div className="flex gap-2 text-xs text-slate-500 mt-0.5">
                  <span>{a.created_at ? new Date(a.created_at).toLocaleString() : a.date}</span>
                  {a.event_type && <span className="opacity-50">• {a.event_type}</span>}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
};

export const LogsWidget = ({ logs, taskHealth }) => (
  <Card>
    <div className="flex items-center justify-between mb-3">
      <h3 className="text-sm text-slate-300 font-medium">LIVE LOGS</h3>
      <span className="text-[10px] text-slate-500 font-mono">LATEST {logs.length} EVENTS</span>
    </div>
    <div className="border-t border-[#1f2735] mb-2"></div>
    {taskHealth && (
      <div className="flex items-center gap-2 mb-2 text-xs">
        <span className="text-slate-400">Task Health:</span>
        {Object.entries(taskHealth).map(([k, v]) => (
          <span
            key={k}
            className={`px-1.5 py-0.5 rounded border ${
              v
                ? 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30'
                : 'bg-red-500/20 text-red-400 border-red-500/30'
            }`}
          >
            {k}: {v ? 'OK' : 'STALE'}
          </span>
        ))}
      </div>
    )}
    <div className="space-y-3 text-sm max-h-[300px] overflow-y-auto custom-scrollbar">
      {logs.map((l, i) => {
        const isError = l.severity === 'error' || l.severity === 'critical';
        const isWarning = l.severity === 'warning';

        return (
          <div key={i} className="flex flex-col gap-1 border-b border-[#1f2735] pb-2 last:border-0">
            <div className="flex items-center gap-2">
              <span
                className={`text-[10px] uppercase font-bold px-1.5 py-0.5 rounded border ${
                  isError
                    ? 'bg-red-500/20 text-red-400 border-red-500/30'
                    : isWarning
                      ? 'bg-orange-500/20 text-orange-400 border-orange-500/30'
                      : 'bg-blue-500/20 text-blue-400 border-blue-500/30'
                }`}
              >
                {l.severity || 'INFO'}
              </span>
              <span className="text-xs text-slate-500 font-mono">
                {l.timestamp ? new Date(l.timestamp).toLocaleTimeString() : ''}
              </span>
            </div>
            <div className="text-slate-300 font-mono text-xs break-all">
              {l.error_message || l.message}
            </div>
          </div>
        );
      })}
      {logs.length === 0 && (
        <div className="text-slate-500 text-xs italic text-center py-4">Waiting for logs...</div>
      )}
    </div>
  </Card>
);

export const MonitoringWidget = () => (
  <Card>
    <h3 className="text-sm text-slate-300 font-medium">MONITORING</h3>
    <div className="border-t border-[#1f2735] mt-2"></div>
    <div className="mt-3 text-sm text-slate-200">Uptime</div>
    <div className="mt-2">
      <Sparkline data={[8, 10, 12, 10, 14, 16, 18]} height={48} animated />
    </div>
    <div className="border-t border-[#1f2735] mt-2"></div>
    <div className="mt-3 text-sm text-slate-200">Alerts</div>
    <div className="mt-2">
      <Sparkline data={[4, 6, 5, 6, 7, 6, 8]} height={48} animated />
    </div>
  </Card>
);

export const DeviceInfoWidget = ({ device }) => {
  const catalog = useDeviceCatalog();
  return (
    <Card>
      <h3 className="text-sm text-slate-300 font-medium mb-3">DEVICE INFO</h3>
      <div className="border-t border-[#1f2735] mb-3"></div>
      <div className="space-y-3 text-sm">
        <div className="flex justify-between items-center">
          <span className="text-slate-400">Connectivity</span>
          <span
            className={`px-2 py-0.5 rounded text-xs font-medium uppercase ${
              device?.connectivity_state === 'online'
                ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20'
                : device?.connectivity_state === 'connecting'
                  ? 'bg-amber-500/10 text-amber-400 border border-amber-500/20'
                  : device?.connectivity_state === 'offline'
                    ? 'bg-red-500/10 text-red-400 border border-red-500/20'
                    : 'bg-yellow-500/10 text-yellow-400 border border-yellow-500/20'
            }`}
          >
            {device?.connectivity_state || 'UNKNOWN'}
          </span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Status</span>
          <span
            className={`px-2 py-0.5 rounded text-xs font-medium uppercase ${
              device?.lifecycle_state === 'active'
                ? 'bg-green-500/10 text-green-500 border border-green-500/20'
                : device?.lifecycle_state === 'suspended'
                  ? 'bg-orange-500/10 text-orange-500 border border-orange-500/20'
                  : device?.lifecycle_state === 'unpaired'
                    ? 'bg-gray-500/10 text-gray-500 border border-gray-500/20'
                    : 'bg-yellow-500/10 text-yellow-500 border border-yellow-500/20'
            }`}
          >
            {device?.lifecycle_state || 'N/A'}
          </span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Health</span>
          <span
            className={`px-2 py-0.5 rounded text-xs font-medium uppercase ${
              device?.health_state === 'healthy'
                ? 'bg-green-500/10 text-green-400 border border-green-500/20'
                : device?.health_state === 'warning'
                  ? 'bg-yellow-500/10 text-yellow-400 border border-yellow-500/20'
                  : device?.health_state === 'error'
                    ? 'bg-red-500/10 text-red-400 border border-red-500/20'
                    : device?.health_state === 'maintenance'
                      ? 'bg-blue-500/10 text-blue-400 border border-blue-500/20'
                      : 'bg-gray-500/10 text-gray-400 border border-gray-500/20'
            }`}
          >
            {device?.health_state || 'UNKNOWN'}
          </span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Source</span>
          {device?.enrollment_method === 'emulated' || device?.device_source === 'emulator' ? (
            <span className="px-2 py-0.5 rounded text-xs font-medium bg-cyan-500/10 text-cyan-400 border border-cyan-500/20">
              EMU
            </span>
          ) : device?.is_simulated ? (
            <span className="px-2 py-0.5 rounded text-xs font-medium bg-purple-500/10 text-purple-400 border border-purple-500/20">
              SIM
            </span>
          ) : (
            <span className="px-2 py-0.5 rounded text-xs font-medium bg-slate-500/10 text-slate-400 border border-slate-500/20">
              REAL{device?.agent_version ? ` v${device.agent_version}` : ''}
            </span>
          )}
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Credential</span>
          <span
            className={`px-2 py-0.5 rounded text-xs font-medium uppercase ${
              device?.credential_status === 'active'
                ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20'
                : 'bg-red-500/10 text-red-400 border border-red-500/20'
            }`}
          >
            {device?.credential_status || 'N/A'}
          </span>
        </div>
        {device?.credential_expires_at && (
          <div className="flex justify-between">
            <span className="text-slate-400">Credential expires</span>
            <span className="text-slate-200 text-xs mt-0.5">
              {new Date(device.credential_expires_at).toLocaleDateString()}
            </span>
          </div>
        )}
        <div className="flex justify-between">
          <span className="text-slate-400">IP Address</span>
          <span className="text-slate-200 font-mono">
            {device?.local_ip || device?.ip_address || 'N/A'}
          </span>
        </div>
        {device?.wifi_band && (
          <div className="flex justify-between">
            <span className="text-slate-400">Wi-Fi band</span>
            <span className="text-slate-200 text-xs mt-0.5">
              {device.wifi_band}
              {device.wifi_channel ? ` (ch ${device.wifi_channel})` : ''}
            </span>
          </div>
        )}
        {typeof device?.network_interface_errors === 'number' && (
          <div className="flex justify-between">
            <span className="text-slate-400">Interface errors</span>
            <span className="text-slate-200 text-xs mt-0.5">{device.network_interface_errors}</span>
          </div>
        )}
        <div className="flex justify-between">
          <span className="text-slate-400">Hostname</span>
          <span className="text-slate-200 font-mono">{device?.hostname || 'N/A'}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">MAC Address</span>
          <span className="text-slate-200 font-mono">{device?.mac_address || 'N/A'}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Firmware</span>
          <span className="text-slate-200">{device?.firmware_version || 'N/A'}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Role</span>
          <span className="flex items-center gap-1.5 text-slate-200">
            <RoleIcon
              role={resolveRoleKey(device, catalog)}
              size="w-3.5 h-3.5"
              className="text-slate-400"
            />
            <span>{roleLabelFor(device, catalog) || 'N/A'}</span>
          </span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Operating System</span>
          <span className="flex items-center gap-1.5 text-slate-200">
            {device?.os_family && <OsIcon type={device.os_family} size="w-3.5 h-3.5" />}
            <span>
              {(device?.os_details || device?.os_family || 'N/A').replace(/\b\w/g, (c) =>
                c.toUpperCase()
              )}
            </span>
          </span>
        </div>
        {device?.hardware && (
          <div className="flex justify-between">
            <span className="text-slate-400">Hardware</span>
            <span className="text-slate-200 text-xs text-right">
              {[
                device.hardware.cpu_count && `${device.hardware.cpu_count} cores`,
                device.hardware.total_memory_gb && `${device.hardware.total_memory_gb} GB RAM`,
                device.hardware.processor,
                device.hardware.arch,
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </div>
        )}
        <div className="flex justify-between">
          <span className="text-slate-400">Site</span>
          <span className="text-teal-400">{device?.site_name || device?.site_id || 'N/A'}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Heartbeat</span>
          <span className="text-slate-200 text-xs mt-0.5">
            {device?.last_heartbeat_at
              ? new Date(device.last_heartbeat_at).toLocaleString()
              : 'N/A'}
          </span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Agent Uptime</span>
          <span className="text-slate-200 text-xs mt-0.5">
            {device?.agent_uptime_seconds != null
              ? device.agent_uptime_seconds >= 3600
                ? `${Math.floor(device.agent_uptime_seconds / 3600)}h ${Math.floor((device.agent_uptime_seconds % 3600) / 60)}m`
                : device.agent_uptime_seconds >= 60
                  ? `${Math.floor(device.agent_uptime_seconds / 60)}m ${device.agent_uptime_seconds % 60}s`
                  : `${device.agent_uptime_seconds}s`
              : 'N/A'}
          </span>
        </div>
        <div className="flex justify-between">
          <span className="text-slate-400">Agent Restarts</span>
          <span className="text-slate-200 text-xs mt-0.5">
            {device?.agent_restart_count != null ? device.agent_restart_count : 'N/A'}
          </span>
        </div>
        {device?.last_offline_reason && (
          <div className="flex justify-between">
            <span className="text-slate-400">Last Offline Reason</span>
            <span className="text-slate-200 text-xs mt-0.5">
              {device.last_offline_reason.replace(/_/g, ' ')}
            </span>
          </div>
        )}
      </div>
    </Card>
  );
};

const PERIPHERAL_CATEGORY_META = {
  printers: { label: 'Printers', color: 'text-cyan-400' },
  scanners: { label: 'Scanners', color: 'text-purple-400' },
  card_readers: { label: 'Card Readers', color: 'text-amber-400' },
};

export const PeripheralsWidget = ({ peripherals }) => {
  const populated = Object.entries(PERIPHERAL_CATEGORY_META).filter(
    ([key]) => Array.isArray(peripherals?.[key]) && peripherals[key].length > 0
  );

  return (
    <Card>
      <h3 className="text-sm text-slate-300 font-medium mb-3">PERIPHERALS</h3>
      <div className="border-t border-[#1f2735] mb-3"></div>

      {!peripherals || populated.length === 0 ? (
        <p className="text-xs text-slate-500">No peripheral devices reported.</p>
      ) : (
        <div className="space-y-3">
          {populated.map(([key, meta]) => (
            <div key={key}>
              <div className={`text-xs font-medium uppercase tracking-wide mb-1.5 ${meta.color}`}>
                {meta.label} ({peripherals[key].length})
              </div>
              <div className="space-y-1.5">
                {peripherals[key].map((p, idx) => (
                  <PeripheralRow
                    key={`${p.name || p.connection_type || idx}-${idx}`}
                    peripheral={p}
                  />
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
};

const PeripheralRow = ({ peripheral }) => {
  const p = peripheral || {};
  const status = p.status || (p.error ? 'error' : '');
  const statusCls =
    status === 'online' || status === 'ok'
      ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20'
      : status === 'error' || status === 'offline'
        ? 'bg-red-500/10 text-red-400 border border-red-500/20'
        : 'bg-yellow-500/10 text-yellow-400 border border-yellow-500/20';

  return (
    <div className="flex items-start justify-between gap-2 rounded border border-[#1f2735] p-2">
      <div className="min-w-0">
        <div className="text-xs text-slate-200 truncate">
          {p.name || p.model || p.driver_name || 'Unknown peripheral'}
        </div>
        <div className="text-[10px] text-slate-500 truncate">
          {[p.manufacturer, p.model, p.connection_type, p.port].filter(Boolean).join(' · ') ||
            p.source ||
            p.type ||
            ''}
        </div>
        {p.is_default && (
          <span className="mt-0.5 inline-block px-1 py-0.5 rounded text-[9px] font-medium bg-slate-500/10 text-slate-400 border border-slate-500/20">
            default
          </span>
        )}
      </div>
      <span
        className={`shrink-0 px-1.5 py-0.5 rounded text-[10px] font-medium uppercase ${statusCls}`}
      >
        {status || '—'}
      </span>
    </div>
  );
};

const PERMISSION_GROUPS = [
  {
    key: 'monitor',
    label: 'Monitoring Access',
    keys: ['command_execution', 'filesystem_access', 'process_monitoring', 'network_monitoring'],
    commands: 'Health Check, List Processes, List Network Connections',
  },
  {
    key: 'manage',
    label: 'Managing Access',
    keys: ['root_access'],
    commands: 'Run Command, Run Script, Scan Filesystem, Update Config/Firmware, Reboot, Shut Down',
  },
];

const CapabilitiesMatrix = ({ device }) => {
  const permissions = device?.device_permissions || {};
  const capabilities = device?.capabilities || {};

  const groupState = (group) => {
    const supported = group.keys.filter((key) => capabilities[key]);
    const capable = supported.length > 0;
    const granted = capable && supported.every((key) => permissions[key]);
    return { capable, granted };
  };

  return (
    <div className="space-y-2 text-xs">
      {PERMISSION_GROUPS.map((group) => {
        const { capable, granted } = groupState(group);
        return (
          <div key={group.key}>
            <div className="flex items-center justify-between">
              <span className="text-slate-400">{group.label}</span>
              <div className="flex items-center gap-2">
                <span
                  className={`text-[10px] font-mono ${capable ? 'text-emerald-500' : 'text-slate-600'}`}
                >
                  {capable ? 'capable' : '—'}
                </span>
                {granted ? (
                  <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                    granted
                  </span>
                ) : (
                  <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-slate-500/10 text-slate-500 border border-slate-500/20">
                    none
                  </span>
                )}
              </div>
            </div>
            <p className="text-[10px] text-slate-500 mt-0.5">{group.commands}</p>
          </div>
        );
      })}
    </div>
  );
};

export const CommandHistoryWidget = ({ device, history = [], onCancelCommand, onCancelled }) => {
  const navigate = useNavigate();
  const deviceId = device?.device_id;
  const [cancellingId, setCancellingId] = useState(null);
  const [cancelTarget, setCancelTarget] = useState(null);
  const [cancelError, setCancelError] = useState(null);

  const openCancelDialog = (e, item) => {
    e.stopPropagation();
    if (!item?.command_id) return;
    setCancelError(null);
    setCancelTarget(item);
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
      await (onCancelCommand
        ? onCancelCommand(deviceId, cancelTarget.command_id)
        : api.devices.cancelCommand(deviceId, cancelTarget.command_id));
      setCancelTarget(null);
      if (onCancelled) onCancelled();
    } catch (err) {
      setCancelError(err?.message || 'Unknown error');
    } finally {
      setCancellingId(null);
    }
  };

  return (
    <div className="space-y-4">
      <Card>
        <h3 className="text-sm text-slate-300 font-medium mb-3">CAPABILITIES & PERMISSIONS</h3>
        <div className="border-t border-[#1f2735] mb-2"></div>
        <CapabilitiesMatrix device={device} />
      </Card>

      <Card>
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm text-slate-300 font-medium">PUSH HISTORY</h3>
          {history.length > 0 && (
            <span className="text-[10px] text-slate-500 font-mono">LATEST {history.length}</span>
          )}
        </div>
        <div className="border-t border-[#1f2735] mb-2"></div>
        {history.length === 0 ? (
          <div className="text-slate-500 text-xs italic text-center py-4">
            No push commands sent yet
          </div>
        ) : (
          <div className="space-y-2 text-xs max-h-[300px] overflow-y-auto custom-scrollbar pr-2">
            {history.map((item, i) => {
              let StatusIcon = CheckCircle2;
              let statusColor = 'text-emerald-400';
              if (item.status === 'failed' || item.status === 'expired') {
                StatusIcon = XCircle;
                statusColor = 'text-red-400';
              } else if (item.status === 'cancelled') {
                StatusIcon = Ban;
                statusColor = 'text-orange-400';
              } else if (item.status === 'pending' || item.status === 'sent') {
                StatusIcon = Loader2;
                statusColor = 'text-blue-400';
              }
              // Prefer the composed title (payload.title, e.g. "Apply Configuration")
              // over the raw command_type, so commands sharing an action (e.g.
              // update_config) keep their distinct labels in Push History.
              const title =
                item.payload?.title ||
                formatCommandType(item.command_type) ||
                item.action_type ||
                'Push Command';
              const label = getStatusMeta(item.status).label;
              const cancellable = item.status === 'pending' || item.status === 'sent';

              return (
                <div
                  key={item.command_id || item.id || i}
                  onClick={() => navigate(`/device/${deviceId}/history`)}
                  title={
                    item.result?.command_executed
                      ? `Command executed: ${item.result.command_executed}`
                      : undefined
                  }
                  className="flex items-center justify-between p-2 rounded bg-[#0b2024]/50 border border-[#1f2735]/50 cursor-pointer hover:bg-[#0b2024]/80 hover:border-teal-500/30 transition-colors"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <StatusIcon className={`w-3.5 h-3.5 shrink-0 ${statusColor}`} />
                    <span className="text-slate-200 font-medium truncate">
                      {title.replace(/_/g, ' ')}
                    </span>
                    {item.issued_by && String(item.issued_by).toLowerCase().startsWith('ai:') && (
                      <span className="inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 font-medium shrink-0">
                        <Bot className="h-3 w-3" />
                        AI
                      </span>
                    )}
                    <span
                      className={`text-[9px] font-mono shrink-0 ${getStatusMeta(item.status).color}`}
                    >
                      {label.toUpperCase()}
                    </span>
                  </div>
                  <div className="flex items-center gap-2 shrink-0 ml-2">
                    {cancellable && (
                      <button
                        onClick={(e) => openCancelDialog(e, item)}
                        className="flex items-center gap-1 text-[9px] font-medium px-2 py-1 rounded bg-[#3a1717]/70 border border-red-500/30 text-red-300 hover:bg-[#4a1a1a]/80 hover:border-red-400/50 transition-colors"
                        title="Cancel this in-flight command"
                      >
                        <Ban className="h-3 w-3" />
                        Cancel
                      </button>
                    )}
                    <span className="text-slate-500">
                      {item.created_at ? new Date(item.created_at).toLocaleString() : ''}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      <CancelCommandDialog
        command={cancelTarget}
        isOpen={!!cancelTarget}
        onClose={closeCancelDialog}
        onConfirm={confirmCancel}
        isCancelling={!!cancellingId}
        error={cancelError}
      />
    </div>
  );
};

export const DeviceActionsWidget = ({ actions, onActionClick, loadingAction }) => (
  <Card>
    <h3 className="text-sm text-slate-300 font-medium mb-3">DEVICE ACTIONS</h3>
    <div className="border-t border-[#1f2735] mb-2"></div>
    <div className="grid grid-cols-1 gap-2">
      {actions.map((action) => (
        <button
          key={action.key}
          onClick={() => onActionClick(action.key)}
          disabled={!!loadingAction}
          className={`px-3 py-2 rounded bg-[#0b3b3f] text-teal-200 text-xs hover:bg-[#0e4b50] transition-colors text-left flex items-center justify-between whitespace-nowrap ${
            loadingAction && loadingAction !== action.key ? 'opacity-50 cursor-not-allowed' : ''
          }`}
        >
          <span>{action.label}</span>
          {loadingAction === action.key && <Loader2 className="h-3 w-3 animate-spin" />}
        </button>
      ))}
    </div>
  </Card>
);

export const DirectConnectWidget = ({
  isOpen,
  onClose,
  terminalOutput,
  terminalInput,
  setTerminalInput,
  handleTerminalSubmit,
  terminalEndRef,
  terminalBusy,
  deviceName,
  elevated = false,
}) => {
  if (!isOpen) return null;

  return (
    <div className="bg-[#020817] border border-[#1e293b] rounded-xl overflow-hidden shadow-2xl animate-in fade-in slide-in-from-top-4 duration-300">
      <div className="bg-[#0f172a] px-4 py-2 border-b border-[#1e293b] flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Terminal className="h-4 w-4 text-teal-400" />
          <span className="text-xs font-medium text-slate-300">Remote Shell - {deviceName}</span>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={onClose} className="text-slate-500 hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>
      <div className="bg-[#0f172a] px-4 py-1 border-b border-[#1e293b] flex items-center justify-between gap-3">
        <span
          className={`text-[10px] font-mono ${terminalBusy ? 'text-amber-400' : 'text-teal-400'}`}
        >
          {terminalBusy ? 'awaiting device response...' : 'connected (command pipeline)'}
        </span>
        <span className="text-[10px] font-mono text-slate-500 truncate">
          Enter runs - Shift+Enter adds a line
        </span>
      </div>
      <div
        className="p-4 h-64 overflow-y-auto font-mono text-xs space-y-1"
        onClick={() => document.getElementById('terminal-input')?.focus()}
      >
        {terminalOutput.map((line, i) => (
          <div
            key={i}
            className={`whitespace-pre-wrap break-words ${
              line.type === 'error'
                ? 'text-red-400'
                : line.type === 'success'
                  ? 'text-green-400'
                  : line.type === 'input'
                    ? 'text-slate-300'
                    : 'text-blue-300'
            }`}
          >
            {line.text}
          </div>
        ))}
        <div ref={terminalEndRef} />
      </div>
      <form
        onSubmit={handleTerminalSubmit}
        className="border-t border-[#1e293b] bg-[#0f172a] p-2 flex items-start gap-2"
      >
        <span className="text-teal-500 font-mono text-sm whitespace-nowrap pt-1.5">
          {elevated
            ? `root@${deviceName?.toLowerCase().replace(/\s+/g, '-') || 'device'}:~#`
            : `user@${deviceName?.toLowerCase().replace(/\s+/g, '-') || 'device'}:~$`}
        </span>
        <textarea
          id="terminal-input"
          rows={2}
          value={terminalInput}
          onChange={(e) => setTerminalInput(e.target.value)}
          // Enter runs the entry; Shift+Enter inserts a newline so a script can
          // be pasted or typed across several lines. Multi-line entries are
          // queued as run_script (see terminalCommand.js), never flattened.
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent?.isComposing) return;
            e.preventDefault();
            e.currentTarget.form?.requestSubmit();
          }}
          disabled={terminalBusy}
          spellCheck={false}
          className="flex-1 resize-none bg-transparent border-none focus:ring-0 text-slate-200 font-mono text-sm placeholder-slate-600 disabled:opacity-50"
          placeholder={
            terminalBusy
              ? 'Awaiting device response...'
              : 'Enter command... (Shift+Enter for a new line)'
          }
          autoComplete="off"
          autoFocus
        />
      </form>
    </div>
  );
};

export const PostureWidget = ({ posture, postureHistory, device }) => {
  const statusTone = (value) => {
    const v = (value || 'unknown').toLowerCase();
    if (['yes', 'healthy', 'running', 'good', 'supported', 'enabled'].includes(v)) {
      return 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20';
    }
    if (['no', 'failing', 'stopped', 'poor', 'disabled'].includes(v)) {
      return 'bg-red-500/10 text-red-400 border border-red-500/20';
    }
    if (['partial', 'fair', 'warning'].includes(v)) {
      return 'bg-amber-500/10 text-amber-400 border border-amber-500/20';
    }
    return 'bg-gray-500/10 text-gray-400 border border-gray-500/20';
  };

  // Tones for the collected-but-previously-hidden security signals. "None"
  // (no AV installed) and "no" are both compliance failures for antivirus.
  const securityTone = (value, good = ['yes'], bad = ['no', 'none']) => {
    const v = (value || 'unknown').toLowerCase();
    if (bad.includes(v)) {
      return 'bg-red-500/10 text-red-400 border border-red-500/20';
    }
    if (good.includes(v)) {
      return 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20';
    }
    return 'bg-gray-500/10 text-gray-400 border border-gray-500/20';
  };

  // Staleness thresholds for age-in-days signals, matched to the anomaly
  // detector's "Stale Virus Definitions" budget (30 days).
  const ageTone = (days) => {
    if (typeof days !== 'number') {
      return 'bg-gray-500/10 text-gray-400 border border-gray-500/20';
    }
    return days > 30
      ? 'bg-amber-500/10 text-amber-400 border border-amber-500/20'
      : 'bg-slate-500/10 text-slate-200 border border-[#1f2735] font-mono';
  };

  const items = [];
  if (posture) {
    items.push({
      label: 'Antivirus',
      value: posture.av_status || 'unknown',
      tone: securityTone(posture.av_status, ['yes'], ['no', 'none']),
    });
    if (posture.av_real_time_protection) {
      items.push({
        label: 'Real-time protection',
        value: posture.av_real_time_protection,
        tone: securityTone(posture.av_real_time_protection),
      });
    }
    if (typeof posture.active_threat_count === 'number') {
      items.push({
        label: 'Active threats',
        value: posture.active_threat_count,
        tone:
          posture.active_threat_count > 0
            ? 'bg-red-500/10 text-red-400 border border-red-500/20'
            : 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20',
      });
    }
    if (typeof posture.av_definitions_age_days === 'number') {
      items.push({
        label: 'Definitions age',
        value: `${posture.av_definitions_age_days}d`,
        tone: ageTone(posture.av_definitions_age_days),
      });
    }
    items.push({
      label: 'Firewall',
      value: posture.firewall_status || 'unknown',
      tone: securityTone(posture.firewall_status),
    });
    if (typeof posture.os_security_update_age_days === 'number') {
      items.push({
        label: 'OS update age',
        value: `${posture.os_security_update_age_days}d`,
        tone: ageTone(posture.os_security_update_age_days),
      });
    }
    const integrityScope = posture.agent_file_integrity_scope;
    const integrityCount = posture.agent_file_integrity_file_count;
    if ((integrityScope && integrityScope !== 'unknown') || typeof integrityCount === 'number') {
      const scopeLabel = integrityScope && integrityScope !== 'unknown' ? integrityScope : 'agent';
      const value =
        typeof integrityCount === 'number' ? `${scopeLabel} (${integrityCount} files)` : scopeLabel;
      items.push({ label: 'Agent integrity', value });
    }
    items.push({ label: 'Disk encryption', value: posture.disk_encryption_status || 'unknown' });
    items.push({ label: 'Secure Boot', value: posture.secure_boot_status || 'unknown' });
    items.push({ label: 'Pending reboot', value: posture.pending_reboot || 'unknown' });
    items.push({
      label: 'Pending updates',
      value:
        typeof posture.pending_update_count === 'number' ? posture.pending_update_count : 'Unknown',
      tone: 'bg-slate-500/10 text-slate-200 border border-[#1f2735] font-mono',
    });
    items.push({ label: 'Service health', value: posture.app_service_status || 'unknown' });
    items.push({
      label: 'Clock skew',
      value:
        typeof posture.clock_skew_seconds === 'number'
          ? `${posture.clock_skew_seconds}s`
          : 'Unknown',
      tone:
        typeof posture.clock_skew_seconds === 'number' && Math.abs(posture.clock_skew_seconds) > 300
          ? 'bg-amber-500/10 text-amber-400 border border-amber-500/20'
          : 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20',
    });
    if (posture.smart_disk_status) {
      items.push({ label: 'Disk health', value: posture.smart_disk_status });
    }
    if (posture.thermal_throttling) {
      items.push({
        label: 'Thermal throttling',
        value: posture.thermal_throttling === 'yes' ? 'Active' : posture.thermal_throttling,
      });
    }
    if (posture.network_quality_status) {
      items.push({ label: 'Network quality', value: posture.network_quality_status });
    }
  }
  if (device?.peripheral_health_status && device.peripheral_health_status !== 'unknown') {
    items.push({
      label: 'Peripherals',
      value: `${device.peripheral_health_status}${device.peripheral_error_count ? ` (${device.peripheral_error_count})` : ''}`,
    });
  }
  if (device?.os_eol_status && device.os_eol_status !== 'unknown') {
    items.push({
      label: 'OS support',
      value: `${device.os_eol_status}${device.os_eol_date ? ` (${device.os_eol_date})` : ''}`,
    });
  }
  if (device?.credential_expires_at) {
    const expiring = new Date(device.credential_expires_at) < new Date(Date.now() + 30 * 86400000);
    items.push({
      label: 'Credential expiry',
      value: new Date(device.credential_expires_at).toLocaleDateString(),
      tone: expiring
        ? 'bg-amber-500/10 text-amber-400 border border-amber-500/20'
        : 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20',
    });
  }

  const history = postureHistory || [];

  return (
    <Card>
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm text-slate-300 font-medium">POSTURE</h3>
        <span className="text-[10px] text-slate-500 font-mono">CURRENT {items.length}</span>
      </div>
      <div className="border-t border-[#1f2735] mb-2"></div>
      {items.length === 0 ? (
        <div className="text-slate-500 text-xs italic text-center py-4">
          No posture data reported yet
        </div>
      ) : (
        <div className="space-y-2 max-h-[320px] overflow-y-auto custom-scrollbar pr-2">
          {items.map((item, idx) => (
            <div
              key={`${item.label}-${idx}`}
              className="flex items-center justify-between p-2 rounded bg-[#0b2024]/50 border border-[#1f2735]/50"
            >
              <span className="text-slate-300 text-xs font-medium">{item.label}</span>
              <span
                className={`px-2 py-0.5 rounded text-[10px] font-medium uppercase ${
                  item.tone || statusTone(item.value)
                }`}
              >
                {item.value}
              </span>
            </div>
          ))}
        </div>
      )}

      <div className="flex items-center justify-between mt-4 mb-2 pt-2 border-t border-[#1f2735]">
        <h4 className="text-xs text-slate-400 font-medium">HISTORY</h4>
        <span className="text-[10px] text-slate-500 font-mono">{history.length} CHECKS</span>
      </div>
      {history.length === 0 ? (
        <div className="text-slate-500 text-xs italic text-center py-3">
          No posture checks recorded yet
        </div>
      ) : (
        <div className="space-y-3 max-h-[280px] overflow-y-auto custom-scrollbar pr-2">
          {history.map((entry, i) => {
            const isWarning = entry.level === 'warning';
            return (
              <div
                key={`${entry.timestamp}-${i}`}
                className="flex flex-col gap-1 border-b border-[#1f2735] pb-2 last:border-0"
              >
                <div className="flex items-center gap-2">
                  <span
                    className={`text-[10px] uppercase font-bold px-1.5 py-0.5 rounded border ${
                      isWarning
                        ? 'bg-orange-500/20 text-orange-400 border-orange-500/30'
                        : 'bg-blue-500/20 text-blue-400 border-blue-500/30'
                    }`}
                  >
                    {entry.level || 'INFO'}
                  </span>
                  <span className="text-xs text-slate-500 font-mono">
                    {entry.timestamp ? new Date(entry.timestamp).toLocaleString() : ''}
                  </span>
                </div>
                <div className="text-slate-300 font-mono text-xs break-all">
                  {entry.summary || 'Security check'}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Card>
  );
};
