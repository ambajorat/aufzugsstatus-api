"""APNs (Apple Push Notification service) Sender.

JWT-basierte Auth mit einem P8-Auth-Key von Apple Developer.
"""
from __future__ import annotations
import json
import os
import time
from pathlib import Path

import httpx
import jwt

KEY_ID = os.environ.get("APNS_KEY_ID", "SBBRZCDRY9")
TEAM_ID = os.environ.get("APNS_TEAM_ID", "GDYQYL67XG")
BUNDLE_ID = os.environ.get("APNS_BUNDLE_ID",
                           "blase-und-darm.Ferien-und-Essen-im-Rollstuhl")
KEY_PATH = Path(__file__).parent / f"AuthKey_{KEY_ID}.p8"

# Production (App Store + TestFlight):  api.push.apple.com
# Sandbox   (Xcode-Debug-Builds):       api.sandbox.push.apple.com
APNS_HOST = os.environ.get("APNS_HOST", "api.push.apple.com")

_token_cache: dict = {"jwt": None, "issued": 0}


def _get_jwt() -> str:
    """JWT hat max. 60 min Gültigkeit – wir refreshen alle 50 min."""
    now = int(time.time())
    if _token_cache["jwt"] and now - _token_cache["issued"] < 3000:
        return _token_cache["jwt"]
    token = jwt.encode(
        {"iss": TEAM_ID, "iat": now},
        KEY_PATH.read_text(),
        algorithm="ES256",
        headers={"kid": KEY_ID, "alg": "ES256"},
    )
    _token_cache["jwt"] = token
    _token_cache["issued"] = now
    return token


def send(device_token: str, title: str, body: str,
         thread_id: str | None = None,
         priority: int = 10) -> tuple[int, str]:
    """Sendet einen Push. Gibt (status_code, response_body_text) zurück."""
    aps: dict = {"alert": {"title": title, "body": body}, "sound": "default"}
    if thread_id:
        aps["thread-id"] = thread_id
    payload = {"aps": aps}

    url = f"https://{APNS_HOST}/3/device/{device_token}"
    headers = {
        "authorization": f"bearer {_get_jwt()}",
        "apns-topic": BUNDLE_ID,
        "apns-push-type": "alert",
        "apns-priority": str(priority),
    }
    with httpx.Client(http2=True, timeout=10.0) as client:
        r = client.post(url, headers=headers, content=json.dumps(payload))
        # Sandbox-Fallback: Tokens aus Xcode-Debug-/TestFlight-Builds sind bei
        # Production ungueltig. Bei BadDeviceToken einmal gegen Sandbox retryen.
        if (r.status_code == 400 and "BadDeviceToken" in r.text
                and APNS_HOST != "api.sandbox.push.apple.com"):
            sb_url = f"https://api.sandbox.push.apple.com/3/device/{device_token}"
            r = client.post(sb_url, headers=headers, content=json.dumps(payload))
    return r.status_code, r.text
