import React, { useEffect, useState } from 'react';
import { X, AlertTriangle, Archive, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { trackActivity } from '@/utils/analytics';

const DELETE_MODES = {
  archive: {
    title: 'Archive',
    heading: 'Archive Site',
    confirmLabel: 'Archive Site',
    busyLabel: 'Archiving...',
    icon: Archive,
    selectedBorder: 'border-teal-500 bg-teal-500/10',
    iconSelected: 'text-teal-400',
    titleSelected: 'text-teal-400',
    description:
      'Hide the site and its devices from the Dashboard. All historical data is retained and the site can be restored later.',
  },
  purge: {
    title: 'Purge',
    heading: 'Purge Site',
    confirmLabel: 'Purge Site',
    busyLabel: 'Purging...',
    icon: Trash2,
    selectedBorder: 'border-red-500 bg-red-500/10',
    iconSelected: 'text-red-400',
    titleSelected: 'text-red-400',
    description:
      'Permanently delete the site and ALL associated data (devices, metrics, commands, history). This action cannot be undone.',
  },
};

function DeleteModeOption({ mode, selected, onSelect }) {
  const config = DELETE_MODES[mode];
  const Icon = config.icon;
  return (
    <button
      type="button"
      onClick={() => onSelect(mode)}
      className={`w-full flex items-start gap-3 p-4 rounded-lg border text-left transition-colors ${
        selected ? config.selectedBorder : 'border-[#1f2735] bg-transparent hover:bg-[#1f2735]'
      }`}
    >
      <Icon className={`h-5 w-5 mt-0.5 ${selected ? config.iconSelected : 'text-gray-400'}`} />
      <div>
        <p className={`font-medium ${selected ? config.titleSelected : 'text-white'}`}>
          {config.title}
        </p>
        <p className="text-sm text-gray-400 mt-0.5">{config.description}</p>
      </div>
    </button>
  );
}

function PurgeConfirmation({ siteName, value, onChange }) {
  return (
    <div className="mb-5">
      <p className="text-sm text-red-400 mb-2">
        Type <span className="font-medium text-white">"{siteName}"</span> to confirm permanent
        deletion.
      </p>
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={siteName}
        className="w-full h-9 rounded-md border border-red-500/50 bg-transparent px-3 py-1 text-sm text-white placeholder:text-gray-500 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-red-500"
      />
    </div>
  );
}

function confirmLabelFor(isDeleting, isPurge) {
  const mode = DELETE_MODES[isPurge ? 'purge' : 'archive'];
  return isDeleting ? mode.busyLabel : mode.confirmLabel;
}

function confirmClassFor(isPurge) {
  return isPurge
    ? 'bg-red-600 hover:bg-red-700 text-white'
    : 'bg-transparent text-teal-400 border border-teal-500 hover:bg-teal-500/10';
}

export default function SiteDeleteDialog({ isOpen, onClose, onConfirm, siteName, isDeleting }) {
  const [mode, setMode] = useState('archive');
  const [purgeConfirmText, setPurgeConfirmText] = useState('');

  useEffect(() => {
    if (isOpen) {
      setMode('archive');
      setPurgeConfirmText('');
      trackActivity('modal_open', '/sites/delete', {
        modal: 'delete_site_dialog',
        site: siteName,
      });
    }
  }, [isOpen, siteName]);

  if (!isOpen) return null;

  const isPurge = mode === 'purge';
  const canConfirm = !isPurge || purgeConfirmText === siteName;

  const handleClose = () => {
    trackActivity('modal_close', '/sites/delete', {
      modal: 'delete_site_dialog',
      site: siteName,
    });
    onClose();
  };

  const handleConfirm = async () => {
    trackActivity('delete_confirm_click', '/sites/delete', { site: siteName, mode });
    try {
      await onConfirm(mode);
      trackActivity('site_deleted', '/sites/delete', { site: siteName, mode });
    } catch (err) {
      trackActivity('delete_failed', '/sites/delete', {
        site: siteName,
        mode,
        error: err?.message || 'Delete failed',
      });
      throw err;
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-lg bg-[#141a24] p-6 shadow-lg border border-[#1f2735] animate-in fade-in zoom-in-95 duration-200">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-white flex items-center gap-2">
            <AlertTriangle className="h-5 w-5 text-red-500" />
            {isPurge ? DELETE_MODES.purge.heading : DELETE_MODES.archive.heading}
          </h2>
          <button
            onClick={handleClose}
            className="text-gray-400 hover:text-white transition-colors"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <p className="text-gray-300 mb-5">
          Choose how you want to remove <span className="font-medium text-white">"{siteName}"</span>
          .
        </p>

        <div className="space-y-3 mb-4">
          <DeleteModeOption mode="archive" selected={!isPurge} onSelect={setMode} />
          <DeleteModeOption mode="purge" selected={isPurge} onSelect={setMode} />
        </div>

        {isPurge && (
          <PurgeConfirmation
            siteName={siteName}
            value={purgeConfirmText}
            onChange={setPurgeConfirmText}
          />
        )}

        <div className="flex justify-end gap-3">
          <Button
            variant="outline"
            onClick={handleClose}
            disabled={isDeleting}
            className="border-[#1f2735] bg-transparent text-gray-300 hover:bg-[#1f2735] hover:text-white"
          >
            Cancel
          </Button>
          <Button
            variant="destructive"
            onClick={handleConfirm}
            disabled={isDeleting || !canConfirm}
            className={confirmClassFor(isPurge)}
          >
            {confirmLabelFor(isDeleting, isPurge)}
          </Button>
        </div>
      </div>
    </div>
  );
}
