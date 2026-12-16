import { useEffect } from 'react'
import type { HeatMetric } from '../api/types'
import { MAX_HOUR, useStore } from '../state/store'

const HOURS_PER_SECOND = 4

/** Forecast playback: advances the hour on requestAnimationFrame, looping. */
export function usePlayback() {
  const playing = useStore((s) => s.playing)
  useEffect(() => {
    if (!playing) return
    let raf = 0
    let last = performance.now()
    const tick = (now: number) => {
      const dt = Math.min(0.1, (now - last) / 1000)
      last = now
      const { hour, setHour } = useStore.getState()
      const next = hour + dt * HOURS_PER_SECOND
      setHour(next > MAX_HOUR ? 0 : next)
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playing])
}

const METRIC_CYCLE: HeatMetric[] = ['risk', 'wind', 'precip', 'snow']

/** Global keyboard shortcuts (ignored while typing in a field). */
export function useShortcuts() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (t.closest('input, textarea, select, [contenteditable="true"]') || e.metaKey || e.ctrlKey || e.altKey) return
      const s = useStore.getState()
      if (!s.plan) return
      const step = e.shiftKey ? 6 : 1
      switch (e.key) {
        case ' ':
          if (t.closest('button')) return
          e.preventDefault()
          s.setPlaying(!s.playing)
          break
        case 'ArrowRight':
        case ']':
          e.preventDefault()
          s.setPlaying(false)
          s.setHour(Math.floor(s.hour) + step)
          break
        case 'ArrowLeft':
        case '[':
          e.preventDefault()
          s.setPlaying(false)
          s.setHour(Math.ceil(s.hour) - step)
          break
        case 'Home':
          s.setHour(0)
          break
        case 'h':
        case 'H':
          s.toggleHeat()
          break
        case 'm':
        case 'M':
          s.setMetric(METRIC_CYCLE[(METRIC_CYCLE.indexOf(s.metric) + 1) % METRIC_CYCLE.length])
          break
        case '1':
        case '2':
        case '3': {
          const ordered = [...s.plan.routes].sort((a, b) => a.rank - b.rank)
          const r = ordered[Number(e.key) - 1]
          if (r) s.select(r.id)
          break
        }
        default:
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
}
