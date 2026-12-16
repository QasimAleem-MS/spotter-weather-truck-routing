import { useEffect, useId, useRef, useState } from 'react'
import { api } from '../../api/client'
import type { Place } from '../../api/types'

interface Props {
  label: string
  value: Place | null
  onChange: (p: Place | null) => void
  placeholder: string
  error?: string
  marker: 'origin' | 'dest'
  autoFocus?: boolean
}

/** Accessible combobox with debounced, cancellable place search. */
export function PlaceInput({ label, value, onChange, placeholder, error, marker, autoFocus }: Props) {
  const id = useId()
  const [text, setText] = useState(value?.label ?? '')
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<Place[]>([])
  const [active, setActive] = useState(0)
  const [loading, setLoading] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)
  const abort = useRef<AbortController | null>(null)
  const timer = useRef<number | undefined>(undefined)

  // Keep the box in sync when the value changes from outside (demo, swap).
  // Sync the text when the value changes from outside (demo trip, swap).
  // A null value comes from typing, so it must not wipe the text.
  const [prevValue, setPrevValue] = useState(value)
  if (value !== prevValue) {
    setPrevValue(value)
    if (value) setText(value.label)
  }

  useEffect(() => () => abort.current?.abort(), [])

  const search = (q: string) => {
    window.clearTimeout(timer.current)
    abort.current?.abort()
    if (q.trim().length < 2) {
      setItems([])
      setLoading(false)
      return
    }
    setLoading(true)
    timer.current = window.setTimeout(async () => {
      const ctrl = new AbortController()
      abort.current = ctrl
      try {
        const res = await api.geocode(q, ctrl.signal)
        if (ctrl.signal.aborted) return
        setItems(res)
        setActive(0)
        setSearchError(null)
        setOpen(true)
      } catch (e) {
        if ((e as Error).name !== 'AbortError') setSearchError((e as Error).message)
      } finally {
        if (!ctrl.signal.aborted) setLoading(false)
      }
    }, 220)
  }

  const choose = (p: Place) => {
    onChange(p)
    setText(p.label)
    setOpen(false)
    setItems([])
  }

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setOpen(true)
      setActive((a) => Math.min(items.length - 1, a + 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActive((a) => Math.max(0, a - 1))
    } else if (e.key === 'Enter' && open && items[active]) {
      e.preventDefault()
      choose(items[active])
    } else if (e.key === 'Escape') {
      setOpen(false)
    }
  }

  const listId = `${id}-list`
  const showList = open && (items.length > 0 || (!loading && text.trim().length >= 2 && !value))
  const message = error ?? searchError

  return (
    <div className={`field place ${message ? 'has-error' : ''}`}>
      <label htmlFor={id} className="field-label">
        <span className={`place-marker is-${marker}`} aria-hidden="true" />
        {label}
      </label>
      <div className="place-box">
        <input
          id={id}
          className="input"
          role="combobox"
          aria-expanded={showList}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={showList && items[active] ? `${listId}-${active}` : undefined}
          aria-invalid={!!message}
          autoComplete="off"
          spellCheck={false}
          autoFocus={autoFocus}
          placeholder={placeholder}
          value={text}
          onChange={(e) => {
            setText(e.target.value)
            if (value) onChange(null)
            search(e.target.value)
          }}
          onFocus={() => items.length && setOpen(true)}
          onBlur={() => window.setTimeout(() => setOpen(false), 120)}
          onKeyDown={onKeyDown}
        />
        {loading && <span className="spinner" aria-label="Searching" />}
        {value && !loading && <span className="place-check" aria-label="Selected">✓</span>}
      </div>
      {showList && (
        <ul id={listId} role="listbox" className="place-list">
          {items.length === 0 && <li className="place-empty">No matches. Try a city name, or "lat, lon".</li>}
          {items.map((p, i) => (
            <li
              key={`${p.lat},${p.lon},${i}`}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              className={i === active ? 'is-active' : ''}
              onMouseDown={(e) => {
                e.preventDefault()
                choose(p)
              }}
              onMouseEnter={() => setActive(i)}
            >
              <span className="place-name">{p.name}</span>
              <span className="place-meta">{[p.region, p.country].filter(Boolean).join(', ')}</span>
            </li>
          ))}
        </ul>
      )}
      {message && <p className="field-error">{message}</p>}
    </div>
  )
}
