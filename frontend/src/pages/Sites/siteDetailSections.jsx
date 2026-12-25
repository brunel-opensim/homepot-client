import React from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  MapPin,
  Server,
  Activity,
  Trash2,
  Copy,
  Edit,
  LayoutDashboard,
  AlertTriangle,
  Check,
  CheckCircle,
  KeyRound,
  RotateCcw,
  Archive,
  Eye,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import DataTable from '@/components/ui/DataTable';
import OsIcon from '@/components/common/OsIcon';
import useCopySiteId from '@/hooks/useCopySiteId';

// Health buckets mirror the backend HealthState enum (healthy/warning/error/
// maintenance/unknown). Clickable dots filter the Associated Devices table.
const HEALTH_BUCKETS = [
  { key: 'healthy', label: 'Healthy', dotClass: 'text-green-400', ringClass: 'ring-green-500/40' },
  {
    key: 'warning',
    label: 'Warning',
    dotClass: 'text-yellow-400',
    ringClass: 'ring-yellow-500/40',
  },
  { key: 'error', label: 'Error', dotClass: 'text-red-400', ringClass: 'ring-red-500/40' },
  { key: 'maintenance', label: 'Maint.', dotClass: 'text-blue-400', ringClass: 'ring-blue-500/40' },
  { key: 'unknown', label: 'Unknown', dotClass: 'text-gray-400', ringClass: 'ring-gray-500/40' },
];

const CONNECTIVITY_BADGE = {
  online: 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20',
  connecting: 'bg-amber-500/10 text-amber-400 border border-amber-500/20',
  offline: 'bg-red-500/10 text-red-400 border border-red-500/20',
  unknown: 'bg-yellow-500/10 text-yellow-400 border border-yellow-500/20',
};
const LIFECYCLE_BADGE = {
  active: 'bg-green-500/10 text-green-500',
  suspended: 'bg-orange-500/10 text-orange-500',
  unpaired: 'bg-gray-500/10 text-gray-500',
  unknown: 'bg-yellow-500/10 text-yellow-500',
};
const HEALTH_BADGE = {
  healthy: 'bg-green-500/10 text-green-400',
  warning: 'bg-yellow-500/10 text-yellow-400',
  error: 'bg-red-500/10 text-red-400',
  maintenance: 'bg-blue-500/10 text-blue-400',
  unknown: 'bg-gray-500/10 text-gray-400',
};

function badgeClass(styles, key) {
  return styles[key] || styles.unknown;
}

function DeviceTypeCell({ device }) {
  return (
    <td className="p-4 align-middle text-gray-300">
      <div className="uppercase">{device.device_type?.replace(/_/g, ' ') || 'Unknown'}</div>
      {device.os_details && device.os_family && (
        <div className="flex items-center gap-1.5 text-xs text-gray-400 normal-case mt-0.5">
          <OsIcon type={device.os_family} size="w-3.5 h-3.5" />
          <span>{device.os_details.replace(/\b\w/g, (c) => c.toUpperCase())}</span>
        </div>
      )}
    </td>
  );
}

function DeviceSourceCell({ device }) {
  const isEmulator = device.enrollment_method === 'emulated' || device.device_source === 'emulator';
  if (isEmulator) {
    return (
      <td className="p-4 align-middle">
        <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium bg-cyan-500/10 text-cyan-400 border border-cyan-500/20">
          EMU
        </span>
      </td>
    );
  }
  if (device.is_simulated) {
    return (
      <td className="p-4 align-middle">
        <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium bg-purple-500/10 text-purple-400 border border-purple-500/20">
          SIM
        </span>
      </td>
    );
  }
  return (
    <td className="p-4 align-middle">
      <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium bg-slate-500/10 text-slate-400 border border-slate-500/20">
        REAL{device.agent_version ? ` v${device.agent_version}` : ''}
      </span>
    </td>
  );
}

function DeviceActionsCell({ device, inactive, siteId, onDeleteDevice }) {
  const navigate = useNavigate();
  const deviceId = device.device_id || device.id;
  if (!inactive) {
    return (
      <td className="p-4 align-middle text-right">
        <div className="flex justify-end gap-2">
          <Button
            variant="ghost"
            size="icon"
            onClick={(e) => {
              e.stopPropagation();
              navigate(`/device/${deviceId}/settings`, {
                state: { mode: 'edit', from: 'site' },
              });
            }}
            className="h-8 w-8 text-gray-400 hover:text-blue-400 hover:bg-blue-400/10"
          >
            <Edit className="h-4 w-4" />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            onClick={(e) => {
              e.stopPropagation();
              onDeleteDevice(device);
            }}
            title="Purge device permanently"
            className="h-8 w-8 text-gray-400 hover:text-red-500 hover:bg-red-500/10"
          >
            <Trash2 className="h-4 w-4" />
          </Button>
        </div>
      </td>
    );
  }
  return (
    <td className="p-4 align-middle text-right">
      <div className="flex justify-end gap-2">
        <Button
          variant="ghost"
          size="sm"
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/device/${deviceId}`, { state: { from: 'site', siteId } });
          }}
          title="View device details"
          className="h-8 text-gray-400 hover:text-teal-400 hover:bg-teal-400/10"
        >
          <Eye className="h-4 w-4 mr-1" />
          View
        </Button>
        <Button
          variant="ghost"
          size="icon"
          onClick={(e) => {
            e.stopPropagation();
            onDeleteDevice(device);
          }}
          title="Purge device permanently"
          className="h-8 w-8 text-gray-400 hover:text-red-500 hover:bg-red-500/10"
        >
          <Trash2 className="h-4 w-4" />
        </Button>
      </div>
    </td>
  );
}

function DeviceAlertsCell({ count }) {
  if (count > 0) {
    return (
      <td className="p-4 align-middle">
        <div className="flex items-center text-orange-400 font-medium bg-orange-500/10 px-2 py-1 rounded w-fit">
          <AlertTriangle className="h-3.5 w-3.5 mr-1.5" />
          {count}
        </div>
      </td>
    );
  }
  return (
    <td className="p-4 align-middle">
      <div className="flex items-center text-emerald-500 font-medium bg-emerald-500/10 px-2 py-1 rounded w-fit">
        <CheckCircle className="h-3.5 w-3.5 mr-1.5" />0
      </div>
    </td>
  );
}

function DeviceLastSeenCell({ device }) {
  return (
    <td className="p-4 align-middle">
      <div className="flex flex-col">
        <span className="text-gray-300">
          {device.last_seen ? new Date(device.last_seen).toLocaleString() : 'Never'}
        </span>
        {device.last_heartbeat_at && (
          <span className="text-[10px] text-gray-500 font-mono">
            HB: {new Date(device.last_heartbeat_at).toLocaleString()}
          </span>
        )}
      </div>
    </td>
  );
}

function SiteDeviceRow({ device, siteId, onDeleteDevice }) {
  const navigate = useNavigate();
  const inactive = device.is_active === false;
  const connectivity = device.connectivity_state || 'unknown';
  const lifecycle = device.lifecycle_state || 'unknown';
  const health = device.health_state || 'unknown';
  const deviceId = device.device_id || device.id;
  return (
    <tr
      className={`border-b border-border transition-colors hover:bg-muted/50 ${
        inactive ? 'bg-gray-500/5 opacity-60 hover:opacity-80' : ''
      }`}
    >
      <td
        className={`p-4 align-middle font-medium text-white ${
          inactive ? 'cursor-default' : 'cursor-pointer hover:underline'
        }`}
        onClick={
          inactive
            ? undefined
            : () => navigate(`/device/${deviceId}`, { state: { from: 'site', siteId } })
        }
      >
        {device.name}
      </td>
      <DeviceTypeCell device={device} />
      <td className="p-4 align-middle">
        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium uppercase ${badgeClass(CONNECTIVITY_BADGE, connectivity)}`}
        >
          {device.connectivity_state || 'unknown'}
        </span>
      </td>
      <td className="p-4 align-middle">
        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium uppercase ${badgeClass(LIFECYCLE_BADGE, lifecycle)}`}
        >
          {device.lifecycle_state === 'unpaired' ? 'INACTIVE' : device.lifecycle_state || 'UNKNOWN'}
        </span>
      </td>
      <td className="p-4 align-middle">
        <span
          className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium uppercase ${badgeClass(HEALTH_BADGE, health)}`}
        >
          {device.health_state || 'UNKNOWN'}
        </span>
      </td>
      <DeviceSourceCell device={device} />
      <td className="p-4 align-middle">
        <span
          className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${
            device.enrollment_method === 'self-enrolled'
              ? 'bg-purple-500/10 text-purple-400'
              : 'bg-blue-500/10 text-blue-400'
          }`}
        >
          {device.enrollment_method === 'self-enrolled' ? 'Self-Enrolled' : 'Pre-Provisioned'}
        </span>
      </td>
      <DeviceAlertsCell count={device.active_alerts} />
      <DeviceLastSeenCell device={device} />
      <DeviceActionsCell
        device={device}
        inactive={inactive}
        siteId={siteId}
        onDeleteDevice={onDeleteDevice}
      />
    </tr>
  );
}

export function SiteDetailHeader({
  site,
  isArchived,
  isRestoringSite,
  onRestore,
  onToggleMonitor,
  onOpenBootstrapKey,
}) {
  const navigate = useNavigate();
  const { copiedSiteId, copySiteId } = useCopySiteId();
  const siteRouteId = site.site_id || site.id;
  return (
    <div className="shrink-0 mb-4 space-y-4">
      <Button
        variant="ghost"
        onClick={() => navigate('/sites', { replace: true })}
        className="pl-0 hover:pl-1 transition-all text-gray-400 hover:text-white hover:bg-transparent"
      >
        <ArrowLeft className="h-4 w-4 mr-2" />
        Back to Sites
      </Button>

      <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight mb-1 text-white">{site.name}</h1>
          <div className="flex items-center gap-1.5 text-teal-400/80 font-mono text-sm mb-2">
            Site ID: {siteRouteId}
            <button
              onClick={() => copySiteId(site)}
              className="p-0.5 rounded text-gray-400 hover:text-teal-400 transition-colors shrink-0"
              title="Copy Site ID"
            >
              {copiedSiteId === siteRouteId ? (
                <Check size={12} className="text-teal-400" />
              ) : (
                <Copy size={12} />
              )}
            </button>
          </div>
          <div className="flex items-center text-gray-400">
            <MapPin className="h-4 w-4 mr-1.5" />
            {site.location || 'No location specified'}
          </div>
          {isArchived && (
            <div className="flex items-center gap-1.5 mt-2 text-xs text-gray-400">
              <Archive className="h-3.5 w-3.5" />
              <span>
                This site is <span className="text-gray-200">archived</span>. Its devices are
                suspended and hidden from the Dashboard.
              </span>
            </div>
          )}
        </div>
        <div className="flex gap-2">
          {isArchived ? (
            <Button
              onClick={onRestore}
              disabled={isRestoringSite}
              className="bg-transparent border text-teal-400 border-teal-400 hover:bg-teal-400/10 disabled:opacity-50"
            >
              <RotateCcw className="h-4 w-4 mr-2" />
              {isRestoringSite ? 'Restoring...' : 'Restore Site'}
            </Button>
          ) : (
            <>
              <Button
                onClick={onToggleMonitor}
                className={`bg-transparent border ${
                  site.is_monitored
                    ? 'text-yellow-400 border-yellow-400 hover:bg-yellow-400/10'
                    : 'text-gray-400 border-gray-400 hover:bg-gray-400/10'
                }`}
              >
                <Activity className="h-4 w-4 mr-2" />
                {site.is_monitored ? 'Monitored' : 'Add to Dashboard'}
              </Button>
              <Button
                onClick={() => navigate(`/sites/${siteRouteId}/enrolment-intents`)}
                className="bg-transparent border text-blue-400 border-blue-400 hover:bg-blue-400/10"
              >
                Enrolment Intents
              </Button>
              <Button
                onClick={onOpenBootstrapKey}
                className="bg-transparent border text-teal-400 border-teal-400 hover:bg-teal-400/10"
              >
                <KeyRound className="h-4 w-4 mr-2" />
                Bootstrap Key
              </Button>
            </>
          )}
          <Button
            onClick={() => navigate('/dashboard')}
            className="bg-transparent border text-gray-400 border-gray-400 hover:bg-gray-400/10"
          >
            <LayoutDashboard className="h-4 w-4 mr-2" />
            Exit
          </Button>
        </div>
      </div>
    </div>
  );
}

export function SiteStatsCards({
  site,
  stats,
  devicesCount,
  healthFilter,
  onToggleHealthFilter,
  onClearHealthFilter,
}) {
  return (
    <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
      <Card className="p-4 bg-card border-border">
        <div className="flex items-center gap-4">
          <div className="p-3 bg-teal-500/10 rounded-full">
            <Server className="h-6 w-6 text-teal-500" />
          </div>
          <div>
            <p className="text-sm text-gray-400 font-medium">Total Devices</p>
            <h3 className="text-2xl font-bold text-white">
              {stats ? stats.total_devices : site.devices_count || devicesCount || 0}
            </h3>
            {stats && (
              <div className="flex gap-2 text-xs text-slate-400 mt-1">
                <span title="Online">● {stats.connectivity_counts?.online || 0} online</span>
                <span title="Offline">○ {stats.connectivity_counts?.offline || 0} offline</span>
              </div>
            )}
          </div>
        </div>
      </Card>

      <Card className="p-4 bg-card border-border">
        <div className="flex items-center gap-4">
          <div className="p-3 bg-green-500/10 rounded-full">
            <Activity className="h-6 w-6 text-green-500" />
          </div>
          <div>
            <p className="text-sm text-gray-400 font-medium">Devices by Health</p>
            <h3 className="text-2xl font-bold text-white">
              {stats?.health_counts
                ? Object.values(stats.health_counts).reduce((a, b) => a + b, 0)
                : 0}
            </h3>
            {stats?.health_counts && (
              <div className="flex flex-wrap gap-2 text-xs mt-1.5">
                {HEALTH_BUCKETS.map((bucket) => (
                  <button
                    key={bucket.key}
                    type="button"
                    title={`Filter to ${bucket.label} devices`}
                    onClick={() => onToggleHealthFilter(bucket.key)}
                    className={`flex items-center gap-1.5 rounded-full px-2 py-0.5 text-slate-300 transition-all ring-1 ring-transparent focus:outline-none ${
                      healthFilter === bucket.key
                        ? `${bucket.ringClass} bg-white/5`
                        : 'hover:bg-white/5'
                    }`}
                  >
                    <span className={`${bucket.dotClass} font-bold`}>●</span>
                    <span>{stats.health_counts[bucket.key] || 0}</span>
                  </button>
                ))}
                {healthFilter && (
                  <button
                    type="button"
                    title="Clear health filter"
                    onClick={onClearHealthFilter}
                    className="text-gray-500 hover:text-white transition-colors"
                  >
                    Clear
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      </Card>

      <Card className="p-4 bg-card border-border md:col-span-1 col-span-1">
        <h2 className="text-sm font-semibold mb-1 text-gray-400">Description</h2>
        <p className="text-gray-300 text-sm line-clamp-2">
          {site.description || 'No description provided for this site.'}
        </p>
      </Card>
    </div>
  );
}

export function SiteDevicesSection({
  devices,
  filteredDevices,
  healthFilter,
  isArchived,
  siteId,
  onDeleteDevice,
}) {
  return (
    <div className="flex-1 min-h-0 flex flex-col">
      <div className="shrink-0 flex items-center justify-between mb-4">
        <h2 className="text-xl font-semibold text-white">Associated Devices</h2>
        {devices.some((d) => d.is_active === false) && (
          <span className="text-sm text-gray-400">
            Grayed-out devices are inactive. View to see their details, or archive/purge to clean
            up.
          </span>
        )}
        {!isArchived && healthFilter && (
          <span className="text-sm text-gray-400">
            Showing <span className="text-teal-400">{filteredDevices.length}</span> {healthFilter}{' '}
            device{filteredDevices.length === 1 ? '' : 's'}
          </span>
        )}
      </div>
      {devices.length > 0 ? (
        <DataTable
          columns={[
            { key: 'name', label: 'Name' },
            { key: 'type', label: 'Type' },
            { key: 'conn', label: 'Connectivity' },
            { key: 'status', label: 'Status' },
            { key: 'health', label: 'Health' },
            { key: 'mode', label: 'Source' },
            { key: 'enrollment', label: 'Enrollment' },
            { key: 'alerts', label: 'Alerts' },
            { key: 'last_seen', label: 'Last Seen' },
            { key: 'actions', label: 'Actions', align: 'right' },
          ]}
        >
          {filteredDevices.map((device) => (
            <SiteDeviceRow
              key={device.id}
              device={device}
              siteId={siteId}
              onDeleteDevice={onDeleteDevice}
            />
          ))}
        </DataTable>
      ) : (
        <Card className="p-8 text-center text-gray-400 border-dashed border-border bg-card">
          <Server className="h-8 w-8 mx-auto mb-3 opacity-50" />
          <p>
            {healthFilter
              ? `No ${healthFilter} devices found for this site.`
              : 'No devices found for this site.'}
          </p>
        </Card>
      )}
    </div>
  );
}
