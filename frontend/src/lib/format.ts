const fmtCache = new Map<string, Intl.DateTimeFormat>()

function fmt(tz: string, opts: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = tz + JSON.stringify(opts)
  let f = fmtCache.get(key)
  if (!f) {
    f = new Intl.DateTimeFormat('en-US', { timeZone: tz, ...opts })
    fmtCache.set(key, f)
  }
  return f
}

/** "Wed 14:20 CST" in the trip's (origin) timezone. */
export function formatEta(iso: string | Date, tz: string, withDay = true): string {
  const d = typeof iso === 'string' ? new Date(iso) : iso
  return fmt(tz, {
    weekday: withDay ? 'short' : undefined,
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
    timeZoneName: 'short',
  }).format(d).replace(',', '')
}

export function formatDayTime(iso: string | Date, tz: string): string {
  const d = typeof iso === 'string' ? new Date(iso) : iso
  return fmt(tz, { weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })
    .format(d)
    .replace(',', '')
}

export function tzAbbr(tz: string, at: Date = new Date()): string {
  const part = fmt(tz, { timeZoneName: 'short' })
    .formatToParts(at)
    .find((p) => p.type === 'timeZoneName')
  return part?.value ?? tz
}

export function formatHours(h: number): string {
  const total = Math.round(h * 60)
  const hh = Math.floor(total / 60)
  const mm = total % 60
  return `${hh}h ${String(mm).padStart(2, '0')}m`
}

export function formatMiles(mi: number): string {
  return mi >= 100 ? `${Math.round(mi).toLocaleString('en-US')}` : mi.toFixed(mi < 10 && mi % 1 ? 1 : 0)
}

export const formatLb = (lb: number) => `${Math.round(lb).toLocaleString('en-US')} lb`

export const num = (v: number | null | undefined, digits = 0, fallback = '–') =>
  v == null || Number.isNaN(v) ? fallback : v.toFixed(digits)

/** Default departure: tomorrow 06:00, as a naive local string for <input type=datetime-local>. */
export function defaultDeparture(now = new Date()): string {
  const d = new Date(now)
  d.setDate(d.getDate() + 1)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T06:00`
}

/** "18:30" in the trip timezone. */
export function formatClock(d: Date, tz: string): string {
  return fmt(tz, { hour: '2-digit', minute: '2-digit', hour12: false }).format(d)
}
