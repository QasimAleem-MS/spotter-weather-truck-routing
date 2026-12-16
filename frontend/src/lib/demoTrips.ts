import type { Place } from '../api/types'

export interface DemoTrip {
  id: string
  title: string
  blurb: string
  origin: Place
  destination: Place
  load_lb: number
  interval_mi: 10 | 25 | 50
}

const place = (name: string, region: string, lat: number, lon: number): Place => ({
  label: `${name}, ${region}`,
  name,
  region,
  country: 'US',
  lat,
  lon,
  kind: 'city',
})

export const DEMO_TRIPS: DemoTrip[] = [
  {
    id: 'dal-den',
    title: 'Dallas → Denver',
    blurb: 'Plains crosswinds, 42,000 lb dry van',
    origin: place('Dallas', 'TX', 32.7767, -96.797),
    destination: place('Denver', 'CO', 39.7392, -104.9903),
    load_lb: 42000,
    interval_mi: 25,
  },
  {
    id: 'chi-msp',
    title: 'Chicago → Minneapolis',
    blurb: 'Winter lake-effect corridor, 38,000 lb reefer',
    origin: place('Chicago', 'IL', 41.8781, -87.6298),
    destination: place('Minneapolis', 'MN', 44.9778, -93.265),
    load_lb: 38000,
    interval_mi: 10,
  },
  {
    id: 'slc-chy',
    title: 'Salt Lake City → Cheyenne',
    blurb: 'I-80 high-wind country, 45,000 lb flatbed',
    origin: place('Salt Lake City', 'UT', 40.7608, -111.891),
    destination: place('Cheyenne', 'WY', 41.14, -104.8202),
    load_lb: 45000,
    interval_mi: 25,
  },
]
