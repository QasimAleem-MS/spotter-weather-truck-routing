import type { MapController } from './MapController'

let active: MapController | null = null

/** MapView registers its controller so toolbar buttons can drive the map. */
export function setActiveMap(c: MapController | null, only?: MapController) {
  if (only && active !== only) return
  active = c
}

/** Re-frame the map on the current routes (used by the "Fit" control). */
export function fitRoutes() {
  active?.fit()
}
