import React, { useState, useEffect } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  AlertTriangle,
  AlertCircle,
  CheckCircle2,
  Maximize2,
  X,
  BellOff,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useNavigate } from 'react-router-dom';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { ALERT_ROTATE_MS, ALERT_SNOOZE_CHECK_MS } from '@/config/polling';

const SNOOZE_STORAGE_KEY = 'snoozedAlerts';

const SEVERITY_STYLES = {
  critical: {
    icon: <AlertCircle className="w-4 h-4 text-red-500" />,
    textClass: 'text-red-400',
    borderClass: 'border-red-500/30 bg-red-500/10',
  },
  default: {
    icon: <AlertTriangle className="w-4 h-4 text-orange-400" />,
    textClass: 'text-orange-300',
    borderClass: 'border-orange-500/30 bg-orange-500/10',
  },
};

function severityStylesFor(severity) {
  return severity === 'critical' ? SEVERITY_STYLES.critical : SEVERITY_STYLES.default;
}

function readSnoozedAlerts() {
  const saved = localStorage.getItem(SNOOZE_STORAGE_KEY);
  try {
    const parsed = JSON.parse(saved);
    return typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

function pruneExpiredSnoozes(snoozed, now) {
  let changed = false;
  const next = {};
  Object.entries(snoozed).forEach(([key, expiry]) => {
    if (expiry < now) changed = true;
    else next[key] = expiry;
  });
  return { changed, next };
}

function snoozeIdFor(alert) {
  if (!alert?.device_id || !alert?.timestamp) return null;
  return `${alert.device_id}-${alert.timestamp}`;
}

function isMockDevice(alert) {
  return Boolean(alert?.device_id?.startsWith('mock-'));
}

function filterVisibleAlerts(rawAlerts, snoozed) {
  const now = Date.now();
  return (rawAlerts || []).filter((alert) => {
    const alertId = snoozeIdFor(alert);
    if (!alertId) return true;
    const snoozeExpiry = snoozed[alertId];
    return !snoozeExpiry || snoozeExpiry < now;
  });
}

function AllClearState({ compact }) {
  return (
    <div
      className={`flex items-center justify-center ${compact ? 'h-8' : 'h-12'} text-green-400 gap-2 bg-green-500/5 rounded-lg border border-green-500/20`}
    >
      <CheckCircle2 className="w-4 h-4" />
      <span className={`${compact ? 'text-xs' : 'text-sm'} font-medium`}>All systems normal</span>
    </div>
  );
}

function AlertDialogContent({ alerts, activeSnoozeId, onSnooze, onToggleSnooze, onOpenDevice }) {
  return (
    <div className="space-y-2 mt-4">
      {alerts.map((alert, idx) => {
        const alertStyles = severityStylesFor(alert.severity);
        const isMock = isMockDevice(alert);
        const alertId = snoozeIdFor(alert);
        return (
          <div
            key={idx}
            className={`flex items-center gap-3 p-3 rounded-lg border ${alertStyles.borderClass} ${isMock ? '' : 'cursor-pointer hover:bg-opacity-20'} group/item`}
            onClick={() => {
              if (alert.device_id && !isMock) onOpenDevice(alert);
            }}
          >
            {alertStyles.icon}
            <div className="flex-1">
              <div className="flex justify-between">
                <span className={`font-medium ${alertStyles.textClass}`}>
                  {alert.id && (
                    <span className="mr-2 text-xs opacity-70 border border-current px-1 rounded font-mono">
                      #{alert.id}
                    </span>
                  )}
                  {alert.message || 'Alert'}
                </span>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-gray-500">
                    {alert.timestamp ? new Date(alert.timestamp).toLocaleString() : ''}
                  </span>
                  {activeSnoozeId === alertId ? (
                    <div
                      className="flex items-center gap-1 bg-black/50 rounded-md p-0.5 border border-gray-700 animate-in fade-in slide-in-from-right-2 duration-200"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {[1, 2, 5].map((mins) => (
                        <Button
                          key={mins}
                          variant="ghost"
                          size="sm"
                          className="h-6 px-2 text-[10px] text-gray-300 hover:bg-orange-500/20 hover:text-orange-400"
                          onClick={(e) => onSnooze(e, alert, mins)}
                        >
                          {mins}m
                        </Button>
                      ))}
                      <div className="w-px h-3 bg-gray-700 mx-0.5" />
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-6 w-6 hover:bg-gray-800 text-gray-400 hover:text-white"
                        onClick={(e) => onToggleSnooze(e, alert)}
                      >
                        <X className="w-3 h-3" />
                      </Button>
                    </div>
                  ) : (
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-6 w-6 opacity-0 group-hover/item:opacity-100 hover:bg-orange-500/20 hover:text-orange-400 transition-all"
                      onClick={(e) => onToggleSnooze(e, alert)}
                      title="Snooze..."
                    >
                      <BellOff className="w-3 h-3" />
                    </Button>
                  )}
                </div>
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function TickerAlertSummary({ alert, compact, styles }) {
  return (
    <div className="flex items-center gap-3 overflow-hidden">
      <div className="shrink-0 animate-pulse">{styles.icon}</div>

      <div className="flex flex-col min-w-0">
        <div className="flex items-center gap-2">
          <span
            className={`${compact ? 'text-xs' : 'text-sm'} font-semibold truncate ${styles.textClass}`}
            title={alert?.message}
          >
            {alert?.id && (
              <span className="mr-1 opacity-70 border border-current px-1 rounded font-mono">
                #{alert.id}
              </span>
            )}
            {(compact ? alert?.message : alert?.message?.split(':')[0]) || 'Alert'}
          </span>
          <span className="text-xs text-gray-500 shrink-0">
            {alert?.timestamp
              ? new Date(alert.timestamp).toLocaleTimeString([], {
                  hour: '2-digit',
                  minute: '2-digit',
                })
              : ''}
          </span>
        </div>
        <span className={`${compact ? 'hidden' : ''} text-xs text-gray-400 truncate`}>
          {alert?.message?.split(':').slice(1).join(':') || ''}
        </span>
      </div>
    </div>
  );
}

function TickerAlertCard({
  alert,
  currentIndex,
  alertCount,
  compact,
  isDialogOpen,
  activeSnoozeId,
  onPrev,
  onNext,
  onOpenDialogChange,
  onPause,
  onResume,
  onOpenDevice,
  onSnooze,
  onToggleSnooze,
  alerts,
}) {
  const styles = severityStylesFor(alert?.severity);
  const clickable = Boolean(alert?.device_id && !isMockDevice(alert));
  return (
    <div
      className={`flex items-center justify-between ${compact ? 'h-8 px-2' : 'p-3'} rounded-lg border transition-all duration-300 ${styles.borderClass} ${clickable ? 'cursor-pointer hover:bg-opacity-20' : ''}`}
      onClick={() => {
        if (clickable) onOpenDevice(alert);
      }}
    >
      <TickerAlertSummary alert={alert} compact={compact} styles={styles} />

      {/* Controls (visible on hover) */}
      <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity absolute right-2 bg-[#080A0A] border border-gray-800 rounded-md shadow-lg">
        <Button variant="ghost" size="icon" className="h-6 w-6 hover:bg-gray-800" onClick={onPrev}>
          <ChevronLeft className="w-3 h-3 text-gray-400" />
        </Button>
        <span className="text-[10px] text-gray-500 font-mono w-8 text-center">
          {currentIndex + 1}/{alertCount}
        </span>
        <Button variant="ghost" size="icon" className="h-6 w-6 hover:bg-gray-800" onClick={onNext}>
          <ChevronRight className="w-3 h-3 text-gray-400" />
        </Button>

        {/* Expand Button */}
        <Dialog open={isDialogOpen} onOpenChange={onOpenDialogChange}>
          <DialogTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="h-6 w-6 hover:bg-gray-800 border-l border-gray-800 ml-1"
              onClick={(e) => {
                e.stopPropagation();
                onPause();
              }}
            >
              <Maximize2 className="w-3 h-3 text-gray-400" />
            </Button>
          </DialogTrigger>
          <DialogContent
            className="bg-[#080A0A] border-gray-800 text-gray-200 max-w-2xl max-h-[80vh] overflow-y-auto"
            onClick={(e) => e.stopPropagation()}
            onPointerDownOutside={onResume}
            onCloseAutoFocus={onResume}
          >
            <DialogHeader>
              <DialogTitle>Active Alerts ({alertCount})</DialogTitle>
            </DialogHeader>
            <AlertDialogContent
              alerts={alerts}
              activeSnoozeId={activeSnoozeId}
              onSnooze={onSnooze}
              onToggleSnooze={onToggleSnooze}
              onOpenDevice={onOpenDevice}
            />
          </DialogContent>
        </Dialog>
      </div>
    </div>
  );
}

const ActiveAlertsTicker = ({ alerts: rawAlerts = [], compact = false }) => {
  const [snoozedAlerts, setSnoozedAlerts] = useState(readSnoozedAlerts);

  // Periodically check for expired snoozes to force re-render/cleanup
  useEffect(() => {
    const interval = setInterval(() => {
      const { changed, next } = pruneExpiredSnoozes(snoozedAlerts, Date.now());
      if (changed) {
        setSnoozedAlerts(next);
        localStorage.setItem(SNOOZE_STORAGE_KEY, JSON.stringify(next));
      }
    }, ALERT_SNOOZE_CHECK_MS);

    return () => clearInterval(interval);
  }, [snoozedAlerts]);

  const alerts = filterVisibleAlerts(rawAlerts, snoozedAlerts);

  const [currentIndex, setCurrentIndex] = useState(0);
  const [isPaused, setIsPaused] = useState(false);
  const [isDialogOpen, setIsDialogOpen] = useState(false);
  const [activeSnoozeId, setActiveSnoozeId] = useState(null);
  const navigate = useNavigate();

  useEffect(() => {
    if (alerts.length === 0) {
      setIsDialogOpen(false);
      setActiveSnoozeId(null);
    }
  }, [alerts.length]);

  useEffect(() => {
    if (alerts.length <= 1 || isPaused || isDialogOpen) return;
    const interval = setInterval(() => {
      setCurrentIndex((prev) => (prev + 1) % alerts.length);
    }, ALERT_ROTATE_MS);
    return () => clearInterval(interval);
  }, [alerts.length, isPaused, isDialogOpen]);

  useEffect(() => {
    if (!isDialogOpen) setActiveSnoozeId(null);
  }, [isDialogOpen]);

  const handleNext = (e) => {
    e.stopPropagation();
    setCurrentIndex((prev) => (prev + 1) % alerts.length);
  };

  const handlePrev = (e) => {
    e.stopPropagation();
    setCurrentIndex((prev) => (prev - 1 + alerts.length) % alerts.length);
  };

  const handleSnooze = (e, alert, durationMinutes = 1) => {
    e.stopPropagation();
    const alertId = snoozeIdFor(alert);
    if (!alertId) return;
    const expiry = Date.now() + durationMinutes * 60 * 1000;
    const nextSnoozed = { ...snoozedAlerts, [alertId]: expiry };
    setSnoozedAlerts(nextSnoozed);
    localStorage.setItem(SNOOZE_STORAGE_KEY, JSON.stringify(nextSnoozed));
    setActiveSnoozeId(null);
    if (currentIndex >= alerts.length - 1) {
      setCurrentIndex(Math.max(0, alerts.length - 2));
    }
  };

  const toggleSnoozeMenu = (e, alert) => {
    e.stopPropagation();
    const alertId = snoozeIdFor(alert);
    setActiveSnoozeId(activeSnoozeId === alertId ? null : alertId);
  };

  const openDevice = (alert) => {
    navigate(`/device/${alert.device_id}`);
  };

  if (alerts.length === 0) return <AllClearState compact={compact} />;

  const safeIndex = currentIndex >= alerts.length ? 0 : currentIndex;
  const currentAlert = alerts[safeIndex];

  return (
    <div
      className="relative group"
      onMouseEnter={() => setIsPaused(true)}
      onMouseLeave={() => setIsPaused(false)}
    >
      <TickerAlertCard
        alert={currentAlert}
        currentIndex={currentIndex}
        alertCount={alerts.length}
        compact={compact}
        isDialogOpen={isDialogOpen}
        activeSnoozeId={activeSnoozeId}
        onPrev={handlePrev}
        onNext={handleNext}
        onOpenDialogChange={setIsDialogOpen}
        onPause={() => setIsPaused(true)}
        onResume={() => setIsPaused(false)}
        onOpenDevice={openDevice}
        onSnooze={handleSnooze}
        onToggleSnooze={toggleSnoozeMenu}
        alerts={alerts}
      />

      {/* Progress Bar */}
      {alerts.length > 1 && !isPaused && (
        <div className="absolute bottom-0 left-0 h-0.5 bg-gray-800 w-full rounded-b-lg overflow-hidden">
          <div
            key={currentIndex} // Reset animation on index change
            className="h-full bg-teal-500/50 animate-progress origin-left"
            style={{ animationDuration: '4000ms' }}
          />
        </div>
      )}
    </div>
  );
};

export default ActiveAlertsTicker;
