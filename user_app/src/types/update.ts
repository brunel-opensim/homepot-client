export type BuildMode = 'packaged' | 'source' | 'none'

export interface SourceUpdateInfo {
  mode: 'source'
  root: string
  branch: string
  headSha: string
  behindCount: number
  aheadCount: number
  dirty: boolean
  fetchSucceeded: boolean
  latestTag: string | null
  currentTag: string | null
  error: string | null
}

export type UpdateState =
  | { kind: 'idle'; channel?: BuildMode }
  | { kind: 'checking'; channel?: BuildMode }
  | { kind: 'available'; version: string; detail?: string; channel?: 'packaged' | 'source' }
  | { kind: 'not-available'; detail?: string }
  | { kind: 'downloading'; percent: number }
  | { kind: 'updating'; detail?: string }
  | { kind: 'downloaded'; version: string; detail?: string }
  | { kind: 'error'; message: string }
  | { kind: 'disabled'; reason?: string }

export interface UpdateCheckResult {
  mode: BuildMode
  status: 'checking' | 'available' | 'not-available' | 'disabled' | 'error'
  currentVersion?: string
  version?: string
  detail?: string
  message?: string
  info?: SourceUpdateInfo
}

export interface UpdateStatePayload {
  state: UpdateState
  currentVersion: string
  mode: BuildMode
  lastCheckedAt?: string | null
}
