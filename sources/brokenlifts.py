"""Adapter für brokenlifts.org (Berlin/Brandenburg: BVG + S-Bahn, via Sozialhelden/VBB).

Der frühere RSS-Feed existiert nicht mehr; die neue Seite ist server-gerendert
und listet auf der Startseite alle Stationen mit AKTUELLEN Störungen:

    <a href=".../station/de:11000:900100003">S+U Alexanderplatz Bhf</a>
    <a href=".../station/de:11000:900100003/5951" class="... elevator-link">1</a>
    <a href=".../station/de:11000:900100003/6745" class="... elevator-broken">2</a>

ACHTUNG: Je Station stehen dort ALLE Aufzüge, auch die laufenden. Defekt ist nur,
was die Klasse "elevator-broken" trägt.

Semantik (Störungsliste, kein Vollsnapshot):
  - "elevator-broken"          -> state = INACTIVE
  - ohne diese Klasse          -> state = ACTIVE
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
    r'<a[^>]+href="[^"]*?/station/(de:[^"/]+)/(\d+)"[^>]*>',
    re.IGNORECASE,
)
# "Aktuell sind 28 von 602 Aufzügen außer Betrieb", Tags dazwischen möglich
_ANZAHL_RE = re.compile(r"(\d+)\s*von\s*\d+\s*Aufzügen außer Betrieb")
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
    for treffer in _LIFT_RE.finditer(page):
        station_id, lift_num = treffer.groups()
        defekt = "elevator-broken" in treffer.group(0)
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
            "state": "INACTIVE" if defekt else "ACTIVE",
            "state_explanation": "Außer Betrieb (brokenlifts.org)" if defekt else None,
        })

    # Nach einem Umbau der Seite lieber laut scheitern als alles für heil halten.
    anzahl = _ANZAHL_RE.search(re.sub(r"\s+", " ", _TAG_RE.sub("", page)))
    gemeldet = int(anzahl.group(1)) if anzahl else None
    if gemeldet != 0 and not any(l["state"] == "INACTIVE" for l in lifts):
        raise ValueError(f"brokenlifts: keine Störung erkannt, Seite nennt {gemeldet}")
    return lifts
