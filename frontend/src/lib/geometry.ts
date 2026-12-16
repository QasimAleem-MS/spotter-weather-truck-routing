import type { GeometryPoint, RouteOption, Segment } from '../api/types'

type LatLng = [number, number]

function lerp(a: number, b: number, t: number) {
  return a + (b - a) * t
}

/** First index i with geom[i][key] >= value (binary search). */
function lowerBound(geom: GeometryPoint[], key: 2 | 3, value: number): number {
  let lo = 0
  let hi = geom.length - 1
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (geom[mid][key] < value) lo = mid + 1
    else hi = mid
  }
  return lo
}

function pointAt(geom: GeometryPoint[], key: 2 | 3, value: number): LatLng {
  if (value <= geom[0][key]) return [geom[0][0], geom[0][1]]
  const last = geom[geom.length - 1]
  if (value >= last[key]) return [last[0], last[1]]
  const i = lowerBound(geom, key, value)
  const a = geom[i - 1]
  const b = geom[i]
  const span = b[key] - a[key]
  const t = span > 0 ? (value - a[key]) / span : 0
  return [lerp(a[0], b[0], t), lerp(a[1], b[1], t)]
}

/** Polyline between two mileposts, with interpolated end points. */
export function sliceByMiles(geom: GeometryPoint[], startMi: number, endMi: number): LatLng[] {
  const out: LatLng[] = [pointAt(geom, 2, startMi)]
  for (let i = lowerBound(geom, 2, startMi); i < geom.length && geom[i][2] < endMi; i++) {
    if (geom[i][2] > startMi) out.push([geom[i][0], geom[i][1]])
  }
  out.push(pointAt(geom, 2, endMi))
  return out
}

/** Truck position after ``hours`` of driving (clamped to the trip). */
export function positionAtHour(route: RouteOption, hours: number): LatLng {
  return pointAt(route.geometry, 3, hours)
}

export function tripHours(route: RouteOption): number {
  return route.duration_s / 3600
}

/** Down-sample a route for the heatmap request (keeps the body small). */
export function corridor(route: RouteOption, maxPoints = 220): LatLng[] {
  const g = route.geometry
  if (g.length <= maxPoints) return g.map((p) => [p[0], p[1]])
  const step = (g.length - 1) / (maxPoints - 1)
  return Array.from({ length: maxPoints }, (_, i) => {
    const p = g[Math.round(i * step)]
    return [p[0], p[1]] as LatLng
  })
}

/** Merge consecutive segments with the same risk level into one run, so the
 *  map draws a few polylines per route instead of one per checkpoint and the
 *  timeline has no hairline seams. */
export function mergeRuns(segments: Segment[]): Segment[] {
  const out: Segment[] = []
  for (const s of segments) {
    const last = out[out.length - 1]
    if (last && last.level === s.level && Math.abs(last.end_mi - s.start_mi) < 1e-6) {
      out[out.length - 1] = { ...last, end_mi: s.end_mi, end_h: s.end_h }
    } else {
      out.push({ ...s })
    }
  }
  return out
}
