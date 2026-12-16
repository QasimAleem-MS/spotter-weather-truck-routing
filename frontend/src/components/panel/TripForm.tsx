import type { FormEvent } from 'react'
import { type Interval, useStore } from '../../state/store'
import { PlaceInput } from './PlaceInput'

const INTERVALS: Interval[] = [10, 25, 50]
const LOAD_PRESETS = [26000, 34000, 42000, 80000]

export function TripForm() {
  const form = useStore((s) => s.form)
  const errors = useStore((s) => s.fieldErrors)
  const status = useStore((s) => s.status)
  const setForm = useStore((s) => s.setForm)
  const swap = useStore((s) => s.swap)
  const runPlan = useStore((s) => s.runPlan)
  const hasPlan = useStore((s) => !!s.plan)
  const openForm = useStore((s) => s.openForm)
  const loading = status === 'loading'

  const submit = (e: FormEvent) => {
    e.preventDefault()
    void runPlan()
  }

  return (
    <form className="trip-form" onSubmit={submit} noValidate aria-label="Trip details">
      <div className="od">
        <PlaceInput
          label="Origin"
          marker="origin"
          value={form.origin}
          onChange={(origin) => setForm({ origin })}
          placeholder="City, address or lat, lon"
          error={errors.origin}
        />
        <button
          type="button"
          className="od-swap"
          onClick={swap}
          aria-label="Swap origin and destination"
          title="Swap origin and destination"
        >
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <path d="M6 3v12M6 15l-3-3M6 15l3-3M14 17V5M14 5l-3 3M14 5l3 3" />
          </svg>
        </button>
        <PlaceInput
          label="Destination"
          marker="dest"
          value={form.destination}
          onChange={(destination) => setForm({ destination })}
          placeholder="Where is the load going?"
          error={errors.destination}
        />
      </div>

      <div className="row-2">
        <div className={`field ${errors.departure ? 'has-error' : ''}`}>
          <label className="field-label" htmlFor="departure">
            Departure <span className="hint">origin local</span>
          </label>
          <input
            id="departure"
            className="input mono"
            type="datetime-local"
            value={form.departure}
            onChange={(e) => setForm({ departure: e.target.value })}
            aria-invalid={!!errors.departure}
          />
          {errors.departure && <p className="field-error">{errors.departure}</p>}
        </div>
        <div className={`field ${errors.load_lb ? 'has-error' : ''}`}>
          <label className="field-label" htmlFor="load">
            Load weight
          </label>
          <div className="suffix-box">
            <input
              id="load"
              className="input mono"
              type="number"
              inputMode="numeric"
              min={0}
              max={200000}
              step={500}
              value={Number.isFinite(form.load_lb) ? form.load_lb : ''}
              onChange={(e) => setForm({ load_lb: e.target.valueAsNumber })}
              aria-invalid={!!errors.load_lb}
            />
            <span className="suffix">lb</span>
          </div>
          {errors.load_lb && <p className="field-error">{errors.load_lb}</p>}
        </div>
      </div>

      <div className="presets" role="group" aria-label="Load presets">
        {LOAD_PRESETS.map((lb) => (
          <button
            key={lb}
            type="button"
            className={`chip ${form.load_lb === lb ? 'is-on' : ''}`}
            onClick={() => setForm({ load_lb: lb })}
          >
            {lb / 1000}k
          </button>
        ))}
        <span className="presets-note">Load rules apply over 30k and 40k lb</span>
      </div>

      <div className="field">
        <span className="field-label" id="interval-label">
          Weather checkpoint every
        </span>
        <div className="seg" role="radiogroup" aria-labelledby="interval-label">
          {INTERVALS.map((mi) => (
            <button
              key={mi}
              type="button"
              role="radio"
              aria-checked={form.interval_mi === mi}
              className={form.interval_mi === mi ? 'is-on' : ''}
              onClick={() => setForm({ interval_mi: mi })}
            >
              {mi} mi
            </button>
          ))}
        </div>
      </div>

      <div className="form-actions">
        <button type="submit" className="btn-primary" disabled={loading}>
          {loading ? (
            <>
              <span className="spinner is-dark" /> Checking roads and skies
            </>
          ) : (
            <>
              Find the safest route <kbd>↵</kbd>
            </>
          )}
        </button>
        {hasPlan && !loading && (
          <button type="button" className="btn-ghost" onClick={() => openForm(false)}>
            Cancel
          </button>
        )}
      </div>
    </form>
  )
}
