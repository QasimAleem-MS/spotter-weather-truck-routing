# Stormline: weather-aware truck routing

Stormline plans a truck trip between two places, finds up to three route options, checks the forecast at the hour the truck actually reaches each point on each route, applies the load-weight wind rules, and recommends the safest route with a plain-English reason.

Built with **React + Vite + TypeScript + Leaflet** on the frontend and **Django + Django REST Framework** on the backend, using free public APIs only (OSRM, Open-Meteo, Photon, Esri basemap tiles). No API key is needed to run it.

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
7. For trips in Pakistan, the PMD motorway/highway fog bulletin and NHMP travel advisories (closures, diversions, lane closures) are matched to the route and can raise a checkpoint's risk. Everywhere else the plan is weather only, exactly as before. See [Pakistan road feeds](#pakistan-road-feeds).
8. The map draws every route coloured by risk, a 48-hour corridor heatmap (risk, wind, rain or snow) you can scrub or play, a truck marker that follows the selected route over time, and a timeline with one lane per route.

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

## Pakistan road feeds

Routes that touch Pakistan also read two public road feeds. Routes elsewhere never call them and their response is unchanged (no `road_feeds` key, no extra checkpoint fields).

| Feed | Source | How it is read |
|---|---|---|
| PMD fog | [Motorway](https://weather.gov.pk/nwfc/motorway-fog-update) and [highway](https://weather.gov.pk/nwfc/highway-fog-update) fog updates, Pakistan Meteorological Department | Static HTML. Per road (M1, M2, M3, M4, M5, M9, M11, M14, N5-1 ... N50), a table of sectors such as "Islamabad - Kallar Kahar" against eight 3-hour windows from 5 PM (Pakistan time), each No Fog, Shallow, Moderate or Dense in any letter case, plus an Issue Date. The parser (`domain/pmd_fog.py`) does not rely on CSS classes: it names each table by the last road code in a heading before it, finds the header row by its time windows, and skips anything it cannot read. Cached 1 hour. |
| NHMP advisory | National Highways & Motorway Police travel advisories. The page at nhmp.gov.pk/travel-advisory is rendered in the browser from NHMP's public read-only JSON API, `https://130.nhmp.gov.pk/api/v1/advisories` (cursor paginated, also `/api/v1/travel-advisory/geojson`) | JSON with category (road_works, diversion, fog, weather, traffic), road status (open / partial / closed), carriageway, start and end coordinates, diversion, published and expiry times. Cached 10 minutes. |

**Placing PMD sectors on the map.** PMD names sectors, not coordinates. Each sector's endpoint towns and motorway interchanges were geocoded once and hard-coded in `scripts/build_pk_fog_sectors.py`, which routes every sector once on OSRM, keeps only the steps on the road PMD means (for example only the M-2 steps of "Islamabad - Kallar Kahar"), simplifies the line and writes `backend/routing/data/pk_fog_sectors.json` (34 sectors, 19 KB). A route *travels* a sector only when at least 60% of the sector lies within 2 km of it, which keeps the M-2 and the parallel N-5 (GT Road) apart even though both link Islamabad and Lahore. Checkpoints whose stretch of road lies on the matched part get the sector's fog for the window containing **their ETA**.

**NHMP matching.** An advisory applies when its start (and end, if any) lies within 1 km of the route, it is active at the ETA there (published, not expired, not resolved), and its carriageway matches the direction of travel (northbound / southbound judged from the route's heading over a few miles; unknown or ambiguous counts as affected).

**How the feeds change risk.** A feed sets a floor on a checkpoint's risk, combined with the weather level by `max`, so it can only make a checkpoint riskier:

| Signal | Checkpoint risk |
|---|---|
| PMD Shallow fog | at least **Moderate** |
| PMD Moderate fog | at least **High** |
| PMD Dense fog | **Severe** |
| NHMP full closure with no diversion | **No Travel** (route flagged unsafe) |
| NHMP closure with traffic diverted onto another road | at least **High**, plus a warning naming the diversion |
| NHMP fog alert | visibility under 50 m Severe, under 200 m High, otherwise Moderate |
| NHMP carriageway closure with contraflow, lane closure, partial diversion, road works | **warning only**, no risk change |
| NHMP shoulder-only closure, weather, congestion, toll notices | shown, no risk change |

Fog steps follow PMD's own scale: shallow fog thins visibility but traffic keeps moving (Moderate), moderate fog is when NHMP starts slowing or convoying traffic (High), dense fog is when motorway sections are closed (Severe rather than No Travel, because PMD forecasts the condition, not a closure; an actual closure arrives through NHMP). Contraflows and lane closures are routine on the motorways and slow traffic without making it unsafe; scoring them would let the average-risk rule in the ranking push trucks onto far longer detours, so they are warnings.

**Explanations and UI.** Checkpoint reasons say what raised them ("PMD fog: Shallow on M2 Islamabad - Kallar Kahar, 2 AM - 5 AM PKT (Moderate)", "NHMP: M-2 closed, no diversion given (No Travel)", "NHMP warning: ... (no risk change)") and `drivers` gains `fog` or `road`. Route cards show chips such as "PMD fog · 3 checkpoints" and "NHMP · 2 contraflows · 1 partial closure"; the results panel shows **PMD fog** and **NHMP advisory** source badges with their state; checkpoint popups list fog and advisories.

**Failure handling.** Neither feed can break trip planning. Each request has an 8 second timeout and no retries, runs beside the weather fetch, and is wrapped so any error becomes a status. A good answer is also kept as a last good copy for 72 hours; a failure is remembered for 5 minutes so a dead source costs one timeout, not one per request. The response's `road_feeds` block reports each feed as `ok`, `cached` (last good copy, with its time), `stale` or `unavailable`, with a plain sentence that the UI shows and `warnings` repeats.

* **Stale fog.** A bulletin whose issue date is more than 2 days old (`PMD_MAX_AGE_DAYS`), or has no readable date, is reported as out of date and not applied.
* **Blocked sources.** weather.gov.pk sits behind a Cloudflare rule that refuses many cloud IP ranges (HTTP 403), and NHMP's API gateway refuses some cloud ranges too. Each feed is read directly first; on a 403, a firewall page or a timeout the same public URL is read through a reader relay (`PMD_RELAY_URL` and `NHMP_RELAY_URL`, default `https://r.jina.ai/`; set either empty to disable). The relay returns the PMD page as Markdown/text, which the fog parser reads with the same rules as the HTML. If the relay is refused as well, the fog feed reports "unavailable" and planning carries on with weather only. Override sources with `PMD_FOG_URLS` and `NHMP_API_URL`.
* **Unknown sectors.** A sector PMD adds or renames that is not in the lookup table is skipped and listed in `road_feeds.pmd_fog.unmapped_sectors`; re-run the build script to add it.

Response additions (Pakistan routes only): `road_feeds` (`pmd_fog`, `nhmp`: status, detail, issue date, matched sectors, alerts on the routes); per route `road_alerts` and `fog_sectors`; per checkpoint `road` (`fog`, `advisories`) and `risk.weather_level` when a feed raised it.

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
make test           # 312 pytest tests + 19 vitest tests
make lint           # ruff check, ruff format --check, oxlint, tsc
```

* Backend tests cover every band edge, the load rules, max-of-factors, unit conversion, sampling, segment attribution, every ranking criterion and its explanation, OSRM alternative generation and de-duplication, forecast hour selection, and the API (validation, upstream failures, rate limiting) with upstream calls mocked.
* Pakistan road feed tests run against saved PMD pages and NHMP API responses (`backend/routing/tests/fixtures/`): parser edge cases (letter case, unclosed cells, missing headers, odd dates, firewall and garbage pages), every fog and advisory rule, corridor matching (including M-2 versus the parallel GT Road), caching, last-good fallback, staleness, relay fallback (including the PMD page as the relay's Markdown, and the relay's own firewall answer), pagination, and end-to-end plans where feeds fail or crash and US trips never touch them. The PMD fixtures keep the published text and values; their markup is reconstructed because the live page refuses cloud IPs.
* Frontend tests cover geometry slicing, heatmap colour ramps, formatting and the road-feed badges and route summaries.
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
    domain/          pure logic: risk.py, ranking.py, geo.py, units.py,
                     pmd_fog.py, nhmp.py, corridor.py (Pakistan road feeds)
    services/        OSRM, Open-Meteo, geocoding, PMD/NHMP feeds, shared HTTP
    data/            pk_fog_sectors.json (PMD sector lines)
    pk_roads.py      applies the Pakistan road feeds to routes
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
scripts/             screenshot capture, PMD sector table builder
```

See [EXPLAINER.md](EXPLAINER.md) for a guided walkthrough of the code and the reasoning behind it.
