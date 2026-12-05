import { session, type Profile } from './session'

function record(value: unknown): Record<string, unknown> | null {
  if (typeof value === 'object' && value !== null) {
    return value as Record<string, unknown>
  }
  return null
}

export function applySession(value: unknown, csrf: string): boolean {
  const body = record(value)
  if (!body || typeof body.username !== 'string' || !Array.isArray(body.profiles)) {
    return false
  }
  const profiles: Profile[] = []
  for (const item of body.profiles) {
    const row = record(item)
    if (
      !row ||
      typeof row.id !== 'string' ||
      typeof row.code !== 'string' ||
      typeof row.name !== 'string'
    ) {
      return false
    }
    profiles.push({ id: row.id, code: row.code, name: row.name })
  }
  if (body.active_profile_id !== null && typeof body.active_profile_id !== 'string') {
    return false
  }
  session.username = body.username
  session.profiles = profiles
  session.activeProfileId = body.active_profile_id
  session.csrf = csrf || session.csrf
  session.signedIn = true
  return true
}
