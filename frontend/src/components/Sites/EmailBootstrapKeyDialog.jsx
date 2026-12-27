import React, { useEffect, useState } from 'react';
import { X, Mail, Loader2, AlertTriangle, CheckCircle2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import api from '@/services/api';
import { flattenDownloadOptions, loadPublishedPlatforms } from '@/lib/downloads';

const inputClass =
  'w-full rounded-md border border-[#1f2735] bg-[#0b0e13] px-3 py-2 text-sm text-white placeholder:text-gray-500 focus:outline-none focus:ring-1 focus:ring-teal-500';

const EMPTY_FORM = {
  recipientEmail: '',
  downloadPath: '',
  deviceLabel: '',
  customMessage: '',
};

function validateForm(form) {
  if (!form.recipientEmail.trim()) {
    return 'Enter the device owner email address.';
  }
  if (!form.downloadPath) {
    return 'Select an installer to include in the email.';
  }
  return null;
}

function buildPayload(form) {
  const payload = {
    recipient_email: form.recipientEmail.trim(),
    download_path: form.downloadPath,
  };
  const label = form.deviceLabel.trim();
  const message = form.customMessage.trim();
  if (label) payload.device_label = label;
  if (message) payload.custom_message = message;
  return payload;
}

function formatApiError(err) {
  const detail = err?.response?.data?.detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => item.msg || 'Invalid value').join(' ');
  }
  return detail || err?.message || 'Failed to send enrolment email.';
}

function EmailSentNotice({ sentTo, onClose }) {
  return (
    <div className="space-y-4">
      <div className="flex items-start gap-2 rounded-md border border-teal-500/30 bg-teal-500/10 px-4 py-3 text-sm text-teal-200">
        <CheckCircle2 className="h-4 w-4 mt-0.5 shrink-0 text-teal-400" />
        <span>
          Enrolment details sent to <span className="font-medium">{sentTo}</span>. Regenerating the
          bootstrap key afterward will invalidate it for the recipient.
        </span>
      </div>
      <div className="flex justify-end">
        <Button onClick={onClose} className="bg-teal-600 hover:bg-teal-700 text-white">
          Done
        </Button>
      </div>
    </div>
  );
}

function InstallerSelect({ loading, options, value, onChange, error }) {
  if (loading) {
    return (
      <div className="flex items-center gap-2 text-sm text-gray-400 py-2">
        <Loader2 className="h-4 w-4 animate-spin" />
        Loading published installers...
      </div>
    );
  }

  return (
    <>
      <select
        id="enrolment-download"
        required
        value={value}
        onChange={onChange}
        disabled={options.length === 0}
        className={inputClass}
      >
        {options.length === 0 && <option value="">No installers available</option>}
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {error && (
        <p className="mt-1.5 text-xs text-amber-400 flex items-start gap-1.5">
          <AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0" />
          {error}
        </p>
      )}
    </>
  );
}

function EnrolmentEmailPreview({ siteId, siteName, bootstrapKey, form, selectedOption }) {
  const label = form.deviceLabel.trim();
  const message = form.customMessage.trim();

  return (
    <div className="rounded-md border border-[#1f2735] bg-[#0b0e13] p-3 text-sm space-y-1.5">
      <p className="text-xs uppercase tracking-wider text-gray-500">Email preview</p>
      <p className="text-gray-300">
        <span className="text-gray-500">Site:</span> {siteName}
      </p>
      <p className="text-gray-300">
        <span className="text-gray-500">Site ID:</span>{' '}
        <code className="text-gray-200 break-all">{siteId}</code>
      </p>
      <p className="text-gray-300">
        <span className="text-gray-500">Bootstrap Key:</span>{' '}
        <code className="text-teal-300 break-all">{bootstrapKey}</code>
      </p>
      <p className="text-gray-300">
        <span className="text-gray-500">Download:</span>{' '}
        <code className="text-gray-200 break-all">
          {selectedOption ? selectedOption.value : 'Not selected'}
        </code>
      </p>
      {label && (
        <p className="text-gray-300">
          <span className="text-gray-500">Device label:</span> {label}
        </p>
      )}
      {message && (
        <p className="text-gray-300 whitespace-pre-wrap">
          <span className="text-gray-500">Technician message:</span> {message}
        </p>
      )}
      <p className="pt-1 text-xs text-yellow-500/90 flex items-start gap-1.5">
        <AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0" />
        The bootstrap key is site-wide and reusable until regenerated or revoked. Keep the email
        confidential.
      </p>
    </div>
  );
}

function EnrolmentEmailFields({
  siteId,
  siteName,
  bootstrapKey,
  form,
  onChange,
  loadingDownloads,
  downloadOptions,
  downloadsError,
}) {
  const selectedOption =
    downloadOptions.find((option) => option.value === form.downloadPath) || null;

  return (
    <>
      <div>
        <label htmlFor="enrolment-recipient-email" className="block text-sm text-gray-300 mb-1">
          Device owner email
        </label>
        <input
          id="enrolment-recipient-email"
          type="email"
          required
          autoComplete="email"
          value={form.recipientEmail}
          onChange={(event) => onChange('recipientEmail', event.target.value)}
          placeholder="owner@example.com"
          className={inputClass}
        />
      </div>

      <div>
        <label htmlFor="enrolment-download" className="block text-sm text-gray-300 mb-1">
          Installer to include
        </label>
        <InstallerSelect
          loading={loadingDownloads}
          options={downloadOptions}
          value={form.downloadPath}
          onChange={(event) => onChange('downloadPath', event.target.value)}
          error={downloadsError}
        />
      </div>

      <div>
        <label htmlFor="enrolment-device-label" className="block text-sm text-gray-300 mb-1">
          Device or owner label (optional)
        </label>
        <input
          id="enrolment-device-label"
          type="text"
          maxLength={100}
          value={form.deviceLabel}
          onChange={(event) => onChange('deviceLabel', event.target.value)}
          placeholder="Front counter tablet"
          className={inputClass}
        />
      </div>

      <div>
        <label htmlFor="enrolment-custom-message" className="block text-sm text-gray-300 mb-1">
          Message from technician (optional)
        </label>
        <textarea
          id="enrolment-custom-message"
          rows={2}
          maxLength={1000}
          value={form.customMessage}
          onChange={(event) => onChange('customMessage', event.target.value)}
          placeholder="Short note for the device owner"
          className={inputClass}
        />
      </div>

      <EnrolmentEmailPreview
        siteId={siteId}
        siteName={siteName}
        bootstrapKey={bootstrapKey}
        form={form}
        selectedOption={selectedOption}
      />
    </>
  );
}

export default function EmailBootstrapKeyDialog({
  isOpen,
  onClose,
  siteId,
  siteName,
  bootstrapKey,
}) {
  const [downloadOptions, setDownloadOptions] = useState([]);
  const [loadingDownloads, setLoadingDownloads] = useState(false);
  const [downloadsError, setDownloadsError] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const [sentTo, setSentTo] = useState(null);

  useEffect(() => {
    if (!isOpen) return undefined;
    let cancelled = false;

    setForm(EMPTY_FORM);
    setError(null);
    setSentTo(null);
    setDownloadsError(null);
    setDownloadOptions([]);
    setLoadingDownloads(true);

    loadPublishedPlatforms()
      .then((platforms) => {
        if (cancelled) return;
        const options = flattenDownloadOptions(platforms);
        setDownloadOptions(options);
        if (options.length > 0) {
          setForm({ ...EMPTY_FORM, downloadPath: options[0].value });
        } else {
          setDownloadsError('No installers are published yet. Check the Downloads page.');
        }
      })
      .catch(() => {
        if (!cancelled) setDownloadsError('Could not load the published installers.');
      })
      .finally(() => {
        if (!cancelled) setLoadingDownloads(false);
      });

    return () => {
      cancelled = true;
    };
  }, [isOpen]);

  if (!isOpen) return null;

  const handleFieldChange = (field, value) => {
    setForm((previous) => ({ ...previous, [field]: value }));
  };

  const handleClose = () => {
    if (sending) return;
    onClose();
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    const validationError = validateForm(form);
    if (validationError) {
      setError(validationError);
      return;
    }

    setSending(true);
    setError(null);
    try {
      await api.sites.emailBootstrapKey(siteId, buildPayload(form));
      setSentTo(form.recipientEmail.trim());
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
      <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-lg border border-[#1f2735] bg-[#141a24] p-6 shadow-lg animate-in fade-in zoom-in-95 duration-200">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-white flex items-center gap-2">
            <Mail className="h-5 w-5 text-teal-400" />
            Email Enrolment Details
          </h2>
          <button
            type="button"
            onClick={handleClose}
            disabled={sending}
            className="text-gray-400 hover:text-white transition-colors disabled:opacity-50"
            aria-label="Close email enrolment dialog"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <p className="text-sm text-gray-400 mb-4">
          Send the Site ID, current bootstrap key and selected installer to the device owner for{' '}
          <span className="font-medium text-white">&quot;{siteName}&quot;</span>. This package is
          intended for one device and one User App installation.
        </p>

        {sentTo ? (
          <EmailSentNotice sentTo={sentTo} onClose={handleClose} />
        ) : (
          <form onSubmit={handleSubmit} className="space-y-4">
            {error && (
              <div className="bg-red-500/10 border border-red-500/20 text-red-400 px-4 py-3 rounded-md text-sm">
                {error}
              </div>
            )}

            <EnrolmentEmailFields
              siteId={siteId}
              siteName={siteName}
              bootstrapKey={bootstrapKey}
              form={form}
              onChange={handleFieldChange}
              loadingDownloads={loadingDownloads}
              downloadOptions={downloadOptions}
              downloadsError={downloadsError}
            />

            <div className="flex justify-end gap-3">
              <Button
                type="button"
                variant="outline"
                onClick={handleClose}
                disabled={sending}
                className="border-[#1f2735] bg-transparent text-gray-300 hover:bg-[#1f2735] hover:text-white"
              >
                Cancel
              </Button>
              <Button
                type="submit"
                disabled={sending || loadingDownloads || downloadOptions.length === 0}
                className="bg-teal-600 hover:bg-teal-700 text-white"
              >
                {sending ? (
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                ) : (
                  <Mail className="h-4 w-4 mr-2" />
                )}
                {sending ? 'Sending...' : 'Send Enrolment Email'}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
