import { useEffect, useState } from 'react'
import { TimeDock } from './components/dock/TimeDock'
import { MapView } from './components/map/MapView'
import { fitRoutes } from './components/map/registry'
import { Panel } from './components/panel/Panel'
import { usePlayback, useShortcuts } from './hooks/useAppEffects'
import { RISK_LABEL, RISK_ORDER } from './lib/risk'
import { useStore } from './state/store'

function RiskLegend() {
  return (
    <div className="risk-legend" aria-label="Risk colour scale">
      {RISK_ORDER.map((k) => (
        <span key={k} className="rl-item">
          <i className={`rl-sw r-bg-${k}`} />
          {RISK_LABEL[k]}
        </span>
      ))}
    </div>
  )
}

const SHORTCUTS: Array<[string, string]> = [
  ['Space', 'Play / pause forecast'],
  ['← →', 'Step 1 hour (Shift: 6 h)'],
  ['1 2 3', 'Select route by rank'],
  ['M', 'Cycle heatmap metric'],
  ['H', 'Show / hide heatmap'],
]

function MapToolbar() {
  const hasPlan = useStore((s) => !!s.plan)
  const [help, setHelp] = useState(false)
  return (
    <div className="map-toolbar">
      <RiskLegend />
      {hasPlan && (
        <button type="button" className="tool" onClick={fitRoutes} title="Fit all routes">
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4" />
          </svg>
          <span className="sr-only">Fit all routes</span>
        </button>
      )}
      <button
        type="button"
        className="tool"
        aria-expanded={help}
        onClick={() => setHelp((h) => !h)}
        title="Keyboard shortcuts"
      >
        ?<span className="sr-only">Keyboard shortcuts</span>
      </button>
      {help && (
        <div className="shortcuts" role="dialog" aria-label="Keyboard shortcuts">
          {SHORTCUTS.map(([k, v]) => (
            <div key={k}>
              <kbd>{k}</kbd>
              <span>{v}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function LoadingBar() {
  const loading = useStore((s) => s.status === 'loading' || s.heatStatus === 'loading')
  return <div className={`loading-bar ${loading ? 'is-on' : ''}`} aria-hidden="true" />
}

export default function App() {
  usePlayback()
  useShortcuts()
  const hasPlan = useStore((s) => !!s.plan)
  const plan = useStore((s) => s.plan)
  // On phones the map sits above the panel: bring it into view for a new plan.
  useEffect(() => {
    if (plan && window.matchMedia('(max-width: 860px)').matches) window.scrollTo({ top: 0, behavior: 'smooth' })
  }, [plan])
  return (
    <div className={`app ${hasPlan ? 'has-plan' : ''}`}>
      <div className="stage">
        <MapView />
        <LoadingBar />
        <MapToolbar />
        <TimeDock />
      </div>
      <Panel />
    </div>
  )
}
