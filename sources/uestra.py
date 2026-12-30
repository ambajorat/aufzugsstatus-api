"""Adapter für die üstra Hannover (aufzuege.uestra.de, server-gerendert).

Startseite listet aktuelle Störungen mit stabilen Anlagen-Kennungen
(z.B. "By.79"). Wir übernehmen nur den Aufzugs-Abschnitt (zwischen
"... Aufzügen außer Betrieb" und "... Rolltreppen außer Betrieb").
STÖRUNGSLISTE, kein Vollsnapshot.
"""
from __future__ import annotations

import html as htmllib
import re

import httpx

URL = "https://aufzuege.uestra.de/ApplianceStatus"

_TAG_RE = re.compile(r"<[^>]+>")
_KENNUNG_RE = re.compile(r"^[A-ZÄÖÜ][a-zäöü]{1,2}\.\d+[A-Z]?$")
_DATUM_RE = re.compile(r"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}")


def fetch_disruptions(client: httpx.Client | None = None) -> list[dict]:
    own_client = client is None
    client = client or httpx.Client(timeout=60, follow_redirects=True,
                                    headers={"User-Agent": "aufzugsstatus-service"})
    try:
        r = client.get(URL)
        r.raise_for_status()
        return parse_text(_to_text(r.text))
    finally:
        if own_client:
            client.close()


def _to_text(page_html: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page_html,
                  flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<br\s*/?>|</p>|</div>|</h\d>|</li>|</a>|</span>|</strong>|</b>",
                  "\n", text, flags=re.IGNORECASE)
    text = _TAG_RE.sub(" ", text)
    text = htmllib.unescape(text)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def parse_text(text: str) -> list[dict]:
    lines = text.splitlines()
    start = end = None
    for i, ln in enumerate(lines):
        if start is None and "Aufzügen außer Betrieb" in ln:
            start = i + 1
        elif start is not None and "Rolltreppen außer Betrieb" in ln:
            end = i
            break
    if start is None:
        return []
    segment = lines[start:end if end is not None else len(lines)]

    lifts: list[dict] = []
    i = 0
    while i < len(segment):
        if _KENNUNG_RE.match(segment[i]):
            kennung = segment[i]
            info = station = None
            meldung_teile: list[str] = []
            j = i + 1
            while j < len(segment) and not _KENNUNG_RE.match(segment[j]):
                ln = segment[j]
                if info is None and _DATUM_RE.search(ln):
                    info = ln
                    station = ln[:_DATUM_RE.search(ln).start()].strip(" -")
                elif info is not None:
                    meldung_teile.append(ln)
                j += 1
            if station:
                lage = info[_DATUM_RE.search(info).end():].strip(" -")
                lifts.append({
                    "id": f"uestra:{kennung.lower()}",
                    "source": "uestra",
                    "source_id": kennung,
                    "type": "ELEVATOR",
                    "station_number": None,
                    "station_name": station,
                    "description": f"Aufzug {kennung}" + (f": {lage}" if lage else ""),
                    "lat": None,
                    "lon": None,
                    "operator": "üstra Hannover",
                    "state": "INACTIVE",
                    "state_explanation": " ".join(meldung_teile)[:200] or None,
                })
            i = j
        else:
            i += 1
    return lifts
