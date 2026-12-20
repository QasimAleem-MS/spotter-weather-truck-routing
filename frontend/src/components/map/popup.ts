import type { Checkpoint, RouteOption } from '../../api/types'
import { formatEta, formatHours, num } from '../../lib/format'
import { RISK_LABEL } from '../../lib/risk'

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`)

function factor(label: string, value: string, level: string, driving: boolean) {
  return `<div class="pp-f${driving ? ' is-driver' : ''}">
    <span class="pp-fl">${label}</span>
    <span class="pp-fv">${value}</span>
    <span class="pp-chip r-${level}">${RISK_LABEL[level as keyof typeof RISK_LABEL]}</span>
  </div>`
}

export function checkpointPopup(route: RouteOption, cp: Checkpoint, tz: string): string {
  const w = cp.weather
  const r = cp.risk
  const kind = cp.kind === 'origin' ? 'Origin' : cp.kind === 'destination' ? 'Destination' : `Checkpoint ${cp.index}`
  const gust = w.gust_mph != null ? ` <small>gust ${num(w.gust_mph)}</small>` : ''
  const windLevel = r.load_rule && r.load_rule !== r.wind ? r.load_rule : r.wind
  return `<div class="pp">
    <div class="pp-h">
      <span class="pp-route">${esc(route.name)}</span>
      <span class="pp-kind">${kind}</span>
    </div>
    <div class="pp-risk r-${r.level}">
      <span class="pp-dot"></span>${RISK_LABEL[r.level]}
    </div>
    <div class="pp-grid">
      <div><span>Mile</span><b>${num(cp.mile)}</b></div>
      <div><span>ETA</span><b>${formatEta(cp.eta, tz)}</b></div>
      <div><span>Elapsed</span><b>${formatHours(cp.hours)}</b></div>
      <div><span>Temp</span><b>${num(w.temp_f)}°F</b></div>
    </div>
    <div class="pp-factors">
      ${factor('Wind', `${num(w.wind_mph)} mph${gust}`, windLevel, r.drivers.includes('wind'))}
      ${factor('Rain', `${num(w.rain_in, 2)} in/hr`, r.rain, r.drivers.includes('rain'))}
      ${factor('Snow', `${num(w.snow_in, 2)} in/hr`, r.snow, r.drivers.includes('snow'))}
    </div>
    <ul class="pp-reasons">${r.reasons.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
    <div class="pp-foot">Forecast hour ${w.wind_hour ? formatEta(w.wind_hour, tz, false) : '–'} · ${esc(w.source ?? 'Open-Meteo')}</div>
  </div>`
}
