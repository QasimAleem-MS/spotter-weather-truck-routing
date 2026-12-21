"""Build backend/routing/data/pk_fog_sectors.json, the lookup table that puts
the PMD fog sectors on the map.

PMD publishes fog per sector by name only ("Islamabad - Kallar Kahar"). Each
sector's endpoint towns / interchanges were geocoded once (Nominatim, Dec 2026)
and are hard-coded below. This script routes each sector once on OSRM (with
via points where the fastest road is not the road PMD means), checks that the
expected road reference dominates, simplifies the line, and writes the table.
Re-run it only if PMD adds or renames sectors:

    python scripts/build_pk_fog_sectors.py
"""

from __future__ import annotations

import itertools
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

OSRM = "https://router.project-osrm.org"
OUT = Path(__file__).resolve().parents[1] / "backend" / "routing" / "data" / "pk_fog_sectors.json"

# Geocoded once (Nominatim); motorway endpoints use the interchange node.
P = {
    "peshawar": (34.0124, 71.5787),
    "swabi": (34.0398, 72.4105),  # Swabi interchange, M-1
    "islamabad": (33.6938, 73.0652),
    "kallar_kahar": (32.7782, 72.7169),  # interchange, M-2
    "kot_momin": (32.1927, 73.0359),  # interchange, M-2
    "pindi_bhattian": (31.9301, 73.2830),  # interchange, M-2
    "sheikhupura": (31.7460, 74.0160),  # interchange, M-2
    "lahore": (31.5657, 74.3142),
    "abdul_hakim": (30.5544, 72.1318),
    "faisalabad": (31.4221, 73.0923),
    "multan": (30.1978, 71.4720),
    "sukkur": (27.7008, 68.8663),
    "hyderabad": (25.4075, 68.3613),
    "karachi": (24.8547, 67.0207),
    "sialkot": (32.4945, 74.5416),
    "fateh_jang": (33.5671, 72.6423),
    "mianwali": (32.5794, 71.5353),
    "di_khan": (31.8275, 70.9091),
    "kharian": (32.8100, 73.8663),
    "gujranwala": (32.1525, 74.1934),
    "okara": (30.8091, 73.4493),
    "mian_channu": (30.4389, 72.3551),
    "bahawalpur": (29.4030, 71.6523),
    "rahim_yar_khan": (28.4225, 70.3034),
    "dadu": (26.7275, 67.7805),
    "ghotki": (27.9941, 69.3134),
    "jacobabad": (28.2813, 68.4364),
    "rohri": (27.6777, 68.9124),
    "jiwani": (25.0503, 61.7466),
    "gwadar": (25.1480, 62.3255),
    "pishin": (30.5829, 66.9966),
    "uthal": (25.8072, 66.6219),
    "bela": (26.2268, 66.3113),
    "muslim_bagh": (30.8082, 67.7411),
    "quetta": (30.1916, 67.0008),
    "khuzdar": (27.8000, 66.6167),
    "kalat": (29.0291, 66.5888),
    "thatta": (24.7475, 67.9235),
    "gojra_ic": (31.1766, 72.6309),  # M-4 interchanges
    "shorkot_ic": (30.8261, 72.1542),
    "khanewal_ic": (30.3256, 71.8522),
    "dhoke_syedan_ic": (33.5302, 72.6379),  # M-14 near Hakla / Fateh Jang
    "m14_hakla": (33.5582, 72.7310),  # on M-14 just before Dhoke Syedan
    "m14_mianwali": (32.7645, 71.5189),  # the point of M-14 nearest Mianwali
    "sehwan": (26.4255, 67.8625),
    "jamshoro": (25.4297, 68.2817),
    "larkana": (27.5564, 68.2101),
}

# (road, sector as PMD writes it, waypoints, road ref expected to dominate)
SECTORS = [
    ("M1", "Peshawar - Swabi", ["peshawar", "swabi"], "M-1"),
    ("M1", "Swabi - Islamabad", ["swabi", "islamabad"], "M-1"),
    ("M2", "Islamabad - Kallar Kahar", ["islamabad", "kallar_kahar"], "M-2"),
    ("M2", "Kallar Kahar - Kot Momin", ["kallar_kahar", "kot_momin"], "M-2"),
    ("M2", "Kot Momin - Pindi Bhattian", ["kot_momin", "pindi_bhattian"], "M-2"),
    ("M2", "Pindi Bhattian - Sheikhupura", ["pindi_bhattian", "sheikhupura"], "M-2"),
    ("M2", "Sheikhupura - Lahore", ["sheikhupura", "lahore"], "M-2"),
    ("M3", "Lahore - Abdul Hakim", ["lahore", "abdul_hakim"], "M-3"),
    ("M4", "Faisalabad - Multan", ["faisalabad", "gojra_ic", "shorkot_ic", "khanewal_ic", "multan"], "M-4"),
    ("M4", "Pindi Bhattian - Faisalabad", ["pindi_bhattian", "faisalabad"], "M-4"),
    ("M5", "Multan - Sukkur", ["multan", "sukkur"], "M-5"),
    ("M9", "Hyderabad - Karachi", ["hyderabad", "karachi"], "M-9"),
    ("M11", "Sialkot - Lahore", ["sialkot", "lahore"], "M-11"),
    ("M14", "Islamabad - Fateh Jang", ["islamabad", "m14_hakla"], "M-14"),
    ("M14", "Fateh Jang - Mianwali", ["dhoke_syedan_ic", "m14_mianwali"], "M-14"),
    ("M14", "Mianwali - D I Khan", ["m14_mianwali", "di_khan"], "M-14"),
    ("N5-1", "Islamabad - Kharian", ["islamabad", "kharian"], "N-5"),
    ("N5-2", "Kharian - Gujranwala", ["kharian", "gujranwala"], "N-5"),
    ("N5-2", "Gujranwala - Lahore", ["gujranwala", "lahore"], "N-5"),
    ("N5-3", "Lahore - Okara", ["lahore", "okara"], "N-5"),
    ("N5-3", "Okara - Mian Channu", ["okara", "mian_channu"], "N-5"),
    ("N5-3", "Mian Channu - Multan", ["mian_channu", "multan"], "N-5"),
    ("N5-4", "Multan - Bahawalpur", ["multan", "bahawalpur"], "N-5"),
    ("N5-4", "Bahawalpur - R.Y.Khan", ["bahawalpur", "rahim_yar_khan"], "N-5"),
    ("N5-5", "R.Y.Khan - Sukkur", ["rahim_yar_khan", "sukkur"], "N-5"),
    ("N5-5", "Sukkur - Hyderabad", ["sukkur", "hyderabad"], "N-5"),
    ("N5-5", "Hyderabad - Karachi", ["hyderabad", "thatta", "karachi"], "N-5"),
    ("N5-5", "Dadu - Hyderabad", ["dadu", "sehwan", "jamshoro", "hyderabad"], "N-55"),
    ("N5-5", "Ghotki - Dadu", ["ghotki", "sukkur", "larkana", "dadu"], None),
    ("N6-5", "Jacobabad - Rohri", ["jacobabad", "rohri"], None),
    ("N10", "Jiwani - Gwadar", ["jiwani", "gwadar"], None),
    ("N25", "Karachi - Pishin", ["karachi", "khuzdar", "kalat", "quetta", "pishin"], "N-25"),
    ("N25", "Karachi - Lasbella", ["karachi", "uthal", "bela"], "N-25"),
    ("N50", "Karachi - Muslim Bagh", ["karachi", "khuzdar", "quetta", "muslim_bagh"], "N-50"),
]


def rdp(pts, tol):
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (y1, x1), (y2, x2) = pts[a], pts[b]
        dx, dy = x2 - x1, y2 - y1
        norm = math.hypot(dx, dy) or 1e-12
        best, idx = 0.0, None
        for i in range(a + 1, b):
            y, x = pts[i]
            d = abs(dy * (x - x1) - dx * (y - y1)) / norm
            if d > best:
                best, idx = d, i
        if idx is not None and best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(pts, keep, strict=True) if k]


def route(names, ref):
    """Route the sector and return the polylines of the steps on ``ref`` (the
    whole route when ``ref`` is None), its length, and the road refs used."""
    path = ";".join(f"{P[n][1]},{P[n][0]}" for n in names)
    q = urllib.parse.urlencode({"overview": "full", "geometries": "geojson", "steps": "true"})
    req = urllib.request.Request(f"{OSRM}/route/v1/driving/{path}?{q}", headers={"User-Agent": "Stormline/1.0"})
    data = json.load(urllib.request.urlopen(req, timeout=40))
    r = data["routes"][0]
    refs: Counter[str] = Counter()
    lines: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for leg in r["legs"]:
        for st in leg["steps"]:
            step_refs = [x.strip() for x in (st.get("ref") or "").split(";") if x.strip()]
            for x in step_refs[:1]:
                refs[x] += st["distance"]
            pts = [(round(c[1], 4), round(c[0], 4)) for c in st["geometry"]["coordinates"]]
            if ref is None or ref in step_refs:
                current.extend(pts if not current else pts[1:])
            elif current:
                lines.append(current)
                current = []
    if current:
        lines.append(current)
    # Drop slivers (ramps that briefly carry the ref) under 1 km of line.
    lines = [ln for ln in lines if len(ln) > 1 and _len_km(ln) >= 1.0]
    return lines, r["distance"] / 1000, refs


def _len_km(pts):
    tot = 0.0
    for (a, b), (c, d) in itertools.pairwise(pts):
        tot += math.hypot(c - a, (d - b) * math.cos(math.radians(a))) * 111.2
    return tot


def main() -> int:
    out = []
    for road, name, wps, ref in SECTORS:
        lines, km, refs = route(wps, ref)
        top = [f"{k} {v / 1000:.0f}km" for k, v in refs.most_common(3)]
        kept = sum(_len_km(ln) for ln in lines)
        print(f"{road:5} {name:30} {km:6.0f} km routed, {kept:6.0f} km on {ref or 'any road'}  ({', '.join(top)})")
        if kept < 5:
            print(f"  !! {name}: nothing kept on {ref}", file=sys.stderr)
            return 1
        out.append(
            {
                "road": road,
                "sector": name,
                "ref": ref,
                "km": round(kept, 1),
                "lines": [[list(p) for p in rdp(ln, 0.003)] for ln in lines],
            }
        )
        time.sleep(1.0)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"source": "PMD fog sectors routed on OSRM", "sectors": out}, separators=(",", ":")))
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
