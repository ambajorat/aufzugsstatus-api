"""Adapter für die VAG Nürnberg (Fahrplanänderungen-&-Störungen-Seite).

Server-gerendert (TYPO3, Aufbau seit Winter 2026). Je Thema ein Abschnitt
<section class="vagmiss-group ..." aria-labelledby="vagmiss-group-aufzug">, darin
je Störung ein <article>: "Scharfreiterring, Aufzug außer Betrieb" und die Lage.

STÖRUNGSLISTE, kein Vollsnapshot. Keine stabilen Kennungen -> ID aus
Station + Lage.
"""
from __future__ import annotations

import hashlib
import html as htmllib
import re

import httpx

URL = "https://www.vag.de/fahrplan/fahrplanaenderungen-stoerungen"

_TAG_RE = re.compile(r"<[^>]+>")


def fetch_disruptions(client: httpx.Client | None = None) -> list[dict]:
    own_client = client is None
    client = client or httpx.Client(timeout=60, follow_redirects=True,
                                    headers={"User-Agent": "aufzugsstatus-service"})
    try:
        r = client.get(URL)
        r.raise_for_status()
        return parse_page(r.text)
    finally:
        if own_client:
            client.close()


def _text(stueck: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(_TAG_RE.sub(" ", stueck))).strip()


def parse_page(page: str) -> list[dict]:
    abschnitte = dict(re.findall(
        r'<section class="vagmiss-group[^"]*" aria-labelledby="vagmiss-group-([^"]+)">(.*?)</section>',
        page, re.DOTALL))
    if not abschnitte:
        raise ValueError("VAG: keine Meldungsabschnitte gefunden, Seite umgebaut?")
    if "aufzug" not in abschnitte:
        return []   # andere Themen da, Aufzüge nicht: gerade keine Störung
    abschnitt = abschnitte["aufzug"]

    lifts = []
    for karte in re.findall(r"<article[^>]*>(.*?)</article>", abschnitt, re.DOTALL):
        absaetze = [_text(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", karte, re.DOTALL)]
        m = re.match(r"^(.+?),\s*(Aufzug .+)$", absaetze[0]) if absaetze else None
        if not m:
            continue
        station, meldung = m.groups()
        lage = " ".join(t for t in absaetze[1:] if not t.startswith("Letzte Aktualisierung"))
        h = hashlib.sha1(f"{station}|{lage}".encode()).hexdigest()[:8]
        slug = re.sub(r"[^a-z0-9]+", "-", station.lower()).strip("-")
        lifts.append({
            "id": f"vagn:{slug}-{h}",
            "source": "vagn",
            "source_id": f"{station}/{lage}"[:120],
            "type": "ELEVATOR",
            "station_number": None,
            "station_name": station,
            "description": lage or "Aufzug",
            "lat": None,
            "lon": None,
            "operator": "VAG Nürnberg",
            "state": "INACTIVE",
            "state_explanation": f"{meldung} (VAG)",
        })
    anzahl = re.search(r'aria-label="(\d+) Meldung', abschnitt)
    if anzahl and int(anzahl.group(1)) != len(lifts):
        raise ValueError(f"VAG: {len(lifts)} Störungen erkannt, Seite nennt {anzahl.group(1)}")
    return lifts
