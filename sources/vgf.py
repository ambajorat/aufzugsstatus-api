"""Adapter für die VGF Frankfurt (Status-Aufzüge-Seite, server-gerendert).

Quelle: https://www.vgf-ffm.de/de/fahrgastinfo/barrierefreies-reisen/status-aufzuege
Liefert nur STÖRUNGEN (kein Vollsnapshot). Einträge mit Betreiber
"Deutsche Bahn" überspringen wir — die deckt FaSta bereits präziser ab.

Das Parsing arbeitet auf dem tag-bereinigten Seitentext (robuster gegen
Markup-Details als HTML-Regexe): Blöcke der Form

    1 Bockenheimer Warte
    Lage/Beschreibung <text>
    Nummer: 2
    Status <Störung|Umbauarbeiten|unbekannt>
    Dauer Von <dd.mm.yyyy> bis <dd.mm.yyyy|Unbekannt>
    Unternehmen: <...>
"""
from __future__ import annotations

import html as htmllib
import re

import httpx

URL = "https://www.vgf-ffm.de/de/fahrgastinfo/barrierefreies-reisen/status-aufzuege"

_TAG_RE = re.compile(r"<[^>]+>")
_STATION_RE = re.compile(r"^\d+\s+(\S.*)$")
_STATUS_MAP = {"störung": "INACTIVE", "umbauarbeiten": "INACTIVE", "unbekannt": "UNKNOWN"}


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
    station = None
    i = 0
    while i < len(lines):
        line = lines[i]
        m = _STATION_RE.match(line)
        # Stationszeile: "1 Bockenheimer Warte" direkt vor einem Lage-Block
        if m and i + 1 < len(lines) and lines[i + 1].startswith("Lage/Beschreibung"):
            station = m.group(1).strip()
        if line.startswith("Lage/Beschreibung") and station:
            eintrag, i = _parse_eintrag(lines, i, station)
            if eintrag:
                lifts.append(eintrag)
            continue
        i += 1
    return lifts


def _parse_eintrag(lines: list[str], start: int, station: str) -> tuple[dict | None, int]:
    lage_teile: list[str] = []
    nummer = status = von = bis = unternehmen = None
    i = start
    first = lines[i][len("Lage/Beschreibung"):].strip()
    if first:
        lage_teile.append(first)
    i += 1
    while i < len(lines):
        line = lines[i]
        if _STATION_RE.match(line) and i + 1 < len(lines) \
                and lines[i + 1].startswith("Lage/Beschreibung"):
            break
        if line.startswith("Lage/Beschreibung"):
            break
        if line.startswith("Nummer:"):
            nummer = line.split(":", 1)[1].strip()
        elif line == "Status" and i + 1 < len(lines):
            status = lines[i + 1].strip(); i += 1
        elif line.startswith("Status "):
            status = line[len("Status "):].strip()
        elif line == "Von" and i + 1 < len(lines):
            von = lines[i + 1].strip(); i += 1
        elif line == "bis" and i + 1 < len(lines):
            bis = lines[i + 1].strip(); i += 1
        elif line.startswith("Unternehmen:"):
            unternehmen = line.split(":", 1)[1].strip()
            i += 1
            break
        elif line not in ("Dauer", "Legende") and nummer is None:
            lage_teile.append(line)
        i += 1

    if unternehmen and "deutsche bahn" in unternehmen.lower():
        return None, i          # deckt FaSta bereits ab
    if nummer is None:
        return None, i
    lage = " ".join(lage_teile).strip()
    expl_teile = [t for t in (status, f"bis vsl. {bis}" if bis and bis.lower() != "unbekannt" else None) if t]
    slug = re.sub(r"[^a-z0-9]+", "-", station.lower()).strip("-")
    return {
        "id": f"vgf:{slug}-{nummer}",
        "source": "vgf",
        "source_id": f"{station}/{nummer}",
        "type": "ELEVATOR",
        "station_number": None,
        "station_name": station,
        "description": (f"Aufzug {nummer}: {lage}"[:160] if lage else f"Aufzug {nummer}"),
        "lat": None,
        "lon": None,
        "operator": "VGF",
        "state": _STATUS_MAP.get((status or "").lower(), "INACTIVE"),
        "state_explanation": ", ".join(expl_teile) or None,
    }, i
