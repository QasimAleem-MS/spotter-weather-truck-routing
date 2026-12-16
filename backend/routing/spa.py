"""Serve the built React app's index.html for every non-API path."""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest, HttpResponse

_PLACEHOLDER = """<!doctype html><meta charset="utf-8"><title>Stormline API</title>
<body style="font:15px system-ui;background:#090b10;color:#e8ecf2;padding:40px">
<h1>Stormline API is running</h1>
<p>The frontend has not been built. Run <code>npm run build</code> in <code>frontend/</code>,
or use the Vite dev server on port 5173.</p>
<p>API: <a style="color:#7fe3ff" href="/api/health">/api/health</a></p></body>"""


def spa_index(request: HttpRequest) -> HttpResponse:
    index = settings.FRONTEND_DIST / "index.html"
    if index.exists():
        resp = HttpResponse(index.read_text(encoding="utf-8"), content_type="text/html; charset=utf-8")
        resp["Cache-Control"] = "no-cache"
        return resp
    return HttpResponse(_PLACEHOLDER, content_type="text/html; charset=utf-8")
