import { useState } from 'react';

/**
 * Shared cancel-command dialog state for command history views.
 *
 * `cancelCommand(commandId)` performs the API call; `onCancelled` runs after
 * it resolves so each caller can refresh its own list or show a toast.
 */
export default function useCommandCancel({ cancelCommand, onCancelled }) {
  const [cancellingId, setCancellingId] = useState(null);
  const [cancelTarget, setCancelTarget] = useState(null);
  const [cancelError, setCancelError] = useState(null);

  const openCancelDialog = (item, event) => {
    event?.stopPropagation();
    if (!item?.command_id) return;
    setCancelError(null);
    setCancelTarget(item);
  };

  const closeCancelDialog = () => {
    if (cancellingId) return;
    setCancelTarget(null);
    setCancelError(null);
  };

  const confirmCancel = async () => {
    if (!cancelTarget) return;
    setCancellingId(cancelTarget.command_id);
    try {
      await cancelCommand(cancelTarget.command_id);
      setCancelTarget(null);
      onCancelled?.();
    } catch (err) {
      setCancelError(err?.message || 'Unknown error');
    } finally {
      setCancellingId(null);
    }
  };

  return {
    cancellingId,
    cancelTarget,
    cancelError,
    openCancelDialog,
    closeCancelDialog,
    confirmCancel,
  };
}
