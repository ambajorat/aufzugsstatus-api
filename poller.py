"""Poller: alle Quellen abrufen, Statuswechsel erkennen, Events + Alerts.

Aufruf per systemd-Timer alle 5 Minuten:  python3 poller.py
Einzelne Quellen:                          python3 poller.py fasta
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone, timedelta

from db import db, init_db
from alerts import dispatch_event
from sources import fasta, brokenlifts, hvv, kvb, mvg, vgf, uestra, vagn, ssb, bvg


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def upsert_lifts(source: str, lifts: list[dict], full_snapshot: bool) -> list[dict]:
    """Lifts einspielen, Statuswechsel als Events zurückgeben.

    full_snapshot=True  -> Quelle liefert ALLE Anlagen (FaSta): fehlende Anlagen
                           behalten ihren Status, last_seen bleibt alt.
    full_snapshot=False -> Quelle liefert nur STÖRUNGEN (brokenlifts): bekannte
                           Anlagen dieser Quelle, die fehlen, gelten als repariert.
    """
    ts = now()
    new_events: list[dict] = []
    with db() as con:
        # HVV überspringt Bahnhöfe, die FaSta schon abdeckt –
        # sonst zählen wir dieselben Aufzüge doppelt.
        if source == "hvv":
            fasta_stations = {r["station_name"] for r in con.execute(
                "SELECT DISTINCT station_name FROM lifts "
                "WHERE source='fasta' AND station_name IS NOT NULL")}
            lifts = [l for l in lifts if l.get("station_name") not in fasta_stations]
        # Plötzlich gar keine Störung mehr heißt meist: Seite umgebaut.
        if not full_snapshot and not lifts:
            offen = con.execute("SELECT COUNT(*) n FROM lifts WHERE source=? "
                                "AND state='INACTIVE'", (source,)).fetchone()["n"]
            if offen >= 3:
                raise ValueError(f"leere Liste trotz {offen} offener Störungen, nicht übernommen")
        seen_ids = set()
        for lift in lifts:
            seen_ids.add(lift["id"])
            row = con.execute("SELECT * FROM lifts WHERE id=?", (lift["id"],)).fetchone()
            if row is None:
                con.execute(
                    """INSERT INTO lifts (id, source, source_id, type, station_number,
                        station_name, description, lat, lon, operator, state,
                        state_explanation, state_since, last_seen, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (lift["id"], lift["source"], lift["source_id"], lift["type"],
                     lift["station_number"], lift["station_name"], lift["description"],
                     lift["lat"], lift["lon"], lift["operator"], lift["state"],
                     lift["state_explanation"], ts, ts, ts),
                )
                new_events.append(_event(con, lift["id"], "new", None, lift["state"],
                                         lift["state_explanation"], ts))
                # Neue Anlage, die direkt kaputt ist, soll auch alarmieren
                if lift["state"] == "INACTIVE":
                    new_events.append(_event(con, lift["id"], "disrupted", None,
                                             "INACTIVE", lift["state_explanation"], ts))
                continue

            old_state = row["state"]
            new_state = lift["state"]
            state_since = row["state_since"]
            if old_state != new_state:
                state_since = ts
                kind = ("disrupted" if new_state == "INACTIVE"
                        else "restored" if old_state == "INACTIVE" and new_state == "ACTIVE"
                        else "changed")
                new_events.append(_event(con, lift["id"], kind, old_state, new_state,
                                         lift["state_explanation"], ts))
            con.execute(
                """UPDATE lifts SET type=?, station_number=?, station_name=COALESCE(?, station_name),
                       description=COALESCE(?, description), lat=COALESCE(?, lat),
                       lon=COALESCE(?, lon), operator=?, state=?, state_explanation=?,
                       state_since=?, last_seen=?, updated_at=? WHERE id=?""",
                (lift["type"], lift["station_number"], lift["station_name"],
                 lift["description"], lift["lat"], lift["lon"], lift["operator"],
                 new_state, lift["state_explanation"], state_since, ts, ts, lift["id"]),
            )

        if not full_snapshot:
            # Störungs-Feed: Was bekannt und nicht mehr gemeldet ist, gilt als in
            # Betrieb. last_seen wird mitgeführt, sonst hält sweep_stale() jeden
            # reparierten Aufzug nach einer Stunde für verstummt.
            rows = con.execute(
                "SELECT id, state FROM lifts WHERE source=?", (source,)).fetchall()
            for row in rows:
                if row["id"] in seen_ids:
                    continue
                if row["state"] == "ACTIVE":
                    con.execute("UPDATE lifts SET last_seen=?, updated_at=? WHERE id=?",
                                (ts, ts, row["id"]))
                    continue
                con.execute(
                    "UPDATE lifts SET state='ACTIVE', state_explanation='Keine Störung gemeldet', "
                    "state_since=?, last_seen=?, updated_at=? WHERE id=?",
                    (ts, ts, ts, row["id"]),
                )
                art = "restored" if row["state"] == "INACTIVE" else "changed"
                new_events.append(_event(con, row["id"], art, row["state"],
                                         "ACTIVE", None, ts))
        # Letzter gelungener Abruf, auch wenn die Störungsliste leer war.
        con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    (f"quelle_ok:{source}", ts))
    return new_events


def _event(con, lift_id, event, old_state, new_state, explanation, ts) -> dict:
    con.execute(
        "INSERT INTO events (lift_id, event, old_state, new_state, explanation, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (lift_id, event, old_state, new_state, explanation, ts),
    )
    return {"lift_id": lift_id, "event": event, "old_state": old_state,
            "new_state": new_state, "explanation": explanation, "created_at": ts}


def resolve_station_names(limit: int = 25) -> None:
    """Fehlende Bahnhofsnamen für FaSta-Anlagen nachladen (schonend, in Häppchen)."""
    with db() as con:
        rows = con.execute(
            """SELECT DISTINCT l.station_number FROM lifts l
               LEFT JOIN stations s ON s.station_number = l.station_number
               WHERE l.station_number IS NOT NULL AND s.station_number IS NULL
               LIMIT ?""", (limit,),
        ).fetchall()
    if not rows:
        return
    import httpx
    with httpx.Client(timeout=30) as client:
        for row in rows:
            num = row["station_number"]
            try:
                st = fasta.fetch_station(num, client)
            except Exception as e:
                print(f"  Station {num}: {e}")
                continue
            if st:
                with db() as con:
                    con.execute(
                        "INSERT OR REPLACE INTO stations (station_number, name) VALUES (?,?)",
                        (st["station_number"], st["name"]),
                    )
    with db() as con:
        con.execute(
            """UPDATE lifts SET station_name = (
                   SELECT name FROM stations WHERE stations.station_number = lifts.station_number)
               WHERE source='fasta' AND station_name IS NULL AND station_number IS NOT NULL""",
        )


STALE_MINUTES = 60


def sweep_stale() -> list[dict]:
    """Aufzüge markieren, deren last_seen > STALE_MINUTES her ist.

    Erzeugt went_dark-Events – der Merklisten-Push weist dann auf
    fehlende Frische hin (nicht mit "funktioniert" verwechseln).
    """
    ts = now()
    cutoff = (datetime.now(timezone.utc)
              - timedelta(minutes=STALE_MINUTES)).isoformat(timespec="seconds")
    events: list[dict] = []
    with db() as con:
        rows = con.execute(
            "SELECT * FROM lifts WHERE state != 'UNKNOWN' AND last_seen < ?",
            (cutoff,),
        ).fetchall()
        for r in rows:
            events.append(_event(con, r["id"], "went_dark", r["state"], "UNKNOWN",
                                 f"Letzter Poll vor > {STALE_MINUTES} Min.", ts))
            con.execute(
                "UPDATE lifts SET state='UNKNOWN', state_since=?, updated_at=? WHERE id=?",
                (ts, ts, r["id"]),
            )
    return events


def run(only: str | None = None) -> None:
    init_db()
    all_events: list[dict] = []

    if only in (None, "fasta"):
        try:
            lifts = fasta.fetch_facilities()
            events = upsert_lifts("fasta", lifts, full_snapshot=True)
            all_events += events
            print(f"FaSta: {len(lifts)} Anlagen, {len(events)} Events")
            resolve_station_names()
        except Exception as e:
            print(f"FaSta FEHLER: {e}")

    if only in (None, "hvv"):
        try:
            lifts = hvv.fetch_facilities()
            events = upsert_lifts("hvv", lifts, full_snapshot=True)
            all_events += events
            print(f"HVV: {len(lifts)} Anlagen, {len(events)} Events")
        except Exception as e:
            print(f"HVV FEHLER: {e}")

    for name, mod in (("kvb", kvb), ("mvg", mvg)):
        if only in (None, name):
            try:
                lifts = mod.fetch_facilities()
                events = upsert_lifts(name, lifts, full_snapshot=True)
                all_events += events
                print(f"{name.upper()}: {len(lifts)} Anlagen, {len(events)} Events")
            except Exception as e:
                print(f"{name.upper()} FEHLER: {e}")

    for name, mod in (("uestra", uestra), ("vagn", vagn), ("ssb", ssb)):
        if only in (None, name):
            try:
                lifts = mod.fetch_disruptions()
                events = upsert_lifts(name, lifts, full_snapshot=False)
                all_events += events
                print(f"{name}: {len(lifts)} Störungen, {len(events)} Events")
            except Exception as e:
                print(f"{name} FEHLER: {e}")

    if only in (None, "vgf"):
        try:
            lifts = vgf.fetch_disruptions()
            events = upsert_lifts("vgf", lifts, full_snapshot=False)
            all_events += events
            print(f"VGF: {len(lifts)} Störungen, {len(events)} Events")
        except Exception as e:
            print(f"VGF FEHLER: {e}")

    if only in (None, "bvg"):
        try:
            lifts = bvg.fetch_disruptions()
            events = upsert_lifts("bvg", lifts, full_snapshot=False)
            all_events += events
            print(f"BVG: {len(lifts)} Störungen, {len(events)} Events")
        except Exception as e:
            print(f"BVG FEHLER: {e}")

    if only in (None, "brokenlifts"):
        try:
            lifts = brokenlifts.fetch_disruptions()
            events = upsert_lifts("brokenlifts", lifts, full_snapshot=False)
            all_events += events
            print(f"brokenlifts: {len(lifts)} Störungen, {len(events)} Events")
        except Exception as e:
            print(f"brokenlifts FEHLER: {e}")

    # Stale-Sweep – nur wenn kein einzelnes Modul geprobed wurde
    if only is None:
        stale_events = sweep_stale()
        all_events += stale_events
        print(f"stale: {len(stale_events)} Aufzüge > {STALE_MINUTES} min ohne Daten")

    # Alerts für echte Statuswechsel und Datenverlust
    for ev in all_events:
        if ev["event"] in ("disrupted", "restored", "went_dark"):
            dispatch_event(ev)


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else None)
