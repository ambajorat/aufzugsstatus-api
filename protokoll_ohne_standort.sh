#!/bin/bash
# Protokolle des Aufzugsdienstes ohne Koordinaten und Gerätekennungen.
# Auf dem Server mit sudo ausführen. Mehrfaches Ausführen schadet nicht.
set -euo pipefail

DOMAIN="aufzuege.ploetzlich-querschnitt.de"
NGINX="${NGINX:-/etc/nginx}"
FORMAT="$NGINX/conf.d/protokoll-ohne-parameter.conf"
SICHERUNG="${SICHERUNG:-/root/aufzuege-sicherung-$(date +%Y%m%d-%H%M%S)}"

SITE=$(grep -lE "^[[:space:]]*server_name[^;]*$DOMAIN" "$NGINX"/sites-enabled/* | head -1 || true)
[ -n "$SITE" ] || { echo "Keine nginx-Datei für $DOMAIN gefunden, nichts geändert."; exit 1; }
SITE=$(readlink -f "$SITE")
mkdir -p "$SICHERUNG"
cp "$SITE" "$SICHERUNG/site"

# $uri statt $request: ohne alles hinter dem Fragezeichen, auch ohne Referer.
cat > "$FORMAT" <<'F'
log_format ohne_parameter '$remote_addr [$time_local] "$request_method $uri" $status $body_bytes_sent "$http_user_agent"';
F

python3 - "$SITE" "$DOMAIN" <<'P'
import re, sys
pfad, domain = sys.argv[1:]
text = open(pfad).read()
# Ältere Protokoll-Zeilen derselben Website schrieben sonst weiter die volle Adresse mit.
namen = re.findall(r"^\s*server_name\s+([^;]+);", text, re.M)
if all(domain in n for n in namen):
    text = re.sub(r"^[ \t]*access_log\b(?!.*(?:ohne_parameter|\boff\b)).*;.*\n", "", text, flags=re.M)
    text = re.sub(r"^[ \t]*error_log\b(?!.*\bcrit\b).*;.*\n", "", text, flags=re.M)
else:
    print("Hinweis: Datei enthält auch andere Websites, ältere Protokoll-Zeilen bleiben:", namen)
if "ohne_parameter" not in text:
    zeilen = []
    for zeile in text.splitlines(keepends=True):
        zeilen.append(zeile)
        if re.match(r"\s*server_name\b[^#]*\b" + re.escape(domain) + r"[^#]*;", zeile):
            zeilen.append("    access_log /var/log/nginx/aufzuege.access.log ohne_parameter;\n")
            # Fehlermeldungen enthalten die ganze Adresse, deshalb nur schwere Fehler.
            zeilen.append("    error_log /var/log/nginx/aufzuege.error.log crit;\n")
    text = "".join(zeilen)
open(pfad, "w").write(text)
P

if ! nginx -t; then
    cp "$SICHERUNG/site" "$SITE"
    rm -f "$FORMAT"
    echo "nginx lehnt die Änderung ab, alter Stand ist zurück."
    exit 1
fi
systemctl reload nginx

UNIT=$(systemctl show -p FragmentPath --value aufzugsstatus-api)
cp "$UNIT" "$SICHERUNG/aufzugsstatus-api.service"
sed -i '/^ExecStart=.*uvicorn api:app/{/--no-access-log/!s/$/ --no-access-log/}' "$UNIT"
systemctl daemon-reload
systemctl restart aufzugsstatus-api
sleep 3

echo "nginx: $(grep -c ohne_parameter "$SITE") Eintrag/Einträge in $SITE"
grep ^ExecStart "$UNIT"
# Probe mit Koordinaten in der Nordsee: Der Aufruf muss im Protokoll stehen, die Koordinate nicht.
PROBE="54.98$(shuf -i 1000-9999 -n 1)"   # jedes Mal neu, sonst zählt der letzte Lauf mit
curl -s -o /dev/null -w "Dienst antwortet: %{http_code}\n" "https://$DOMAIN/stations/near?lat=$PROBE&lon=6.98765"
sleep 1
echo "Aufruf protokolliert:      $(grep -c '/stations/near' /var/log/nginx/aufzuege.access.log || true)"
echo "Koordinate in nginx:       $(cat /var/log/nginx/*.log | grep -cF "$PROBE" || true)"
echo "Koordinate im Dienst:      $(journalctl -u aufzugsstatus-api --since '-1 min' --no-pager | grep -cF "$PROBE" || true)"
echo "Protokoll-Zeilen:"; grep -nE "(access|error)_log" "$SITE"
echo "Sicherung: $SICHERUNG"
