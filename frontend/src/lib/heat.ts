import type { HeatMetric } from '../api/types'
import { RISK_RGB } from './risk'

type Stop = [value: number, rgba: [number, number, number, number]]

const a = (rgb: [number, number, number], alpha: number): [number, number, number, number] => [...rgb, alpha]

/**
 * Colour ramps are aligned to the risk thresholds: a wind cell turns amber
 * exactly at 25 mph (Moderate), orange at 35 (High) and so on, so the heatmap
 * reads in the same language as the route colours.
 */
export const RAMPS: Record<HeatMetric, { max: number; unit: string; label: string; stops: Stop[]; ticks: number[] }> = {
  risk: {
    max: 4,
    unit: '',
    label: 'Combined risk (with load rules)',
    ticks: [0, 1, 2, 3, 4],
    stops: [
      [0, a(RISK_RGB.low, 0.035)],
      [0.5, a(RISK_RGB.low, 0.12)],
      [1, a(RISK_RGB.moderate, 0.42)],
      [2, a(RISK_RGB.high, 0.55)],
      [3, a(RISK_RGB.severe, 0.66)],
      [4, a(RISK_RGB.no_travel, 0.78)],
    ],
  },
  wind: {
    max: 65,
    unit: 'mph',
    label: 'Sustained wind',
    ticks: [0, 25, 35, 45, 55],
    stops: [
      [0, [90, 200, 250, 0]],
      [8, [90, 200, 250, 0.08]],
      [18, [90, 200, 250, 0.28]],
      [25, a(RISK_RGB.moderate, 0.48)],
      [35, a(RISK_RGB.high, 0.58)],
      [45, a(RISK_RGB.severe, 0.68)],
      [55, a(RISK_RGB.no_travel, 0.8)],
      [65, a(RISK_RGB.no_travel, 0.88)],
    ],
  },
  precip: {
    max: 1.2,
    unit: 'in/hr',
    label: 'Rain rate',
    ticks: [0, 0.1, 0.25, 0.5, 1],
    stops: [
      [0, [70, 150, 255, 0]],
      [0.005, [70, 150, 255, 0.12]],
      [0.04, [70, 150, 255, 0.4]],
      [0.1, a(RISK_RGB.moderate, 0.52)],
      [0.25, a(RISK_RGB.high, 0.6)],
      [0.5, a(RISK_RGB.severe, 0.7)],
      [1.0, a(RISK_RGB.no_travel, 0.82)],
      [1.2, a(RISK_RGB.no_travel, 0.88)],
    ],
  },
  snow: {
    max: 3.5,
    unit: 'in/hr',
    label: 'Snowfall rate',
    ticks: [0, 0.5, 1, 2, 3],
    stops: [
      [0, [220, 235, 255, 0]],
      [0.02, [220, 235, 255, 0.16]],
      [0.2, [220, 235, 255, 0.42]],
      [0.5, a(RISK_RGB.moderate, 0.52)],
      [1, a(RISK_RGB.high, 0.6)],
      [2, a(RISK_RGB.severe, 0.7)],
      [3, a(RISK_RGB.no_travel, 0.82)],
      [3.5, a(RISK_RGB.no_travel, 0.88)],
    ],
  },
}

export const LUT_SIZE = 256

/** Pre-baked RGBA lookup tables (alpha already 0..255) for the hot loop. */
export function buildLut(metric: HeatMetric): Uint8ClampedArray {
  const { stops, max } = RAMPS[metric]
  const lut = new Uint8ClampedArray(LUT_SIZE * 4)
  for (let i = 0; i < LUT_SIZE; i++) {
    const v = (i / (LUT_SIZE - 1)) * max
    let k = 0
    while (k < stops.length - 2 && v > stops[k + 1][0]) k++
    const [v0, c0] = stops[k]
    const [v1, c1] = stops[k + 1]
    const t = v1 === v0 ? 0 : Math.min(1, Math.max(0, (v - v0) / (v1 - v0)))
    lut[i * 4] = c0[0] + (c1[0] - c0[0]) * t
    lut[i * 4 + 1] = c0[1] + (c1[1] - c0[1]) * t
    lut[i * 4 + 2] = c0[2] + (c1[2] - c0[2]) * t
    lut[i * 4 + 3] = (c0[3] + (c1[3] - c0[3]) * t) * 255
  }
  return lut
}

export function rampCss(metric: HeatMetric): string {
  const { stops, max } = RAMPS[metric]
  const parts = stops.map(([v, c]) => `rgba(${c[0]},${c[1]},${c[2]},${Math.max(c[3], 0.12)}) ${((v / max) * 100).toFixed(1)}%`)
  return `linear-gradient(90deg, ${parts.join(', ')})`
}
