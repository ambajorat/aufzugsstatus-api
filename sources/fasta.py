"""Adapter für die DB FaSta API (Station Facilities Status, v2).

Zugang: https://developers.deutschebahn.com → API-Produkt "FaSta" abonnieren
(kostenloser Plan reicht). Credentials in .env:
    DB_CLIENT_ID=...
    DB_API_KEY=...

Lizenz der Daten: CC BY 4.0 (Namensnennung "Deutsche Bahn AG" im Frontend!).
"""
from __future__ import annotations

import os

import httpx

BASE = "https://apis.deutschebahn.com/db-api-marketplace/apis/fasta/v2"


def _headers() -> dict:
    client_id = os.environ.get("DB_CLIENT_ID", "")
    api_key = os.environ.get("DB_API_KEY", "")
    if not client_id or not api_key:
        raise RuntimeError("DB_CLIENT_ID / DB_API_KEY fehlen (.env)")
    return {
        "DB-Client-Id": client_id,
        "DB-Api-Key": api_key,
        "Accept": "application/json",
    }


def fetch_facilities(client: httpx.Client | None = None) -> list[dict]:
    """Alle Aufzüge (keine Rolltreppen) im Normalschema zurückgeben."""
    own_client = client is None
    client = client or httpx.Client(timeout=60)
    try:
        r = client.get(
            f"{BASE}/facilities",
            params={"type": "ELEVATOR"},
            headers=_headers(),
        )
        r.raise_for_status()
        return [normalize(f) for f in r.json()]
    finally:
        if own_client:
            client.close()


def normalize(f: dict) -> dict:
    """FaSta-Facility → einheitliches Lift-Schema."""
    return {
        "id": f"fasta:{f['equipmentnumber']}",
        "source": "fasta",
        "source_id": str(f["equipmentnumber"]),
        "type": f.get("type", "ELEVATOR"),
        "station_number": f.get("stationnumber"),
        "station_name": None,  # wird über stations-Tabelle aufgelöst
        "description": f.get("description"),
        "lat": f.get("geocoordY"),
        "lon": f.get("geocoordX"),
        "operator": "DB InfraGO",
        "state": f.get("state", "UNKNOWN"),
        "state_explanation": f.get("stateExplanation"),
    }


def fetch_station(station_number: int, client: httpx.Client | None = None) -> dict | None:
    """Bahnhofsname zu einer stationnumber (für die stations-Tabelle)."""
    own_client = client is None
    client = client or httpx.Client(timeout=30)
    try:
        r = client.get(f"{BASE}/stations/{station_number}", headers=_headers())
        if r.status_code == 404:
            return None
        r.raise_for_status()
        d = r.json()
        return {"station_number": d["stationnumber"], "name": d.get("name", f"Bahnhof {station_number}")}
    finally:
        if own_client:
            client.close()
