"""Verfügbarkeitsstatistik pro Aufzug aus der Event-Historie.

Rekonstruiert aus den Statuswechsel-Events die INACTIVE-Zeiträume in einem
Zeitfenster und berechnet daraus die Verfügbarkeit in Prozent. Wichtig:
Die Daten existieren erst seit Start des Pollers — 'beobachtet_seit' im
Ergebnis macht das transparent.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from db import db


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def verfuegbarkeit(lift_id: str, tage: int = 30) -> dict | None:
    now = datetime.now(timezone.utc)
    fenster_start = now - timedelta(days=tage)

    with db() as con:
        lift = con.execute("SELECT id FROM lifts WHERE id=?", (lift_id,)).fetchone()
        if lift is None:
            return None
        erste = con.execute(
            "SELECT MIN(created_at) t FROM events WHERE lift_id=?", (lift_id,),
        ).fetchone()["t"]
        vorher = con.execute(
            """SELECT new_state FROM events WHERE lift_id=? AND created_at < ?
               ORDER BY created_at DESC LIMIT 1""",
            (lift_id, fenster_start.isoformat(timespec="seconds")),
        ).fetchone()
        events = con.execute(
            """SELECT new_state, created_at FROM events
               WHERE lift_id=? AND created_at >= ? ORDER BY created_at""",
            (lift_id, fenster_start.isoformat(timespec="seconds")),
        ).fetchall()

    if erste is None:
        return None
    beobachtet_seit = _parse(erste)
    # Fenster beginnt frühestens mit der ersten Beobachtung
    start = max(fenster_start, beobachtet_seit)
    beobachtet_s = (now - start).total_seconds()
    if beobachtet_s <= 0:
        return None

    zustand = (vorher["new_state"] if vorher else None) or "ACTIVE"
    cursor = start
    inaktiv_s = 0.0
    stoerungen = 0
    for ev in events:
        t = _parse(ev["created_at"])
        if t < start:
            continue
        if zustand == "INACTIVE":
            inaktiv_s += (t - cursor).total_seconds()
        if ev["new_state"] == "INACTIVE" and zustand != "INACTIVE":
            stoerungen += 1
        zustand = ev["new_state"] or zustand
        cursor = t
    if zustand == "INACTIVE":
        inaktiv_s += (now - cursor).total_seconds()

    return {
        "lift_id": lift_id,
        "zeitraum_tage": tage,
        "beobachtet_seit": beobachtet_seit.isoformat(timespec="seconds"),
        "beobachtet_stunden": round(beobachtet_s / 3600, 1),
        "verfuegbarkeit_prozent": round(100 * (1 - inaktiv_s / beobachtet_s), 1),
        "ausfall_stunden": round(inaktiv_s / 3600, 1),
        "stoerungen": stoerungen,
    }


def problemaufzuege(tage: int = 30, limit: int = 20, min_stunden: float = 24.0) -> list[dict]:
    """Aufzüge mit der schlechtesten Verfügbarkeit im Zeitraum.

    min_stunden: Mindest-Beobachtungszeit, damit frisch erfasste Anlagen die
    Liste nicht verzerren.
    """
    with db() as con:
        ids = [r["id"] for r in con.execute(
            "SELECT DISTINCT lift_id AS id FROM events WHERE created_at >= ?",
            ((datetime.now(timezone.utc) - timedelta(days=tage)).isoformat(timespec="seconds"),),
        )]
    ergebnisse = []
    for lift_id in ids:
        s = verfuegbarkeit(lift_id, tage)
        if s and s["beobachtet_stunden"] >= min_stunden and s["verfuegbarkeit_prozent"] < 100:
            ergebnisse.append(s)
    ergebnisse.sort(key=lambda s: s["verfuegbarkeit_prozent"])
    ergebnisse = ergebnisse[:limit]

    # Anzeigedaten dazu
    if ergebnisse:
        with db() as con:
            for s in ergebnisse:
                row = con.execute(
                    "SELECT station_name, station_number, description FROM lifts WHERE id=?",
                    (s["lift_id"],),
                ).fetchone()
                if row:
                    s["station"] = row["station_name"] or f"Bahnhof {row['station_number']}"
                    s["lage"] = row["description"]
    return ergebnisse
