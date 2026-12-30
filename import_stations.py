"""Einmaliger Backfill aller fehlenden Bahnhofsnamen.

Versucht zuerst die StaDa-API (alle Bahnhöfe in EINEM Request – dafür muss
das kostenlose Produkt "StaDa - Station Data" im DB API Marketplace für
dieselbe Anwendung abonniert sein). Fällt sonst auf Einzelabfragen über
FaSta zurück (gedrosselt, ~45-60 Min für alle).

Aufruf:  cd ~/aufzugsstatus && set -a && source .env && set +a && python3 import_stations.py
"""
from __future__ import annotations

import os
import time

import httpx

from db import db, init_db
from sources import fasta

STADA_URL = "https://apis.deutschebahn.com/db-api-marketplace/apis/station-data/v2/stations"


def fehlende_nummern() -> list[int]:
    with db() as con:
        return [r["station_number"] for r in con.execute(
            """SELECT DISTINCT l.station_number FROM lifts l
               LEFT JOIN stations s ON s.station_number = l.station_number
               WHERE l.station_number IS NOT NULL AND s.station_number IS NULL"""
        )]


def speichere(paare: list[tuple[int, str]]) -> None:
    with db() as con:
        con.executemany(
            "INSERT OR REPLACE INTO stations (station_number, name) VALUES (?,?)", paare)
        con.execute(
            """UPDATE lifts SET station_name = (
                   SELECT name FROM stations WHERE stations.station_number = lifts.station_number)
               WHERE source='fasta' AND station_number IS NOT NULL""")


def via_stada() -> bool:
    headers = {
        "DB-Client-Id": os.environ["DB_CLIENT_ID"],
        "DB-Api-Key": os.environ["DB_API_KEY"],
        "Accept": "application/json",
    }
    try:
        r = httpx.get(STADA_URL, params={"limit": 10000}, headers=headers, timeout=120)
        if r.status_code in (401, 403, 404):
            print(f"StaDa nicht verfügbar (HTTP {r.status_code}) – Produkt nicht abonniert?")
            return False
        r.raise_for_status()
        result = r.json().get("result", [])
        paare = [(s["number"], s["name"]) for s in result if s.get("number") and s.get("name")]
        speichere(paare)
        print(f"StaDa: {len(paare)} Bahnhofsnamen importiert.")
        return True
    except Exception as e:
        print(f"StaDa-Fehler: {e}")
        return False


def via_fasta_einzeln() -> None:
    nummern = fehlende_nummern()
    print(f"Fallback über FaSta-Einzelabfragen: {len(nummern)} Bahnhöfe "
          f"(gedrosselt auf ~55/Min)...")
    ok = 0
    with httpx.Client(timeout=30) as client:
        for i, num in enumerate(nummern, 1):
            try:
                st = fasta.fetch_station(num, client)
                if st:
                    speichere([(st["station_number"], st["name"])])
                    ok += 1
            except Exception as e:
                print(f"  Station {num}: {e}")
            if i % 50 == 0:
                print(f"  {i}/{len(nummern)} ...")
            time.sleep(1.1)  # Rate-Limit des kostenlosen Plans respektieren
    print(f"Fertig: {ok} Namen importiert.")


if __name__ == "__main__":
    init_db()
    fehlt = fehlende_nummern()
    print(f"Fehlende Bahnhofsnamen: {len(fehlt)}")
    if not fehlt:
        print("Nichts zu tun.")
    elif not via_stada():
        via_fasta_einzeln()
    rest = fehlende_nummern()
    print(f"Verbleibend ohne Namen: {len(rest)}")
