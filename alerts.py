"""Alerts bei Statuswechseln an Abonnenten verschicken.

Kanäle:
  ntfy    — target = Topic-Name (Push aufs Handy via ntfy-App, perfekt für den MVP)
  webhook — target = URL, bekommt JSON per POST
  email   — target = Adresse, braucht SMTP_* in .env
"""
from __future__ import annotations

import json
import os
import smtplib
from email.mime.text import MIMEText

import httpx

from db import db

NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh")


DARK_PUSH_COOLDOWN_MIN = 60


def _rate_limit_key(sub, lift) -> str:
    # Ein Push pro Bahnhof (nicht pro Aufzug) im Cooldown-Fenster.
    bahnhof = sub["station_number"] or lift.get("station_number") or lift.get("station_name") or "unknown"
    return f"dark_push:{sub['id']}:{bahnhof}"


def _rate_limited(sub, lift, cooldown_min: int) -> bool:
    from datetime import datetime, timezone, timedelta
    key = _rate_limit_key(sub, lift)
    with db() as con:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if not row:
        return False
    try:
        last = datetime.fromisoformat(row["value"].replace("Z", "+00:00"))
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - last) < timedelta(minutes=cooldown_min)
    except Exception:
        return False


def _rate_limit_stamp(sub, lift) -> None:
    from datetime import datetime, timezone
    key = _rate_limit_key(sub, lift)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db() as con:
        con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, now))


def dispatch_event(ev: dict) -> None:
    with db() as con:
        lift = con.execute("SELECT * FROM lifts WHERE id=?", (ev["lift_id"],)).fetchone()
        if lift is None:
            return
        subs = con.execute(
            """SELECT * FROM subscriptions
               WHERE (lift_id = ?)
                  OR (station_number IS NOT NULL AND station_number = ?)""",
            (ev["lift_id"], lift["station_number"]),
        ).fetchall()

    for sub in subs:
        # went_dark ist neu – bestehende Subs mit events="disrupted,restored"
        # kriegen es trotzdem (implicit opt-in), sonst müsste jeder Nutzer
        # sein Abo aktiv aktualisieren.
        allowed = (sub["events"] or "").split(",")
        if ev["event"] not in allowed and ev["event"] != "went_dark":
            continue
        # Rate-Limit pro Bahnhof für went_dark
        if ev["event"] == "went_dark" and _rate_limited(sub, dict(lift), DARK_PUSH_COOLDOWN_MIN):
            continue
        try:
            _send(sub, ev, dict(lift))
            if ev["event"] == "went_dark":
                _rate_limit_stamp(sub, dict(lift))
        except Exception as e:
            print(f"Alert-Fehler ({sub['channel']} -> {sub['target']}): {e}")


def _message(ev: dict, lift: dict) -> tuple[str, str]:
    station = lift.get("station_name") or f"Bahnhof {lift.get('station_number')}"
    where = f" ({lift['description']})" if lift.get("description") else ""
    if ev["event"] == "disrupted":
        title = f"🔴 Aufzug defekt: {station}"
        body = f"Aufzug{where} ist ausgefallen."
        if ev.get("explanation"):
            body += f" Grund: {ev['explanation']}"
    elif ev["event"] == "restored":
        title = f"🟢 Aufzug wieder in Betrieb: {station}"
        body = f"Aufzug{where} funktioniert wieder."
    elif ev["event"] == "went_dark":
        title = f"⚪ Datenverlust: {station}"
        body = (f"Aufzug{where} liefert seit über 60 Min. keine Daten – "
                "aktueller Zustand unklar.")
    else:
        title = f"Aufzug {station}: {ev['new_state']}"
        body = f"Status{where}: {ev['old_state']} → {ev['new_state']}"
    return title, body


def _send(sub, ev: dict, lift: dict) -> None:
    title, body = _message(ev, lift)
    if sub["channel"] == "ntfy":
        httpx.post(
            f"{NTFY_SERVER}/{sub['target']}",
            content=body.encode(),
            headers={"Title": title.encode("ascii", "ignore").decode() or "Aufzugsstatus",
                     "Priority": "high" if ev["event"] == "disrupted" else "default",
                     "Tags": "elevator"},
            timeout=15,
        )
    elif sub["channel"] == "webhook":
        httpx.post(sub["target"], json={"title": title, "body": body,
                                        "event": ev, "lift": lift}, timeout=15)
    elif sub["channel"] == "email":
        _send_mail(sub["target"], title, body)
    elif sub["channel"] == "apns":
        from push_apns import send as apns_send
        status, resp = apns_send(
            sub["target"], title, body,
            thread_id=str(lift.get("station_number") or lift.get("id")))
        # 410 = Token nicht mehr registriert (App deinstalliert) → subscription raus
        if status == 410:
            with db() as con:
                con.execute("DELETE FROM subscriptions WHERE id=?", (sub["id"],))
        elif status >= 400:
            print(f"APNs {status}: {resp}")
    elif sub["channel"] == "apns":
        from push_apns import send as apns_send
        status, resp = apns_send(
            sub["target"], title, body,
            thread_id=str(lift.get("station_number") or lift.get("id")))
        # 410 = Token nicht mehr registriert (App deinstalliert) → subscription raus
        if status == 410:
            with db() as con:
                con.execute("DELETE FROM subscriptions WHERE id=?", (sub["id"],))
        elif status >= 400:
            print(f"APNs {status}: {resp}")


def _send_mail(to: str, subject: str, body: str) -> None:
    host = os.environ.get("SMTP_HOST")
    if not host:
        print("SMTP nicht konfiguriert, E-Mail übersprungen")
        return
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = os.environ.get("SMTP_FROM", "aufzugsstatus@localhost")
    msg["To"] = to
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587"))) as s:
        s.starttls()
        user = os.environ.get("SMTP_USER")
        if user:
            s.login(user, os.environ["SMTP_PASSWORD"])
        s.send_message(msg)
