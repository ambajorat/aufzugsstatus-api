#!/bin/bash
# Lädt .env (für WATCHDOG_NTFY_TOPIC) und startet den Watchdog
cd "$(dirname "$0")"
set -a; [ -f .env ] && source .env; set +a
exec python3 watchdog.py
