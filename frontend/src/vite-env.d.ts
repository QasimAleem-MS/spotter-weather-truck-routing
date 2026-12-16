/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Base URL of the Django API when the frontend is hosted on its own (Vercel). */
  readonly VITE_API_URL?: string
  /** Optional XYZ tile template overrides for the basemap and its label layer. */
  readonly VITE_TILE_URL?: string
  readonly VITE_TILE_LABELS_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
