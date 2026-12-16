# Stormline explained

A plain-English guide to this codebase for someone who knows Python and Flask but has not used Django or seen this project. Read it top to bottom once, then use the question list and the Loom script to prepare for the review.

## 1. The problem in one paragraph

A dispatcher wants to send a truck from A to B. Weather changes along the way and over time, and heavy trucks are more exposed to wind. Stormline finds up to three routes, works out **when** the truck reaches each point on each route, reads the forecast **for that hour at that point**, scores each point with the spec's rules (including load weight), adds up how many miles of each risk level every route has, and picks the safest route with a sentence explaining why.

## 2. What each folder and key file does

### Backend (`backend/`)

| Path | What it is | Flask equivalent |
|---|---|---|
| `manage.py` | Django's command runner (`python manage.py runserver`). | `flask run` |
| `config/settings.py` | All configuration, read from environment variables with safe defaults. No database. File cache in `/tmp/stormline-cache`. Upstream URLs, `TRUCK_SPEED_FACTOR`, heatmap cap, throttle rate. | `app.config` |
| `config/urls.py` | Root URL table: `/api/` goes to the routing app, everything else returns the React `index.html`. | top-level `@app.route`s or blueprint registration |
| `config/wsgi.py` | WSGI entry point gunicorn loads (`gunicorn config.wsgi`). | `app = Flask(__name__)` for gunicorn |
| `routing/` | The single Django "app" (a self-contained package). | a Blueprint |
| `routing/urls.py` | Four routes: `health`, `geocode`, `plan`, `heatmap`. | `bp.route(...)` lines |
| `routing/views.py` | The endpoint functions. Each validates input with a serializer, calls the planner or heatmap, and turns upstream failures into clean 502 or 503 JSON. | view functions |
| `routing/serializers.py` | Input validation: types, ranges, the allowed intervals (10, 25, 50), "origin equals destination", the departure window, and converting a local departure to UTC. | marshmallow or pydantic schemas |
| `routing/planner.py` | The pipeline. Fetch routes, sample checkpoints, fetch weather, score, attribute miles, rank, explain, build the JSON. It makes no decisions itself; it wires the pure modules together. | a service module |
| `routing/heatmap.py` | Builds the corridor grid and 49 hourly frames for the map heatmap. | a service module |
| `routing/spa.py` | Returns the built React `index.html` for non API paths. | a catch-all route with `send_file` |
| `routing/domain/risk.py` | **The rules.** Wind, rain and snow bands, load rules, `assess()` which returns the max level plus reasons. Pure functions. | plain Python module |
| `routing/domain/ranking.py` | Segment miles per checkpoint, route stats, the rank key, and the one-line verdicts. Pure. | plain Python module |
| `routing/domain/geo.py` | Distances, checkpoint sampling, polyline simplification, sideways waypoint, route overlap, Web Mercator helpers. Pure. | plain Python module |
| `routing/domain/units.py` | km/h to mph, mm to inches, cm to inches, C to F. Pure. | plain Python module |
| `routing/services/http.py` | One shared `requests.Session` with timeouts, User-Agent, retries, and an `UpstreamError` that knows if it was a rate limit. | same |
| `routing/services/osrm.py` | OSRM client and the "always try to get three routes" strategy. | same |
| `routing/services/weather.py` | Open-Meteo client: batching, caching, and reading a series at an ETA. | same |
| `routing/services/geocoding.py` | Photon first, Open-Meteo geocoding as fallback, with a small circuit breaker. | same |
| `routing/tests/` | 125 pytest tests. Upstream HTTP is mocked, so tests run offline in under a second. | pytest with the Flask test client |

The split that matters: **`domain/` never does I/O** and never imports Django. That is why the rules are easy to test and easy to read in one place.

### Frontend (`frontend/src/`)

| Path | What it is |
|---|---|
| `main.tsx`, `App.tsx` | Mounts React; lays out the map, the left panel, the bottom time dock and the toolbar (legend, fit, shortcuts). |
| `api/client.ts`, `api/types.ts` | Typed fetch wrapper that turns server errors into readable messages, and TypeScript types that mirror the backend JSON. `VITE_API_URL` points it at a separate API host. |
| `state/store.ts` | Zustand store: form values, the current plan, selected and hovered route, forecast hour, heatmap state. `runPlan()` calls `/api/plan`, then `loadHeat()` calls `/api/heatmap` with one automatic retry on a rate limit. |
| `components/panel/` | Trip form with place autocomplete, recommendation box (with the Trade-off note), route cards. |
| `components/map/MapController.ts` | Owns every Leaflet object. React tells it what changed; it never re-renders through React, so scrubbing stays smooth. |
| `components/map/HeatLayer.ts` | The heatmap as one canvas. Each grid cell is one pixel, stretched by the browser with smoothing. Changing the hour only rewrites a few hundred pixels. |
| `components/dock/` | Play button, hour scrubber, metric switch, and the timeline with one lane per route. |
| `lib/` | Geometry (slice a route by miles, truck position at an hour), heat colour ramps, formatting, the three demo trips. Covered by 14 vitest tests. |

### Repo root

`Dockerfile` (two stages: build the React app, then run Django with gunicorn), `render.yaml`, `railway.json`, `Procfile` and `bin/build.sh` for hosting, `Makefile` for local commands, `.github/workflows/ci.yml` for CI, `scripts/screenshots.py` for README images.

## 3. What happens when you click Plan

1. **Form to store.** `TripForm` holds origin and destination (each a place with `lat` and `lon` from `/api/geocode`), departure like `2026-12-17T06:00`, `load_lb` and `interval_mi`. Clicking the button calls `runPlan()` in `store.ts`. Any previous request is aborted.
2. **HTTP.** `api.plan()` sends `POST /api/plan` with JSON.
3. **URL routing.** Django matches `api/` in `config/urls.py`, then `plan` in `routing/urls.py`, and calls `views.plan`.
4. **Throttle and validation.** DRF checks the per-client rate (`PLAN_RATE`). `PlanRequestSerializer` checks every field. Errors come back as 400 with field names, which the form shows under the right input.
5. **Timezone and departure.** If the request has no timezone, `weather.resolve_timezone()` asks Open-Meteo for the origin's IANA zone. `resolve_departure()` treats a naive time as origin-local and converts it to UTC. `check_departure_window()` rejects times more than 3 hours past or 7 days ahead.
6. **Routes.** `osrm.get_route_options()` asks OSRM for alternatives. If fewer than three distinct routes come back, it routes through sideways waypoints until it has three or runs out of offsets.
7. **Truck time.** `_track()` builds cumulative miles and cumulative **truck** seconds (car seconds times 1.15) at every vertex.
8. **Checkpoints.** `sample_every()` places points at mile 0, every N miles, and the destination, each with its elapsed seconds.
9. **Weather.** All checkpoints from all routes are rounded to 0.1 degree, de-duplicated, looked up in the cache, and the rest fetched from Open-Meteo in batches of 60 in parallel.
10. **Score.** For each checkpoint, `series.at(eta)` returns wind at the nearest hour and rain and snow for the hour that contains the ETA. `assess()` returns the level and reasons.
11. **Miles and rank.** `attribute_segments()` gives each checkpoint its stretch of road; `route_stats()` sums miles per level and the average; `rank()` sorts; `explain_pair()` writes the verdicts; `_tradeoff()` adds the note when it applies.
12. **Response.** JSON with routes (geometry simplified for display, checkpoints, segments, stats, rank, verdict), the recommendation and warnings. The store saves it and selects the recommended route.
13. **Map draws.** `MapView` sees `plan` changed and calls `MapController.setPlan()`: a dark casing line per route, coloured segments per risk run, hatching on No Travel, checkpoint dots with popups, O and D pins, then a fly-to that frames all routes inside the area not covered by the panel and dock.
14. **Heatmap.** In parallel, `loadHeat()` posts the route lines to `/api/heatmap`. When it returns, `HeatLayer` paints the frame for the current hour. Scrubbing or pressing play only changes the hour; the truck marker moves along the selected route, and the heat layer blends between the two nearest hourly frames.

## 4. Worked example

### One checkpoint

Load 42,000 lb. At the truck's ETA the forecast says wind 38 mph, rain 0.12 in/hr, snow 0.

* Wind 38 is in the 35 to below 45 band: **High**.
* Load rule: 35 to below 45 mph **and** load over 40,000 lb: raise to **Severe**.
* Rain 0.12 is in 0.10 to below 0.25: **Moderate**.
* Snow 0: **Low**.
* Checkpoint level = max(Severe, Moderate, Low) = **Severe**, driven by wind. Reasons: "Wind 38 mph with 42,000 lb (over 40,000 lb): Severe", "Rain 0.12 in/hr (Moderate)".

Same weather with a 26,000 lb load: no load rule applies, so the checkpoint is **High**. Other quick checks: 47 mph with 34,000 lb is No Travel (45 to below 55 and over 30,000). Exactly 1.00 in/hr of rain is Severe, not No Travel. Exactly 3.0 in/hr of snow is Severe.

### Segment miles

Route A is 100 miles with checkpoints every 25 miles at miles 0, 25, 50, 75, 100, scored Low, Severe, Low, Moderate, Low. Each checkpoint owns the road halfway to its neighbours:

| Checkpoint | Mile | Level | Owns | Miles |
|---|---|---|---|---|
| 0 | 0 | Low | 0 to 12.5 | 12.5 |
| 1 | 25 | Severe | 12.5 to 37.5 | 25 |
| 2 | 50 | Low | 37.5 to 62.5 | 25 |
| 3 | 75 | Moderate | 62.5 to 87.5 | 25 |
| 4 | 100 | Low | 87.5 to 100 | 12.5 |

Totals: 25 Severe miles, 0 High, 25 Moderate. Average risk = (25 x 3 + 25 x 1) / 100 = **1.00**.

### Ranking three routes

| Route | Length | Truck time | No Travel mi | Severe mi | High mi | Avg risk |
|---|---|---|---|---|---|---|
| A | 100 mi | 2h 00m | 0 | 25 | 0 | 1.00 |
| B | 110 mi | 2h 24m | 0 | 0 | 25 | 0.455 |
| C | 90 mi | 1h 48m | 30 | 0 | 0 | 1.333 |

Route B has a High checkpoint at mile 50 (owning 37.5 to 62.5). Route C has a No Travel checkpoint at mile 30 with checkpoints every 30 miles (owning 15 to 45).

* C crosses No Travel, so it is **unsafe and ranked last**, even though it is the shortest and fastest.
* A and B are both safe. Compare Severe miles: B has 0, A has 25. **B wins.** High miles and time are never reached.
* Result: **B, A, C**. The verdicts read "Route B has 0 Severe mi vs 25 on Route A." and "Route C crosses 30 mi of No Travel conditions, so it is flagged unsafe."

These numbers come straight from `ranking.attribute_segments`, `route_stats` and `rank`; the same cases are in the tests.

### When the Trade-off note appears

If B and A had the same Severe and High miles and B won only because its average risk was lower (say from Moderate wind), while A was 45 minutes faster, the recommendation keeps B but shows: "Route A is 0h 45m faster with the same Severe and High mileage (average risk ..., Moderate conditions only). If the schedule is tight it is a reasonable call." Salt Lake City to Cheyenne showed exactly this on the day of the screenshots, with a 4h 45m difference.

## 5. Key decisions and their trade-offs

| Decision | Why | Trade-off |
|---|---|---|
| Forecast at each checkpoint's **ETA**, not at departure | A storm at mile 400 matters at the hour the truck gets there. This is the core of the problem. | More forecast hours to read, but one request already returns 4 days hourly, so it costs nothing extra. |
| **Truck time = OSRM car time x 1.15** | The free OSRM server has no truck profile. A single, configurable factor is honest and easy to explain. | Not road-specific; a real truck profile (self-hosted OSRM or a paid API) would be better. |
| **Sideways waypoint** for missing alternatives | The public OSRM often returns one or two routes and none when a via point is used. Pushing a midpoint waypoint left or right of the straight line reliably finds a different corridor. | Generated routes can be a little odd (a detour through a town). Filters drop anything over 45% longer or 85% overlapping. |
| **Halfway segment attribution** | Miles add up exactly to the route length; each reading counts once; changing the interval changes resolution, not totals. | A short storm between checkpoints can be missed at 50 mile spacing; the 10 mile option exists for that. |
| **Bands include the lower bound** | One consistent rule for every overlapping edge, resolving toward safety. | A reader may expect 35 mph to be "the top of 25-34", but the spec does not define that case; we document the choice and test it. |
| **Unsafe routes ranked last first**, then the spec order | A route through No Travel conditions should never be recommended over a safe one. | Strictly a stronger reading than "fewest Severe miles first", which is why it is called out. |
| **Trade-off note** instead of changing the ranking | Keeps the spec ranking intact while showing the dispatcher the time cost. | Adds a little text; only shown when it really applies (30 minutes or more, same Severe and High). |
| **Pure `domain/` package** | Rules and ranking are testable without HTTP or Django; the planner just wires them. | One more layer than a single-file solution. |
| **No database**, file cache | Nothing needs storing between requests. A file cache is shared by gunicorn workers on one machine and survives restarts. | Not shared across machines; Redis would be the next step at scale. |
| **Rounding to 0.1 degree** for checkpoints, **0.25 degree lattice** for the heatmap, **180 cell cap** | Stays under Open-Meteo's free 600 locations per minute quota and lets nearby points share cached forecasts. | The heatmap is coarse (about 40 to 60 km cells), which is fine for a corridor overview. |
| **Imperative Leaflet controller** outside React | Scrubbing the hour 60 times a second would be slow through React re-renders. | Two styles in one frontend: React for UI, plain classes for the map. |
| **One service** (Django serves the built app) | One deploy, one URL, no CORS needed. Vercel is still possible with `VITE_API_URL`. | Static files go through Python (WhiteNoise), which is fine at this scale. |
| **Whole zoom levels** on the map | Esri tiles are 256 px rasters; fractional zoom stretches them and labels go blurry. | Zoom steps are coarser; framing a trip can leave a bit more margin. |

## 6. Django for a Flask developer

| Concept | Flask | Django in this repo |
|---|---|---|
| App object and config | `app = Flask(__name__)`, `app.config[...]` | `config/settings.py` is a module of constants; `django.conf.settings.X` reads them anywhere. |
| Routes | `@app.route("/api/plan", methods=["POST"])` | `config/urls.py` includes `routing/urls.py`, which maps `path("plan", views.plan)`. URLs and functions live in separate files. |
| Views | a function that returns `jsonify(...)` | a function decorated with DRF's `@api_view(["POST"])` that returns `Response(...)`. DRF parses JSON into `request.data`. |
| Validation | marshmallow, pydantic, or manual checks | DRF **serializers**: declare fields (`FloatField(min_value=0)`), add `validate_<field>()` and `validate()` methods, call `is_valid(raise_exception=True)`. Errors become a 400 with field names automatically. Here serializers only validate input; no models. |
| Blueprints | `Blueprint("routing", ...)` | a Django **app**: the `routing/` package listed in `INSTALLED_APPS`. |
| Middleware | `before_request`, WSGI middleware | `MIDDLEWARE` list in settings: security headers, WhiteNoise for static files, CORS, gzip. |
| Rate limiting | Flask-Limiter | DRF throttles: `PlanThrottle(AnonRateThrottle)` with the rate in `REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]`. |
| Cache | Flask-Caching | `django.core.cache.cache` with the file backend from `CACHES`. |
| Static files | `static_folder` | WhiteNoise serves `frontend/dist` at the site root (`WHITENOISE_ROOT`). |
| Test client | `app.test_client()` | pytest-django's `client` fixture (`client.post("/api/plan", data, content_type="application/json")`), `settings` fixture to override config. |
| Run | `flask run`, `gunicorn app:app` | `python manage.py runserver`, `gunicorn config.wsgi`. |

What we did not use from Django: models, the ORM, migrations, admin, templates, sessions, auth. The service is stateless.

## 7. Likely interviewer questions

1. **Why read the forecast at the ETA and not now?** Because the truck is not at mile 400 now. A storm arriving at hour 6 at mile 400 only matters if the truck is there at hour 6. Each checkpoint has its own ETA from cumulative truck time.
2. **How do you get three routes from OSRM?** Ask for native alternatives first. If fewer than three distinct ones come back, route through a waypoint pushed sideways from the midpoint (18%, 32%, 10% of trip length, both sides), and keep candidates that are under 45% longer than the fastest and share less than 85% of their road with routes already kept.
3. **How did you interpret overlapping band edges?** Lower bound included, upper excluded, so an edge value goes to the higher band. Exception: 1.00 in/hr rain and 3.0 in/hr snow stay Severe because No Travel is strictly greater than those. All edges have tests.
4. **How do load rules combine with weather?** They only raise the wind level: `max(wind_level, load_override)`. The checkpoint is then the max of that, rain and snow.
5. **How are miles per risk level computed?** Each checkpoint owns the road from halfway to the previous checkpoint to halfway to the next. First starts at 0, last ends at the destination, so the sum equals the route length.
6. **Why are unsafe routes ranked first, before Severe miles?** A route through No Travel conditions should never beat a safe one. Among unsafe routes, fewer No Travel miles wins.
7. **A route is 4 hours slower but wins on average risk. Is that right?** It follows the spec order. Because that can surprise a dispatcher, the Trade-off note shows the faster option when it only lost on average risk and saves 30 minutes or more.
8. **How do you estimate truck time?** OSRM car duration times `TRUCK_SPEED_FACTOR` (1.15), applied per road segment. It is configurable; a truck routing profile is the real fix.
9. **How do you stay inside free API limits?** Round checkpoints to 0.1 degree and heatmap cells to a 0.25 degree lattice, cache every series for 30 minutes and routes for an hour, cap the heatmap at 180 cells, batch 60 locations per request, and turn Open-Meteo's per-minute 429 into a clear 503 with `Retry-After`. The frontend retries the heatmap once after 45 seconds.
10. **Which forecast hour do you use for 13:20?** Wind at 13:00 (nearest, instantaneous). Rain and snow stamped 14:00, because Open-Meteo precipitation is the sum over the preceding hour, so the 14:00 value covers 13:00 to 14:00.
11. **What is not modelled?** Hours-of-service breaks, truck-specific restrictions (bridges, weight limits, hazmat), gusts in the score, road surface or visibility, and forecast uncertainty.
12. **Why Django when Flask would do?** DRF gives validation with field errors, throttling and a test client out of the box, and the settings module makes environment-driven config straightforward. The domain code is framework-free either way.
13. **How is it tested?** 125 pytest tests: table tests for every band edge and load rule, ranking criteria one by one, segment attribution, OSRM alternatives and de-duplication with mocked responses, forecast hour selection, and API validation and error paths. 14 vitest tests for geometry, colour ramps and formatting. CI runs lint and both suites.
14. **What happens if Open-Meteo or OSRM is down?** Retries with backoff for timeouts and 5xx; then a 502 with a readable message, or 503 for a rate limit. Geocoding falls back from Photon to Open-Meteo. Missing forecast values are treated as zero and flagged on the checkpoint and in the warnings.
15. **How does the frontend stay smooth while scrubbing 48 hours?** The heatmap is one canvas where each grid cell is a pixel; changing the hour rewrites a few hundred pixels and the browser stretches the image. Leaflet objects are owned by a plain class, not re-rendered by React.
16. **How would you scale this?** Shared cache (Redis), a self-hosted OSRM with a truck profile, a paid Open-Meteo key, precomputed weather for busy corridors, and a queue if plans get heavier.
17. **Why does departure use origin-local time?** Dispatchers think in local time at the yard. A naive time is interpreted in the origin's timezone and converted to UTC; responses carry the timezone so the UI shows local times.

## 8. Loom script (about 8 minutes)

**0:00 to 0:40 Intro**
"Hi, I'm Qasim. This is Stormline, a weather-aware truck routing tool for the Spotter take-home. It finds up to three routes, checks the forecast at the hour the truck reaches each checkpoint, applies the load rules, and recommends the safest route with a reason. React, Vite, TypeScript and Leaflet on the front, Django and DRF on the back, and only free APIs: OSRM, Open-Meteo, Photon and Esri tiles."

**0:40 to 2:30 Demo: Dallas to Denver, 42,000 lb**
* Click the Dallas to Denver demo trip. Point out the form values: departure in origin-local time, 42,000 lb, every 25 miles.
* "Three routes come back. The panel says which one wins and why, one line per losing route."
* Hover the cards, select another route, show the route colour by risk segment.
* Click a checkpoint: "Here is the ETA, the forecast for that hour, the level per factor, and the load rule if one applied."
* Switch the heatmap to Wind and scrub to +9h, then press play. "The truck marker moves with the forecast hour, so you see what weather it meets where."
* Mention the timeline lanes at the bottom: one per route, coloured by risk over time.

**2:30 to 3:30 Demo: Salt Lake City to Cheyenne, the trade-off**
* Click the Salt Lake City to Cheyenne demo (45,000 lb flatbed).
* "Here the winner has the lowest average risk, but another route is hours faster with the same Severe and High miles. The spec ranks average risk above time, so I keep that ranking, and I add a Trade-off note so the dispatcher sees the cost and can choose."

**3:30 to 5:00 Logic**
* Open `backend/routing/domain/risk.py`. "Every threshold is here. Bands include their lower bound, so an edge value goes to the higher band. 1.00 inch of rain and 3.0 inches of snow stay Severe because No Travel is strictly greater."
* Load rules: "They can only raise the wind level. 38 mph with 42,000 lb becomes Severe."
* Open `ranking.py`. "Each checkpoint owns the road halfway to its neighbours, so miles add up exactly. Unsafe routes go last, then fewest Severe miles, fewest High miles, lowest average risk, shortest time."
* "Truck time is OSRM car time times 1.15, configurable."

**5:00 to 6:00 Architecture**
* Show the README diagram. "Views validate with DRF serializers and call the planner. The planner only wires things together. All decisions live in a pure `domain` package with no I/O. Services wrap OSRM, Open-Meteo and geocoding with one HTTP session, retries and a file cache."
* "In production one Docker service serves the API and the built React app through WhiteNoise. There is a Render Blueprint, Railway config, and the frontend can also go on Vercel with `VITE_API_URL`."

**6:00 to 6:50 Performance and limits**
* "Open-Meteo's free tier allows about 600 locations a minute. I round checkpoints to 0.1 degree, snap heatmap cells to a 0.25 degree lattice, cap the heatmap at 180 cells, batch requests and cache for 30 minutes. A rate limit becomes a clear message and the heatmap retries once."
* "On the frontend the heatmap is a single canvas and Leaflet is driven imperatively, so scrubbing stays at display refresh rate."
* "125 backend tests and 14 frontend tests, lint and CI."

**6:50 to 7:40 Trade-offs and what next**
* "Not modelled: hours-of-service breaks, truck restrictions, gusts in the score. Next steps would be a truck routing profile, HOS-aware ETAs, a shared Redis cache, and departure-time suggestions: try leaving 2 hours later and see if the No Travel window passes."

**7:40 to 8:00 Wrap**
"That's Stormline: routes scored on the weather the truck will actually meet, explained in plain language. The README has the rules, assumptions and run instructions. Thanks for watching."
