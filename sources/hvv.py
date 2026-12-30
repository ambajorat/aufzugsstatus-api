"""Adapter für den HVV-Aufzugsplan (Hamburg + Umland).

Nutzt den offenen JSON-Endpoint hinter hvv.de/de/aufzuege:
    https://www.hvv.de/elevators

Liefert einen VOLLSNAPSHOT aller Anlagen (nicht nur Störungen):
    state  1 = in Betrieb, 0 = außer Betrieb, -1 = kann keinen Zustand melden
    instCause = Störungsgrund/Hinweis

Achtung: lon/lat im Feed sind schematische Kartenkoordinaten des
Aufzugsplans, KEINE Geokoordinaten — wir übernehmen sie deshalb nicht.
(Über die mitgelieferte osmId ließen sich später echte Koordinaten aus
OpenStreetMap auflösen.)
"""
from __future__ import annotations

import httpx

URL = "https://www.hvv.de/elevators"

_STATE = {1: "ACTIVE", 0: "INACTIVE", -1: "UNKNOWN"}


def fetch_facilities(client: httpx.Client | None = None) -> list[dict]:
    own_client = client is None
    client = client or httpx.Client(timeout=60, follow_redirects=True,
                                    headers={"User-Agent": "aufzugsstatus-service"})
    try:
        r = client.get(URL)
        r.raise_for_status()
        return parse(r.json())
    finally:
        if own_client:
            client.close()


def parse(data: dict) -> list[dict]:
    lifts: list[dict] = []
    for station in data.get("stations", []):
        gfx_id = station.get("gfxId", "")
        name = (station.get("mainSubStation") or {}).get("stationName") or gfx_id
        for label, e in (station.get("elevators") or {}).items():
            desc = (e.get("description") or "").replace("\n", " ").strip()
            lifts.append({
                "id": f"hvv:{gfx_id}-{label}",
                "source": "hvv",
                "source_id": f"{gfx_id}/{label}",
                "type": "ELEVATOR",
                "station_number": None,
                "station_name": name,
                "description": f"Aufzug {label}: {desc}" if desc else f"Aufzug {label}",
                "lat": None,   # Feed-Koordinaten sind schematisch, s.o.
                "lon": None,
                "operator": "HVV",
                "state": _STATE.get(e.get("state"), "UNKNOWN"),
                "state_explanation": (e.get("instCause") or "").strip() or None,
            })
    return lifts
