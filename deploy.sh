#!/bin/bash
set -e
cd ~/aufzugsstatus
git pull --ff-only
sudo systemctl restart aufzugsstatus-api
sleep 2
sudo systemctl status aufzugsstatus-api --no-pager | head -6
curl -sS localhost:8093/health
echo
