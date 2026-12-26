import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  Search,
  Edit,
  Trash2,
  ArrowLeft,
  Copy,
  Check,
  RotateCcw,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import OsIcon from '@/components/common/OsIcon';
import { Toast } from '@/components/ui/Toast';
import api from '@/services/api';
import SiteDeleteDialog from '@/components/Sites/SiteDeleteDialog';
import useCopySiteId from '@/hooks/useCopySiteId';
import { trackActivity, trackSearch } from '@/utils/analytics';

function normalizeSite(site) {
  return {
    ...site,
    id: site.site_id || site.id,
    // Status is now provided by backend, fallback to Offline if missing
    status: site.status || 'Offline',
    alert: site.alert || null,
  };
}

function prepareSites(data, includeArchived) {
  const fetchedSites = Array.isArray(data) ? data : data.sites || [];
  const withStaticValues = fetchedSites.map(normalizeSite);
  // When viewing the Archived tab, only keep archived sites.
  const tabSites = includeArchived
    ? withStaticValues.filter((site) => site.is_active === false)
    : withStaticValues;
  return [...tabSites].sort((a, b) => (a.name || '').localeCompare(b.name || ''));
}

function filterSites(sites, searchTerm, locationFilter) {
  const normalizedSearch = searchTerm.toLowerCase();
  return sites.filter((site) => {
    const name = (site.name || '').toLowerCase();
    const matchSearch =
      name.includes(normalizedSearch) || (site.id && site.id.toString().includes(searchTerm));
    const matchLocation = locationFilter ? site.location === locationFilter : true;
    return matchSearch && matchLocation;
  });
}

function siteLocations(sites) {
  return [...new Set(sites.map((site) => site.location).filter(Boolean))];
}

function siteOsIcons(osTypes) {
  if (!Array.isArray(osTypes)) return [];
  const types = osTypes.map(String);
  const present = new Set(types);
  const icons = [];
  if (present.has('windows')) icons.push('windows');
  if (present.has('linux')) icons.push('linux');
  if (present.has('macos') || present.has('ios') || present.has('apple')) icons.push('macos');
  if (present.has('android')) icons.push('android');
  if (present.has('web')) icons.push('web');
  const hasIot =
    ['iot', 'sensor', 'iot_sensor', 'embedded'].some((token) => present.has(token)) ||
    types.some((type) => type.includes('iot'));
  if (hasIot) icons.push('iot');
  return icons;
}

function SiteOsIcons({ osTypes }) {
  return (
    <div className="flex items-center space-x-3 mb-3">
      {siteOsIcons(osTypes).map((type) => (
        <OsIcon key={type} type={type} />
      ))}
    </div>
  );
}

function statusDotClass(status) {
  if (status === 'Online') return 'bg-green-400';
  if (status === 'Warning') return 'bg-yellow-400';
  return 'bg-red-500';
}

function SiteCardActions({ site, activeTab, isRestoring, onRestore, onEdit, onDelete }) {
  if (activeTab === 'archived') {
    return (
      <button
        onClick={(e) => {
          e.stopPropagation();
          trackActivity('click', '/sites', { site_id: site.id }, 'restore_site_btn');
          onRestore(e, site);
        }}
        className="p-1.5 rounded-md bg-[#1f2735] hover:bg-teal-900/30 text-gray-400 hover:text-teal-400 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        title="Restore"
        disabled={isRestoring}
      >
        <RotateCcw size={14} />
      </button>
    );
  }
  return (
    <>
      <button
        onClick={(e) => {
          e.stopPropagation();
          trackActivity('click', '/sites', { site_id: site.id }, 'edit_site_btn');
          onEdit(e, site);
        }}
        className="p-1.5 rounded-md bg-[#1f2735] hover:bg-[#2a3441] text-gray-400 hover:text-white transition-colors"
        title="Edit"
      >
        <Edit size={14} />
      </button>
      <button
        onClick={(e) => {
          e.stopPropagation();
          trackActivity('click', '/sites', { site_id: site.id }, 'delete_site_btn');
          onDelete(e, site);
        }}
        className="p-1.5 rounded-md bg-[#1f2735] hover:bg-red-900/30 text-gray-400 hover:text-red-400 transition-colors"
        title="Delete"
      >
        <Trash2 size={14} />
      </button>
    </>
  );
}

function SiteCard({
  site,
  activeTab,
  copiedSiteId,
  isRestoring,
  onCopyId,
  onRestore,
  onEdit,
  onDelete,
  onViewDetails,
}) {
  const siteId = site.site_id || site.id;
  return (
    <div className="bg-[#141a24] border border-[#1f2735] rounded-xl p-5 hover:border-teal-400 transition-all flex flex-col group relative">
      <div className="absolute top-4 right-4 flex gap-2">
        <SiteCardActions
          site={site}
          activeTab={activeTab}
          isRestoring={isRestoring}
          onRestore={onRestore}
          onEdit={onEdit}
          onDelete={onDelete}
        />
      </div>

      <div className="mb-6">
        <h2
          className="text-lg font-semibold text-white text-start truncate pr-16"
          title={site.name}
        >
          {site.name}
        </h2>
        <div className="flex flex-col gap-1 mt-1 mb-2">
          <div className="flex items-center gap-1.5">
            <p className="text-xs font-mono text-teal-400/70 text-start truncate">
              Site ID: {siteId}
            </p>
            <button
              onClick={(e) => onCopyId(site, e)}
              className="p-0.5 rounded text-gray-400 hover:text-teal-400 transition-colors shrink-0"
              title="Copy Site ID"
            >
              {copiedSiteId === siteId ? (
                <Check size={12} className="text-teal-400" />
              ) : (
                <Copy size={12} />
              )}
            </button>
          </div>
          <p className="text-sm text-gray-400 text-start truncate">
            {site.location || 'No location'}
          </p>
        </div>
      </div>

      <SiteOsIcons osTypes={site.os_types} />

      {site.alert && (
        <div className="flex items-center text-yellow-400 text-sm mb-2">
          <AlertTriangle size={16} className="mr-2" /> {site.alert}
        </div>
      )}

      <div className="flex flex-col gap-2 mb-3">
        <div className="flex items-center gap-2">
          <span className={`w-3 h-3 rounded-full ${statusDotClass(site.status)}`}></span>
          <span className="text-sm">{site.status}</span>
        </div>
        <div className="flex items-center gap-2 text-sm text-gray-400">
          <span>Registered Devices:</span>
          <span className="font-semibold text-white">{site.devices_count || 0}</span>
        </div>
      </div>

      <button
        onClick={(e) => onViewDetails(e, site)}
        className="mt-auto w-full border border-[#1f2735] py-2 rounded-lg text-sm hover:bg-[#1f2735] text-gray-300 transition"
      >
        View Details
      </button>
    </div>
  );
}

export default function SitesList() {
  const navigate = useNavigate();
  const [sites, setSites] = useState([]);
  const [loading, setLoading] = useState(true);
  const [searchTerm, setSearchTerm] = useState('');
  const [locationFilter, setLocationFilter] = useState('');
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [siteToDelete, setSiteToDelete] = useState(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [isRestoring, setIsRestoring] = useState(false);
  const { copiedSiteId, copySiteId } = useCopySiteId();
  const [activeTab, setActiveTab] = useState('active');
  const [toast, setToast] = useState(null);

  useEffect(() => {
    fetchSites();

    // Track PAGE VIEW
    trackActivity(
      'page_view',
      '/sites',
      {}, // extra_data
      null, // elementId
      null, // searchQuery
      0 // duration_ms (optional now)
    );
  }, []);

  const fetchSites = async (includeArchived = false) => {
    try {
      setLoading(true);
      const data = await api.sites.list({ includeArchived });
      setSites(prepareSites(data, includeArchived));
    } catch (err) {
      console.error('Failed to fetch sites:', err);
    } finally {
      setLoading(false);
    }
  };

  const handleTabChange = (tab) => {
    setActiveTab(tab);
    setSearchTerm('');
    setLocationFilter('');
    setToast(null);
    fetchSites(tab === 'archived');
  };

  const handleRestoreClick = async (e, site) => {
    e.stopPropagation();
    try {
      setIsRestoring(true);
      await api.sites.restore(site.id);
      setSites(sites.filter((s) => s.id !== site.id));
    } catch (err) {
      console.error('Failed to restore site:', err);
      alert('Failed to restore site');
    } finally {
      setIsRestoring(false);
    }
  };

  const handleDeleteClick = (e, site) => {
    e.stopPropagation();
    setSiteToDelete(site);
    setDeleteDialogOpen(true);
  };

  const handleEditClick = (e, site) => {
    e.stopPropagation();
    navigate(`/sites/${site.id}/edit`);
  };

  const handleViewDetails = (e, site) => {
    e.stopPropagation();
    if (!site.id) return;

    trackActivity('click', '/sites', { site_id: site.id }, 'view_site_details_btn');

    if (site.is_active === false) {
      setToast({
        title: 'Archived site',
        message: `Details for "${site.name}" are not available until the site is restored.`,
        type: 'error',
      });
      return;
    }

    navigate(`/sites/${site.id}`);
  };

  const handleConfirmDelete = async (mode) => {
    if (!siteToDelete) return;

    try {
      setIsDeleting(true);
      await api.sites.delete(siteToDelete.id, mode);
      setSites(sites.filter((s) => s.id !== siteToDelete.id));
      setDeleteDialogOpen(false);
      setSiteToDelete(null);
    } catch (err) {
      console.error('Failed to delete site:', err);
      alert('Failed to delete site');
    } finally {
      setIsDeleting(false);
    }
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-[#0b0e13] text-white flex items-center justify-center">
        <p className="text-teal-400 animate-pulse">Loading sites...</p>
      </div>
    );
  }

  const filteredSites = filterSites(sites, searchTerm, locationFilter);
  const locations = siteLocations(sites);

  return (
    <div className="h-full max-h-screen bg-[#0b0e13] text-white p-2 flex flex-col overflow-hidden">
      <div className="max-w-content mx-auto w-full h-full flex flex-col">
        <div className="shrink-0 mb-2">
          <Button
            variant="ghost"
            onClick={() => navigate('/dashboard')}
            className="mb-2 pl-0 hover:pl-1 transition-all text-gray-400 hover:text-white hover:bg-transparent"
          >
            <ArrowLeft className="h-4 w-4 mr-2" />
            Back to Dashboard
          </Button>

          <div className="flex flex-col md:flex-row justify-between items-center mb-4 gap-3">
            <h1 className="text-xl font-semibold">Manage Sites</h1>
          </div>

          {/* Active / Archived tabs */}
          <div className="flex gap-1 mb-4 bg-[#141a24] border border-[#1f2735] rounded-lg p-1 w-fit">
            <button
              onClick={() => handleTabChange('active')}
              className={`px-4 py-1.5 text-sm rounded-md transition-colors ${
                activeTab === 'active'
                  ? 'bg-teal-500/20 text-teal-400 border border-teal-500/30'
                  : 'text-gray-400 hover:text-white hover:bg-[#1f2735]'
              }`}
            >
              Active
            </button>
            <button
              onClick={() => handleTabChange('archived')}
              className={`px-4 py-1.5 text-sm rounded-md transition-colors ${
                activeTab === 'archived'
                  ? 'bg-teal-500/20 text-teal-400 border border-teal-500/30'
                  : 'text-gray-400 hover:text-white hover:bg-[#1f2735]'
              }`}
            >
              Archived
            </button>
          </div>

          <div className="flex flex-col md:flex-row items-center gap-2 mb-4">
            {/* Search input */}
            <div className="relative w-full md:w-1/2">
              <span className="absolute inset-y-0 left-0 flex items-center pl-3 pointer-events-none">
                <Search className="h-4 w-4 text-gray-400" />
              </span>
              <input
                type="text"
                placeholder="Search by site ID or name"
                className="bg-[#141a24] border border-[#1f2735] text-white px-9 py-1.5 text-sm rounded-lg w-full focus:outline-none focus:border-teal-500 transition-colors"
                value={searchTerm}
                onChange={(e) => {
                  setSearchTerm(e.target.value);

                  // Track Search
                  trackSearch(e.target.value, '/sites', 0);
                }}
              />
            </div>

            {/* Location dropdown */}
            <select
              className="bg-[#141a24] border border-[#1f2735] text-white w-full md:w-64 px-3 py-[7px] text-sm rounded-lg focus:outline-none focus:border-teal-500 transition-colors"
              value={locationFilter}
              onChange={(e) => {
                setLocationFilter(e.target.value);

                trackActivity(
                  'interaction',
                  '/sites',
                  { selected_location: e.target.value }, // extra_data
                  'location_filter' // element id
                );
              }}
            >
              <option value="">All Locations</option>
              {locations.map((loc) => (
                <option key={loc} value={loc}>
                  {loc}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto min-h-0 pb-2 pr-1 custom-scrollbar">
          {filteredSites.length === 0 ? (
            <div className="flex items-center justify-center h-full text-gray-500 text-sm">
              {activeTab === 'archived'
                ? 'No archived sites. Archive a site from the Active tab to see it here.'
                : 'No sites found.'}
            </div>
          ) : (
            <div className="grid sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3">
              {filteredSites.map((site) => (
                <SiteCard
                  key={site.id}
                  site={site}
                  activeTab={activeTab}
                  copiedSiteId={copiedSiteId}
                  isRestoring={isRestoring}
                  onCopyId={copySiteId}
                  onRestore={handleRestoreClick}
                  onEdit={handleEditClick}
                  onDelete={handleDeleteClick}
                  onViewDetails={handleViewDetails}
                />
              ))}
            </div>
          )}
        </div>

        <SiteDeleteDialog
          isOpen={deleteDialogOpen}
          onClose={() => setDeleteDialogOpen(false)}
          onConfirm={handleConfirmDelete}
          siteName={siteToDelete?.name}
          isDeleting={isDeleting}
        />

        {toast && <Toast {...toast} onClose={() => setToast(null)} />}
      </div>
    </div>
  );
}
