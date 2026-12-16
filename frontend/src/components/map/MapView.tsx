import 'leaflet/dist/leaflet.css'
import { useEffect, useRef } from 'react'
import { useStore } from '../../state/store'
import { MapController } from './MapController'
import { setActiveMap } from './registry'

/** Mounts Leaflet once and wires store changes to the imperative controller. */
export function MapView() {
  const el = useRef<HTMLDivElement>(null)
  const ctl = useRef<MapController | null>(null)

  useEffect(() => {
    if (!el.current) return
    const { select, hover, focusCheckpoint } = useStore.getState()
    const c = new MapController(el.current, {
      onSelect: select,
      onHover: hover,
      onCheckpoint: focusCheckpoint,
    })
    ctl.current = c
    setActiveMap(c)

    const apply = (s = useStore.getState(), prev?: ReturnType<typeof useStore.getState>) => {
      if (!prev || s.plan !== prev.plan) c.setPlan(s.plan)
      if (!prev || s.plan !== prev.plan || s.selectedId !== prev.selectedId || s.hoveredId !== prev.hoveredId)
        c.setEmphasis(s.selectedId, s.hoveredId)
      if (!prev || s.heat !== prev.heat) c.setHeat(s.heat)
      if (!prev || s.metric !== prev.metric) c.setMetric(s.metric)
      if (!prev || s.heatVisible !== prev.heatVisible) c.setHeatVisible(s.heatVisible)
      if (!prev || s.hour !== prev.hour || s.plan !== prev.plan) c.setHour(s.hour)
      if (s.focus && s.focus !== prev?.focus) c.focusCheckpoint(s.focus.routeId, s.focus.index)
    }
    apply()
    const unsub = useStore.subscribe((s, prev) => apply(s, prev))
    const ro = new ResizeObserver(() => c.map.invalidateSize({ pan: false }))
    ro.observe(el.current)
    return () => {
      unsub()
      ro.disconnect()
      c.destroy()
      ctl.current = null
      setActiveMap(null, c)
    }
  }, [])

  return <div ref={el} className="map" role="region" aria-label="Route map" />
}
