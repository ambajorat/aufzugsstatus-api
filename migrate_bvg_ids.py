#!/usr/bin/env python3
"""Einmalig: führt die alten BVG-Einträge (eine ID je Meldung) je Aufzug zusammen.

Legt vorher eine Sicherung der Datenbank in data/ an. Kann gefahrlos erneut laufen.
Historie und Abos wandern zum zusammengeführten Aufzug.
"""
import re
import sqlite3
from datetime import datetime

from db import DB_PATH, connect
from sources.bvg import stabile_id


def main() -> None:
    con = connect()
    alt = [r for r in con.execute("SELECT * FROM lifts WHERE source='bvg'")
           if re.fullmatch(r"bvg:\d+", r["id"])]
    if not alt:
        print("Nichts zu tun.")
        return
    sicherung = DB_PATH.parent / f"sicherung-{datetime.now():%Y%m%d-%H%M%S}.sqlite3"
    with sqlite3.connect(sicherung) as ziel:
        con.backup(ziel)
    print(f"Sicherung: {sicherung}")

    gruppen: dict[str, list] = {}
    for r in alt:
        gruppen.setdefault(stabile_id(r["station_name"] or "", r["description"] or ""), []).append(r)
    with con:
        for neu, zeilen in gruppen.items():
            # Eine offene Störung zählt, sonst der jüngste Eintrag.
            beste = max(zeilen, key=lambda r: (r["state"] == "INACTIVE", r["last_seen"]))
            werte = dict(beste) | {"id": neu}
            con.execute(f"INSERT OR IGNORE INTO lifts ({','.join(werte)}) "
                        f"VALUES ({','.join('?' * len(werte))})", list(werte.values()))
            for r in zeilen:
                con.execute("UPDATE events SET lift_id=? WHERE lift_id=?", (neu, r["id"]))
                con.execute("UPDATE subscriptions SET lift_id=? WHERE lift_id=?", (neu, r["id"]))
                con.execute("DELETE FROM lifts WHERE id=?", (r["id"],))
    con.close()
    print(f"{len(alt)} BVG-Einträge zu {len(gruppen)} Aufzügen zusammengeführt.")


if __name__ == "__main__":
    main()
