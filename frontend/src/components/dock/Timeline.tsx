import { useCallback, useEffect, useRef, useState } from 'react'
import type { PlanResponse } from '../../api/types'
import { formatClock, formatEta, formatHours } from '../../lib/format'
import { mergeRuns } from '../../lib/geometry'
import { RISK_COLOR, RISK_LABEL } from '../../lib/risk'
import { MAX_HOUR, useStore } from '../../state/store'

const ROW_H = 16
const ROW_GAP = 6
const PAD_X = 24
const PAD_R = 12
const AXIS_H = 18

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  const [w, setW] = useState(600)
  useEffect(() => {
    if (!ref.current) return
    const ro = new ResizeObserver(([e]) => setW(Math.max(200, e.contentRect.width)))
    ro.observe(ref.current)
    return () => ro.disconnect()
  }, [])
  return [ref, w] as const
}

/** Playhead lives in its own component so only it re-renders while scrubbing. */
function Playhead({ x, height }: { x: (h: number) => number; height: number }) {
  const hour = useStore((s) => s.hour)
  return (
    <g className="tl-playhead" transform={`translate(${x(hour)},0)`}>
      <line y1={0} y2={height} />
      <circle cy={height - 3} r={3.5} />
    </g>
  )
}

/**
 * Risk along every route against time since departure, sharing the 0-48 h
 * axis with the forecast slider. Clicking or dragging anywhere scrubs time;
 * clicking a checkpoint tick flies the map to it.
 */
export function Timeline({ plan }: { plan: PlanResponse }) {
  const [ref, width] = useWidth<HTMLDivElement>()
  const selectedId = useStore((s) => s.selectedId)
  const hoveredId = useStore((s) => s.hoveredId)
  const setHour = useStore((s) => s.setHour)
  const setPlaying = useStore((s) => s.setPlaying)
  const focusCheckpoint = useStore((s) => s.focusCheckpoint)
  const select = useStore((s) => s.select)
  const [tip, setTip] = useState<{ x: number; text: string } | null>(null)

  const routes = [...plan.routes].sort((a, b) => a.id.localeCompare(b.id))
  const inner = width - PAD_X - PAD_R
  const x = useCallback((h: number) => PAD_X + (Math.min(MAX_HOUR, Math.max(0, h)) / MAX_HOUR) * inner, [inner])
  const height = AXIS_H + routes.length * (ROW_H + ROW_GAP)

  const hourFromEvent = (e: React.PointerEvent) => {
    const rect = (e.currentTarget as SVGElement).getBoundingClientRect()
    return ((e.clientX - rect.left - PAD_X) / inner) * MAX_HOUR
  }
  const dragging = useRef(false)

  const compact = inner < 520
  const tickStep = compact ? 12 : 6
  const ticks = Array.from({ length: MAX_HOUR / tickStep + 1 }, (_, i) => i * tickStep)
  const depart = new Date(plan.departure).getTime()

  return (
    <div className="timeline" ref={ref}>
      <svg
        width={width}
        height={height}
        role="img"
        aria-label="Risk along each route by hours from departure"
        onPointerDown={(e) => {
          dragging.current = true
          ;(e.currentTarget as SVGElement).setPointerCapture(e.pointerId)
          setPlaying(false)
          setHour(hourFromEvent(e))
        }}
        onPointerMove={(e) => {
          if (dragging.current) setHour(hourFromEvent(e))
        }}
        onPointerUp={() => (dragging.current = false)}
        onPointerLeave={() => setTip(null)}
      >
        <defs>
          <pattern id="tl-hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="5" height="5" fill={RISK_COLOR.no_travel} />
            <line x1="0" y1="0" x2="0" y2="5" stroke="#05070a" strokeWidth="2.2" />
          </pattern>
        </defs>
        {ticks.map((h) => (
          <g key={h} className="tl-tick">
            <line x1={x(h)} x2={x(h)} y1={AXIS_H - 4} y2={height} />
            <text x={x(h)} y={10} textAnchor={h === 0 ? 'start' : h === MAX_HOUR ? 'end' : 'middle'}>
              {h === 0
                ? 'Depart'
                : compact
                  ? `+${h}h`
                  : `+${h}h · ${formatClock(new Date(depart + h * 3600e3), plan.timezone)}`}
            </text>
          </g>
        ))}
        {routes.map((r, i) => {
          const y = AXIS_H + i * (ROW_H + ROW_GAP)
          const isSel = r.id === selectedId
          const isHov = r.id === hoveredId
          return (
            <g key={r.id} className={`tl-row ${isSel ? 'is-sel' : ''} ${isHov ? 'is-hov' : ''}`}>
              <rect className="tl-track" x={PAD_X} y={y} width={inner} height={ROW_H} rx={3} />
              {mergeRuns(r.segments).map((s, k) => {
                if (s.start_h >= MAX_HOUR) return null
                const x0 = x(s.start_h)
                const x1 = x(s.end_h)
                return (
                  <rect
                    key={k}
                    x={x0}
                    y={y}
                    width={Math.max(0.8, x1 - x0)}
                    height={ROW_H}
                    fill={s.level === 'no_travel' ? 'url(#tl-hatch)' : RISK_COLOR[s.level]}
                    onPointerEnter={() =>
                      setTip({
                        x: (x0 + x1) / 2,
                        text: `${r.name} · mi ${Math.round(s.start_mi)}–${Math.round(s.end_mi)} · ${RISK_LABEL[s.level]} · ${formatHours(s.start_h)}`,
                      })
                    }
                  />
                )
              })}
              <text className="tl-label" x={PAD_X - 8} y={y + ROW_H - 4} textAnchor="end">
                {r.id}
              </text>
              {isSel &&
                r.checkpoints.map((cp) =>
                  cp.hours <= MAX_HOUR ? (
                    <circle
                      key={cp.index}
                      className="tl-cp"
                      cx={x(cp.hours)}
                      cy={y + ROW_H / 2}
                      r={2.2}
                      onPointerDown={(e) => {
                        e.stopPropagation()
                        focusCheckpoint(r.id, cp.index)
                      }}
                    >
                      <title>{`Mile ${cp.mile} · ${formatEta(cp.eta, plan.timezone)} · ${cp.risk.label}`}</title>
                    </circle>
                  ) : null,
                )}
              {!isSel && (
                <rect
                  className="tl-hit"
                  x={0}
                  y={y}
                  width={PAD_X - 2}
                  height={ROW_H}
                  onPointerDown={(e) => {
                    e.stopPropagation()
                    select(r.id)
                  }}
                />
              )}
              {r.duration_s / 3600 > MAX_HOUR && (
                <text className="tl-more" x={width - PAD_R - 4} y={y + ROW_H - 4} textAnchor="end">
                  +{formatHours(r.duration_s / 3600 - MAX_HOUR)}
                </text>
              )}
            </g>
          )
        })}
        <Playhead x={x} height={height} />
      </svg>
      {tip && (
        <div className="tl-tip" style={{ left: Math.min(width - 120, Math.max(120, tip.x)) }}>
          {tip.text}
        </div>
      )}
    </div>
  )
}
