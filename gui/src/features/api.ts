export { sourceQuery } from '../api/client'

export const featureUrl = (id: string, path = '', query: Record<string, string> = {}) => {
  const q = new URLSearchParams(query).toString()
  return `/api/x/${id}${path}${q && `?${q}`}`
}

const reason = (body: unknown): string | null => {
  const d = (body as { detail?: unknown } | null)?.detail
  return typeof d === 'string' ? d : null
}

export async function featureFetch(url: string, init?: RequestInit): Promise<Response> {
  const r = await fetch(url, init)
  if (!r.ok) throw new Error(reason(await r.json().catch(() => null)) ?? `The server answered ${r.status}`)
  return r
}

export const featureJson = async <T>(url: string, body?: unknown): Promise<T> =>
  (await featureFetch(url, body === undefined ? undefined : { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })).json() as Promise<T>
