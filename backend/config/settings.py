"""Django settings. Everything that differs between environments comes from
environment variables, with safe local-development defaults so the project
runs with zero configuration."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent
FRONTEND_DIST = Path(os.environ.get("FRONTEND_DIST", REPO_DIR / "frontend" / "dist"))


def env_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


DEBUG = env_bool("DEBUG", True)
SECRET_KEY = os.environ.get("SECRET_KEY") or "dev-only-insecure-key-change-me-in-production"
if not DEBUG and SECRET_KEY.startswith("dev-only"):
    raise RuntimeError("Set SECRET_KEY when DEBUG is off.")

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1,.onrender.com,.up.railway.app")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "routing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": False,
        "OPTIONS": {},
    }
]

DATABASES: dict = {}  # stateless service, no database needed

CACHES = {
    "default": {
        # File cache is shared by every gunicorn worker on the instance.
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": os.environ.get("CACHE_DIR", "/tmp/stormline-cache"),
        "TIMEOUT": 1800,
        "OPTIONS": {"MAX_ENTRIES": 20000},
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_TZ = True

# The built React app is served from the site root by WhiteNoise, so
# /assets/*.js and /favicon.svg resolve without a separate static host.
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATIC_ROOT.mkdir(exist_ok=True)  # WhiteNoise warns when it is missing
WHITENOISE_ROOT = FRONTEND_DIST if FRONTEND_DIST.exists() else None
WHITENOISE_IMMUTABLE_FILE_TEST = r"^.+[.-][0-9a-zA-Z_-]{8,12}\..+$"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_THROTTLE_RATES": {"plan": os.environ.get("PLAN_RATE", "40/min")},
}

CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
CORS_ALLOWED_ORIGIN_REGEXES = env_list("CORS_ALLOWED_ORIGIN_REGEXES")

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_CONTENT_TYPE_NOSNIFF = True

# --- Upstream APIs (all free, no key) -----------------------------------------
OSRM_URL = os.environ.get("OSRM_URL", "https://router.project-osrm.org").rstrip("/")
OPEN_METEO_URL = os.environ.get("OPEN_METEO_URL", "https://api.open-meteo.com").rstrip("/")
# Optional: a commercial Open-Meteo key (use with OPEN_METEO_URL=https://customer-api.open-meteo.com)
# lifts the free tier's 600 locations per minute quota. Not needed to run the app.
OPEN_METEO_API_KEY = os.environ.get("OPEN_METEO_API_KEY", "")
OPEN_METEO_GEOCODING_URL = os.environ.get("OPEN_METEO_GEOCODING_URL", "https://geocoding-api.open-meteo.com").rstrip(
    "/"
)
PHOTON_URL = os.environ.get("PHOTON_URL", "https://photon.komoot.io").rstrip("/")
# Free fallback when Open-Meteo is rate limited (common on shared cloud IPs).
# MET Norway's terms require an identifying User-Agent and caching.
MET_NORWAY_URL = os.environ.get("MET_NORWAY_URL", "https://api.met.no/weatherapi/locationforecast/2.0/compact").rstrip(
    "/"
)
MET_NORWAY_USER_AGENT = os.environ.get("MET_NORWAY_USER_AGENT", "Stormline/1.0 stormline-ycax.onrender.com")
TIMEZONE_FALLBACK_URL = os.environ.get("TIMEZONE_FALLBACK_URL", "https://timeapi.io").rstrip("/")
HTTP_USER_AGENT = os.environ.get(
    "HTTP_USER_AGENT", "Stormline/1.0 (weather-aware truck routing; github.com/QasimAleem-MS)"
)

# --- Domain tuning ------------------------------------------------------------
# OSRM's public profile is a car. Heavy trucks run slower (speed governors,
# grades, lower limits in several states), so car durations are scaled up.
TRUCK_SPEED_FACTOR = float(os.environ.get("TRUCK_SPEED_FACTOR", "1.15"))
ROUTE_CACHE_SECONDS = 3600
WEATHER_CACHE_SECONDS = 1800  # Open-Meteo models update hourly
GEOMETRY_TOLERANCE_DEG = 0.0006  # ~60 m simplification for map display
HEATMAP_MAX_POINTS = int(os.environ.get("HEATMAP_MAX_POINTS", "180"))
# Cells allowed when the heatmap has to use MET Norway (one request per cell).
HEATMAP_FALLBACK_MAX_POINTS = int(os.environ.get("HEATMAP_FALLBACK_MAX_POINTS", "40"))
DEPARTURE_PAST_HOURS = 3
DEPARTURE_MAX_DAYS = 7

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}

# --- Pakistan road feeds (used only for routes in Pakistan) -------------------
# PMD fog bulletins (static HTML) and NHMP travel advisories (public JSON API).
PMD_FOG_URLS = [
    u.strip()
    for u in os.environ.get(
        "PMD_FOG_URLS",
        "https://weather.gov.pk/nwfc/motorway-fog-update,https://weather.gov.pk/nwfc/highway-fog-update",
    ).split(",")
    if u.strip()
]
NHMP_API_URL = os.environ.get("NHMP_API_URL", "https://130.nhmp.gov.pk/api/v1/advisories").rstrip("/")
# NHMP's gateway refuses many cloud IP ranges. When the direct call fails the
# same public URL is read through this reader relay (empty string disables it).
NHMP_RELAY_URL = os.environ.get("NHMP_RELAY_URL", "https://r.jina.ai/")
# PMD's site sits behind a Cloudflare rule that refuses many cloud IPs. On a
# 403, firewall page or timeout the page is read through this relay, which
# returns Markdown/text (empty string disables it).
PMD_RELAY_URL = os.environ.get("PMD_RELAY_URL", "https://r.jina.ai/")
PK_FEED_TIMEOUT = float(os.environ.get("PK_FEED_TIMEOUT", "8"))
PMD_CACHE_SECONDS = 3600
NHMP_CACHE_SECONDS = 600
PK_FEED_FAIL_SECONDS = 300  # after a failure, do not retry (and wait) for this long
PK_FEED_LAST_GOOD_SECONDS = 72 * 3600
PMD_MAX_AGE_DAYS = int(os.environ.get("PMD_MAX_AGE_DAYS", "2"))
