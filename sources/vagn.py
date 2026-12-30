"""Adapter für die VAG Nürnberg (Fahrplanänderungen-&-Störungen-Seite).

Server-gerendert (TYPO3). Aufzugsstörungen stehen in einer eigenen Sektion
"Aufzugsstörungen (N)"; existiert die Sektion nicht, gibt es aktuell keine
Störungen. Einträge:

    Stadtgrenze, Aufzug außer Betrieb
    Bahnsteig (Ri. Fürth) <> Straßenebene
    Letzte Aktualisierung: 30.05.2026 um 05:05 Uhr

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
        return parse_text(_to_text(r.text))
    finally:
        if own_client:
            client.close()


def _to_text(page_html: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page_html,
                  flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<br\s*/?>|</p>|</div>|</h\d>|</li>|</a>|</strong>", "\n",
                  text, flags=re.IGNORECASE)
    text = _TAG_RE.sub(" ", text)
    text = htmllib.unescape(text)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def parse_text(text: str) -> list[dict]:
    lines = text.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if re.match(r"^Aufzugsstörungen(\s*\(\d+\))?$", ln):
            start = i + 1
            break
    if start is None:
        # Früher hieß das "keine Störungen". Seit dem Umbau der Seite hieß es aber:
        # Abschnitt umbenannt, alle Störungen übersehen.
        raise ValueError("VAG: Abschnitt der Aufzugsstörungen nicht gefunden")

    lifts: list[dict] = []
    station = None
    lage_teile: list[str] = []
    for ln in lines[start:]:
        # Sektionsende: nächste Überschrift ("U-Bahn ...", "Aktuelle ...", "Tram/Bus (N)")
        if re.match(r"^(Aktuelle |U-Bahn|Tram|Bus)\b", ln):
            break
        m = re.match(r"^(.+?),\s*Aufzug außer Betrieb$", ln)
        if m:
            _flush(lifts, station, lage_teile)
            station, lage_teile = m.group(1).strip(), []
        elif ln.startswith("Letzte Aktualisierung"):
            _flush(lifts, station, lage_teile)
            station, lage_teile = None, []
        elif station:
            lage_teile.append(ln)
    _flush(lifts, station, lage_teile)
    return lifts


def _flush(lifts: list, station: str | None, lage_teile: list[str]) -> None:
    if not station:
        return
    lage = " ".join(lage_teile).strip()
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
        "state_explanation": "Außer Betrieb (VAG)",
    })
