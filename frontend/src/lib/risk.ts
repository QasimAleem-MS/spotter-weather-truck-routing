import type { RiskKey } from '../api/types'

export const RISK_ORDER: RiskKey[] = ['low', 'moderate', 'high', 'severe', 'no_travel']

export const RISK_LABEL: Record<RiskKey, string> = {
  low: 'Low',
  moderate: 'Moderate',
  high: 'High',
  severe: 'Severe',
  no_travel: 'No Travel',
}

/** Single source of truth for the risk scale. Mirrored in styles/tokens.css. */
export const RISK_COLOR: Record<RiskKey, string> = {
  low: '#2fd17a',
  moderate: '#f5c242',
  high: '#ff8a3d',
  severe: '#ff4757',
  no_travel: '#a259ff',
}

export const RISK_RGB: Record<RiskKey, [number, number, number]> = {
  low: [47, 209, 122],
  moderate: [245, 194, 66],
  high: [255, 138, 61],
  severe: [255, 71, 87],
  no_travel: [162, 89, 255],
}

export const riskFromScore = (s: number): RiskKey => RISK_ORDER[Math.max(0, Math.min(4, Math.round(s)))]

export const RULES = {
  wind: [
    ['Low', '< 25 mph'],
    ['Moderate', '25 to 34'],
    ['High', '35 to 44'],
    ['Severe', '45 to 54'],
    ['No Travel', '55 mph and up'],
  ],
  rain: [
    ['Low', '< 0.10 in/hr'],
    ['Moderate', '0.10 to < 0.25'],
    ['High', '0.25 to < 0.50'],
    ['Severe', '0.50 to 1.00'],
    ['No Travel', '> 1.00'],
  ],
  snow: [
    ['Low', '< 0.5 in/hr'],
    ['Moderate', '0.5 to < 1.0'],
    ['High', '1.0 to < 2.0'],
    ['Severe', '2.0 to 3.0'],
    ['No Travel', '> 3.0'],
  ],
} as const
