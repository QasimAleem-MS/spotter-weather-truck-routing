import { useState } from 'react'
import type { PlanResponse } from '../../api/types'
import { formatDayTime, formatLb, tzAbbr } from '../../lib/format'
import { RULES } from '../../lib/risk'
import { feedBadges, otherWarnings } from '../../lib/roadFeeds'
import { useStore } from '../../state/store'
import { RouteCard } from './RouteCard'

export function TripSummary({ plan }: { plan: PlanResponse }) {
  const openForm = useStore((s) => s.openForm)
  return (
    <div className="trip-summary">
      <div className="ts-route">
        <span className="place-marker is-origin" aria-hidden="true" />
        <span className="ts-place">{plan.origin.name}</span>
        <span className="ts-arrow" aria-hidden="true">
          →
        </span>
        <span className="place-marker is-dest" aria-hidden="true" />
        <span className="ts-place">{plan.destination.name}</span>
      </div>
      <div className="ts-meta mono">
        <span>
          {formatDayTime(plan.departure, plan.timezone)} {tzAbbr(plan.timezone, new Date(plan.departure))}
        </span>
        <span>{formatLb(plan.load_lb)}</span>
        <span>every {plan.interval_mi} mi</span>
      </div>
      <button type="button" className="btn-ghost sm" onClick={() => openForm(true)}>
        Edit trip
      </button>
    </div>
  )
}

export function Recommendation({ plan }: { plan: PlanResponse }) {
  const [open, setOpen] = useState(false)
  const rec = plan.recommendation
  const best = plan.routes.find((r) => r.id === rec.route_id)!
  return (
    <section className={`reco ${best.stats.unsafe ? 'is-unsafe' : ''}`} aria-labelledby="reco-h">
      <div className="reco-eyebrow">Why {best.name}</div>
      <h2 id="reco-h" className="reco-h">
        {rec.headline}
      </h2>
      <ul className="reco-list">
        {rec.reasons.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>
      {rec.tradeoff && (
        <p className="reco-tradeoff">
          <strong>Trade-off</strong> {rec.tradeoff}
        </p>
      )}
      <button type="button" className="reco-more" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {open ? 'Hide' : 'How'} routes are scored
      </button>
      {open && (
        <div className="rules">
          <ol className="rules-order">
            {rec.criteria.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ol>
          <table className="rules-table">
            <thead>
              <tr>
                <th />
                <th>Wind</th>
                <th>Rain</th>
                <th>Snow</th>
              </tr>
            </thead>
            <tbody>
              {RULES.wind.map(([level], i) => (
                <tr key={level}>
                  <th className={`r-text-${['low', 'moderate', 'high', 'severe', 'no_travel'][i]}`}>{level}</th>
                  <td>{RULES.wind[i][1]}</td>
                  <td>{RULES.rain[i][1]}</td>
                  <td>{RULES.snow[i][1]}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="rules-note">
            Load rules: 55+ mph is No Travel for any load. 45 to 54 mph over 30,000 lb is No Travel. 35 to 44 mph over
            40,000 lb is Severe. Checkpoint risk is the worst of wind, rain and snow. Each checkpoint covers the road
            halfway to its neighbours. Truck time is OSRM car time × {plan.truck_speed_factor}.
          </p>
        </div>
      )}
    </section>
  )
}

export function RouteList({ plan }: { plan: PlanResponse }) {
  const ordered = [...plan.routes].sort((a, b) => a.rank - b.rank)
  return (
    <section className="route-list" aria-label="Route options">
      {ordered.map((r, i) => (
        <RouteCard key={r.id} route={r} tz={plan.timezone} index={i} />
      ))}
      <RoadFeedsNote plan={plan} />
      {otherWarnings(plan).map((w) => (
        <p key={w} className="warn-note">
          {w}
        </p>
      ))}
    </section>
  )
}

/** Source badges for the Pakistan road feeds, with a plain note when one is
 *  unavailable or out of date. Renders nothing outside Pakistan. */
export function RoadFeedsNote({ plan }: { plan: PlanResponse }) {
  const badges = feedBadges(plan)
  if (!badges.length) return null
  return (
    <div className="feeds" aria-label="Pakistan road feeds">
      <div className="feeds-badges">
        {badges.map((b) => (
          <span key={b.key} className={`feed-badge is-${b.status}`} title={b.detail}>
            <span className="feed-dot" aria-hidden="true" />
            {b.label}
            <small>{b.state}</small>
          </span>
        ))}
      </div>
      <ul className="feeds-notes">
        {badges.map((b) => (
          <li key={b.key} className={`is-${b.status}`}>
            {b.detail}
          </li>
        ))}
      </ul>
    </div>
  )
}
