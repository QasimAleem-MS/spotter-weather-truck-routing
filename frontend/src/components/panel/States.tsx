import { useEffect, useState } from 'react'
import { DEMO_TRIPS } from '../../lib/demoTrips'
import { useStore } from '../../state/store'

export function DemoTrips({ compact = false }: { compact?: boolean }) {
  const loadDemo = useStore((s) => s.loadDemo)
  const loading = useStore((s) => s.status === 'loading')
  return (
    <section className={`demos ${compact ? 'is-compact' : ''}`} aria-label="Demo trips">
      <div className="section-label">One-click demo trips</div>
      <div className="demo-grid">
        {DEMO_TRIPS.map((d) => (
          <button key={d.id} type="button" className="demo" onClick={() => loadDemo(d)} disabled={loading}>
            <span className="demo-title">{d.title}</span>
            {!compact && <span className="demo-blurb">{d.blurb}</span>}
          </button>
        ))}
      </div>
    </section>
  )
}

const STAGES = [
  'Requesting route options from OSRM',
  'Placing weather checkpoints along each route',
  'Reading the hourly forecast at each ETA',
  'Scoring wind, rain, snow and load rules',
  'Ranking routes',
]

export function PlanningSkeleton() {
  const [stage, setStage] = useState(0)
  useEffect(() => {
    const t = window.setInterval(() => setStage((s) => Math.min(STAGES.length - 1, s + 1)), 1100)
    return () => window.clearInterval(t)
  }, [])
  return (
    <div className="skeleton-wrap" aria-live="polite" aria-busy="true">
      <ol className="stages">
        {STAGES.map((s, i) => (
          <li key={s} className={i < stage ? 'is-done' : i === stage ? 'is-now' : ''}>
            {s}
          </li>
        ))}
      </ol>
      {[0, 1, 2].map((i) => (
        <div key={i} className="sk-card" style={{ animationDelay: `${i * 120}ms` }}>
          <div className="sk-line w40" />
          <div className="sk-line w80" />
          <div className="sk-line w100 thin" />
        </div>
      ))}
    </div>
  )
}

export function ErrorCard() {
  const error = useStore((s) => s.error)
  const runPlan = useStore((s) => s.runPlan)
  if (!error) return null
  return (
    <div className="error-card" role="alert">
      <div className="error-title">Could not plan this trip</div>
      <p>{error}</p>
      <button type="button" className="btn-ghost sm" onClick={() => void runPlan()}>
        Try again
      </button>
    </div>
  )
}

export function EmptyIntro() {
  return (
    <div className="intro">
      <h1 className="intro-h">Pick the route the weather will let you drive.</h1>
      <p className="intro-p">
        Three route options, the forecast at the hour your truck actually reaches each checkpoint, and the load rules
        applied for you.
      </p>
    </div>
  )
}
