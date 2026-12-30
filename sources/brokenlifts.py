"""Adapter für brokenlifts.org (Berlin/Brandenburg: BVG + S-Bahn, via Sozialhelden/VBB).

Der frühere RSS-Feed existiert nicht mehr; die neue Seite ist server-gerendert
und listet auf der Startseite alle AKTUELLEN Störungen mit stabilen IDs:

    <a href=".../station/de:11000:900100003">S+U Alexanderplatz Bhf</a>
    <a href=".../station/de:11000:900100003/5951">1</a>   <- defekter Aufzug 5951

Wir parsen genau diese Links. Semantik wie gehabt (Störungsliste, kein
Vollsnapshot):
  - Aufzug auf der Startseite  -> state = INACTIVE
  - bekannter Aufzug, der nicht mehr gelistet ist -> state = ACTIVE
"""
from __future__ import annotations

import html as htmllib
import re

import httpx

BASE_URL = "https://brokenlifts.org/"

# Stations-Link mit Name als Linktext (auch mit verschachtelten Tags)
_STATION_RE = re.compile(
    r'<a[^>]+href="[^"]*?/station/(de:[^"/]+)"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
# Aufzugs-Link: /station/<stationId>/<liftId>
_LIFT_RE = re.compile(
    r'href="[^"]*?/station/(de:[^"/]+)/(\d+)"',
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")


def fetch_disruptions(client: httpx.Client | None = None) -> list[dict]:
    own_client = client is None
    client = client or httpx.Client(timeout=30, follow_redirects=True,
                                    headers={"User-Agent": "aufzugsstatus-service"})
    try:
        r = client.get(BASE_URL)
        r.raise_for_status()
        return parse_page(r.text)
    finally:
        if own_client:
            client.close()


def parse_page(page: str) -> list[dict]:
    # Stationsnamen einsammeln: erste Nennung pro Station gewinnt
    names: dict[str, str] = {}
    for station_id, inner in _STATION_RE.findall(page):
        name = htmllib.unescape(_TAG_RE.sub("", inner)).strip()
        if name and station_id not in names:
            names[station_id] = name

    lifts: list[dict] = []
    seen: set[str] = set()
    for station_id, lift_num in _LIFT_RE.findall(page):
        source_id = f"{station_id}/{lift_num}"
        if source_id in seen:
            continue
        seen.add(source_id)
        lifts.append({
            "id": f"brokenlifts:{station_id}-{lift_num}",
            "source": "brokenlifts",
            "source_id": source_id,
            "type": "ELEVATOR",
            "station_number": None,
            "station_name": names.get(station_id, station_id),
            "description": f"Anlage {lift_num}",
            "lat": None,
            "lon": None,
            "operator": "BVG/S-Bahn Berlin (VBB)",
            "state": "INACTIVE",
            "state_explanation": "Außer Betrieb (brokenlifts.org)",
        })
    return lifts
