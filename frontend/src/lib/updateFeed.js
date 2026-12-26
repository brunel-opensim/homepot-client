/**
 * Reader for the electron-builder update feeds published under /downloads.
 *
 * The Downloads page shows whatever version is actually staged rather than a
 * hardcoded number, so it cannot drift from the real release. The feeds are a
 * small flat YAML subset, parsed here without pulling in a YAML dependency.
 */

function stripQuotes(value) {
  return value.trim().replace(/^['"]|['"]$/g, '');
}

function parseFeedEntry(entry) {
  const urlMatch = entry.match(/url:\s*(.+)/);
  if (!urlMatch) return null;
  const sizeMatch = entry.match(/size:\s*(\d+)/);
  return {
    url: stripQuotes(urlMatch[1]),
    size: sizeMatch ? Number(sizeMatch[1]) : null,
  };
}

function parseFilesBlock(text) {
  const filesBlock = text.match(/^files:\s*\n((?:[ \t]+.*\n?)*)/m);
  if (!filesBlock) return [];
  return filesBlock[1]
    .split(/^\s*-\s+/m)
    .slice(1)
    .map(parseFeedEntry)
    .filter(Boolean);
}

function parsePathFallback(text) {
  const pathMatch = text.match(/^path:\s*(.+)$/m);
  if (!pathMatch) return [];
  const sizeMatch = text.match(/^size:\s*(\d+)$/m);
  return [
    {
      url: stripQuotes(pathMatch[1]),
      size: sizeMatch ? Number(sizeMatch[1]) : null,
    },
  ];
}

/** Minimal parser for the flat electron-builder update feed (YAML subset). */
export function parseUpdateFeed(text) {
  const result = { version: null, files: [] };
  if (!text) return result;

  const versionMatch = text.match(/^version:\s*(.+)$/m);
  if (versionMatch) {
    result.version = stripQuotes(versionMatch[1]);
  }

  // `files:` lists every artifact. Fall back to `path:` (the single canonical
  // entry) when the block is absent or has no usable entries.
  const files = parseFilesBlock(text);
  result.files = files.length > 0 ? files : parsePathFallback(text);
  return result;
}

export function formatBytes(bytes) {
  if (!bytes && bytes !== 0) return null;
  const mb = bytes / (1024 * 1024);
  return `${mb.toFixed(1)} MB`;
}

/**
 * Reader for checksums.json, published next to the installers by the packaging
 * job and generated from the exact bytes that were uploaded.
 *
 * Returns an empty map when the manifest is absent or malformed so the page
 * degrades to "no checksum shown" rather than rendering a wrong digest.
 */
export function parseChecksums(text) {
  if (!text) return {};
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    return {};
  }
  const files = parsed && parsed.files;
  if (!files || typeof files !== 'object') return {};

  const result = {};
  for (const [name, entry] of Object.entries(files)) {
    if (!entry || typeof entry !== 'object') continue;
    const { sha256, sha512, size } = entry;
    if (typeof sha256 !== 'string' || !/^[0-9a-f]{64}$/i.test(sha256)) continue;
    result[name] = { sha256: sha256.toLowerCase(), sha512: sha512 || null, size: size ?? null };
  }
  return result;
}

/** The command a technician runs to hash a downloaded file on their OS. */
export function verifyCommand(platformId, filename) {
  switch (platformId) {
    case 'windows':
      return `certutil -hashfile "${filename}" SHA256`;
    case 'macos':
      return `shasum -a 256 ~/Downloads/${filename}`;
    case 'linux':
      return `sha256sum ~/Downloads/${filename}`;
    default:
      return `sha256sum ${filename}`;
  }
}
