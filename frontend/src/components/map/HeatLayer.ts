import L from 'leaflet'
import type { HeatMetric, HeatmapResponse } from '../../api/types'
import { buildLut, LUT_SIZE, RAMPS } from '../../lib/heat'

const SOFT_SCALE = 8

/**
 * Corridor heatmap as a single canvas.
 *
 * The backend grid is regular in Web Mercator, so one frame is just an
 * ``nx x ny`` image: each cell is one pixel. Changing the forecast hour only
 * rewrites those few hundred pixels (interpolating between the two nearest
 * hourly frames) and asks the browser to stretch the image over the map with
 * bilinear smoothing. No network, no DOM churn, at most one paint per
 * animation frame however fast the slider moves.
 */
export class HeatLayer extends L.Layer {
  private canvas: HTMLCanvasElement | null = null
  private ctx: CanvasRenderingContext2D | null = null
  private grid = document.createElement('canvas')
  private gridCtx = this.grid.getContext('2d')!
  /** Grid image upscaled and softened once per frame change, so panning only
   *  costs one drawImage and the blur runs on a small bitmap, never the screen. */
  private soft = document.createElement('canvas')
  private softCtx = this.soft.getContext('2d')!
  private image: ImageData | null = null
  private data: HeatmapResponse | null = null
  private metric: HeatMetric = 'risk'
  private lut = buildLut('risk')
  private hour = 0
  private frameDirty = true
  private raf = 0
  private visible = true

  onAdd(map: L.Map): this {
    this.canvas = L.DomUtil.create('canvas', 'sl-heat leaflet-zoom-hide') as HTMLCanvasElement
    this.ctx = this.canvas.getContext('2d')
    map.getPane('heat')!.appendChild(this.canvas)
    map.on('moveend zoomend resize viewreset', this.schedule, this)
    map.on('move', this.schedule, this)
    this.schedule()
    return this
  }

  onRemove(map: L.Map): this {
    map.off('moveend zoomend resize viewreset move', this.schedule, this)
    cancelAnimationFrame(this.raf)
    this.canvas?.remove()
    this.canvas = null
    return this
  }

  setData(data: HeatmapResponse | null) {
    this.data = data
    if (data) {
      // One transparent cell of padding on every side so the corridor fades
      // out instead of ending in a hard edge at the grid boundary.
      this.grid.width = data.nx + 2
      this.grid.height = data.ny + 2
      this.image = this.gridCtx.createImageData(data.nx + 2, data.ny + 2)
      this.soft.width = this.grid.width * SOFT_SCALE
      this.soft.height = this.grid.height * SOFT_SCALE
    }
    this.frameDirty = true
    this.schedule()
  }

  setMetric(metric: HeatMetric) {
    if (metric === this.metric) return
    this.metric = metric
    this.lut = buildLut(metric)
    this.frameDirty = true
    this.schedule()
  }

  setHour(hour: number) {
    if (hour === this.hour) return
    this.hour = hour
    this.frameDirty = true
    this.schedule()
  }

  setVisible(v: boolean) {
    this.visible = v
    if (this.canvas) this.canvas.style.opacity = v ? '1' : '0'
    this.schedule()
  }

  private schedule() {
    if (this.raf || !this.canvas) return
    this.raf = requestAnimationFrame(() => {
      this.raf = 0
      if (this.frameDirty) this.paintFrame()
      this.draw()
    })
  }

  /** Write the current hour's values into the tiny grid image. */
  private paintFrame() {
    this.frameDirty = false
    const d = this.data
    const img = this.image
    if (!d || !img) return
    const frames = d.metrics[this.metric]
    const h = Math.max(0, Math.min(d.hours, this.hour))
    const h0 = Math.floor(h)
    const h1 = Math.min(d.hours, h0 + 1)
    const t = h - h0
    const f0 = frames[h0]
    const f1 = frames[h1]
    const scale = (LUT_SIZE - 1) / RAMPS[this.metric].max
    const px = img.data
    px.fill(0)
    const lut = this.lut
    const nx = d.nx
    const stride = nx + 2
    for (let k = 0; k < d.cells.length; k++) {
      const a = f0[k]
      const b = f1[k]
      if (a == null && b == null) continue
      const v = a == null ? b! : b == null ? a : a + (b - a) * t
      const li = Math.min(LUT_SIZE - 1, Math.max(0, Math.round(v * scale))) * 4
      const cell = d.cells[k]
      const o = ((Math.floor(cell / nx) + 1) * stride + (cell % nx) + 1) * 4
      px[o] = lut[li]
      px[o + 1] = lut[li + 1]
      px[o + 2] = lut[li + 2]
      px[o + 3] = lut[li + 3]
    }
    this.gridCtx.putImageData(img, 0, 0)
    const sc = this.softCtx
    sc.clearRect(0, 0, this.soft.width, this.soft.height)
    sc.imageSmoothingEnabled = true
    sc.imageSmoothingQuality = 'high'
    sc.filter = `blur(${SOFT_SCALE * 0.45}px)`
    sc.drawImage(this.grid, 0, 0, this.soft.width, this.soft.height)
    sc.filter = 'none'
  }

  /** Stretch the grid image over its geographic bounds on screen. */
  private draw() {
    const map = this._map
    const canvas = this.canvas
    const ctx = this.ctx
    if (!map || !canvas || !ctx) return
    const size = map.getSize()
    const dpr = Math.min(window.devicePixelRatio || 1, 2)
    if (canvas.width !== size.x * dpr || canvas.height !== size.y * dpr) {
      canvas.width = size.x * dpr
      canvas.height = size.y * dpr
      canvas.style.width = `${size.x}px`
      canvas.style.height = `${size.y}px`
    }
    L.DomUtil.setPosition(canvas, map.containerPointToLayerPoint([0, 0]))
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, size.x, size.y)
    const d = this.data
    if (!d || !this.visible) return
    const nw = map.latLngToContainerPoint([d.bounds.north, d.bounds.west])
    const se = map.latLngToContainerPoint([d.bounds.south, d.bounds.east])
    const w = se.x - nw.x
    const hgt = se.y - nw.y
    ctx.imageSmoothingEnabled = true
    ctx.imageSmoothingQuality = 'high'
    const cw = w / d.nx
    const ch = hgt / d.ny
    ctx.drawImage(this.soft, nw.x - cw, nw.y - ch, w + 2 * cw, hgt + 2 * ch)
  }
}
