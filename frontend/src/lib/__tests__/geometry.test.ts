import { describe, expect, it } from 'vitest'
import type { GeometryPoint, RouteOption, Segment } from '../../api/types'
import { corridor, mergeRuns, positionAtHour, sliceByMiles } from '../geometry'

// Straight line north: 1 vertex per 10 miles, 1 hour per 50 miles.
const geom: GeometryPoint[] = Array.from({ length: 11 }, (_, i) => [i, 0, i * 10, i * 0.2])
const route = { geometry: geom, duration_s: 7200 } as unknown as RouteOption

describe('sliceByMiles', () => {
  it('interpolates both ends and keeps inner vertices', () => {
    const pts = sliceByMiles(geom, 15, 35)
    expect(pts[0]).toEqual([1.5, 0])
    expect(pts.slice(1, -1)).toEqual([
      [2, 0],
      [3, 0],
    ])
    expect(pts[pts.length - 1]).toEqual([3.5, 0])
  })

  it('clamps to the route', () => {
    expect(sliceByMiles(geom, -5, 500).at(-1)).toEqual([10, 0])
  })
})

describe('positionAtHour', () => {
  it('follows elapsed time along the line', () => {
    expect(positionAtHour(route, 1)[0]).toBeCloseTo(5)
    expect(positionAtHour(route, 0)).toEqual([0, 0])
    expect(positionAtHour(route, 99)).toEqual([10, 0])
  })
})

describe('mergeRuns', () => {
  it('joins consecutive segments with the same level', () => {
    const seg = (a: number, b: number, level: Segment['level']): Segment => ({
      start_mi: a,
      end_mi: b,
      start_h: a / 50,
      end_h: b / 50,
      level,
      checkpoint: 0,
    })
    const runs = mergeRuns([seg(0, 10, 'low'), seg(10, 20, 'low'), seg(20, 30, 'high'), seg(30, 40, 'low')])
    expect(runs.map((r) => [r.start_mi, r.end_mi, r.level])).toEqual([
      [0, 20, 'low'],
      [20, 30, 'high'],
      [30, 40, 'low'],
    ])
    expect(runs[0].end_h).toBeCloseTo(0.4)
  })
})

describe('corridor', () => {
  it('down-samples but keeps both endpoints', () => {
    const c = corridor(route, 4)
    expect(c).toHaveLength(4)
    expect(c[0]).toEqual([0, 0])
    expect(c[3]).toEqual([10, 0])
  })
})
