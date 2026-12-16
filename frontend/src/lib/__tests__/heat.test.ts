import { describe, expect, it } from 'vitest'
import { buildLut, LUT_SIZE, RAMPS } from '../heat'
import { RISK_RGB } from '../risk'

function colourAt(metric: keyof typeof RAMPS, value: number) {
  const lut = buildLut(metric)
  const i = Math.round((value / RAMPS[metric].max) * (LUT_SIZE - 1)) * 4
  return [lut[i], lut[i + 1], lut[i + 2]]
}

describe('heat ramps are aligned to the risk thresholds', () => {
  it.each([
    ['wind', 25, RISK_RGB.moderate],
    ['wind', 45, RISK_RGB.severe],
    ['precip', 0.5, RISK_RGB.severe],
    ['snow', 3, RISK_RGB.no_travel],
    ['risk', 2, RISK_RGB.high],
  ] as const)('%s at %s uses the matching risk colour', (metric, value, rgb) => {
    const c = colourAt(metric, value)
    c.forEach((v, k) => expect(Math.abs(v - rgb[k])).toBeLessThanOrEqual(8))
  })

  it('calm conditions are nearly transparent', () => {
    const lut = buildLut('wind')
    expect(lut[3]).toBe(0)
  })
})
