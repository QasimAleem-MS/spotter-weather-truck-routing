import type { PlanResponse, RiskKey, RoadAlert, RoadFeedState, RouteOption } from '../api/types'
import { RISK_ORDER } from './risk'

export interface FeedBadge {
  key: 'pmd' | 'nhmp'
  label: string
  status: RoadFeedState['status']
  /** Short state word shown on the badge. */
  state: string
  detail: string
}

const STATE_WORD: Record<RoadFeedState['status'], string> = {
  ok: 'live',
  cached: 'last good copy',
  stale: 'out of date',
  unavailable: 'unavailable',
}

/** Badges for the Pakistan road feeds, or [] when the trip is outside Pakistan. */
export function feedBadges(plan: PlanResponse): FeedBadge[] {
  const f = plan.road_feeds
  if (!f) return []
  return [
    { key: 'pmd', label: 'PMD fog', status: f.pmd_fog.status, state: STATE_WORD[f.pmd_fog.status], detail: f.pmd_fog.detail },
    { key: 'nhmp', label: 'NHMP advisory', status: f.nhmp.status, state: STATE_WORD[f.nhmp.status], detail: f.nhmp.detail },
  ]
}

/** Warnings minus the feed notes that the feed badges already show. */
export function otherWarnings(plan: PlanResponse): string[] {
  const shown = new Set(feedBadges(plan).map((b) => b.detail))
  return plan.warnings.filter((w) => !shown.has(w))
}

const KIND_WORD: Record<RoadAlert['kind'], [string, string]> = {
  closure: ['closure', 'closures'],
  diversion: ['diversion', 'diversions'],
  contraflow: ['contraflow', 'contraflows'],
  partial: ['partial closure', 'partial closures'],
  works: ['road works', 'road works'],
  fog: ['fog alert', 'fog alerts'],
  info: ['notice', 'notices'],
}

const KIND_ORDER: RoadAlert['kind'][] = ['closure', 'diversion', 'fog', 'contraflow', 'partial', 'works', 'info']

export interface RouteRoadSummary {
  /** e.g. "1 closure · 2 partial closures"; null when nothing is on the route. */
  alerts: string | null
  alertLevel: RiskKey
  /** Any alert that is a warning (even when it does not raise risk). */
  hasWarning: boolean
  /** Checkpoints whose risk was raised by PMD fog. */
  fogCheckpoints: number
  fogLevel: RiskKey
}

export function roadSummary(route: RouteOption): RouteRoadSummary {
  const alerts = route.road_alerts ?? []
  const counts = new Map<RoadAlert['kind'], number>()
  for (const a of alerts) counts.set(a.kind, (counts.get(a.kind) ?? 0) + 1)
  const parts = KIND_ORDER.filter((k) => counts.has(k)).map((k) => {
    const n = counts.get(k)!
    return `${n} ${KIND_WORD[k][n === 1 ? 0 : 1]}`
  })
  const worst = (levels: RiskKey[]) =>
    levels.reduce<RiskKey>((m, l) => (RISK_ORDER.indexOf(l) > RISK_ORDER.indexOf(m) ? l : m), 'low')
  const fogs = route.checkpoints.map((c) => c.road?.fog).filter((f) => f != null)
  return {
    alerts: parts.length ? parts.join(' · ') : null,
    alertLevel: worst(alerts.map((a) => a.level)),
    hasWarning: alerts.some((a) => a.warning),
    fogCheckpoints: fogs.length,
    fogLevel: worst(fogs.map((f) => f.risk)),
  }
}

/** Colour class for the route card's NHMP chip: the risk it sets, or amber for warnings. */
export function alertTone(s: RouteRoadSummary): RiskKey {
  return s.alertLevel === 'low' && s.hasWarning ? 'moderate' : s.alertLevel
}
