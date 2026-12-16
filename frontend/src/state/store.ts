import { create } from 'zustand'
import { api, ApiError } from '../api/client'
import type { HeatMetric, HeatmapResponse, Place, PlanResponse } from '../api/types'
import type { DemoTrip } from '../lib/demoTrips'
import { defaultDeparture } from '../lib/format'
import { corridor } from '../lib/geometry'

export type Interval = 10 | 25 | 50
type Status = 'idle' | 'loading' | 'ready' | 'error'

export interface TripForm {
  origin: Place | null
  destination: Place | null
  departure: string
  load_lb: number
  interval_mi: Interval
}

interface FocusRequest {
  routeId: string
  index: number
  nonce: number
}

export interface AppState {
  form: TripForm
  status: Status
  error: string | null
  fieldErrors: Record<string, string>
  plan: PlanResponse | null
  selectedId: string | null
  hoveredId: string | null

  heat: HeatmapResponse | null
  heatStatus: Status
  heatError: string | null
  heatVisible: boolean
  metric: HeatMetric

  hour: number
  playing: boolean
  focus: FocusRequest | null
  formOpen: boolean

  setForm: (patch: Partial<TripForm>) => void
  swap: () => void
  runPlan: () => Promise<void>
  loadDemo: (demo: DemoTrip) => void
  select: (id: string) => void
  hover: (id: string | null) => void
  setHour: (h: number) => void
  setPlaying: (p: boolean) => void
  setMetric: (m: HeatMetric) => void
  toggleHeat: () => void
  focusCheckpoint: (routeId: string, index: number) => void
  openForm: (open: boolean) => void
}

export const MAX_HOUR = 48
let planAbort: AbortController | null = null
let heatAbort: AbortController | null = null

export const useStore = create<AppState>((set, get) => ({
  form: { origin: null, destination: null, departure: defaultDeparture(), load_lb: 42000, interval_mi: 25 },
  status: 'idle',
  error: null,
  fieldErrors: {},
  plan: null,
  selectedId: null,
  hoveredId: null,

  heat: null,
  heatStatus: 'idle',
  heatError: null,
  heatVisible: true,
  metric: 'risk',

  hour: 0,
  playing: false,
  focus: null,
  formOpen: true,

  setForm: (patch) => set((s) => ({ form: { ...s.form, ...patch }, fieldErrors: {} })),
  swap: () => set((s) => ({ form: { ...s.form, origin: s.form.destination, destination: s.form.origin } })),

  runPlan: async () => {
    const { form } = get()
    const fieldErrors: Record<string, string> = {}
    if (!form.origin) fieldErrors.origin = 'Pick an origin from the list'
    if (!form.destination) fieldErrors.destination = 'Pick a destination from the list'
    if (!form.departure) fieldErrors.departure = 'Set a departure time'
    if (!(form.load_lb >= 0 && form.load_lb <= 200000)) fieldErrors.load_lb = 'Load must be 0 to 200,000 lb'
    if (Object.keys(fieldErrors).length) {
      set({ fieldErrors })
      return
    }
    planAbort?.abort()
    heatAbort?.abort()
    const ctrl = new AbortController()
    planAbort = ctrl
    set({ status: 'loading', error: null, heat: null, heatStatus: 'idle', playing: false, hoveredId: null })
    try {
      const plan = await api.plan(
        {
          origin: { name: form.origin!.label, lat: form.origin!.lat, lon: form.origin!.lon },
          destination: { name: form.destination!.label, lat: form.destination!.lat, lon: form.destination!.lon },
          departure: form.departure,
          load_lb: form.load_lb,
          interval_mi: form.interval_mi,
        },
        ctrl.signal,
      )
      if (ctrl.signal.aborted) return
      set({ plan, status: 'ready', selectedId: plan.recommendation.route_id, hour: 0, formOpen: false })
      void loadHeat(plan)
    } catch (err) {
      if ((err as Error).name === 'AbortError') return
      const e = err as ApiError
      const fe: Record<string, string> = {}
      if (e.fields && typeof e.fields === 'object') {
        for (const [k, v] of Object.entries(e.fields)) fe[k] = Array.isArray(v) ? String(v[0]) : JSON.stringify(v)
      }
      set({ status: 'error', error: e.message, fieldErrors: fe, formOpen: true })
    }
  },

  loadDemo: (demo) => {
    set((s) => ({
      form: {
        ...s.form,
        origin: demo.origin,
        destination: demo.destination,
        load_lb: demo.load_lb,
        interval_mi: demo.interval_mi,
        departure: defaultDeparture(),
      },
      fieldErrors: {},
    }))
    void get().runPlan()
  },

  select: (id) => set({ selectedId: id }),
  hover: (id) => set({ hoveredId: id }),
  setHour: (h) => set({ hour: Math.max(0, Math.min(MAX_HOUR, h)) }),
  setPlaying: (p) => set({ playing: p }),
  setMetric: (m) => set({ metric: m, heatVisible: true }),
  toggleHeat: () => set((s) => ({ heatVisible: !s.heatVisible })),
  focusCheckpoint: (routeId, index) => {
    const route = get().plan?.routes.find((r) => r.id === routeId)
    const cp = route?.checkpoints[index]
    set((s) => ({
      selectedId: routeId,
      focus: { routeId, index, nonce: (s.focus?.nonce ?? 0) + 1 },
      hour: cp ? Math.min(MAX_HOUR, cp.hours) : s.hour,
      playing: false,
    }))
  },
  openForm: (open) => set({ formOpen: open }),
}))

let heatRetry: number | undefined

async function loadHeat(plan: PlanResponse, attempt = 0) {
  window.clearTimeout(heatRetry)
  heatAbort?.abort()
  const ctrl = new AbortController()
  heatAbort = ctrl
  useStore.setState({ heatStatus: 'loading', heatError: null })
  try {
    const heat = await api.heatmap(
      { departure: plan.departure, load_lb: plan.load_lb, routes: plan.routes.map((r) => corridor(r)) },
      ctrl.signal,
    )
    if (!ctrl.signal.aborted) useStore.setState({ heat, heatStatus: 'ready' })
  } catch (err) {
    if ((err as Error).name === 'AbortError') return
    useStore.setState({ heatStatus: 'error', heatError: (err as Error).message })
    // The free weather API has a per-minute quota: retry once it has reset.
    if (err instanceof ApiError && err.status === 503 && attempt === 0) {
      heatRetry = window.setTimeout(() => {
        if (useStore.getState().plan === plan) void loadHeat(plan, 1)
      }, 45_000)
    }
  }
}

export const retryHeat = () => {
  const plan = useStore.getState().plan
  if (plan) void loadHeat(plan)
}

export const selectedRoute = (s: AppState) => s.plan?.routes.find((r) => r.id === s.selectedId) ?? null
