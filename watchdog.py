#!/usr/bin/env python3
"""Watchdog für den Aufzugsstatus-Service.

Läuft alle 10 Minuten per Cron und prüft drei Dinge:
  1. API erreichbar?          (GET /health)
  2. Poller aktuell?          (last_poll nicht älter als 20 Min)
  3. Jede Quelle lebendig?    (letzter gelungener Abruf nicht älter als 60 Min,
                               fängt kaputte Scraper nach Website-Relaunches ab)

Alerts gehen per ntfy an das Topic aus WATCHDOG_NTFY_TOPIC (.env).
Anti-Spam: Ein Fehler wird beim Auftreten gemeldet, danach höchstens alle
6 Stunden erinnert; die Entwarnung kommt genau einmal.

Cron-Eintrag (crontab -e):
  */10 * * * * cd $HOME/aufzugsstatus && ./run_watchdog.sh >> data/watchdog.log 2>&1
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

BASIS = Path(__file__).parent
DB_PATH = BASIS / "data" / "aufzugsstatus.sqlite3"
STATE_PATH = BASIS / "data" / "watchdog_state.json"
API = "http://127.0.0.1:8093"
NTFY_TOPIC = os.environ.get("WATCHDOG_NTFY_TOPIC", "").strip()
POLL_MAX_MIN = 20        # last_poll älter -> "Poller hängt"
QUELLE_MAX_MIN = 60      # Quelle ohne frisches last_seen -> "Quelle tot"
ERWARTET = {"fasta", "hvv", "kvb", "mvg", "vgf", "uestra", "vagn", "ssb", "bvg", "brokenlifts"}
ERINNERUNG_STD = 6       # Fehler-Erinnerung höchstens alle X Stunden


def jetzt() -> datetime:
    return datetime.now(timezone.utc)


def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.replace(" ", "T")
    if not s.endswith(("Z", "+00:00")):
        s += "+00:00"
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def pruefe() -> list[str]:
    """Liefert Liste aktueller Probleme (leer = alles gut)."""
    probleme: list[str] = []

    # 1) API
    try:
        r = httpx.get(f"{API}/health", timeout=10)
        r.raise_for_status()
        h = r.json()
    except Exception as e:
        probleme.append(f"API antwortet nicht auf /health ({type(e).__name__})")
        h = None

    # 2) Poller-Frische
    if h:
        t = parse_ts(h.get("last_poll"))
        if t is None:
            probleme.append("Kein last_poll vorhanden – Poller lief noch nie?")
        elif jetzt() - t > timedelta(minutes=POLL_MAX_MIN):
            minuten = int((jetzt() - t).total_seconds() // 60)
            probleme.append(f"Poller hängt: letzter Abruf vor {minuten} Min")

    # 3) Quellen (direkt aus der DB, unabhängig von der API)
    try:
        con = sqlite3.connect(DB_PATH)
        con.row_factory = sqlite3.Row
        ok = {r["key"].split(":", 1)[1]: parse_ts(r["value"]) for r in con.execute(
            "SELECT key, value FROM meta WHERE key LIKE 'quelle_ok:%'")}
        con.close()
        for quelle in sorted(ERWARTET):
            t = ok.get(quelle)
            if t is None:
                probleme.append(f"Quelle {quelle}: noch kein gelungener Abruf")
            elif jetzt() - t > timedelta(minutes=QUELLE_MAX_MIN):
                probleme.append(f"Quelle {quelle}: seit {t:%d.%m. %H:%M} UTC kein gelungener "
                                f"Abruf (Seite geändert oder gesperrt?)")
    except Exception as e:
        probleme.append(f"DB nicht lesbar ({type(e).__name__}: {e})")

    return probleme


def sende(titel: str, text: str, prioritaet: str = "high") -> None:
    print(f"[{jetzt().isoformat(timespec='seconds')}] {titel}: {text}")
    if not NTFY_TOPIC:
        print("  (WATCHDOG_NTFY_TOPIC nicht gesetzt – keine Push-Nachricht)")
        return
    try:
        httpx.post(
            f"https://ntfy.sh/{NTFY_TOPIC}",
            content=text.encode(),
            headers={"Title": titel.encode("ascii", "ignore").decode() or "Aufzugsstatus",
                     "Priority": prioritaet, "Tags": "warning" if prioritaet == "high" else "white_check_mark"},
            timeout=10,
        )
    except Exception as e:
        print(f"  ntfy-Versand fehlgeschlagen: {e}")


def lade_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {}


def main() -> None:
    probleme = pruefe()
    state = lade_state()
    vorher = state.get("probleme", [])
    letzte_meldung = parse_ts(state.get("letzte_meldung"))

    if probleme:
        neu = [p for p in probleme if p not in vorher]
        erinnerung_faellig = (letzte_meldung is None or
                              jetzt() - letzte_meldung > timedelta(hours=ERINNERUNG_STD))
        if neu or erinnerung_faellig:
            sende(f"⚠️ Aufzugsstatus: {len(probleme)} Problem(e)", "\n".join(probleme))
            state["letzte_meldung"] = jetzt().isoformat()
    elif vorher:
        sende("Aufzugsstatus wieder OK", "Alle Prüfungen bestanden.", prioritaet="default")
        state["letzte_meldung"] = None

    state["probleme"] = probleme
    STATE_PATH.parent.mkdir(exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    print(f"[{jetzt().isoformat(timespec='seconds')}] Prüfung fertig: "
          f"{'OK' if not probleme else f'{len(probleme)} Problem(e)'}")


if __name__ == "__main__":
    main()
