"""Adapter für die MVG München (MVG-zoom-API hinter mvg.de).

Endpoint: https://www.mvg.de/.rest/mvgZoom/api/stations
VOLLSNAPSHOT: Status IN_BETRIEB / AUSSER_BETRIEB / UNBEKANNT, inkl. geplanter
Sperrungen (planned: {description, until}). Wir übernehmen nur FAHRSTUHL
(Rolltreppen liefert die API auch – späteres Feature).

Hinweis MVG-Impressum: private, nicht-kommerzielle, gemäßigte Nutzung wird
geduldet. Ein Abruf alle 5 Minuten ist gemäßigt; nicht aggressiver pollen.
Koordinaten im Feed sind Stationsplan-Pixel, keine Geokoordinaten -> weglassen.
"""
from __future__ import annotations

from datetime import datetime, timezone

import httpx

URL = "https://www.mvg.de/.rest/mvgZoom/api/stations"

_STATE = {"IN_BETRIEB": "ACTIVE", "AUSSER_BETRIEB": "INACTIVE", "UNBEKANNT": "UNKNOWN"}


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


def _datum(wert) -> str | None:
    """Datum als TT.MM.JJJJ. Die MVG schickt mal Millisekunden, mal ISO-Text.

    Unlesbares ergibt None: Ein Zusatzfeld darf nie die ganze Quelle lahmlegen.
    """
    try:
        if isinstance(wert, str) and not wert.strip().isdigit():
            return datetime.fromisoformat(wert.strip().replace("Z", "+00:00")).strftime("%d.%m.%Y")
        return datetime.fromtimestamp(int(wert) / 1000, tz=timezone.utc).strftime("%d.%m.%Y")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def parse(stations: list) -> list[dict]:
    lifts = []
    for st in stations or []:
        name = st.get("name") or f"efa:{st.get('efaId')}"
        # identifier ist nur je (Station, Typ) eindeutig -> Laufindex je Duplikat
        gesehen: dict[str, int] = {}
        for dev in st.get("transportDevices") or []:
            if dev.get("type") != "FAHRSTUHL":
                continue
            ident = dev.get("identifier") or dev.get("name") or "X"
            n = gesehen.get(ident, 0)
            gesehen[ident] = n + 1
            suffix = f"-{n+1}" if n else ""
            expl = None
            planned = dev.get("planned")
            if planned and planned.get("status") == "AUSSER_BETRIEB":
                bis = _datum(planned.get("until"))
                bis_s = f", vsl. bis {bis}" if bis else ""
                expl = f"{planned.get('description') or 'Geplante Sperrung'}{bis_s}"
            lifts.append({
                "id": f"mvg:{st.get('efaId')}-{ident}{suffix}",
                "source": "mvg",
                "source_id": f"{st.get('efaId')}/{ident}{suffix}",
                "type": "ELEVATOR",
                "station_number": None,
                "station_name": name,
                "description": (dev.get("description") or f"Aufzug {ident}").strip(),
                "lat": None,   # Feed-Koordinaten sind Stationsplan-Pixel
                "lon": None,
                "operator": "MVG",
                "state": _STATE.get(dev.get("status"), "UNKNOWN"),
                "state_explanation": expl,
            })
    return lifts
