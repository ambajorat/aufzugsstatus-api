"""Adapter für den BVG-Aufzugsstörungs-Feed (Berlin).

Nutzt den Backend-Endpoint der bvg.de-Störungsmeldungen-Seite:
    https://www.bvg.de/disruption-reports-service/disruptions/v1/de

Liefert einen STÖRUNGS-Feed (nur INACTIVE-Aufzüge), analog zu brokenlifts:
sobald ein Aufzug wieder funktioniert, verschwindet er aus dem Feed;
der Poller markiert ihn dann automatisch als restored.

Fokus: messageType = "ELEVATOR" – TRAFFIC-Meldungen werden ignoriert.
"""
from __future__ import annotations

import re
import httpx

BASE = "https://www.bvg.de/disruption-reports-service/disruptions/v1/de"


def fetch_disruptions(client: httpx.Client | None = None) -> list[dict]:
    own_client = client is None
    client = client or httpx.Client(timeout=60, follow_redirects=True,
                                    headers={"User-Agent": "aufzugsstatus-service",
                                             "Accept": "application/json"})
    try:
        elements: list[dict] = []
        for page in range(1, 20):  # safeguard, real: ~5
            r = client.get(BASE, params={"page": page, "size": 100})
            r.raise_for_status()
            data = r.json()
            elements.extend(data.get("elements", []))
            if page >= data.get("numPages", 1):
                break
        return zusammenfassen(
            [_map(e) for e in elements if e.get("messageType") == "ELEVATOR"])
    finally:
        if own_client:
            client.close()


_TAG_RE = re.compile(r"<[^>]+>")


def _extract_location(html_content: str) -> str | None:
    """Aus dem Content-HTML den Aufzugs-Standort in Klammern rausziehen.

    Beispiel: "Der Aufzug im Bahnhof U Unter den Linden (Straße < > Bahnsteig U5)…"
               → "Straße < > Bahnsteig U5"
    """
    plain = _TAG_RE.sub("", html_content or "").strip()
    m = re.search(r"Bahnhof [^(]+\(([^)]+)\)", plain)
    return m.group(1).strip() if m else None


def stabile_id(station: str, lage: str) -> str:
    """ID aus Station und Lage. Die Nummer im Feed gehört zur Meldung, nicht zum
    Aufzug: Mit ihr entstand bei jeder Störung ein neuer Aufzug."""
    def slug(text: str) -> str:
        text = text.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
        return re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return f"bvg:{slug(station)}:{slug(lage)}"


def zusammenfassen(lifts: list[dict]) -> list[dict]:
    """Mehrere Meldungen zum selben Aufzug ergeben einen Eintrag."""
    return list({l["id"]: l for l in lifts}.values())


def _map(e: dict) -> dict:
    station = (e.get("stationOne") or {}).get("displayName") or "Unbekannt"
    content = (e.get("content") or [{}])[0]
    location = _extract_location(content.get("content", ""))
    headline = (content.get("headline") or "").strip()
    desc = location or headline or "Aufzug"

    end = e.get("endDate")
    expl_parts = [headline] if headline and location else []
    if end:
        expl_parts.append(f"voraussichtlich bis {end[:10]}")
    expl = " · ".join(expl_parts) if expl_parts else None

    return {
        "id": stabile_id(station, desc),
        "source": "bvg",
        "source_id": str(e["id"]),
        "type": "ELEVATOR",
        "station_number": None,
        "station_name": station,
        "description": desc,
        "lat": None,
        "lon": None,
        "operator": "BVG (Berlin)",
        "state": "INACTIVE",
        "state_explanation": expl,
    }
