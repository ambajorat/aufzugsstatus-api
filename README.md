# Aufzugsstatus-Service

Gebündelter Live-Status von Aufzügen an Bahnhöfen. Quellen:
- **DB FaSta API** (alle DB-InfraGO-Bahnhöfe, CC BY 4.0 → Namensnennung "Deutsche Bahn AG" nicht vergessen)
- **brokenlifts.org** (Berlin: BVG + S-Bahn, RSS)

Komponenten: Poller (systemd-Timer, 5 Min) → SQLite → REST-API (Port 8093) + MCP-Server (Port 8094) + Alerts (ntfy/Webhook/E-Mail).

## Setup auf dem VPS

```bash
cd ~ && unzip aufzugsstatus.zip -d aufzugsstatus && cd aufzugsstatus
pip install --break-system-packages -r requirements.txt
cp .env.example .env && nano .env    # DB_CLIENT_ID + DB_API_KEY eintragen
python3 db.py                        # DB anlegen
./run_poller.sh                      # erster Poll (dauert wegen Bahnhofsnamen etwas)
```

**API-Key holen:** developers.deutschebahn.com → Anmelden → Anwendung anlegen → Produkt "FaSta – Station Facilities Status" abonnieren (kostenlos) → Client-ID + API-Key in `.env`.

## Dienste einrichten

```bash
sudo cp systemd/*.service systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now aufzugsstatus-poller.timer aufzugsstatus-api aufzugsstatus-mcp
```

Nginx: API auf `127.0.0.1:8093`, MCP auf `127.0.0.1:8094` (Pfad `/mcp`) proxen — gleiches Muster wie deine bestehenden Sites.

## Alerts

ntfy-App aufs iPhone, Topic abonnieren (z.B. `andre-aufzuege-x7k2`, was Zufälliges nehmen — ntfy-Topics sind öffentlich), dann:

```bash
curl -X POST localhost:8093/subscriptions -H 'Content-Type: application/json' \
  -d '{"station_number": 2517, "channel": "ntfy", "target": "andre-aufzuege-x7k2"}'
```

Alternativ `"lift_id": "fasta:..."` für einen einzelnen Aufzug. Kanäle: `ntfy`, `webhook`, `email` (SMTP in `.env`).

## MCP-Tools

`aufzug_status(bahnhof)` · `defekte_aufzuege(suche)` · `stoerungshistorie(lift_id)` · `bahnhof_suche(name)`

Endpoint für Claude: `https://<deine-domain>/mcp` (Streamable HTTP, stateless).

## Nächste Ausbaustufen

1. Weitere Quellen: HVV-Scraper (`hvv.de/de/aufzuege`), VAG Nürnberg — je ein Modul in `sources/` nach dem Muster von `brokenlifts.py`
2. Verfügbarkeitsstatistik pro Aufzug aus der `events`-Tabelle ("zu X% verfügbar")
3. Routen-Check: FaSta × Fahrplanauskunft ("ist meine Verbindung rollstuhltauglich?")
4. iOS-App / PWA auf Basis der REST-API
