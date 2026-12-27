import React, { useEffect, useState } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Download, AlertTriangle, CheckCircle2, Check, Copy, Package, Info } from 'lucide-react';
import PageShell from '@/components/common/PageShell';
import { formatBytes, verifyCommand } from '@/lib/updateFeed';
import { DOWNLOADS_BASE, PLATFORMS, loadPublishedPlatforms } from '@/lib/downloads';

/**
 * Downloads page.
 *
 * The installers live under /downloads on the dashboard host and are served by
 * Apache as plain static files. Directory listing is disabled (Options
 * -Indexes), so browsing to /downloads/ returns 403 and there is no way to
 * discover the files without knowing their exact names. This page provides the
 * discoverable entry point and the exact URLs.
 *
 * The published version and file names are read from the electron-builder
 * update feed (latest.yml / latest-mac.yml / latest-linux.yml) at runtime
 * rather than hardcoded here, so this page can never disagree with what is
 * actually staged. If the feed is missing or unreadable the page falls back to
 * showing the platform cards without version details instead of inventing a
 * version number.
 */

/**
 * Checksum block for one artifact: the SHA-256 with a copy button plus the
 * exact command that reproduces it on the technician's OS.
 *
 * SHA-256 is shown rather than the feed's SHA-512 because that is what
 * `certutil`, `shasum` and `sha256sum` print by default -- a checksum nobody
 * can easily reproduce is not a check at all. Both digests live in
 * checksums.json; this is the one a technician pastes into a terminal.
 */
function ChecksumLine({ platformId, filename, checksum }) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);

  if (!checksum) return null;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(checksum.sha256);
      setCopied(true);
    } catch {
      // Clipboard API can be unavailable (insecure origin, denied permission).
      // The digest is still selectable text, so fail quietly.
    }
  };

  return (
    <div className="mt-2 rounded-md bg-slate-950/60 border border-slate-800 p-2 space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[10px] uppercase tracking-wider text-slate-500">SHA-256</span>
        <button
          type="button"
          onClick={copy}
          className="flex items-center gap-1 text-[10px] text-slate-400 hover:text-indigo-400 transition-colors"
          aria-label={`Copy SHA-256 for ${filename}`}
          data-testid={`copy-checksum-${platformId}`}
        >
          {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <code
        className="block text-[10px] leading-relaxed text-slate-400 break-all font-mono"
        data-testid={`sha256-${platformId}`}
      >
        {checksum.sha256}
      </code>
      <details className="group">
        <summary className="text-[10px] text-slate-500 hover:text-slate-300 cursor-pointer select-none">
          Verify this download
        </summary>
        <code className="mt-1 block text-[10px] text-emerald-400/90 break-all font-mono bg-slate-900/80 rounded px-1.5 py-1">
          {verifyCommand(platformId, filename)}
        </code>
      </details>
    </div>
  );
}

export default function Downloads() {
  const [loading, setLoading] = useState(true);
  const [platforms, setPlatforms] = useState([]);
  const [feedError, setFeedError] = useState(false);

  useEffect(() => {
    let cancelled = false;

    loadPublishedPlatforms().then((results) => {
      if (cancelled) return;
      setPlatforms(results);
      setFeedError(results.every((p) => !p.available));
      setLoading(false);
    });

    return () => {
      cancelled = true;
    };
  }, []);

  function renderPlatformCard(platform) {
    const Icon = platform.icon;
    const primary = platform.files.find(platform.preferred) || platform.files[0];
    const others = platform.files.filter((f) => f !== primary);

    return (
      <Card
        key={platform.id}
        className="bg-slate-900/50 border-slate-800 flex flex-col min-h-0 overflow-hidden"
      >
        <CardHeader className="pb-3">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-slate-800 flex items-center justify-center">
              <Icon className="h-5 w-5 text-indigo-400" />
            </div>
            <div>
              <CardTitle className="text-white text-lg">{platform.label}</CardTitle>
              {platform.version && (
                <p className="text-xs text-slate-500 mt-0.5">v{platform.version}</p>
              )}
            </div>
          </div>
        </CardHeader>
        <CardContent className="flex-1 flex flex-col gap-3 min-h-0">
          {!platform.available || !primary ? (
            <div className="flex items-start gap-2 text-sm text-slate-500">
              <Info className="h-4 w-4 shrink-0 mt-0.5" />
              <span>No build published for this platform yet.</span>
            </div>
          ) : (
            <div className="flex-1 min-h-0 overflow-y-auto pr-1 space-y-3">
              <a
                href={`${DOWNLOADS_BASE}/${primary.url}`}
                download
                className="w-full"
                data-testid={`download-${platform.id}-primary`}
              >
                <Button className="w-full bg-indigo-600 hover:bg-indigo-500 text-white">
                  <Download className="h-4 w-4 mr-2" />
                  Download
                  {primary.size ? (
                    <span className="ml-2 text-indigo-200 text-xs font-normal">
                      {formatBytes(primary.size)}
                    </span>
                  ) : null}
                </Button>
              </a>

              <div className="flex items-start gap-2 text-xs">
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500 shrink-0 mt-0.5" />
                <code className="text-slate-400 break-all">{primary.url}</code>
              </div>

              <ChecksumLine
                platformId={platform.id}
                filename={primary.url}
                checksum={primary.checksum}
              />

              {others.length > 0 && (
                <div className="pt-3 border-t border-slate-800 space-y-2">
                  <p className="text-xs text-slate-500 uppercase tracking-wider">Also available</p>
                  {others.map((file) => (
                    <div key={file.url}>
                      <a
                        href={`${DOWNLOADS_BASE}/${file.url}`}
                        download
                        className="flex items-center justify-between gap-2 text-xs text-slate-400 hover:text-indigo-400 transition-colors"
                      >
                        <span className="flex items-center gap-1.5 truncate">
                          <Download className="h-3 w-3 shrink-0" />
                          <span className="truncate">{file.url}</span>
                        </span>
                        {file.size ? (
                          <span className="shrink-0 text-slate-600">{formatBytes(file.size)}</span>
                        ) : null}
                      </a>
                      <ChecksumLine
                        platformId={platform.id}
                        filename={file.url}
                        checksum={file.checksum}
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
          {platform.note && platform.available && primary && (
            <p className="text-xs text-slate-500 shrink-0">{platform.note}</p>
          )}
        </CardContent>
      </Card>
    );
  }

  const latestVersion = platforms.find((p) => p.version)?.version || null;

  return (
    <PageShell
      loading={loading}
      title="Downloads"
      description="Install the HOMEPOT Agent on a device. Installers are published straight from the release build, so this page always reflects the current version. Each file lists its SHA-256 so you can verify the download before running it."
      actions={
        latestVersion && (
          <div className="flex items-center gap-2 px-3 py-2 rounded-md bg-slate-900 border border-slate-800">
            <Package className="h-4 w-4 text-indigo-400" />
            <span className="text-sm text-slate-400">Latest release</span>
            <span className="text-sm font-semibold text-white">v{latestVersion}</span>
          </div>
        )
      }
    >
      {feedError && (
        <Card className="bg-amber-950/30 border-amber-900/50 mb-4">
          <CardContent className="p-4 flex items-start gap-3">
            <AlertTriangle className="h-5 w-5 text-amber-400 shrink-0 mt-0.5" />
            <div className="text-sm">
              <p className="text-amber-200 font-medium">Could not read the release feed</p>
              <p className="text-amber-400/80 mt-1">
                The platform list below may be incomplete. Release information is read from the
                update feeds (for example{' '}
                <code className="text-amber-300">{DOWNLOADS_BASE}/latest.yml</code>); if you are
                offline or the files have not been published, the exact download links cannot be
                shown.
              </p>
            </div>
          </CardContent>
        </Card>
      )}

      <div className="flex-1 min-h-0 grid grid-cols-2 grid-rows-2 gap-4">
        {platforms.map(renderPlatformCard)}
      </div>

      {/* Enrolment reminder */}
      <Card className="bg-slate-900/50 border-slate-800 mt-4 shrink-0">
        <CardContent className="p-4">
          <h2 className="text-sm font-semibold text-white mb-1">After installing</h2>
          <p className="text-sm text-slate-400">
            The app starts a setup wizard that asks for a{' '}
            <strong className="text-slate-300">Site ID</strong> and a{' '}
            <strong className="text-slate-300">Bootstrap Key</strong>. Both are on the site page
            under <strong className="text-slate-300">Sites</strong> — open the site and use the{' '}
            <strong className="text-slate-300">Bootstrap Key</strong> dialog to generate or copy it.
          </p>
        </CardContent>
      </Card>
    </PageShell>
  );
}
