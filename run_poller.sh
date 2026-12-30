#!/bin/bash
# Wrapper für systemd/cron: lädt .env und startet den Poller
cd "$(dirname "$0")"
set -a; [ -f .env ] && source .env; set +a
exec python3 poller.py "$@"
