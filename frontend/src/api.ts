import { messageOf } from './labels'
import { readCsrf } from './session'

export class ApiError extends Error {
  readonly code: string

  constructor(code: string) {
    super(messageOf(code))
    this.code = code
  }
}

export async function api(path: string, init: RequestInit = {}): Promise<unknown> {
  const headers = new Headers(init.headers)
  headers.set('accept', 'application/json')
  const token = readCsrf()
  if (token && init.method && init.method !== 'GET') {
    headers.set('X-CSRF-Token', token)
  }
  let response: Response
  try {
    response = await fetch(path, { ...init, headers, credentials: 'same-origin' })
  } catch {
    throw new ApiError('network')
  }
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const code =
      typeof body === 'object' && body !== null && 'error' in body
        ? String((body as { error: unknown }).error)
        : 'network'
    throw new ApiError(code)
  }
  return body
}
