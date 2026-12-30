"""Adapter für die üstra Hannover (aufzuege.uestra.de, server-gerendert).

Je Anlage ein Block <div class="panel panel-default"> mit Kennung (z.B. "Gs.79"),
Haltestelle (<h3>), Ebenen (<strong> in ul.linesList) und Meldung (div.alert).
Erst kommen gestörte Aufzüge, dann geplante Wartungen, dann Rolltreppen.
STÖRUNGSLISTE, kein Vollsnapshot.
"""
from __future__ import annotations

import html as htmllib
import re

import httpx

URL = "https://aufzuege.uestra.de/ApplianceStatus"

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


def _finde(muster: str, block: str) -> list[str]:
    return [t for t in (_text(x) for x in re.findall(muster, block, re.DOTALL)) if t]


def parse_page(page: str) -> list[dict]:
    kopf = re.search(r"(\d+)\s*/\s*\d+\s*(?:</[^>]+>\s*)*Aufzügen außer Betrieb", page)
    ende = re.search(r"Rolltreppen außer Betrieb", page)
    if not kopf or not ende:
        raise ValueError("üstra: Abschnitt der Aufzüge nicht gefunden, Seite umgebaut?")
    wartung = re.search(r"Wartung(?:en)? geplant", page)
    grenze = wartung.start() if wartung else ende.start()

    lifts: list[dict] = []
    for m in re.finditer(r'<div class="panel panel-default">(.*?)(?=<div class="panel panel-default">|\Z)',
                         page[:ende.start()], re.DOTALL):
        block = m.group(1)
        kennung = _finde(r'<a[^>]*class="labelheader[^>]*>(.*?)</a>', block)
        station = _finde(r"<h3[^>]*>(.*?)</h3>", block)
        if not kennung or not station:
            continue
        ebenen = " <> ".join(_finde(r'layerContentBox">\s*<div>\s*<strong>(.*?)</strong>', block))
        richtung = " / ".join(dict.fromkeys(_finde(r"</div>\s*<span>(.*?)</span>", block)))
        lage = ebenen + (f" ({richtung})" if richtung else "")
        meldung = _finde(r'<div class="alert[^>]*>(.*?)</div>', block)
        gestoert = m.start() < grenze
        lifts.append({
            "id": f"uestra:{kennung[0].lower()}",
            "source": "uestra",
            "source_id": kennung[0],
            "type": "ELEVATOR",
            "station_number": None,
            "station_name": station[0],
            "description": f"Aufzug {kennung[0]}" + (f": {lage}" if lage else ""),
            "lat": None,
            "lon": None,
            "operator": "üstra Hannover",
            # Geplante Wartung: Ob der Aufzug gerade fährt, sagt die Seite nicht.
            "state": "INACTIVE" if gestoert else "UNKNOWN",
            "state_explanation": (("" if gestoert else "Wartung geplant: ") + " ".join(meldung))[:200] or None,
        })
    anzahl = sum(l["state"] == "INACTIVE" for l in lifts)
    if anzahl != int(kopf.group(1)):
        raise ValueError(f"üstra: {anzahl} Störungen erkannt, Seite nennt {kopf.group(1)}")
    return lifts
