import type { RouteOption } from '../../api/types'
import { formatEta, formatMiles } from '../../lib/format'
import { RISK_LABEL, RISK_ORDER } from '../../lib/risk'
import { alertTone, roadSummary } from '../../lib/roadFeeds'
import { useStore } from '../../state/store'

interface Props {
  route: RouteOption
  tz: string
  index: number
}

export function RiskBar({ route }: { route: RouteOption }) {
  const total = route.distance_mi || 1
  return (
    <div className="riskbar" aria-hidden="true">
      {RISK_ORDER.map((k) => {
        const mi = route.stats.miles[k]
        if (!mi) return null
        return <span key={k} className={`r-bg-${k}`} style={{ flexGrow: mi / total }} title={`${RISK_LABEL[k]} ${mi} mi`} />
      })}
    </div>
  )
}

export function RouteCard({ route, tz, index }: Props) {
  const selected = useStore((s) => s.selectedId === route.id)
  const select = useStore((s) => s.select)
  const hover = useStore((s) => s.hover)
  const st = route.stats
  const road = roadSummary(route)

  return (
    <button
      type="button"
      className={`route-card ${selected ? 'is-selected' : ''} ${route.recommended ? 'is-best' : ''} ${st.unsafe ? 'is-unsafe' : ''}`}
      onClick={() => select(route.id)}
      onMouseEnter={() => hover(route.id)}
      onMouseLeave={() => hover(null)}
      onFocus={() => hover(route.id)}
      onBlur={() => hover(null)}
      aria-pressed={selected}
      aria-label={`${route.name} via ${route.via}, ${formatMiles(route.distance_mi)} miles, ${route.duration_text}. ${route.recommended ? 'Recommended.' : route.verdict}`}
      style={{ animationDelay: `${index * 60}ms` }}
    >
      <div className="rc-head">
        <span className="rc-letter">{route.id}</span>
        <div className="rc-title">
          <span className="rc-name">{route.name}</span>
          <span className="rc-via">via {route.via}</span>
        </div>
        {route.recommended && <span className="badge-best">Recommended</span>}
        {st.unsafe && <span className="badge-unsafe">Unsafe</span>}
        <span className="rc-key" aria-hidden="true">
          {index + 1}
        </span>
      </div>

      <dl className="rc-stats">
        <div>
          <dt>Distance</dt>
          <dd>
            {formatMiles(route.distance_mi)}
            <small>mi</small>
          </dd>
        </div>
        <div>
          <dt>Truck time</dt>
          <dd>{route.duration_text}</dd>
        </div>
        <div className={st.severe_mi + st.no_travel_mi > 0 ? 'is-bad' : ''}>
          <dt>Severe+</dt>
          <dd>
            {formatMiles(st.severe_mi + st.no_travel_mi)}
            <small>mi</small>
          </dd>
        </div>
        <div className={st.high_mi > 0 ? 'is-warn' : ''}>
          <dt>High</dt>
          <dd>
            {formatMiles(st.high_mi)}
            <small>mi</small>
          </dd>
        </div>
        <div>
          <dt>Avg risk</dt>
          <dd>{st.avg_risk.toFixed(2)}</dd>
        </div>
      </dl>

      <RiskBar route={route} />

      <div className="rc-foot">
        <span className="rc-arrive">Arrive {formatEta(route.arrival, tz)}</span>
        {st.unsafe && <span className="rc-nt">{formatMiles(st.no_travel_mi)} mi No Travel</span>}
      </div>
      {(road.alerts || road.fogCheckpoints > 0) && (
        <div className="rc-road">
          {road.fogCheckpoints > 0 && (
            <span className={`rc-road-chip r-${road.fogLevel}`}>
              PMD fog · {road.fogCheckpoints} checkpoint{road.fogCheckpoints === 1 ? '' : 's'}
            </span>
          )}
          {road.alerts && <span className={`rc-road-chip r-${alertTone(road)}`}>NHMP · {road.alerts}</span>}
        </div>
      )}
      {!route.recommended && <p className="rc-verdict">{route.verdict}</p>}
    </button>
  )
}
