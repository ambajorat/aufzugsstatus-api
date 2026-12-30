"""MCP-Server für den Aufzugsstatus-Service (Streamable HTTP).

Start:  python3 mcp_server.py          (Port 8094, Pfad /mcp)
Nginx davor → z.B. https://mcp.aufzugsstatus.deine-domain.de/mcp

Tools:
  aufzug_status(bahnhof)        — Status aller Aufzüge eines Bahnhofs
  defekte_aufzuege(suche)       — aktuelle Störungen, optional gefiltert
  stoerungshistorie(lift_id)    — Historie + Verfügbarkeit einer Anlage
  bahnhof_suche(name)           — Bahnhöfe mit Aufzugsanzahl finden
"""
from __future__ import annotations

from datetime import datetime, timezone

from mcp.server.mcpserver import MCPServer

from db import db, init_db

init_db()
mcp = MCPServer(
    "aufzugsstatus",
    instructions="Gebündelter Live-Status von Aufzügen an deutschen Bahnhöfen "
                 "(Quellen: DB FaSta, brokenlifts.org). IDs haben die Form "
                 "'fasta:<equipmentnumber>' oder 'brokenlifts:<hash>'.",
)


STALE_AFTER_MIN = 15  # nach so vielen Minuten ohne Poll gilt der Status als unklar


def _age_minutes(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        # SQLite liefert "2026-08-30T12:34:56+00:00" (aus poller.py: datetime.now(tz).isoformat)
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int((datetime.now(timezone.utc) - dt).total_seconds() // 60)
    except Exception:
        return None


def _fmt_lift(r) -> str:
    age = _age_minutes(r["last_seen"] if "last_seen" in r.keys() else None)
    stale = age is not None and age > STALE_AFTER_MIN
    # ACTIVE-Status ist bei alten Daten irreführend – als "unklar" darstellen
    effective = "UNKNOWN" if (r["state"] == "ACTIVE" and stale) else r["state"]
    icon = {"ACTIVE": "🟢", "INACTIVE": "🔴"}.get(effective, "⚪")
    where = f" – {r['description']}" if r["description"] else ""
    expl = f" ({r['state_explanation']})" if r["state_explanation"] else ""
    since = f", seit {r['state_since']}" if r["state"] == "INACTIVE" and r["state_since"] else ""
    freshness = ""
    if age is None:
        freshness = " [Datenalter unbekannt]"
    elif stale:
        freshness = f" [ACHTUNG: letzter Poll vor {age} Minuten – aktueller Zustand unklar]"
    return f"{icon} [{r['id']}]{where}: {effective}{expl}{since}{freshness}"


@mcp.tool()
def aufzug_status(bahnhof: str) -> str:
    """Status aller Aufzüge an einem Bahnhof (Suche im Bahnhofsnamen)."""
    with db() as con:
        rows = con.execute(
            "SELECT * FROM lifts WHERE station_name LIKE ? ORDER BY station_name, description",
            (f"%{bahnhof}%",),
        ).fetchall()
    if not rows:
        return f"Keine Aufzüge zu '{bahnhof}' gefunden. Tipp: bahnhof_suche nutzen."
    out, current = [], None
    for r in rows:
        if r["station_name"] != current:
            current = r["station_name"]
            out.append(f"\n## {current} ({r['operator']})")
        out.append(_fmt_lift(r))
    return "\n".join(out).strip()


@mcp.tool()
def defekte_aufzuege(suche: str = "") -> str:
    """Alle aktuell defekten Aufzüge, optional gefiltert nach Bahnhofsname."""
    sql = "SELECT * FROM lifts WHERE state='INACTIVE'"
    params: list = []
    if suche:
        sql += " AND station_name LIKE ?"
        params.append(f"%{suche}%")
    sql += " ORDER BY station_name LIMIT 300"
    with db() as con:
        rows = con.execute(sql, params).fetchall()
    if not rows:
        return "Keine Störungen gefunden. 🎉"
    lines = [f"{len(rows)} defekte Aufzüge:"]
    for r in rows:
        station = r["station_name"] or f"Bahnhof {r['station_number']}"
        lines.append(f"🔴 {station}: {r['description'] or 'Aufzug'} [{r['id']}]")
    return "\n".join(lines)


@mcp.tool()
def stoerungshistorie(lift_id: str) -> str:
    """Störungshistorie und Verfügbarkeit einer Anlage (ID z.B. 'fasta:10499201')."""
    with db() as con:
        lift = con.execute("SELECT * FROM lifts WHERE id=?", (lift_id,)).fetchone()
        if lift is None:
            return f"Anlage '{lift_id}' nicht gefunden."
        events = con.execute(
            "SELECT * FROM events WHERE lift_id=? ORDER BY created_at DESC LIMIT 30",
            (lift_id,),
        ).fetchall()
        n_dis = con.execute(
            "SELECT COUNT(*) c FROM events WHERE lift_id=? AND event='disrupted'",
            (lift_id,),
        ).fetchone()["c"]
    station = lift["station_name"] or f"Bahnhof {lift['station_number']}"
    out = [f"# {station} – {lift['description'] or 'Aufzug'}",
           _fmt_lift(lift),
           f"Störungen insgesamt erfasst: {n_dis}", "", "Letzte Ereignisse:"]
    for e in events:
        out.append(f"- {e['created_at']}: {e['event']} "
                   f"({e['old_state']} → {e['new_state']})"
                   + (f" – {e['explanation']}" if e["explanation"] else ""))
    return "\n".join(out)


@mcp.tool()
def bahnhof_suche(name: str) -> str:
    """Bahnhöfe finden, inkl. Anzahl Aufzüge und aktueller Störungen."""
    with db() as con:
        rows = con.execute(
            """SELECT station_name, station_number, COUNT(*) n,
                      SUM(CASE WHEN state='INACTIVE' THEN 1 ELSE 0 END) defekt
               FROM lifts WHERE station_name LIKE ?
               GROUP BY station_name ORDER BY station_name LIMIT 40""",
            (f"%{name}%",),
        ).fetchall()
    if not rows:
        return f"Kein Bahnhof zu '{name}' gefunden."
    return "\n".join(
        f"- {r['station_name']}: {r['n']} Aufzüge, {r['defekt']} defekt"
        for r in rows)


# ASGI-App für uvicorn (stateless, damit Reconnects unkritisch sind)
app = mcp.streamable_http_app(stateless_http=True)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8094)
