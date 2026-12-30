"""Adapter für die KVB Köln (offizielle Open-Data-Endpoints).

Quelle: https://www.kvb.koeln/service/open_data.html
  - alle Aufzüge:  /service/opendata/aufzuege/json         (GeoJSON, WGS84)
  - Störungen:     /service/opendata/aufzugsstoerung/json  (nur defekte)
Aktualisierung laut KVB ca. alle 15 Minuten. VOLLSNAPSHOT (beide kombiniert).
"""
from __future__ import annotations

import json
import re

import httpx

BASE = "https://data.webservice-kvb.koeln/service/opendata"

_BEZ_RE = re.compile(r"^(.*?)\s*-\s*H[ÜU]\s*\d+\s*\((.+)\)\s*$")


def fetch_facilities(client: httpx.Client | None = None) -> list[dict]:
    own_client = client is None
    client = client or httpx.Client(timeout=60, follow_redirects=True,
                                    headers={"User-Agent": "aufzugsstatus-service"})
    try:
        alle = _get(client, f"{BASE}/aufzuege/json")
        defekt = _get(client, f"{BASE}/aufzugsstoerung/json")
        return parse(alle, defekt)
    finally:
        if own_client:
            client.close()


def _get(client: httpx.Client, url: str) -> dict:
    r = client.get(url)
    r.raise_for_status()
    # Server liefert UTF-8, deklariert aber teils falsches Charset
    return json.loads(r.content.decode("utf-8", errors="replace"))


def parse(alle: dict, defekt: dict) -> list[dict]:
    defekte_kennungen = {
        f["properties"].get("Kennung")
        for f in (defekt or {}).get("features", [])
        if f.get("properties")
    }
    lifts = []
    for f in (alle or {}).get("features", []):
        p = f.get("properties") or {}
        kennung = p.get("Kennung")
        if not kennung:
            continue
        coords = (f.get("geometry") or {}).get("coordinates") or [None, None]
        bez = (p.get("Bezeichnung") or "").strip()
        m = _BEZ_RE.match(bez)
        if m:
            beschreibung, station = m.group(1).strip(), m.group(2).strip()
        else:
            beschreibung, station = bez or f"Aufzug {kennung}", bez or "KVB"
        lifts.append({
            "id": f"kvb:{kennung}",
            "source": "kvb",
            "source_id": kennung,
            "type": "ELEVATOR",
            "station_number": None,
            "station_name": station,
            "description": beschreibung,
            "lat": coords[1],
            "lon": coords[0],
            "operator": "KVB",
            "state": "INACTIVE" if kennung in defekte_kennungen else "ACTIVE",
            "state_explanation": p.get("Info") if kennung in defekte_kennungen else None,
        })
    return lifts
