import { describe, expect, it } from 'vitest'
import { defaultDeparture, formatEta, formatHours } from '../format'

describe('format', () => {
  it('formats durations', () => {
    expect(formatHours(16.44)).toBe('16h 26m')
    expect(formatHours(0)).toBe('0h 00m')
  })

  it('shows ETAs in the trip timezone', () => {
    expect(formatEta('2026-12-17T12:00:00Z', 'America/Chicago')).toBe('Thu 06:00 CST')
  })

  it('defaults departure to tomorrow 06:00 local', () => {
    expect(defaultDeparture(new Date(2026, 11, 16, 15, 7))).toBe('2026-12-17T06:00')
  })
})
