import { vi } from 'vitest'

export const mockFetch = vi.fn()
globalThis.fetch = mockFetch

export const DEVICE_ID = 'test-device'
export const API_KEY = 'test-key'

export function ok(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))
}

export function notFound(detail: string) {
  return Promise.resolve(
    new Response(JSON.stringify({ detail }), { status: 404 }),
  )
}

export function serverError(detail: string) {
  return Promise.resolve(
    new Response(JSON.stringify({ detail }), { status: 500 }),
  )
}
