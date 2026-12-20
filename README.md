# Stormline: weather-aware truck routing

Stormline plans a truck trip between two places, finds up to three route options, checks the forecast at the hour the truck actually reaches each point on each route, applies the load-weight wind rules, and recommends the safest route with a plain-English reason.

Built for the Spotter take-home with **React + Vite + TypeScript + Leaflet** on the frontend and **Django + Django REST Framework** on the backend, using free public APIs only (OSRM, Open-Meteo, Photon, Esri basemap tiles). No API key is needed to run it.

![Dallas to Denver, three routes ranked](docs/screenshots/02-plan.png)

| | |
|---|---|
| ![Wind heatmap scrubbed to +9h](docs/screenshots/03-heatmap-wind.png) | ![Checkpoint popup with forecast at ETA](docs/screenshots/04-checkpoint.png) |
| Corridor heatmap (wind, 9 hours after departure) | Checkpoint detail: forecast at the truck's ETA |
| ![Salt Lake City to Cheyenne with a trade-off note](docs/screenshots/06-wind-corridor.png) | ![Empty state with demo trips](docs/screenshots/01-empty.png) |
| I-80 wind country, with the Trade-off note | Empty state and one-click demo trips |

More shots: [winter corridor](docs/screenshots/05-winter.png), [mobile](docs/screenshots/07-mobile.png).

## What it does

1. You pick an origin, a destination, a departure time (local time at the origin), the load weight in pounds and a checkpoint interval (10, 25 or 50 miles). Or click one of the three demo trips.
2. The backend asks OSRM for driving routes and keeps up to three distinct ones.
3. Each route is sampled every N miles. Each checkpoint gets an ETA from the truck travel time.
4. Open-Meteo hourly forecasts are read **at each checkpoint's ETA**, not at departure time.
5. Each checkpoint is scored Low, Moderate, High, Severe or No Travel from wind, rain and snow, with the load rules on top.
6. Each checkpoint's level is spread over the miles around it, the routes are ranked, and the best one is explained.
7. The map draws every route coloured by risk, a 48-hour corridor heatmap (risk, wind, rain or snow) you can scrub or play, a truck marker that follows the selected route over time, and a timeline with one lane per route.

## Architecture

```mermaid
flowchart LR
  subgraph Browser["Browser: React + Vite + TS"]
    Form["TripForm / PlaceInput"] --> Store["Zustand store"]
    Store --> Panel["Panel: recommendation, route cards"]
    Store --> Dock["TimeDock: scrubber, timeline"]
    Store --> MC["MapController (Leaflet, imperative)"]
    MC --> Heat["HeatLayer (one canvas)"]
  end

  subgraph Django["Django + DRF (gunicorn, WhiteNoise)"]
    Views["views.py: /api/plan, /api/heatmap, /api/geocode, /api/health"]
    Ser["serializers.py: validation, departure to UTC"]
    Plan["planner.py: pipeline wiring"]
    HM["heatmap.py: Mercator grid, 49 frames"]
    subgraph Domain["routing/domain (pure, no I/O)"]
      Risk["risk.py: bands + load rules"]
      Rank["ranking.py: segment miles + ranking"]
      Geo["geo.py: sampling, simplify, overlap"]
      Units["units.py: km/h, mm, cm to US units"]
    end
    subgraph Services["routing/services (I/O)"]
      OSRM["osrm.py"]
      WX["weather.py"]
      GEO["geocoding.py"]
      HTTP["http.py: session, retries"]
    end
    Cache[("File cache /tmp/stormline-cache")]
  end

  Store -- "POST /api/plan" --> Views
  Store -- "POST /api/heatmap" --> Views
  Form -- "GET /api/geocode" --> Views
  Views --> Ser --> Plan
  Views --> HM
  Plan --> Domain
  HM --> Domain
  Plan --> OSRM & WX
  HM --> WX
  Views --> GEO
  OSRM & WX & GEO --> HTTP
  OSRM & WX & GEO <--> Cache
  HTTP --> Ext1["router.project-osrm.org"]
  HTTP --> Ext2["api.open-meteo.com"]
  HTTP --> Ext3["photon.komoot.io / Open-Meteo geocoding"]
  MC --> Tiles["Esri Dark Gray tiles"]
```

In production one service serves both: Vite builds the React app into `frontend/dist`, and Django serves it from the site root through WhiteNoise next to `/api/*`.

## Risk rules

Every threshold lives in [`backend/routing/domain/risk.py`](backend/routing/domain/risk.py) and is covered by table tests in `backend/routing/tests/test_risk.py`.

| Level | Wind (mph) | Rain (in/hr) | Snow (in/hr) |
|---|---|---|---|
| Low | below 25 | below 0.10 | below 0.5 |
| Moderate | 25 to below 35 | 0.10 to below 0.25 | 0.5 to below 1.0 |
| High | 35 to below 45 | 0.25 to below 0.50 | 1.0 to below 2.0 |
| Severe | 45 to below 55 | 0.50 to 1.00 inclusive | 2.0 to 3.0 inclusive |
| No Travel | 55 and above | above 1.00 | above 3.0 |

A checkpoint's level is the **maximum** of its wind level (after load rules), rain level and snow level. The popup lists every reason and which factor drove the level.

### Boundary interpretation

The spec writes bands like `25-34` and `0.10-0.25`, where one band's top equals the next band's bottom. Stormline resolves every shared edge the same way: **a band includes its lower bound and excludes its upper bound**, so a reading exactly on an edge goes to the higher (safer for the driver) band. So 25.0 mph is Moderate, 35.0 mph is High, 0.25 in/hr of rain is High.

Two edges are different because the spec defines No Travel as strictly greater than a value: **1.00 in/hr of rain stays Severe** and **3.0 in/hr of snow stays Severe**. Only values above them are No Travel.

Integer wind bands also cover the gaps between integers, so 34.6 mph is Moderate. Readings are rounded before classification (wind to 0.1 mph, rain and snow to 0.001 in) so unit conversion noise, such as 2.54 mm becoming 0.09999 in, never moves a reading across a boundary. Missing values are treated as zero and the checkpoint is flagged as incomplete.

### Load rules

Applied on top of the wind level. They can only raise a level, never lower it.

| Wind | Load | Result |
|---|---|---|
| 55 mph or more | any load | No Travel |
| 45 to below 55 mph | over 30,000 lb | No Travel |
| 35 to below 45 mph | over 40,000 lb | Severe |

"Over" means strictly greater, so exactly 30,000 lb or 40,000 lb does not trigger the rule. The form's 26k, 34k, 42k and 80k presets sit on either side of those limits.

## Ranking

Implemented in [`backend/routing/domain/ranking.py`](backend/routing/domain/ranking.py). Routes are sorted by this key, best first:

1. **Unsafe last.** Any route with No Travel miles is flagged unsafe and ranked after every safe route. Among unsafe routes, fewer No Travel miles wins.
2. Fewest **Severe** miles.
3. Fewest **High** miles.
4. Lowest **average risk**: mileage-weighted score with Low = 0, Moderate = 1, High = 2, Severe = 3, No Travel = 4.
5. Shortest **truck travel time**.

Miles are compared at 0.1 mi and average risk at 0.001 so float noise never decides a ranking. Each losing route gets a one-line verdict naming the first criterion that separated it from the winner, for example "Route B has 0 Severe mi vs 25 on Route A." If every route is unsafe the headline says so and suggests delaying departure.

### The Trade-off note

The spec puts average risk above travel time, so a much slower route can win on Moderate conditions alone. Stormline keeps the spec ranking but adds a **Trade-off** box when all of these hold:

* the fastest route is not the winner and is not unsafe,
* the winner beat it only on average risk (same Severe and High miles),
* it saves at least 30 minutes.

Example from Salt Lake City to Cheyenne with 45,000 lb on the day the screenshot was taken: "Route A is 4h 45m faster with the same Severe and High mileage (average risk 0.22, Moderate conditions only). If the schedule is tight it is a reasonable call." The dispatcher sees both the rule-based answer and the cost of following it.

## Checkpoints, segment miles and ETAs

* **Truck time.** OSRM's public server only has a car profile. Car durations are multiplied by `TRUCK_SPEED_FACTOR` (default **1.15**) to approximate truck speeds (governors, grades, lower truck limits). OSRM returns a duration for every road segment, so the factor is applied per segment and cumulative truck seconds are known at every vertex of the route.
* **Checkpoints.** Placed at mile 0, then every N miles, plus the destination. A final stub shorter than 20% of the interval is merged into the destination so the last two markers never overlap. Position and elapsed time are interpolated along the polyline.
* **ETA.** Departure (converted to UTC) plus the checkpoint's cumulative truck seconds.
* **Forecast at ETA.** Wind is instantaneous, so it uses the nearest forecast hour. Open-Meteo rain and snowfall are sums over the preceding hour, so they use the hour that ends after the ETA (ceiling). A truck at 13:20 uses wind at 13:00 and precipitation stamped 14:00 (13:00 to 14:00).
* **Segment miles.** Each checkpoint owns the road from halfway back to the previous checkpoint to halfway forward to the next one. The first starts at mile 0 and the last ends at the destination, so segment miles add up exactly to the route length and no reading is counted twice.

## API choices and limits

| Need | Service | Notes |
|---|---|---|
| Routing | [OSRM public demo](https://router.project-osrm.org) | Free, no key, car profile. Returns at most two or three native alternatives and none when a via waypoint is used. When it returns fewer than three distinct routes, Stormline generates more by routing through a waypoint pushed sideways off the straight line (offsets of 18%, 32% and 10% of trip length, both sides, fetched in parallel with at most three workers). Candidates over 45% longer than the fastest or sharing 85% or more of their road with a kept route are dropped. Results are labelled `osrm` or `osrm-via`. Responses are cached for an hour. |
| Weather | [Open-Meteo forecast](https://open-meteo.com) | Free, no key, hourly wind, gusts, rain, showers, snowfall, temperature and weather code. Queried in metric and converted in `units.py`. Coordinates are rounded to 0.1 degree so nearby checkpoints share one forecast; up to 60 locations per request, batches in parallel, each series cached for 30 minutes. The free tier allows about **600 locations per minute**; a 429 names its quota (per minute, hour or day) in a clear 503. Set `OPEN_METEO_API_KEY` (with `OPEN_METEO_URL=https://customer-api.open-meteo.com`) to use a commercial key. |
| Weather fallback | [MET Norway Locationforecast 2.0](https://api.met.no/weatherapi/locationforecast/2.0/documentation) (compact) | Free, no key. Used when Open-Meteo fails or is rate limited, which is common on shared cloud IPs (Render answers "Daily API request limit exceeded"). One point per request on a 0.25 degree lattice, 4 in parallel, identifying `User-Agent`, every answer cached. Wind m/s to mph, `next_1_hours` precipitation as rain, or as snow (10:1) when air temperature is at or below 0 C or the symbol says snow; weather code approximated from the symbol. After a rate limit Open-Meteo is skipped for a while. Timezone lookup falls back to timeapi.io. Data from The Norwegian Meteorological Institute (CC BY 4.0). |
| Heatmap | Open-Meteo | A grid regular in Web Mercator around all routes, only cells within a buffer of a route, **capped at 180 cells** (`HEATMAP_MAX_POINTS`). Cells sample a global **0.25 degree lattice** so nearby trips and repeat runs share cached forecasts. 49 hourly frames (T+0 to T+48h). When Open-Meteo is rate limited the grid is rebuilt with at most 40 cells (`HEATMAP_FALLBACK_MAX_POINTS`) and filled from MET Norway; if that fails too, the heatmap answers a clear 503 (`heatmap_unavailable`) while the route plan keeps working, and the frontend retries **once** after 45 seconds and offers a manual retry. |
| Basemap | Esri World Dark Gray Canvas | No key. Base and labels are separate layers so labels sit above the heatmap. Override with `VITE_TILE_URL` and `VITE_TILE_LABELS_URL`. The map uses whole zoom levels so the 256 px raster tiles are never stretched and labels stay crisp. |
| Place search | [Photon](https://photon.komoot.io), fallback [Open-Meteo Geocoding](https://open-meteo.com/en/docs/geocoding-api) | Photon handles addresses and partial input. If it is slow or down it is skipped for five minutes (a small circuit breaker) and Open-Meteo geocoding answers instead, with "City, ST" hints ranked first. Typing `lat, lon` uses the coordinate directly. |

The plan and heatmap endpoints are throttled per client (`PLAN_RATE`, default 40/min). All upstream calls share one HTTP session with timeouts, a descriptive User-Agent and a small retry policy.

## Assumptions

* **No hours-of-service stops.** ETAs assume continuous driving. A 16 hour trip is treated as 16 hours of driving, with no 30 minute break or 10 hour reset.
* **Departure is origin-local time.** A departure without an offset is local time at the origin (timezone looked up from the origin's coordinates). Times on cards and popups are shown in that timezone.
* Departure must be between 3 hours ago and 7 days ahead, since forecasts beyond that are not useful.
* Car route geometry is used for trucks. Truck restrictions (bridges, hazmat, weight limits) are out of scope for the free OSRM profile.
* Sustained wind drives the rules. Gusts are shown in the popup but not scored, because the spec gives sustained-wind thresholds.
* Rain includes Open-Meteo `showers`. Snow uses `snowfall`, which is snow depth per hour, not water equivalent.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Liveness, returns the truck speed factor |
| GET | `/api/geocode?q=Dallas, TX&limit=6` | Place search |
| POST | `/api/plan` | Routes, checkpoints, risk, ranking, recommendation |
| POST | `/api/heatmap` | 48 hour corridor grid for the routes returned by `/api/plan` |

```bash
curl -s localhost:8000/api/plan -H 'Content-Type: application/json' -d '{
  "origin": {"name": "Dallas, TX", "lat": 32.7767, "lon": -96.797},
  "destination": {"name": "Denver, CO", "lat": 39.7392, "lon": -104.9903},
  "departure": "2026-12-17T06:00",
  "load_lb": 42000,
  "interval_mi": 25
}'
```

## Run locally

Needs Python 3.12 and Node 22.

```bash
python -m venv .venv && . .venv/bin/activate
make install        # pip install -r requirements-dev.txt, npm ci in frontend/
make dev-api        # Django on http://127.0.0.1:8000
make dev-web        # Vite on http://localhost:5173, proxies /api to :8000
```

Open http://localhost:5173. To try the production setup (one process serving the built app and the API):

```bash
make serve          # npm run build, then gunicorn on :8000 with DEBUG=0
```

Every setting is optional for local use. See [`.env.example`](.env.example) for the full list (`TRUCK_SPEED_FACTOR`, `HEATMAP_MAX_POINTS`, `PLAN_RATE`, upstream URLs, `OPEN_METEO_API_KEY`, `CACHE_DIR`, CORS settings).

## Tests and lint

```bash
make test           # 125 pytest tests + 14 vitest tests
make lint           # ruff check, ruff format --check, oxlint, tsc
```

* Backend tests cover every band edge, the load rules, max-of-factors, unit conversion, sampling, segment attribution, every ranking criterion and its explanation, OSRM alternative generation and de-duplication, forecast hour selection, and the API (validation, upstream failures, rate limiting) with upstream calls mocked.
* Frontend tests cover geometry slicing, heatmap colour ramps and formatting.
* CI (`.github/workflows/ci.yml`) runs both on every push.

Screenshots are produced by `scripts/screenshots.py` (Playwright) against a running instance.

## Deploy

### Render (one service, recommended)

`render.yaml` is a Blueprint: in Render choose **New, then Blueprint**, pick this repo. It builds the `Dockerfile` (Vite build stage, then Python 3.12 with gunicorn), sets `DEBUG=0`, generates `SECRET_KEY`, allows `.onrender.com` and checks `/api/health`.

### Railway or any Docker host

`railway.json` points Railway at the same Dockerfile with the same health check. Any Docker host works:

```bash
docker build -t stormline .
docker run -p 8000:8000 -e SECRET_KEY=change-me -e ALLOWED_HOSTS=localhost stormline
```

Buildpack hosts can use the `Procfile` with `bin/build.sh` as the build step.

### Vercel frontend with a separate API

Deploy the API on Render or Railway as above, then import the repo in Vercel with root directory `frontend`, build command `npm run build`, output `dist`, and the environment variable `VITE_API_URL=https://your-api.onrender.com`. The API already allows `https://*.vercel.app` through `CORS_ALLOWED_ORIGIN_REGEXES`; set `CORS_ALLOWED_ORIGINS` for a custom domain.

## Project layout

```
backend/
  config/            Django settings, root urls, wsgi
  routing/
    domain/          pure logic: risk.py, ranking.py, geo.py, units.py
    services/        OSRM, Open-Meteo, geocoding, shared HTTP
    planner.py       plan pipeline
    heatmap.py       corridor heatmap
    serializers.py   request validation
    views.py         API endpoints
    spa.py           serves the built React app
    tests/           pytest suite
frontend/
  src/api/           typed client and response types
  src/state/         Zustand store
  src/components/    panel, map (Leaflet controller, heat layer), dock
  src/lib/           geometry, heat ramps, formatting, demo trips
docs/screenshots/    README images
scripts/             screenshot capture
```

See [EXPLAINER.md](EXPLAINER.md) for a guided walkthrough of the code and the reasoning behind it.
