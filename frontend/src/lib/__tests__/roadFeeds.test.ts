import { describe, expect, it } from 'vitest'
import type { PlanResponse, RouteOption } from '../../api/types'
import { alertTone, feedBadges, otherWarnings, roadSummary } from '../roadFeeds'

const cp = (fog: null | { risk: 'moderate' | 'high' | 'severe' }) =>
  ({
    road: fog
      ? { fog: { level: 'Moderate', risk: fog.risk, road: 'M2', sector: 'Islamabad - Kallar Kahar', window: '5 AM - 8 AM PKT' }, advisories: [] }
      : { fog: null, advisories: [] },
  }) as unknown as RouteOption['checkpoints'][number]

const alert = (kind: string, level: string, warning = true) => ({ kind, level, warning }) as unknown as NonNullable<RouteOption['road_alerts']>[number]

describe('road feeds', () => {
  it('shows no badges for trips outside Pakistan', () => {
    const plan = { warnings: ['Only 2 distinct route(s) exist'] } as PlanResponse
    expect(feedBadges(plan)).toEqual([])
    expect(otherWarnings(plan)).toEqual(['Only 2 distinct route(s) exist'])
  })

  it('labels feed states and keeps feed notes out of the warning list', () => {
    const plan = {
      warnings: ['PMD fog update unavailable (HTTP 403); fog is not included in the risk.', 'Route B: NHMP reports M-9 closed'],
      road_feeds: {
        region: 'PK',
        pmd_fog: { name: 'PMD fog', status: 'unavailable', detail: 'PMD fog update unavailable (HTTP 403); fog is not included in the risk.', fetched_at: null, issued: null, matched_sectors: [], fog_checkpoints: 0 },
        nhmp: { name: 'NHMP advisory', status: 'ok', detail: 'NHMP advisories: 44 active nationwide.', fetched_at: null, issued: null, on_routes: 3 },
      },
    } as unknown as PlanResponse
    const b = feedBadges(plan)
    expect(b.map((x) => [x.label, x.state])).toEqual([
      ['PMD fog', 'unavailable'],
      ['NHMP advisory', 'live'],
    ])
    expect(otherWarnings(plan)).toEqual(['Route B: NHMP reports M-9 closed'])
  })

  it('summarises alerts and fog on a route', () => {
    const route = {
      road_alerts: [alert('partial', 'moderate'), alert('closure', 'no_travel'), alert('partial', 'moderate')],
      checkpoints: [cp(null), cp({ risk: 'high' }), cp({ risk: 'moderate' })],
    } as unknown as RouteOption
    const s = roadSummary(route)
    expect(s.alerts).toBe('1 closure · 2 partial closures')
    expect(s.alertLevel).toBe('no_travel')
    expect(s.fogCheckpoints).toBe(2)
    expect(s.fogLevel).toBe('high')
    expect(alertTone(s)).toBe('no_travel')
  })

  it('tints warnings that do not raise risk amber, and notices grey', () => {
    const warn = roadSummary({ road_alerts: [alert('contraflow', 'low')], checkpoints: [] } as unknown as RouteOption)
    expect(warn.alerts).toBe('1 contraflow')
    expect(alertTone(warn)).toBe('moderate')
    const note = roadSummary({ road_alerts: [alert('info', 'low', false)], checkpoints: [] } as unknown as RouteOption)
    expect(alertTone(note)).toBe('low')
  })

  it('is empty for routes without road data', () => {
    const s = roadSummary({ checkpoints: [] } as unknown as RouteOption)
    expect(s).toEqual({ alerts: null, alertLevel: 'low', hasWarning: false, fogCheckpoints: 0, fogLevel: 'low' })
  })
})
