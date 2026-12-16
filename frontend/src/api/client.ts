import type { HeatmapResponse, Place, PlanRequest, PlanResponse } from './types'

/** Empty string = same origin (Django serves the app, or the Vite proxy). */
const API_BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '')

export class ApiError extends Error {
  status: number
  fields?: Record<string, unknown>
  constructor(message: string, status: number, fields?: Record<string, unknown>) {
    super(message)
    this.status = status
    this.fields = fields
  }
}

function flatten(fields: Record<string, unknown>): string {
  const parts: string[] = []
  const walk = (v: unknown, path: string) => {
    if (Array.isArray(v)) v.forEach((x) => walk(x, path))
    else if (v && typeof v === 'object') Object.entries(v).forEach(([k, x]) => walk(x, k === 'non_field_errors' ? path : k))
    else if (v != null) parts.push(path && path !== 'detail' ? `${path.replace(/_/g, ' ')}: ${v}` : String(v))
  }
  walk(fields, '')
  return parts.join(' · ')
}

async function request<T>(path: string, init: RequestInit & { signal?: AbortSignal } = {}): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
    })
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err
    throw new ApiError('Cannot reach the routing service. Check your connection and try again.', 0)
  }
  const text = await res.text()
  let body: unknown = null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    body = null
  }
  if (!res.ok) {
    const b = (body ?? {}) as Record<string, unknown>
    if (res.status === 429) throw new ApiError('Too many requests. Give it a few seconds and try again.', 429)
    if (typeof b.detail === 'string' && b.error === 'upstream') throw new ApiError(b.detail, res.status)
    throw new ApiError(flatten(b) || `Request failed (${res.status})`, res.status, b)
  }
  return body as T
}

export const api = {
  geocode: (q: string, signal?: AbortSignal) =>
    request<{ results: Place[] }>(`/api/geocode?q=${encodeURIComponent(q)}&limit=6`, { signal }).then((r) => r.results),

  plan: (body: PlanRequest, signal?: AbortSignal) =>
    request<PlanResponse>('/api/plan', { method: 'POST', body: JSON.stringify(body), signal }),

  heatmap: (body: { departure: string; load_lb: number; routes: Array<Array<[number, number]>> }, signal?: AbortSignal) =>
    request<HeatmapResponse>('/api/heatmap', { method: 'POST', body: JSON.stringify(body), signal }),
}
