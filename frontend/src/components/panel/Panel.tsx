import { useStore } from '../../state/store'
import { Recommendation, RouteList, TripSummary } from './Results'
import { DemoTrips, EmptyIntro, ErrorCard, PlanningSkeleton } from './States'
import { TripForm } from './TripForm'

function Brand() {
  return (
    <header className="brand">
      <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden="true">
        <path d="M4 22c5-0 6-8 12-8s7 8 12 8" />
        <path d="M4 14c5 0 6-6 12-6s7 6 12 6" opacity=".45" />
        <circle cx="16" cy="14" r="2.4" />
      </svg>
      <div>
        <div className="brand-name">Stormline</div>
        <div className="brand-tag">Weather-aware truck routing</div>
      </div>
      <span className="brand-badge">Dispatch</span>
    </header>
  )
}

export function Panel() {
  const status = useStore((s) => s.status)
  const plan = useStore((s) => s.plan)
  const formOpen = useStore((s) => s.formOpen)

  const showForm = formOpen || !plan
  return (
    <aside className="panel" aria-label="Trip planner">
      <Brand />
      <div className="panel-scroll">
        {!plan && status !== 'loading' && <EmptyIntro />}
        {showForm ? <TripForm /> : plan && <TripSummary plan={plan} />}
        {status === 'error' && <ErrorCard />}
        {!plan && status !== 'loading' && <DemoTrips />}
        {status === 'loading' && <PlanningSkeleton />}
        {plan && status !== 'loading' && (
          <>
            <Recommendation plan={plan} />
            <RouteList plan={plan} />
            <DemoTrips compact />
          </>
        )}
      </div>
    </aside>
  )
}
