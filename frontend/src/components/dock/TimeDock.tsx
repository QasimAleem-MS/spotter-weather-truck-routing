import type { HeatMetric } from '../../api/types'
import { formatEta, formatHours } from '../../lib/format'
import { RAMPS, rampCss } from '../../lib/heat'
import { MAX_HOUR, retryHeat, selectedRoute, useStore } from '../../state/store'
import { Timeline } from './Timeline'

const METRICS: Array<{ key: HeatMetric; label: string }> = [
  { key: 'risk', label: 'Risk' },
  { key: 'wind', label: 'Wind' },
  { key: 'precip', label: 'Rain' },
  { key: 'snow', label: 'Snow' },
]

function Readout() {
  const hour = useStore((s) => s.hour)
  const plan = useStore((s) => s.plan)!
  const route = useStore(selectedRoute)
  const when = new Date(new Date(plan.departure).getTime() + hour * 3600e3)
  const trip = route ? route.duration_s / 3600 : 0
  const status = !route ? '' : hour >= trip ? 'Arrived' : `${route.name} at mile ${Math.round(milesAt(route, hour))}`
  return (
    <div className="readout" aria-live="off">
      <div className="readout-t mono">T+{formatHours(hour)}</div>
      <div className="readout-d">{formatEta(when, plan.timezone)}</div>
      <div className="readout-s">{status}</div>
    </div>
  )
}

function milesAt(route: NonNullable<ReturnType<typeof selectedRoute>>, hour: number): number {
  const g = route.geometry
  for (let i = 1; i < g.length; i++) {
    if (g[i][3] >= hour) {
      const a = g[i - 1]
      const b = g[i]
      const t = b[3] > a[3] ? (hour - a[3]) / (b[3] - a[3]) : 0
      return a[2] + (b[2] - a[2]) * t
    }
  }
  return route.distance_mi
}

function Legend({ metric }: { metric: HeatMetric }) {
  const r = RAMPS[metric]
  return (
    <div className="legend" aria-label={`${r.label} colour scale`}>
      <div className="legend-bar" style={{ background: rampCss(metric) }} />
      <div className="legend-ticks mono">
        {r.ticks.map((t) => (
          <span key={t} style={{ left: `${(t / r.max) * 100}%` }}>
            {metric === 'risk' ? ['L', 'M', 'H', 'S', 'NT'][t] : t}
          </span>
        ))}
      </div>
      <div className="legend-label">
        {r.label}
        {r.unit && <span> · {r.unit}</span>}
      </div>
    </div>
  )
}

function Scrubber() {
  const hour = useStore((s) => s.hour)
  const setHour = useStore((s) => s.setHour)
  const setPlaying = useStore((s) => s.setPlaying)
  const plan = useStore((s) => s.plan)!
  const when = new Date(new Date(plan.departure).getTime() + hour * 3600e3)
  return (
    <input
      className="scrubber"
      type="range"
      min={0}
      max={MAX_HOUR}
      step={0.25}
      value={hour}
      aria-label="Forecast hour after departure"
      aria-valuetext={`${formatHours(hour)} after departure, ${formatEta(when, plan.timezone)}`}
      onChange={(e) => {
        setPlaying(false)
        setHour(e.target.valueAsNumber)
      }}
    />
  )
}

export function TimeDock() {
  const plan = useStore((s) => s.plan)
  const playing = useStore((s) => s.playing)
  const setPlaying = useStore((s) => s.setPlaying)
  const metric = useStore((s) => s.metric)
  const setMetric = useStore((s) => s.setMetric)
  const heatStatus = useStore((s) => s.heatStatus)
  const heatError = useStore((s) => s.heatError)
  const heatVisible = useStore((s) => s.heatVisible)
  const toggleHeat = useStore((s) => s.toggleHeat)
  const heat = useStore((s) => s.heat)
  if (!plan) return null

  return (
    <section className="dock" aria-label="Forecast timeline">
      <div className="dock-top">
        <button
          type="button"
          className={`play ${playing ? 'is-on' : ''}`}
          onClick={() => setPlaying(!playing)}
          aria-label={playing ? 'Pause forecast animation' : 'Play forecast animation'}
          title="Play / pause (Space)"
        >
          {playing ? (
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <rect x="5" y="4" width="3.5" height="12" rx="1" />
              <rect x="11.5" y="4" width="3.5" height="12" rx="1" />
            </svg>
          ) : (
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="M6 4l10 6-10 6z" />
            </svg>
          )}
        </button>
        <Readout />
        <div className="dock-controls">
          <div className="seg sm" role="radiogroup" aria-label="Heatmap metric">
            {METRICS.map((m) => (
              <button
                key={m.key}
                type="button"
                role="radio"
                aria-checked={metric === m.key}
                className={metric === m.key && heatVisible ? 'is-on' : ''}
                onClick={() => setMetric(m.key)}
              >
                {m.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            className={`chip ${heatVisible ? 'is-on' : ''}`}
            onClick={toggleHeat}
            aria-pressed={heatVisible}
            title="Toggle heatmap (H)"
          >
            Heatmap
          </button>
          <Legend metric={metric} />
          <div className="heat-status mono">
            {heatStatus === 'loading' && (
              <>
                <span className="spinner" /> corridor forecast
              </>
            )}
            {heatStatus === 'error' && (
              <button type="button" className="link" onClick={retryHeat} title={heatError ?? ''}>
                Heatmap failed · retry
              </button>
            )}
            {heatStatus === 'ready' && heat && (
              <span title={`${heat.cells.length} grid cells, ~${heat.cell_km} km apart, ${heat.buffer_mi} mi buffer`}>
                {heat.cells.length} cells · {heat.cell_km} km
              </span>
            )}
          </div>
        </div>
      </div>
      <Scrubber />
      <Timeline plan={plan} />
    </section>
  )
}
