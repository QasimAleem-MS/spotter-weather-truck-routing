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
  /** 'fog' (PMD fog bulletin) and 'road' (NHMP advisory) appear only on routes in Pakistan. */
  drivers: Array<'wind' | 'rain' | 'snow' | 'fog' | 'road'>
  reasons: string[]
  data_complete: boolean
  /** Weather-only level, present when a road feed raised the checkpoint. */
  weather_level?: RiskKey
}

/** PMD fog for the 3-hour window containing a checkpoint's ETA (Pakistan only). */
export interface CheckpointFog {
  level: 'Shallow' | 'Moderate' | 'Dense'
  risk: RiskKey
  road: string
  sector: string
  window: string
}

export interface CheckpointRoad {
  fog: CheckpointFog | null
  advisories: Array<{ id: string; kind: RoadAlertKind; level: RiskKey; warning: boolean; label: string; road: string }>
}

export type RoadAlertKind = 'closure' | 'diversion' | 'contraflow' | 'partial' | 'works' | 'fog' | 'info'

/** An NHMP travel advisory that lies on a route at its ETA. */
export interface RoadAlert {
  id: string
  source: 'NHMP'
  kind: RoadAlertKind
  /** Risk floor it sets; 'low' for warnings and notices. */
  level: RiskKey
  /** Shown as a warning (closure, diversion, contraflow, lane closure, road works). */
  warning: boolean
  label: string
  title: string
  message: string
  road: string
  carriageway: string | null
  start_mi: number
  end_mi: number
  eta: string
  expires: string | null
  checkpoints: number[]
}

export interface FogSector {
  road: string
  sector: string
  start_mi: number
  end_mi: number
  peak: string
  checkpoints: number[]
}

export type FeedStatus = 'ok' | 'cached' | 'stale' | 'unavailable'

export interface RoadFeedState {
  name: string
  status: FeedStatus
  detail: string
  fetched_at: string | null
  issued: string | null
}

export interface RoadFeeds {
  region: 'PK'
  pmd_fog: RoadFeedState & { matched_sectors: string[]; fog_checkpoints: number; unmapped_sectors?: string[] }
  nhmp: RoadFeedState & { on_routes: number }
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
  road?: CheckpointRoad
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
  road_alerts?: RoadAlert[]
  fog_sectors?: FogSector[]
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
  /** Pakistan road feeds; absent for routes outside Pakistan. */
  road_feeds?: RoadFeeds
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
