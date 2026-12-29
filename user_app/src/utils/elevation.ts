import { updatePermissions } from '../services/api'

/**
 * Apply a permission patch and, when requested on a real desktop device,
 * install OS elevation immediately afterwards. The grant is committed first so
 * the backend consent and the one-time installer flow stay ordered; repeated
 * grants reuse the locally remembered approval. If elevation installation
 * fails, the grant is rolled back so consent never outlives a failed install.
 */
export async function applyPermissionsWithElevation({
  deviceId,
  apiKey,
  patch,
  installElevation,
  failureMessage,
}: {
  deviceId: string
  apiKey: string
  patch: Record<string, boolean>
  installElevation: boolean
  failureMessage: string
}): Promise<void> {
  if (!installElevation || !window.electronAPI?.elevation) {
    await updatePermissions(deviceId, apiKey, patch)
    return
  }

  await updatePermissions(deviceId, apiKey, patch)
  const res = await window.electronAPI.elevation.install()
  if (res.installed) return

  const revert: Record<string, boolean> = {}
  for (const key of Object.keys(patch)) revert[key] = false
  let rollbackNote = ''
  try {
    await updatePermissions(deviceId, apiKey, revert)
  } catch (rollbackError) {
    rollbackNote = `; grant rollback failed: ${
      rollbackError instanceof Error ? rollbackError.message : String(rollbackError)
    }`
  }
  throw new Error((res.reason || failureMessage) + rollbackNote)
}
