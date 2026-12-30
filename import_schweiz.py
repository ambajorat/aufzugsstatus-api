#!/usr/bin/env python3
"""Schweiz-Aufzüge aus OpenStreetMap (Swiss Overpass) wöchentlich frisch ziehen.
Nur Aufzüge, die einem Bahnhof (≤300 m) zugeordnet werden. Bahnhöfe, die
bereits von einem Live-Feed abgedeckt sind (fasta/bvg/hvv/…), werden
übersprungen – sonst würde der grüne Live-Status durch grau UNKNOWN
überschrieben."""
import urllib.request, urllib.parse, json, math, sqlite3, datetime, sys
from pathlib import Path

DB = Path(__file__).parent / "data" / "aufzugsstatus.sqlite3"
LIVE_SOURCES = ("fasta","bvg","hvv","kvb","mvg","vgf","bogestra","brokenlifts")

QUERY = """[out:json][timeout:120];
(
  node["railway"~"^(station|halt)$"](45.8,5.9,47.9,10.5);
  node["public_transport"="station"](45.8,5.9,47.9,10.5);
  node["highway"="elevator"](45.8,5.9,47.9,10.5);
  node["elevator"="yes"](45.8,5.9,47.9,10.5);
);
out;
"""

def hav(a, b, c, d):
    R = 6371000
    dl = math.radians(c-a); dm = math.radians(d-b)
    x = math.sin(dl/2)**2 + math.cos(math.radians(a))*math.cos(math.radians(c))*math.sin(dm/2)**2
    return 2*R*math.asin(math.sqrt(x))

def main():
    print(f"[schweiz-import] {datetime.datetime.now().isoformat()}")
    data = urllib.parse.urlencode({"data": QUERY}).encode()
    resp = urllib.request.urlopen("https://overpass.osm.ch/api/interpreter",
                                  data=data, timeout=180)
    d = json.loads(resp.read())
    el = d['elements']
    stations = [e for e in el if e.get('tags',{}).get('railway') in ('station','halt')
                              or e.get('tags',{}).get('public_transport')=='station']
    lifts = [e for e in el if e.get('tags',{}).get('highway')=='elevator'
                            or e.get('tags',{}).get('elevator')=='yes']
    print(f"  {len(stations)} Bahnhöfe, {len(lifts)} Aufzüge Rohdaten")

    c = sqlite3.connect(str(DB))
    # Bahnhof-Namen mit bereits Live-Feed-Aufzügen → skippen
    placeholders = ",".join("?"*len(LIVE_SOURCES))
    live_stations = {r[0].lower() for r in c.execute(
        f"SELECT DISTINCT station_name FROM lifts WHERE source IN ({placeholders})",
        LIVE_SOURCES) if r[0]}
    print(f"  {len(live_stations)} Bahnhöfe schon mit Live-Feed abgedeckt (werden übersprungen)")

    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    imported = skipped_dup = skipped_far = 0
    for lift in lifts:
        best = min(stations, key=lambda s: hav(lift['lat'], lift['lon'], s['lat'], s['lon']))
        dist = hav(lift['lat'], lift['lon'], best['lat'], best['lon'])
        if dist > 300:
            skipped_far += 1; continue
        station_name = best.get('tags',{}).get('name') or f"Bahnhof #{best['id']}"
        if station_name.lower() in live_stations:
            skipped_dup += 1; continue
        src_id = str(lift['id'])
        lift_id = f"osm-ch:{src_id}"
        t = lift.get('tags',{})
        beschr_parts = []
        if t.get('ref'): beschr_parts.append(f"Ref {t['ref']}")
        if t.get('level'): beschr_parts.append(f"Ebenen {t['level']}")
        if t.get('wheelchair')=='yes': beschr_parts.append("rollstuhlgerecht")
        beschr = " · ".join(beschr_parts) or "Aufzug"
        c.execute("""INSERT OR REPLACE INTO lifts
            (id, source, source_id, type, station_number, station_name, description,
             lat, lon, operator, state, state_explanation, state_since, last_seen, updated_at)
            VALUES (?, 'osm-ch', ?, 'ELEVATOR', NULL, ?, ?, ?, ?, ?,
                    'UNKNOWN', 'Kein Live-Status verfügbar (Schweiz: nur OSM-Standortdaten)',
                    NULL, ?, ?)""",
            (lift_id, src_id, station_name, beschr, lift['lat'], lift['lon'],
             t.get('operator'), now, now))
        imported += 1
    c.commit()
    print(f"  ✓ {imported} importiert · {skipped_dup} als Live-Duplikat · {skipped_far} zu weit von Bahnhof")

if __name__ == "__main__":
    try: main()
    except Exception as e:
        print(f"  FEHLER: {type(e).__name__}: {e}", file=sys.stderr); sys.exit(1)
