"""REST-API für den Aufzugsstatus-Service (Basis für App/PWA).

Start:  uvicorn api:app --host 127.0.0.1 --port 8093
Doku:   http://127.0.0.1:8093/docs
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from db import db, init_db
import stats

app = FastAPI(
    title="Aufzugsstatus",
    version="1.0.0",
    summary="Live status of 3,500+ elevators at German rail and metro stations",
    description=(
        "Aggregated real-time elevator status for railway and metro stations in Germany: "
        "Deutsche Bahn nationwide (DB InfraGO FaSta) plus local transit in Berlin, Hamburg, "
        "Munich, Nuremberg, Cologne, Frankfurt, Stuttgart and Hanover. Polled every 5 minutes. "
        "Free, no API key, no tracking. Fair use: ~60 requests/min per IP, please set a "
        "descriptive User-Agent. Docs: https://aufzuege.ploetzlich-querschnitt.de/api/ · "
        "Part of the accessibility app \"Barrierefrei unterwegs\" (ploetzlich-querschnitt.de)."
    ),
    contact={
        "name": "André M. Bajorat",
        "url": "https://aufzuege.ploetzlich-querschnitt.de/api/",
    },
    license_info={
        "name": "CC BY 4.0 (aggregation) – source terms apply, see docs",
        "url": "https://creativecommons.org/licenses/by/4.0/",
    },
    servers=[{"url": "https://aufzuege.ploetzlich-querschnitt.de"}],
)

# Browser-Zugriff erlauben (nur GET, keine Credentials)
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

# --- SBB-SIRI-SX-Aggregat aus dedizierter Poller-DB -----------------
# Poller schreibt ch_lift_failures in eine SEPARATE SQLite-Datei
# (import_sbb_liftfailure.py) – wir lesen sie nur, keine Cross-DB-JOINs.
import sqlite3 as _sqlite3
from pathlib import Path as _Path
_SBB_POLLER_DB = _Path("/home/ambajorat/aufzugsstatus/aufzugsstatus.db")


def _sbb_defekt_pro_station(namen: list[str]) -> dict[str, int]:
    """Pro Bahnhofsname die Anzahl aktueller SBB-Aufzugsstörungen zurückgeben,
    die einem OSM-Aufzug dieses Bahnhofs entsprechen (Match über OSM-Node-ID).
    Leeres Dict wenn Poller-DB fehlt oder keine Störungen aktiv sind."""
    if not namen or not _SBB_POLLER_DB.exists():
        return {}
    try:
        with _sqlite3.connect(f"file:{_SBB_POLLER_DB}?mode=ro", uri=True) as pc:
            pc.row_factory = _sqlite3.Row
            sbb_nodes = {r[0] for r in pc.execute(
                "SELECT osm_node_id FROM ch_lift_failures "
                "WHERE active=1 AND osm_node_id IS NOT NULL")}
    except _sqlite3.Error:
        return {}
    if not sbb_nodes:
        return {}
    zaehler: dict[str, int] = {}
    with db() as con:
        ph = ",".join("?" * len(sbb_nodes))
        ph2 = ",".join("?" * len(namen))
        for r in con.execute(
            f"""SELECT station_name, COUNT(*) AS n FROM lifts
                 WHERE source LIKE 'osm-%'
                   AND station_name IN ({ph2})
                   AND CAST(source_id AS INTEGER) IN ({ph})
                 GROUP BY station_name""",
            [*namen, *(int(x) for x in sbb_nodes)],
        ):
            zaehler[r["station_name"]] = r["n"]
    return zaehler


def _sbb_addiere_defekt(rows: list[dict]) -> None:
    """In-place: erhöht `defekt` in jeder Zeile um die aktiven SBB-Störungen
    dieses Bahnhofs. Erwartet Zeilen mit "name" und "defekt"."""
    cache = _sbb_defekt_pro_station([r.get("name") or "" for r in rows])
    for r in rows:
        r["defekt"] = (r.get("defekt") or 0) + cache.get(r.get("name"), 0)


init_db()


def _lift_out(row) -> dict:
    d = dict(row)
    d["station"] = d.get("station_name") or (
        f"Bahnhof {d['station_number']}" if d.get("station_number") else None)
    return d


@app.get("/health")
def health():
    with db() as con:
        n = con.execute("SELECT COUNT(*) c FROM lifts").fetchone()["c"]
        last = con.execute("SELECT MAX(last_seen) t FROM lifts").fetchone()["t"]
    return {"status": "ok", "lifts": n, "last_poll": last}


@app.get("/lifts")
def list_lifts(
    q: str | None = Query(None, description="Suche im Bahnhofsnamen"),
    state: str | None = Query(None, description="ACTIVE | INACTIVE | UNKNOWN"),
    station_number: int | None = None,
    limit: int = Query(100, le=1000),
):
    sql = "SELECT * FROM lifts WHERE 1=1"
    params: list = []
    if q:
        sql += " AND station_name LIKE ?"
        params.append(f"%{q}%")
    if state:
        sql += " AND state = ?"
        params.append(state.upper())
    if station_number is not None:
        sql += " AND station_number = ?"
        params.append(station_number)
    sql += " ORDER BY station_name LIMIT ?"
    params.append(limit)
    with db() as con:
        rows = con.execute(sql, params).fetchall()
    return [_lift_out(r) for r in rows]


@app.get("/lifts/{lift_id}")
def get_lift(lift_id: str):
    with db() as con:
        row = con.execute("SELECT * FROM lifts WHERE id=?", (lift_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Aufzug nicht gefunden")
        events = con.execute(
            "SELECT event, old_state, new_state, explanation, created_at "
            "FROM events WHERE lift_id=? ORDER BY created_at DESC LIMIT 50",
            (lift_id,),
        ).fetchall()
    out = _lift_out(row)
    out["history"] = [dict(e) for e in events]
    return out


@app.get("/stations/search")
def search_stations(q: str, limit: int = Query(20, le=100)):
    """Bahnhofssuche über beide Quellen (stations-Tabelle + brokenlifts-Namen).

    `defekt` = FaSta/brokenlifts-INACTIVE + aktive SBB-SIRI-SX-Störungen
    (Match über OSM-Node-ID, dedizierte Poller-DB nur lesend geöffnet).
    """
    with db() as con:
        rows = con.execute(
            """SELECT station_name AS name, MAX(station_number) AS station_number,
                      COUNT(*) AS lifts,
                      SUM(CASE WHEN state='INACTIVE' THEN 1 ELSE 0 END) AS defekt
               FROM lifts WHERE station_name LIKE ?
               GROUP BY station_name
               ORDER BY station_name LIMIT ?""",
            (f"%{q}%", limit),
        ).fetchall()
    result = [dict(r) for r in rows]
    _sbb_addiere_defekt(result)
    return result


@app.get("/disruptions")
def disruptions(limit: int = Query(200, le=1000)):
    with db() as con:
        rows = con.execute(
            "SELECT * FROM lifts WHERE state='INACTIVE' ORDER BY state_since DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_lift_out(r) for r in rows]


class SubscriptionIn(BaseModel):
    lift_id: str | None = None
    station_number: int | None = None
    channel: str  # ntfy | webhook | email
    target: str
    events: str = "disrupted,restored"


@app.post("/subscriptions", status_code=201)
def create_subscription(sub: SubscriptionIn):
    if not sub.lift_id and sub.station_number is None:
        raise HTTPException(422, "lift_id oder station_number angeben")
    if sub.channel not in ("ntfy", "webhook", "email"):
        raise HTTPException(422, "channel muss ntfy, webhook oder email sein")
    from datetime import datetime, timezone
    with db() as con:
        cur = con.execute(
            "INSERT INTO subscriptions (lift_id, station_number, channel, target, events, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (sub.lift_id, sub.station_number, sub.channel, sub.target, sub.events,
             datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
        return {"id": cur.lastrowid, **sub.model_dump()}


@app.get("/subscriptions")
def list_subscriptions():
    with db() as con:
        rows = con.execute("SELECT * FROM subscriptions ORDER BY id").fetchall()
    return [dict(r) for r in rows]


@app.delete("/subscriptions/{sub_id}", status_code=204)
def delete_subscription(sub_id: int):
    with db() as con:
        cur = con.execute("DELETE FROM subscriptions WHERE id=?", (sub_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "Subscription nicht gefunden")


@app.get("/lifts/{lift_id}/stats")
def lift_stats(lift_id: str, tage: int = Query(30, le=365)):
    s = stats.verfuegbarkeit(lift_id, tage)
    if s is None:
        raise HTTPException(404, "Keine Daten zu dieser Anlage")
    return s


@app.get("/stats/worst")
def worst_lifts(tage: int = Query(30, le=365), limit: int = Query(20, le=100)):
    return stats.problemaufzuege(tage, limit)


STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", include_in_schema=False)
def startseite():
    index = STATIC_DIR / "index.html"
    if index.exists():
        return FileResponse(index)
    raise HTTPException(404)


@app.get("/summary")
def summary():
    """Übersicht pro Quelle für die Statusseite."""
    with db() as con:
        rows = con.execute(
            """SELECT source, operator, COUNT(*) AS gesamt,
                      SUM(CASE WHEN state='INACTIVE' THEN 1 ELSE 0 END) AS defekt,
                      SUM(CASE WHEN state='UNKNOWN' THEN 1 ELSE 0 END) AS unbekannt
               FROM lifts GROUP BY source ORDER BY gesamt DESC"""
        ).fetchall()
        last = con.execute("SELECT MAX(last_seen) t FROM lifts").fetchone()["t"]
    quellen = [dict(r) for r in rows]
    return {
        "last_poll": last,
        "gesamt": sum(q["gesamt"] for q in quellen),
        "defekt": sum(q["defekt"] or 0 for q in quellen),
        "quellen": quellen,
    }


# ---- /stations/near — Bahnhöfe im Umkreis, sortiert nach Distanz ----
from math import asin, cos, radians, sin, sqrt


class NearbyStation(BaseModel):
    name: str
    station_number: int | None = None
    lifts: int
    defekt: int
    distance_km: float
    lat: float
    lon: float


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = radians(lat1), radians(lat2)
    dp, dl = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * r * asin(min(1.0, sqrt(a)))


@app.get("/stations/near", response_model=list[NearbyStation],
         summary="Bahnhöfe im Umkreis (nach Distanz)")
def stations_near(
    lat: float = Query(..., ge=-90, le=90, description="Breitengrad (WGS84)"),
    lon: float = Query(..., ge=-180, le=180, description="Längengrad (WGS84)"),
    radius_km: float = Query(25.0, gt=0, le=200, description="Suchradius in km"),
    limit: int = Query(20, gt=0, le=100, description="Maximale Trefferanzahl"),
) -> list[NearbyStation]:
    """Bahnhöfe im Umkreis, sortiert nach Distanz (Haversine).

    Aggregiert `lifts` je Bahnhof; Bahnhofs-Koordinate = Mittelwert der
    Aufzugs-Koordinaten. Bounding-Box-Vorfilter in SQL, exakte Distanz
    in Python. Deckt heute FaSta + KVB ab (die haben Koordinaten).
    """
    dlat = radius_km / 111.0
    dlon = radius_km / (111.0 * max(0.1, cos(radians(lat))))
    lat_min, lat_max = lat - dlat, lat + dlat
    lon_min, lon_max = lon - dlon, lon + dlon

    sql = """
        SELECT
            COALESCE(station_name, 'Bahnhof ' || CAST(station_number AS TEXT)) AS name,
            station_number,
            COUNT(*) AS lifts,
            SUM(CASE WHEN state = 'INACTIVE' THEN 1 ELSE 0 END) AS defekt,
            AVG(lat) AS lat_avg,
            AVG(lon) AS lon_avg
        FROM lifts
        WHERE lat IS NOT NULL AND lon IS NOT NULL
          AND lat BETWEEN ? AND ?
          AND lon BETWEEN ? AND ?
        GROUP BY station_name
    """
    with db() as con:
        rows = con.execute(sql, (lat_min, lat_max, lon_min, lon_max)).fetchall()

    # Alle SBB-Nodes einmalig einsammeln, Zuordnung Bahnhof→n cachen (siehe Helper).
    _sbb_cache = _sbb_defekt_pro_station([r["name"] for r in rows])
    treffer: list[NearbyStation] = []
    for r in rows:
        d = _haversine_km(lat, lon, r["lat_avg"], r["lon_avg"])
        if d <= radius_km:
            _row_defekt = int(r["defekt"] or 0) + _sbb_cache.get(r["name"], 0)
            treffer.append(NearbyStation(
                name=r["name"],
                station_number=r["station_number"],
                lifts=int(r["lifts"]),
                defekt=_row_defekt,
                distance_km=round(d, 2),
                lat=r["lat_avg"],
                lon=r["lon_avg"],
            ))
    treffer.sort(key=lambda s: s.distance_km)
    return treffer[:limit]


# ---- Push-Abo (APNs) – idempotent -------------------------------------
class PushSubIn(BaseModel):
    device_token: str
    lift_id: str | None = None
    station_number: int | None = None


@app.post("/push/subscribe", summary="APNs-Push-Abo anlegen (idempotent)")
def push_subscribe(sub: PushSubIn):
    if not sub.lift_id and not sub.station_number:
        raise HTTPException(400, "lift_id oder station_number erforderlich")
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db() as con:
        existing = con.execute(
            "SELECT id FROM subscriptions WHERE channel='apns' AND target=? "
            "AND COALESCE(lift_id,'') = COALESCE(?,'') "
            "AND COALESCE(station_number,0) = COALESCE(?,0)",
            (sub.device_token, sub.lift_id, sub.station_number),
        ).fetchone()
        if existing:
            return {"id": existing["id"], "status": "already_subscribed"}
        cur = con.execute(
            "INSERT INTO subscriptions "
            "(lift_id, station_number, channel, target, events, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (sub.lift_id, sub.station_number, "apns", sub.device_token,
             "disrupted,restored", now),
        )
        return {"id": cur.lastrowid, "status": "created"}


@app.delete("/push/subscribe", summary="APNs-Push-Abo löschen")
def push_unsubscribe(device_token: str,
                     lift_id: str | None = None,
                     station_number: int | None = None):
    with db() as con:
        cur = con.execute(
            "DELETE FROM subscriptions WHERE channel='apns' AND target=? "
            "AND COALESCE(lift_id,'') = COALESCE(?,'') "
            "AND COALESCE(station_number,0) = COALESCE(?,0)",
            (device_token, lift_id, station_number),
        )
        return {"deleted": cur.rowcount}


# ---- Push-Abo (APNs) – idempotent -------------------------------------
class PushSubIn(BaseModel):
    device_token: str
    lift_id: str | None = None
    station_number: int | None = None


@app.post("/push/subscribe", summary="APNs-Push-Abo anlegen (idempotent)")
def push_subscribe(sub: PushSubIn):
    if not sub.lift_id and not sub.station_number:
        raise HTTPException(400, "lift_id oder station_number erforderlich")
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db() as con:
        existing = con.execute(
            "SELECT id FROM subscriptions WHERE channel='apns' AND target=? "
            "AND COALESCE(lift_id,'') = COALESCE(?,'') "
            "AND COALESCE(station_number,0) = COALESCE(?,0)",
            (sub.device_token, sub.lift_id, sub.station_number),
        ).fetchone()
        if existing:
            return {"id": existing["id"], "status": "already_subscribed"}
        cur = con.execute(
            "INSERT INTO subscriptions "
            "(lift_id, station_number, channel, target, events, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (sub.lift_id, sub.station_number, "apns", sub.device_token,
             "disrupted,restored", now),
        )
        return {"id": cur.lastrowid, "status": "created"}


@app.delete("/push/subscribe", summary="APNs-Push-Abo löschen")
def push_unsubscribe(device_token: str,
                     lift_id: str | None = None,
                     station_number: int | None = None):
    with db() as con:
        cur = con.execute(
            "DELETE FROM subscriptions WHERE channel='apns' AND target=? "
            "AND COALESCE(lift_id,'') = COALESCE(?,'') "
            "AND COALESCE(station_number,0) = COALESCE(?,0)",
            (device_token, lift_id, station_number),
        )
        return {"deleted": cur.rowcount}

from stations_access import router as stations_access_router
app.include_router(stations_access_router)

from stations_liftstatus import router as stations_liftstatus_router
app.include_router(stations_liftstatus_router)
