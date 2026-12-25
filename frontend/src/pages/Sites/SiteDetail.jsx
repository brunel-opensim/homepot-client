import React, { useState, useEffect, useCallback } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import api from '@/services/api';
import { SITE_POLL_MS } from '@/config/polling';
import { Button } from '@/components/ui/button';
import DeviceDeleteDialog from '@/components/Devices/DeviceDeleteDialog';
import BootstrapKeyDialog from '@/components/Sites/BootstrapKeyDialog';
import { SiteDetailHeader, SiteDevicesSection, SiteStatsCards } from './siteDetailSections';

export default function SiteDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [site, setSite] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [devices, setDevices] = useState([]);
  const [stats, setStats] = useState(null);
  const [healthFilter, setHealthFilter] = useState('');

  // Device deletion state
  const [deviceToDelete, setDeviceToDelete] = useState(null);
  const [isDeletingDevice, setIsDeletingDevice] = useState(false);
  const [isRestoringSite, setIsRestoringSite] = useState(false);

  // Bootstrap key dialog state
  const [isBootstrapKeyOpen, setIsBootstrapKeyOpen] = useState(false);

  const isArchived = site ? site.is_active === false : false;

  const refreshStats = useCallback(async () => {
    try {
      const statsData = await api.sites.getDashboard(id);
      setStats(statsData);
    } catch (err) {
      console.error('Failed to load dashboard stats:', err);
    }
  }, [id]);

  const refreshDevices = useCallback(async () => {
    try {
      const devicesData = await api.devices.getSiteId(id, { includeUnpaired: true });
      const devicesList = Array.isArray(devicesData) ? devicesData : devicesData.devices || [];
      devicesList.sort((a, b) => (a.name || '').localeCompare(b.name || ''));
      setDevices(devicesList);
    } catch (err) {
      console.error('Failed to load devices:', err);
    }
  }, [id]);

  useEffect(() => {
    const fetchSiteAndDevices = async () => {
      if (!id || id === 'undefined' || id === 'null') {
        console.error('Invalid ID:', id);
        // If we somehow got here with an invalid ID, go back to list
        navigate('/sites', { replace: true });
        return;
      }

      setLoading(true);

      let siteData = null;
      try {
        // Fetch Site
        siteData = await api.sites.get(id);
        setSite(siteData);
      } catch (err) {
        console.error('Failed to load site:', err);
        setError('Failed to load site details.');
        setLoading(false);
        return;
      }

      try {
        await refreshDevices();
        await refreshStats();
      } catch (err) {
        console.error('Failed to load devices:', err);
      } finally {
        setLoading(false);
      }
    };

    fetchSiteAndDevices();
  }, [id, navigate, refreshDevices, refreshStats]);

  // Poll for live stats (Total Devices, Devices by Health) and the device list
  // so values update without a manual page refresh when devices are added or
  // removed from any source.
  useEffect(() => {
    if (!id || id === 'undefined' || id === 'null') return;
    const timer = setInterval(async () => {
      await refreshStats();
      await refreshDevices();
    }, SITE_POLL_MS);
    return () => clearInterval(timer);
  }, [id, refreshStats, refreshDevices]);

  const handleToggleMonitor = async () => {
    try {
      const updatedSite = await api.sites.toggleMonitor(id, !site.is_monitored);
      setSite((prev) => ({ ...prev, is_monitored: updatedSite.is_monitored }));
    } catch (err) {
      console.error('Failed to toggle monitor:', err);
    }
  };

  const handleRestoreSite = async () => {
    try {
      setIsRestoringSite(true);
      await api.sites.restore(id);
      // Re-fetch site + devices. Devices stay suspended (Model B) and remain
      // visible, so keep includeUnpaired=true.
      const siteData = await api.sites.get(id);
      setSite(siteData);
      await refreshDevices();
      await refreshStats();
    } catch (err) {
      console.error('Failed to restore site:', err);
      alert(`Failed to restore site: ${err.response?.data?.detail || err.message}`);
    } finally {
      setIsRestoringSite(false);
    }
  };

  const handleDeleteDeviceClick = (device) => {
    setDeviceToDelete(device);
  };

  const handleConfirmDeleteDevice = async () => {
    if (!deviceToDelete) return;

    try {
      setIsDeletingDevice(true);
      // Use device_id (string) if available, otherwise fallback to id (int) but convert to string if needed
      // The backend expects the string ID (e.g. "device-123")
      const idToDelete = deviceToDelete.device_id || deviceToDelete.id;
      await api.devices.delete(idToDelete);

      // Remove from list
      setDevices((prev) => prev.filter((d) => (d.device_id || d.id) !== idToDelete));

      // Update total counts immediately
      setStats((prev) =>
        prev ? { ...prev, total_devices: Math.max(0, prev.total_devices - 1) } : null
      );
      setSite((prev) =>
        prev ? { ...prev, devices_count: Math.max(0, (prev.devices_count || 0) - 1) } : null
      );

      setDeviceToDelete(null);
    } catch (err) {
      console.error('Failed to delete device:', err);
      alert(`Failed to delete device: ${err.response?.data?.detail || err.message}`);
    } finally {
      setIsDeletingDevice(false);
    }
  };

  const filteredDevices = healthFilter
    ? devices.filter((d) => (d.health_state || 'unknown') === healthFilter)
    : devices;

  const toggleHealthFilter = (key) => {
    setHealthFilter((prev) => (prev === key ? '' : key));
  };

  if (loading) {
    return (
      <div className="flex justify-center items-center h-64">
        <Loader2 className="h-8 w-8 animate-spin text-primary" />
      </div>
    );
  }

  if (error || !site) {
    return (
      <div className="container mx-auto py-12 px-4 text-center">
        <h2 className="text-lg font-semibold text-destructive mb-2">Error</h2>
        <p className="text-muted-foreground mb-4">{error || 'Site not found'}</p>
        <Button onClick={() => navigate('/sites', { replace: true })}>Back to Sites</Button>
      </div>
    );
  }

  return (
    <div className="h-full flex flex-col overflow-hidden bg-[#0b0e13] p-2">
      <div className="mx-auto max-w-content w-full h-full flex flex-col">
        <div className="shrink-0 mb-4 space-y-4">
          <SiteDetailHeader
            site={site}
            isArchived={isArchived}
            isRestoringSite={isRestoringSite}
            onRestore={handleRestoreSite}
            onToggleMonitor={handleToggleMonitor}
            onOpenBootstrapKey={() => setIsBootstrapKeyOpen(true)}
          />
          <SiteStatsCards
            site={site}
            stats={stats}
            devicesCount={devices.length}
            healthFilter={healthFilter}
            onToggleHealthFilter={toggleHealthFilter}
            onClearHealthFilter={() => setHealthFilter('')}
          />
        </div>

        <SiteDevicesSection
          devices={devices}
          filteredDevices={filteredDevices}
          healthFilter={healthFilter}
          isArchived={isArchived}
          siteId={id}
          onDeleteDevice={handleDeleteDeviceClick}
        />

        <DeviceDeleteDialog
          isOpen={!!deviceToDelete}
          onClose={() => setDeviceToDelete(null)}
          onConfirm={handleConfirmDeleteDevice}
          deviceName={deviceToDelete?.name}
          isDeleting={isDeletingDevice}
        />

        <BootstrapKeyDialog
          isOpen={isBootstrapKeyOpen}
          onClose={() => setIsBootstrapKeyOpen(false)}
          siteId={site.site_id || site.id}
          siteName={site.name}
        />
      </div>
    </div>
  );
}
