import React from 'react';
import {
  ArrowLeft,
  Radio,
  FileText,
  Shield,
  ShieldCheck,
  TerminalSquare,
  History,
  AlertTriangle,
  Copy,
  Check,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  AlertsWidget,
  AuditWidget,
  JobHistoryWidget,
  CommandHistoryWidget,
  LogsWidget,
  PostureWidget,
  StatBlock,
} from './DeviceWidgets';

function ActionButton({ children, onClick, className, disabled = false, title }) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      title={title}
      className={`px-4 py-2 rounded-md text-sm font-medium border backdrop-blur-sm border-[#0b3b3f] text-teal-200 hover:brightness-105 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:brightness-100 ${className || ''}`}
    >
      {children}
    </button>
  );
}

export function DeviceMetricsGrid({ statCards }) {
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-4 shrink-0">
      {statCards.map((metric) => (
        <StatBlock
          key={metric.key}
          title={metric.label}
          value={metric.value}
          subtitle={metric.subtitle}
          data={metric.data}
        />
      ))}
    </div>
  );
}

export function DeviceHeader({
  device,
  location,
  copiedDeviceId,
  onBack,
  onCopyDeviceId,
  onToggleMonitor,
  directConnectAllowed,
  onDirectConnect,
  onExit,
}) {
  return (
    <div className="shrink-0 space-y-2 mb-4">
      <Button
        variant="ghost"
        onClick={onBack}
        className="pl-0 hover:pl-1 transition-all text-gray-400 hover:text-white hover:bg-transparent"
      >
        <ArrowLeft className="h-4 w-4 mr-2" />
        {location.state?.from === 'site' || device?.site_id ? 'Back to Site' : 'Back'}
      </Button>

      <header className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div className="flex items-center gap-4">
          <div className="w-16 h-16 rounded-xl bg-gradient-to-tr from-teal-400 to-cyan-400 flex items-center justify-center shadow-[0_6px_24px_rgba(2,136,153,0.18)] ring-1 ring-white/5">
            <svg
              xmlns="http://www.w3.org/2000/svg"
              className="w-9 h-9 text-[#022426]"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
            >
              <path
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M9 12h6M9 16h6M8 8h8M5 21h14a1 1 0 001-1V8a1 1 0 00-1-1H5a1 1 0 00-1 1v12a1 1 0 001 1z"
              />
            </svg>
          </div>

          <div className="leading-tight">
            <h1 className="text-2xl sm:text-3xl font-semibold tracking-tight">
              {device?.name || device?.device_id || 'Unknown Device'}
            </h1>

            <div className="text-xs text-slate-500 mt-1 font-mono tracking-wider flex items-center gap-1.5">
              Device ID: {device?.device_id || 'NO ID'}
              {device?.device_id && (
                <button
                  onClick={onCopyDeviceId}
                  className="p-0.5 rounded text-gray-400 hover:text-teal-400 transition-colors shrink-0"
                  title="Copy Device ID"
                >
                  {copiedDeviceId === device?.device_id ? (
                    <Check size={12} className="text-teal-400" />
                  ) : (
                    <Copy size={12} />
                  )}
                </button>
              )}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <ActionButton
            onClick={onToggleMonitor}
            className={device?.monitoring_active ? 'text-yellow-400 border-yellow-400' : ''}
          >
            {device?.monitoring_active ? 'Remove from Dashboard' : 'Add to Dashboard'}
          </ActionButton>

          <ActionButton
            onClick={onDirectConnect}
            disabled={!directConnectAllowed}
            title={
              directConnectAllowed
                ? 'Open the remote shell'
                : 'Manage access required for Direct Connect'
            }
            className="flex items-center gap-2"
          >
            <Radio className="w-4 h-4" />
            Direct Connect
          </ActionButton>

          <ActionButton onClick={onExit}>Exit</ActionButton>
        </div>
      </header>
    </div>
  );
}

const ACTIVITY_TABS = [
  { key: 'logs', label: 'Live Logs', icon: FileText },
  { key: 'audit', label: 'Audit Trail', icon: Shield },
  { key: 'jobs', label: 'Job History', icon: History },
  { key: 'alerts', label: 'Alerts', icon: AlertTriangle },
  { key: 'posture', label: 'Posture', icon: ShieldCheck },
  { key: 'commands', label: 'Commands', icon: TerminalSquare },
];

function ActivityTabButton({ tab, active, alertCount, onSelect }) {
  const Icon = tab.icon;
  return (
    <button
      onClick={() => onSelect(tab.key)}
      className={`flex items-center gap-2 px-6 py-3 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ${
        active
          ? 'border-teal-500 text-teal-400 bg-teal-500/5'
          : 'border-transparent text-slate-400 hover:text-slate-200'
      }`}
    >
      <Icon className="w-4 h-4" /> {tab.label}
      {tab.key === 'alerts' && alertCount > 0 && (
        <span className="ml-1 px-1.5 py-0.5 text-xs bg-red-500/20 text-red-400 rounded-full">
          {alertCount}
        </span>
      )}
    </button>
  );
}

function ActivityTabContent({
  activeTab,
  device,
  errorLogs,
  auditLogs,
  jobHistory,
  alerts,
  postureEvents,
  pushHistory,
  onRefreshCommands,
}) {
  if (activeTab === 'logs') {
    return <LogsWidget logs={errorLogs} taskHealth={device?.task_health} />;
  }
  if (activeTab === 'audit') return <AuditWidget audit={auditLogs} />;
  if (activeTab === 'jobs') return <JobHistoryWidget jobs={jobHistory} />;
  if (activeTab === 'alerts') return <AlertsWidget alerts={alerts} />;
  if (activeTab === 'posture') return <PostureWidget postureHistory={postureEvents} />;
  if (activeTab === 'commands') {
    return (
      <CommandHistoryWidget device={device} history={pushHistory} onCancelled={onRefreshCommands} />
    );
  }
  return null;
}

export function DeviceActivityPanel({
  activeTab,
  onTabChange,
  device,
  alerts,
  errorLogs,
  auditLogs,
  jobHistory,
  postureEvents,
  pushHistory,
  onRefreshCommands,
}) {
  return (
    <div className="bg-[#06181c] border border-[#0e3b3f] rounded-xl overflow-hidden shadow-sm flex flex-col flex-1 min-h-0">
      <div className="flex border-b border-[#0e3b3f] bg-[#041014] overflow-x-auto shrink-0">
        {ACTIVITY_TABS.map((tab) => (
          <ActivityTabButton
            key={tab.key}
            tab={tab}
            active={activeTab === tab.key}
            alertCount={alerts.length}
            onSelect={onTabChange}
          />
        ))}
      </div>

      <div className="p-4 flex-1 overflow-auto">
        <ActivityTabContent
          activeTab={activeTab}
          device={device}
          errorLogs={errorLogs}
          auditLogs={auditLogs}
          jobHistory={jobHistory}
          alerts={alerts}
          postureEvents={postureEvents}
          pushHistory={pushHistory}
          onRefreshCommands={onRefreshCommands}
        />
      </div>
    </div>
  );
}

export function PushNotificationModal({ message, onMessageChange, onCancel, onSend }) {
  return (
    <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-50">
      <div className="bg-[#062125] border border-[#0e3b3f] rounded-xl p-6 w-96 shadow-xl">
        <h2 className="text-xl font-semibold text-teal-300 mb-4">Send Push Notification</h2>
        <textarea
          className="w-full bg-[#0a2b2f] border border-[#0e3b3f] rounded-lg p-3 text-slate-200 focus:outline-none focus:border-teal-500 mb-4 h-32 resize-none"
          placeholder="Enter your message here..."
          value={message}
          onChange={(e) => onMessageChange(e.target.value)}
        />
        <div className="flex justify-end gap-3">
          <button
            onClick={onCancel}
            className="px-4 py-2 rounded-md text-sm font-medium text-slate-400 hover:text-white"
          >
            Cancel
          </button>
          <button
            onClick={onSend}
            className="px-4 py-2 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-500"
          >
            Send
          </button>
        </div>
      </div>
    </div>
  );
}

export function ConfirmDeviceModal({
  tone,
  title,
  description,
  reason,
  onReasonChange,
  onCancel,
  onConfirm,
  confirmLabel,
  busyLabel,
  busy = false,
}) {
  const isDanger = tone === 'danger';
  const isWarn = tone === 'warn';
  const titleClass = isDanger ? 'text-red-400' : isWarn ? 'text-amber-400' : 'text-teal-300';
  const borderClass = isDanger
    ? 'focus:border-red-500'
    : isWarn
      ? 'focus:border-amber-500'
      : 'focus:border-teal-500';
  const confirmClass = isDanger
    ? 'bg-red-600 hover:bg-red-500 disabled:opacity-50 disabled:cursor-not-allowed'
    : isWarn
      ? 'bg-amber-600 hover:bg-amber-500'
      : 'bg-teal-600 hover:bg-teal-500';
  return (
    <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-50">
      <div className="bg-[#062125] border border-[#0e3b3f] rounded-xl p-6 w-96 shadow-xl">
        <h2 className={`text-xl font-semibold mb-2 ${titleClass}`}>{title}</h2>
        <p className="text-sm text-slate-400 mb-4">{description}</p>
        <input
          type="text"
          className={`w-full bg-[#0a2b2f] border border-[#0e3b3f] rounded-lg p-3 text-slate-200 focus:outline-none ${borderClass} mb-4 text-sm`}
          placeholder="Reason (optional)"
          value={reason}
          onChange={(e) => onReasonChange(e.target.value)}
        />
        <div className="flex justify-end gap-3">
          <button
            onClick={onCancel}
            className="px-4 py-2 rounded-md text-sm font-medium text-slate-400 hover:text-white"
          >
            Cancel
          </button>
          <button
            onClick={onConfirm}
            disabled={busy}
            className={`px-4 py-2 rounded-md text-sm font-medium text-white ${confirmClass}`}
          >
            {busy ? busyLabel : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
