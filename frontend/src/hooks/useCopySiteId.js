import { useState } from 'react';

const COPY_FEEDBACK_MS = 2000;

/**
 * Copy a site's canonical ID to the clipboard and briefly track which ID was
 * copied so the caller can swap the copy icon for a confirmation icon.
 */
export default function useCopySiteId() {
  const [copiedSiteId, setCopiedSiteId] = useState(null);

  const copySiteId = async (site, event) => {
    event?.stopPropagation();
    const siteId = site?.site_id || site?.id;
    if (!siteId) return;
    try {
      await navigator.clipboard.writeText(siteId);
      setCopiedSiteId(siteId);
      setTimeout(() => setCopiedSiteId(null), COPY_FEEDBACK_MS);
    } catch {
      console.error('Failed to copy site ID');
    }
  };

  return { copiedSiteId, copySiteId };
}
