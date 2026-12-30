#!/usr/bin/env python3
"""Wien Aufzug-Kataster wöchentlich frisch ziehen (statische Standorte, kein Live-Status)."""
import urllib.request, json, sqlite3, datetime, sys
from pathlib import Path

WFS = ("https://data.wien.gv.at/daten/geo?service=WFS&version=1.1.0"
       "&request=GetFeature&typeName=ogdwien:AUFZUGOGD"
       "&outputFormat=application/json&srsName=EPSG:4326")
DB = Path(__file__).parent / "data" / "aufzugsstatus.sqlite3"

def main():
    print(f"[wien-import] {datetime.datetime.now().isoformat()}")
    data = json.loads(urllib.request.urlopen(WFS, timeout=60).read())
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    c = sqlite3.connect(str(DB)); n = 0
    for f in data['features']:
        p = f['properties']
        lon, lat = f['geometry']['coordinates']
        src_id = p.get('ANLAGEN_ID') or f"obj{p['OBJECTID']}"
        station = p.get('STATION') or "Wien (ohne Stationszuordnung)"
        linie = p.get('LINIE') or ""
        beschr = p.get('BEMERKUNG') or ""
        if linie: beschr = f"{linie} · {beschr}" if beschr else linie
        c.execute("""INSERT OR REPLACE INTO lifts
            (id, source, source_id, type, station_number, station_name, description,
             lat, lon, operator, state, state_explanation, state_since, last_seen, updated_at)
            VALUES (?, 'wienogd', ?, 'ELEVATOR', NULL, ?, ?, ?, ?, ?,
                    'UNKNOWN', 'Kein Live-Status verfügbar (Wien: nur Standortdaten)',
                    NULL, ?, ?)""",
            (f"wienogd:{src_id}", src_id, station, beschr, lat, lon, p.get('BETREIBER'), now, now))
        n += 1
    c.commit()
    print(f"  {n} Wien-Aufzüge geschrieben")

if __name__ == "__main__":
    try: main()
    except Exception as e:
        print(f"  FEHLER: {type(e).__name__}: {e}", file=sys.stderr); sys.exit(1)
