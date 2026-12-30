"""Adapter für die SSB Stuttgart (Aufzüge-und-Rolltreppen-Meldungsseite).

Server-gerendert (TYPO3). Einträge:

    25.08.2026 - 01.09.2026
    Haltestelle Rathaus
    An der Haltestelle Rathaus ist der Aufzug von Gleis 2/3 ... außer Betrieb.

Wir übernehmen nur "Haltestelle ..."-Einträge (SSB-Stadtbahn). Einträge
"Bahnhof ..." sind S-Bahn-/DB-Stationen, die FaSta bereits abdeckt.
STÖRUNGSLISTE, kein Vollsnapshot; IDs aus Station + Beschreibungs-Hash.
"""
from __future__ import annotations

import hashlib
import html as htmllib
import re

import httpx

URL = "https://www.ssb-ag.de/kundeninfo/aktuelle-meldungen/aufzuege-und-rolltreppen/"

_TAG_RE = re.compile(r"<[^>]+>")
_ZEITRAUM_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}\s*-\s*\d{2}\.\d{2}\.\d{4}$")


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
    text = re.sub(r"<br\s*/?>|</p>|</div>|</h\d>|</li>", "\n", text, flags=re.IGNORECASE)
    text = _TAG_RE.sub(" ", text)
    text = htmllib.unescape(text)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def parse_text(text: str) -> list[dict]:
    lines = text.splitlines()
    lifts: list[dict] = []
    i = 0
    while i < len(lines):
        if _ZEITRAUM_RE.match(lines[i]) and i + 2 < len(lines):
            zeitraum = lines[i]
            titel = lines[i + 1]
            # Beschreibung: nächste Zeile(n) bis zum nächsten Zeitraum/Footer
            j = i + 2
            besch_teile = []
            while j < len(lines) and not _ZEITRAUM_RE.match(lines[j]) \
                    and lines[j] not in ("Allgemeines",):
                besch_teile.append(lines[j])
                j += 1
                if len(besch_teile) >= 3:
                    break
            beschreibung = " ".join(besch_teile).strip()
            m = re.match(r"^(Haltestelle|Bahnhof)\s+(.+)$", titel)
            if m and "aufzug" in beschreibung.lower() or (m and "Aufzüge" in beschreibung):
                art, station = m.group(1), m.group(2).strip()
                if art == "Haltestelle":   # "Bahnhof" = S-Bahn/DB -> FaSta
                    h = hashlib.sha1(beschreibung.encode()).hexdigest()[:8]
                    slug = re.sub(r"[^a-z0-9]+", "-", station.lower()).strip("-")
                    bis = zeitraum.split("-")[-1].strip()
                    lifts.append({
                        "id": f"ssb:{slug}-{h}",
                        "source": "ssb",
                        "source_id": f"{station}/{h}",
                        "type": "ELEVATOR",
                        "station_number": None,
                        "station_name": station,
                        "description": beschreibung[:200],
                        "lat": None,
                        "lon": None,
                        "operator": "SSB Stuttgart",
                        "state": "INACTIVE",
                        "state_explanation": f"Außer Betrieb, gemeldet bis {bis}",
                    })
            i = j
        else:
            i += 1
    return lifts
