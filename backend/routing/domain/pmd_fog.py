"""PMD motorway / highway fog bulletin: parsing and fog-to-risk rules.

Pure functions only: no I/O, no Django imports.

The Pakistan Meteorological Department publishes two static pages
(``/nwfc/motorway-fog-update`` and ``/nwfc/highway-fog-update``). Each holds an
"Issue Date" and, per road (M1, M2, ..., N5-1, ...), a table of sectors such as
"Islamabad - Kallar Kahar" against eight 3-hour windows that start at 5 PM
(5-8 PM, 8-11 PM, ... 2-5 PM, Pakistan time). Cells read No Fog, Shallow,
Moderate or Dense, in any letter case.

The parser does not depend on CSS classes or exact markup. It walks the HTML
once, collects every ``<table>``, and names each table by the last road code
(``M2``, ``N5-1``) seen in a heading, or failing that in the text, before it.
A row is a sector row when its first cell has text and the header row of its
table gave at least three time windows. Anything it cannot read is skipped,
never guessed.

A reader relay returns the same page as Markdown/text instead;
:func:`parse_bulletin_text` reads that form with the same rules, and
:func:`parse_any` picks whichever reader the body needs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from enum import IntEnum
from html.parser import HTMLParser

from .risk import Risk


class Fog(IntEnum):
    NONE = 0
    SHALLOW = 1
    MODERATE = 2
    DENSE = 3

    @property
    def label(self) -> str:
        return {Fog.NONE: "No Fog", Fog.SHALLOW: "Shallow", Fog.MODERATE: "Moderate", Fog.DENSE: "Dense"}[self]


# Fog floor on checkpoint risk. Combined with the weather level using max, so
# fog can only make a checkpoint riskier.
FOG_RISK = {
    Fog.NONE: Risk.LOW,
    Fog.SHALLOW: Risk.MODERATE,
    Fog.MODERATE: Risk.HIGH,
    Fog.DENSE: Risk.SEVERE,
}


def fog_risk(level: Fog) -> Risk:
    return FOG_RISK[level]


def normalize_fog(text: str | None) -> Fog | None:
    """Map a cell to a fog level. ``None`` when the cell is empty or unknown."""
    if not text:
        return None
    t = re.sub(r"\s+", " ", text).strip().lower()
    if not t:
        return None
    if "dense" in t or "thick" in t:
        return Fog.DENSE
    if "moderate" in t or t == "mod":
        return Fog.MODERATE
    if "shallow" in t or "light" in t or "patch" in t or "mist" in t:
        return Fog.SHALLOW
    if t in {"no fog", "nofog", "no", "nil", "none", "clear", "-", "--"} or t.startswith("no fog"):
        return Fog.NONE
    return None


_WINDOW_RE = re.compile(
    r"(\d{1,2})\s*(?::\s*(\d{2}))?\s*([ap])\.?\s*m\.?\s*(?:-|–|—|to)\s*(\d{1,2})\s*(?::\s*\d{2})?\s*([ap])\.?\s*m\.?",
    re.IGNORECASE,
)


def _to_24h(hour: int, ampm: str) -> int:
    hour %= 12
    return hour + (12 if ampm.lower() == "p" else 0)


@dataclass(frozen=True)
class Window:
    start_h: int  # 0..23, Pakistan time
    end_h: int
    label: str

    def contains(self, hour: float) -> bool:
        """``hour`` is a time of day in hours (0 <= hour < 24)."""
        if self.start_h < self.end_h:
            return self.start_h <= hour < self.end_h
        return hour >= self.start_h or hour < self.end_h  # wraps midnight


def parse_window(text: str) -> Window | None:
    m = _WINDOW_RE.search(text or "")
    if not m:
        return None
    start = _to_24h(int(m.group(1)), m.group(3))
    end = _to_24h(int(m.group(4)), m.group(5))
    if start == end:
        return None
    label = f"{int(m.group(1))} {m.group(3).upper()}M - {int(m.group(4))} {m.group(5).upper()}M"
    return Window(start, end, label)


_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"],
    )
}


def parse_issue_date(text: str) -> date | None:
    """Find "Issue Date: 17 December 2026" (and common variants) in page text."""
    m = re.search(r"issue\s*date\s*[:\-]?\s*(.{0,40})", text or "", re.IGNORECASE)
    if not m:
        return None
    s = m.group(1)
    # 17 December 2026 / 17th Dec, 2026
    d = re.search(r"(\d{1,2})(?:st|nd|rd|th)?[\s\-/]+([A-Za-z]{3,9})\.?,?[\s\-/]+(\d{4})", s)
    if d and d.group(2)[:3].lower() in _MONTHS:
        return _safe_date(int(d.group(3)), _MONTHS[d.group(2)[:3].lower()], int(d.group(1)))
    # December 17, 2026
    d = re.search(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", s)
    if d and d.group(1)[:3].lower() in _MONTHS:
        return _safe_date(int(d.group(3)), _MONTHS[d.group(1)[:3].lower()], int(d.group(2)))
    # 2026-12-17
    d = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if d:
        return _safe_date(int(d.group(1)), int(d.group(2)), int(d.group(3)))
    # 17-12-2026 or 17/12/2026 (day first, as PMD writes dates)
    d = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})", s)
    if d:
        return _safe_date(int(d.group(3)), int(d.group(2)), int(d.group(1)))
    return None


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


_ROAD_RE = re.compile(r"\b([MN])\s?-?\s?(\d{1,3})(?:\s?-\s?(\d))?(?![\d])")


def road_code(text: str) -> str | None:
    """Last road code in ``text``: "M2", "N5-1", "N25". ``None`` if absent."""
    found = list(_ROAD_RE.finditer(text or ""))
    if not found:
        return None
    m = found[-1]
    return f"{m.group(1).upper()}{int(m.group(2))}" + (f"-{m.group(3)}" if m.group(3) else "")


def road_family(code: str) -> str:
    """ "N5-1" -> "N5"; "M2" -> "M2"."""
    return code.split("-")[0].upper()


@dataclass(frozen=True)
class SectorForecast:
    road: str  # as found on the page, e.g. "M2" or "N5-1"
    sector: str  # as written, e.g. "Islamabad - Kallar Kahar"
    levels: tuple[Fog | None, ...]  # one per window of its table


@dataclass(frozen=True)
class RoadTable:
    road: str
    windows: tuple[Window, ...]
    sectors: tuple[SectorForecast, ...]


@dataclass(frozen=True)
class FogBulletin:
    issue_date: date | None
    roads: tuple[RoadTable, ...] = field(default_factory=tuple)

    @property
    def sector_count(self) -> int:
        return sum(len(r.sectors) for r in self.roads)


_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "caption", "legend"}


class _Collector(HTMLParser):
    """One pass over the page: text outside tables, headings, and tables as
    lists of rows of cell text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text_parts: list[str] = []
        self.tables: list[tuple[str | None, list[list[str]]]] = []
        self._table_depth = 0
        self._rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._heading: list[str] | None = None
        self._last_code_heading: str | None = None
        self._last_code_text: str | None = None
        self._skip = 0  # inside <script>/<style>

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
            return
        if tag == "table":
            self._table_depth += 1
            if self._table_depth == 1:
                self._rows = []
        elif self._table_depth == 1 and tag == "tr":
            self._close_cell()
            if self._row is not None:  # previous <tr> never closed
                self._rows.append(self._row)
            self._row = []
        elif self._table_depth == 1 and tag in ("td", "th"):
            self._close_cell()  # previous <td> never closed
            self._cell = []
        elif tag in _HEADING_TAGS and self._table_depth == 0:
            self._heading = []
        elif tag == "br":
            self.handle_data(" ")

    def _close_cell(self) -> None:
        if self._cell is not None:
            if self._row is None:
                self._row = []
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self._skip = max(0, self._skip - 1)
            return
        if self._table_depth == 1 and tag in ("td", "th") and self._cell is not None:
            self._close_cell()
        elif self._table_depth == 1 and tag == "tr" and self._row is not None:
            self._close_cell()
            self._rows.append(self._row)
            self._row = None
        elif tag == "table" and self._table_depth:
            if self._table_depth == 1:
                self._close_cell()
                if self._row:
                    self._rows.append(self._row)
                    self._row = None
                name = self._last_code_heading or self._last_code_text
                self.tables.append((name, self._rows))
                self._last_code_heading = None
                self._last_code_text = None
            self._table_depth -= 1
        elif tag in _HEADING_TAGS and self._heading is not None:
            code = road_code("".join(self._heading))
            if code:
                self._last_code_heading = code
            self._heading = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._table_depth:
            if self._cell is not None:
                self._cell.append(data)
            return
        self.text_parts.append(data)
        if self._heading is not None:
            self._heading.append(data)
        code = road_code(data)
        if code:
            self._last_code_text = code


def parse_bulletin(html: str) -> FogBulletin:
    """Parse one PMD fog page. Never raises on odd markup; returns what it can."""
    c = _Collector()
    try:
        c.feed(html or "")
        c.close()
    except Exception:
        pass
    text = " ".join(" ".join(c.text_parts).split())
    roads: list[RoadTable] = []
    for name, rows in c.tables:
        table = _parse_table(name, rows)
        if table is not None:
            roads.append(table)
    return FogBulletin(parse_issue_date(text), tuple(roads))


_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*)$")
_MD_SEPARATOR_RE = re.compile(r"^[\s|:\-]+$")


def _md_clean(text: str) -> str:
    """Drop Markdown emphasis and link syntax, collapse whitespace."""
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [label](url) -> label
    t = t.replace("**", " ").replace("__", " ").replace("`", " ")
    return " ".join(t.split())


def parse_bulletin_text(text: str) -> FogBulletin:
    """Parse the same page delivered as Markdown or plain text, as a reader
    relay returns it ("| Sector | 5 PM - 8 PM | ... |" rows under "#### M2 ...").

    Mirrors :func:`parse_bulletin`: a table is a run of lines holding at least
    three ``|`` separated cells; it is named by the last road code in a heading
    before it, or failing that in the text before it. Separator rows
    (``|---|---|``) and blank lines inside a table are skipped. Never raises.
    """
    text_parts: list[str] = []
    tables: list[tuple[str | None, list[list[str]]]] = []
    rows: list[list[str]] | None = None
    last_heading: str | None = None
    last_text: str | None = None

    def close() -> None:
        nonlocal rows, last_heading, last_text
        if rows:
            tables.append((last_heading or last_text, rows))
            last_heading = last_text = None
        rows = None

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.count("|") >= 2:
            if _MD_SEPARATOR_RE.match(line):
                continue
            cells = [_md_clean(c) for c in line.strip("|").split("|")]
            if len([c for c in cells if c]) >= 2:
                if rows is None:
                    rows = []
                rows.append(cells)
                continue
        close()
        clean = _md_clean(line)
        text_parts.append(clean)
        h = _MD_HEADING_RE.match(raw)
        code = road_code(clean)
        if code:
            if h:
                last_heading = code
            else:
                last_text = code
    close()
    roads = [t for t in (_parse_table(name, r) for name, r in tables) if t is not None]
    return FogBulletin(parse_issue_date(" ".join(text_parts)), tuple(roads))


def parse_any(body: str) -> FogBulletin:
    """Parse a page that may be HTML (direct fetch) or Markdown/text (relay).

    HTML is tried first when the body looks like HTML; when that yields no
    road tables the Markdown reader is tried, and the better result wins.
    """
    body = body or ""
    looks_html = bool(re.search(r"<\s*(table|html|body|div)\b", body, re.IGNORECASE))
    first = parse_bulletin(body) if looks_html else parse_bulletin_text(body)
    if first.roads:
        return first
    second = parse_bulletin_text(body) if looks_html else parse_bulletin(body)
    if second.roads:
        return second
    return FogBulletin(first.issue_date or second.issue_date, ())


def _parse_table(name: str | None, rows: list[list[str]]) -> RoadTable | None:
    if not name:
        return None
    header_i, cols = None, []
    for i, row in enumerate(rows):
        found = [(j, parse_window(cell)) for j, cell in enumerate(row)]
        found = [(j, w) for j, w in found if w is not None]
        if len(found) >= 3:
            header_i, cols = i, found
            break
    if header_i is None:
        return None
    windows = tuple(w for _, w in cols)
    sectors: list[SectorForecast] = []
    for row in rows[header_i + 1 :]:
        if not row or not row[0].strip() or parse_window(row[0]):
            continue
        sector = row[0].strip()
        if sector.lower() in {"sector", "sectors"}:
            continue
        levels = tuple(normalize_fog(row[j]) if j < len(row) else None for j, _ in cols)
        if all(lv is None for lv in levels):
            continue
        sectors.append(SectorForecast(name, sector, levels))
    if not sectors:
        return None
    return RoadTable(name, windows, tuple(sectors))


def merge(*bulletins: FogBulletin | None) -> FogBulletin | None:
    """Join the motorway and highway pages into one bulletin (newest issue date)."""
    got = [b for b in bulletins if b is not None and b.roads]
    if not got:
        return None
    dates = [b.issue_date for b in got if b.issue_date]
    return FogBulletin(max(dates) if dates else None, tuple(r for b in got for r in b.roads))


def age_days(issue: date | None, today: date) -> int | None:
    return None if issue is None else (today - issue).days


def is_stale(issue: date | None, today: date, max_age_days: int) -> bool:
    """A bulletin without a readable issue date counts as stale."""
    age = age_days(issue, today)
    return age is None or age > max_age_days or age < -1


# --- Sector names -> lookup keys ------------------------------------------------

_ALIASES = {
    "sawabi": "swabi",
    "sheikhupura": "sheikhupura",
    "sheikhpura": "sheikhupura",
    "dikhan": "dikhan",
    "deraismailkhan": "dikhan",
    "rykhan": "rahimyarkhan",
    "ryk": "rahimyarkhan",
    "miachannu": "mianchannu",
    "mianchanu": "mianchannu",
    "jaccobabad": "jacobabad",
    "lasbella": "lasbela",
    "pashin": "pishin",
    "gawadar": "gwadar",
    "muslimbag": "muslimbagh",
    "kallarkahar": "kallarkahar",
    "kalarkahar": "kallarkahar",
    "pindibhatian": "pindibhattian",
    "kotmomen": "kotmomin",
}


def _place_key(name: str) -> str:
    k = re.sub(r"[^a-z]", "", name.lower())
    return _ALIASES.get(k, k)


def sector_key(road: str, sector: str) -> tuple[str, frozenset[str]] | None:
    """Order-insensitive key: ("M2", {"islamabad", "kallarkahar"})."""
    parts = re.split(r"\s*(?:-|–|—|\bto\b)\s*", sector.strip(), flags=re.IGNORECASE)
    parts = [_place_key(p) for p in parts if p.strip()]
    parts = [p for p in parts if p]
    if len(parts) != 2:
        return None
    return road_family(road), frozenset(parts)
