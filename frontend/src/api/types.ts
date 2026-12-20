// Mirrors the JSON produced by backend/routing/planner.py and heatmap.py.

export type RiskKey = 'low' | 'moderate' | 'high' | 'severe' | 'no_travel'

export interface Place {
  label: string
  name: string
  region: string
  country: string
  lat: number
  lon: number
  kind: string
}

export interface CheckpointWeather {
  wind_mph: number | null
  gust_mph: number | null
  rain_in: number | null
  snow_in: number | null
  temp_f: number | null
  weather_code: number | null
  /** Forecast provider for this checkpoint: Open-Meteo, or MET Norway as fallback. */
  source?: string | null
  wind_hour: string | null
  precip_hour: string | null
}

export interface CheckpointRisk {
  level: RiskKey
  label: string
  score: number
  wind: RiskKey
  rain: RiskKey
  snow: RiskKey
  load_rule: RiskKey | null
  drivers: Array<'wind' | 'rain' | 'snow'>
  reasons: string[]
  data_complete: boolean
}

export interface Checkpoint {
  index: number
  kind: 'origin' | 'checkpoint' | 'destination'
  mile: number
  lat: number
  lon: number
  eta: string
  hours: number
  weather: CheckpointWeather
  risk: CheckpointRisk
}

export interface Segment {
  start_mi: number
  end_mi: number
  start_h: number
  end_h: number
  level: RiskKey
  checkpoint: number
}

export interface RouteStats {
  miles: Record<RiskKey, number>
  no_travel_mi: number
  severe_mi: number
  high_mi: number
  avg_risk: number
  max_level: RiskKey
  unsafe: boolean
  incomplete_checkpoints: number
}

/** [lat, lon, mile, hoursFromDeparture] */
export type GeometryPoint = [number, number, number, number]

export interface RouteOption {
  id: string
  name: string
  via: string
  source: 'osrm' | 'osrm-via'
  distance_mi: number
  car_duration_s: number
  duration_s: number
  duration_text: string
  arrival: string
  stats: RouteStats
  geometry: GeometryPoint[]
  checkpoints: Checkpoint[]
  segments: Segment[]
  rank: number
  recommended: boolean
  verdict: string
}

export interface PlanResponse {
  origin: { name: string; lat: number; lon: number }
  destination: { name: string; lat: number; lon: number }
  departure: string
  timezone: string
  load_lb: number
  interval_mi: number
  truck_speed_factor: number
  routes: RouteOption[]
  recommendation: {
    route_id: string
    headline: string
    reasons: string[]
    criteria: string[]
    tradeoff: string | null
  }
  warnings: string[]
  weather_sources?: string[]
  generated_at: string
  elapsed_ms: number
}

export type HeatMetric = 'risk' | 'wind' | 'precip' | 'snow'

export interface HeatmapResponse {
  nx: number
  ny: number
  bounds: { north: number; south: number; west: number; east: number }
  cell_km: number
  buffer_mi: number
  cells: number[]
  start: string
  hours: number
  times: string[]
  metrics: Record<HeatMetric, Array<Array<number | null>>>
  weather_sources?: string[]
  /** True when fewer, larger cells were used because the fallback source answered. */
  reduced?: boolean
}

export interface PlanRequest {
  origin: { name: string; lat: number; lon: number }
  destination: { name: string; lat: number; lon: number }
  departure: string // naive local time at origin, e.g. 2026-12-17T06:00
  load_lb: number
  interval_mi: 10 | 25 | 50
}
