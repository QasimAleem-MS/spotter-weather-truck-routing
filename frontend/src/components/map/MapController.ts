import L from 'leaflet'
import type { HeatMetric, HeatmapResponse, PlanResponse, RouteOption } from '../../api/types'
import { mergeRuns, positionAtHour, sliceByMiles } from '../../lib/geometry'
import { RISK_COLOR } from '../../lib/risk'
import { HeatLayer } from './HeatLayer'
import { checkpointPopup } from './popup'

// Esri's Dark Gray Canvas needs no API key. Base and labels are separate
// layers so labels can sit above the heatmap. Both are overridable.
const ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas'
const TILE_BASE = import.meta.env.VITE_TILE_URL ?? `${ESRI}/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}`
const TILE_LABELS = import.meta.env.VITE_TILE_LABELS_URL ?? `${ESRI}/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}`
const ATTRIBUTION =
  'Basemap &copy; <a href="https://www.esri.com">Esri</a>, HERE, Garmin, &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · Routing <a href="https://project-osrm.org">OSRM</a> · Weather <a href="https://open-meteo.com">Open-Meteo</a>, <a href="https://api.met.no">MET Norway</a>'

interface RouteLayers {
  route: RouteOption
  casing: L.Polyline
  segments: L.Polyline[]
  hatches: L.Polyline[]
  checkpoints: L.CircleMarker[]
}

export interface MapCallbacks {
  onSelect: (routeId: string) => void
  onHover: (routeId: string | null) => void
  onCheckpoint: (routeId: string, index: number) => void
}

/**
 * Imperative owner of every Leaflet object. React components call these
 * methods when state changes; nothing here re-renders through React, which
 * keeps slider scrubbing and playback at display refresh rate.
 */
export class MapController {
  readonly map: L.Map
  private renderer: L.Canvas
  private heat = new HeatLayer()
  private layers = new Map<string, RouteLayers>()
  private group = L.layerGroup()
  private endpoints = L.layerGroup()
  private truck: L.Marker
  private plan: PlanResponse | null = null
  private selected: string | null = null
  private cb: MapCallbacks

  constructor(el: HTMLElement, cb: MapCallbacks) {
    this.cb = cb
    this.map = L.map(el, {
      center: [39.5, -98.35],
      zoom: 4,
      minZoom: 3,
      maxZoom: 13,
      zoomControl: false,
      attributionControl: true,
      preferCanvas: true,
      // Whole zoom levels only: Esri serves 256 px raster tiles, and any
      // fractional zoom stretches them, which turns the label layer blurry.
      zoomSnap: 1,
      zoomDelta: 1,
      wheelPxPerZoomLevel: 90,
    })
    L.control.zoom({ position: 'topright' }).addTo(this.map)
    this.map.attributionControl.setPrefix(false)

    const heatPane = this.map.createPane('heat')
    heatPane.style.zIndex = '350'
    heatPane.style.pointerEvents = 'none'
    const labelPane = this.map.createPane('labels')
    labelPane.style.zIndex = '380'
    labelPane.style.pointerEvents = 'none'

    const tiles = { maxZoom: 16, maxNativeZoom: 16 }
    L.tileLayer(TILE_BASE, { ...tiles, attribution: ATTRIBUTION, className: 'sl-base' }).addTo(this.map)
    if (TILE_LABELS) L.tileLayer(TILE_LABELS, { ...tiles, pane: 'labels', className: 'sl-labels' }).addTo(this.map)

    this.renderer = L.canvas({ padding: 0.4, tolerance: 6 })
    this.heat.addTo(this.map)
    this.group.addTo(this.map)
    this.endpoints.addTo(this.map)
    this.showOverview()
    this.truck = L.marker([0, 0], {
      icon: L.divIcon({
        className: 'sl-truck',
        html: '<div class="sl-truck-pulse"></div><div class="sl-truck-dot"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h11v9H3zM14 9h4l3 3v3h-7z" fill="currentColor"/><circle cx="7" cy="17" r="2" fill="currentColor"/><circle cx="17" cy="17" r="2" fill="currentColor"/></svg></div>',
        iconSize: [30, 30],
        iconAnchor: [15, 15],
      }),
      interactive: false,
      keyboard: false,
      zIndexOffset: 1000,
    })
  }

  destroy() {
    this.map.remove()
  }

  setPlan(plan: PlanResponse | null) {
    this.plan = plan
    this.group.clearLayers()
    this.endpoints.clearLayers()
    this.layers.clear()
    this.truck.remove()
    if (!plan) return
    // Draw worst-ranked first so the recommended route ends up on top.
    const ordered = [...plan.routes].sort((a, b) => b.rank - a.rank)
    for (const route of ordered) this.layers.set(route.id, this.buildRoute(route, plan.timezone))
    this.addEndpoints(plan)
    this.truck.addTo(this.map)
    // Wait one frame so React has mounted the dock, whose height we pad for.
    requestAnimationFrame(() => requestAnimationFrame(() => this.fit()))
  }

  private buildRoute(route: RouteOption, tz: string): RouteLayers {
    const renderer = this.renderer
    const full = route.geometry.map((p) => [p[0], p[1]] as [number, number])
    const casing = L.polyline(full, {
      renderer,
      color: '#05070a',
      weight: 10,
      opacity: 0.9,
      lineCap: 'round',
      lineJoin: 'round',
      interactive: true,
    })
    const segments: L.Polyline[] = []
    const hatches: L.Polyline[] = []
    for (const s of mergeRuns(route.segments)) {
      const pts = sliceByMiles(route.geometry, s.start_mi, s.end_mi)
      segments.push(
        L.polyline(pts, { renderer, color: RISK_COLOR[s.level], weight: 5, lineCap: 'butt', lineJoin: 'round' }),
      )
      if (s.level === 'no_travel') {
        hatches.push(
          L.polyline(pts, { renderer, color: '#05070a', weight: 5, dashArray: '2 6', lineCap: 'butt', interactive: false }),
        )
      }
    }
    const checkpoints = route.checkpoints.map((cp) =>
      L.circleMarker([cp.lat, cp.lon], {
        renderer,
        radius: 4,
        color: '#05070a',
        weight: 2,
        fillColor: RISK_COLOR[cp.risk.level],
        fillOpacity: 1,
      })
        .bindPopup(() => checkpointPopup(route, cp, tz), {
          className: 'sl-popup',
          maxWidth: 300,
          minWidth: 260,
          autoPanPaddingTopLeft: [420, 80],
          autoPanPaddingBottomRight: [40, 200],
        })
        .on('click', () => this.cb.onCheckpoint(route.id, cp.index)),
    )

    const lines: L.Polyline[] = [casing, ...segments]
    for (const l of lines) {
      l.on('mouseover', () => this.cb.onHover(route.id))
      l.on('mouseout', () => this.cb.onHover(null))
      l.on('click', () => this.cb.onSelect(route.id))
      this.group.addLayer(l)
    }
    for (const h of hatches) this.group.addLayer(h)
    for (const c of checkpoints) this.group.addLayer(c)
    return { route, casing, segments, hatches, checkpoints }
  }

  private addEndpoints(plan: PlanResponse) {
    const pin = (cls: string, label: string) =>
      L.divIcon({ className: `sl-pin ${cls}`, html: `<span>${label}</span>`, iconSize: [26, 26], iconAnchor: [13, 13] })
    L.marker([plan.origin.lat, plan.origin.lon], { icon: pin('is-origin', 'O'), title: plan.origin.name, keyboard: false })
      .bindTooltip(plan.origin.name, { direction: 'top', offset: [0, -12], className: 'sl-tip' })
      .addTo(this.endpoints)
    L.marker([plan.destination.lat, plan.destination.lon], {
      icon: pin('is-dest', 'D'),
      title: plan.destination.name,
      keyboard: false,
    })
      .bindTooltip(plan.destination.name, { direction: 'top', offset: [0, -12], className: 'sl-tip' })
      .addTo(this.endpoints)
  }

  /** Visual emphasis: selected > hovered > the rest. */
  setEmphasis(selected: string | null, hovered: string | null) {
    this.selected = selected
    const front: RouteLayers[] = []
    for (const [id, l] of this.layers) {
      const isSel = id === selected
      const isHov = id === hovered && !isSel
      const dim = !isSel && !isHov
      l.casing.setStyle({ weight: isSel ? 11 : isHov ? 10 : 7, opacity: dim ? 0.55 : 0.95 })
      for (const s of l.segments) s.setStyle({ weight: isSel ? 6 : isHov ? 5.5 : 3.5, opacity: dim ? 0.38 : 1 })
      for (const h of l.hatches) h.setStyle({ weight: isSel ? 6 : isHov ? 5.5 : 3.5, opacity: dim ? 0.4 : 1 })
      for (const c of l.checkpoints) {
        c.setStyle({ opacity: dim ? 0.35 : 1, fillOpacity: dim ? 0.35 : 1, weight: isSel ? 2 : 1.5 })
        c.setRadius(isSel ? 5 : isHov ? 4.5 : 3)
      }
      if (!dim) front.push(l)
    }
    // Hovered under selected; both above dimmed ones.
    front.sort((a, b) => Number(a.route.id === selected) - Number(b.route.id === selected))
    for (const l of front) {
      l.casing.bringToFront()
      l.segments.forEach((s) => s.bringToFront())
      l.hatches.forEach((h) => h.bringToFront())
      l.checkpoints.forEach((c) => c.bringToFront())
    }
    this.updateTruck(this.lastHour)
  }

  private lastHour = 0

  setHour(hour: number) {
    this.lastHour = hour
    this.heat.setHour(hour)
    this.updateTruck(hour)
  }

  private updateTruck(hour: number) {
    const route = this.plan?.routes.find((r) => r.id === this.selected)
    if (!route) return
    this.truck.setLatLng(positionAtHour(route, hour))
    const el = this.truck.getElement()
    if (el) el.classList.toggle('is-arrived', hour >= route.duration_s / 3600)
  }

  setHeat(heat: HeatmapResponse | null) {
    this.heat.setData(heat)
  }

  setMetric(metric: HeatMetric) {
    this.heat.setMetric(metric)
  }

  setHeatVisible(v: boolean) {
    this.heat.setVisible(v)
  }

  focusCheckpoint(routeId: string, index: number) {
    const l = this.layers.get(routeId)
    const marker = l?.checkpoints[index]
    if (!marker) return
    const zoom = Math.max(this.map.getZoom(), 8)
    this.map.flyTo(this.centerFor(marker.getLatLng(), zoom), zoom, { duration: 0.9, easeLinearity: 0.2 })
    this.map.once('moveend', () => marker.openPopup())
  }

  /** Map centre that puts ``target`` in the middle of the area not covered by
   *  the floating panel (left) and the time dock (bottom). */
  private centerFor(target: L.LatLng, zoom: number): L.LatLng {
    const { left, bottom } = this.overlayInsets()
    const p = this.map.project(target, zoom).subtract(L.point(left / 2, -bottom / 2))
    return this.map.unproject(p, zoom)
  }

  /** Pixels of the map hidden by the floating panel (left) and dock (bottom). */
  private overlayInsets(): { left: number; bottom: number } {
    const mapRect = this.map.getContainer().getBoundingClientRect()
    const panel = document.querySelector('.panel')?.getBoundingClientRect()
    const dock = document.querySelector('.dock')?.getBoundingClientRect()
    const left = panel && panel.top < mapRect.bottom - 50 ? Math.max(0, panel.right - mapRect.left) : 0
    const bottom = dock ? Math.max(0, mapRect.bottom - dock.top) : 0
    return { left: left > mapRect.width * 0.6 ? 0 : left, bottom: Math.min(bottom, mapRect.height * 0.6) }
  }

  /** Continental US framed in the visible area (empty state). */
  showOverview() {
    const { left } = this.overlayInsets()
    this.map.fitBounds(
      [
        [25, -124],
        [49, -67],
      ],
      { paddingTopLeft: [left + 10, 20], paddingBottomRight: [20, 20] },
    )
  }

  fit() {
    if (!this.plan) return
    const all = this.plan.routes.flatMap((r) => r.geometry.map((p) => [p[0], p[1]] as [number, number]))
    if (!all.length) return
    const { left, bottom } = this.overlayInsets()
    this.map.flyToBounds(L.latLngBounds(all), {
      paddingTopLeft: [left + 30, 70],
      paddingBottomRight: [60, bottom + 30],
      duration: 0.9,
    })
  }
}
