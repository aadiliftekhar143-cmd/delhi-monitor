"""Phone alerts through Firebase Cloud Messaging (HTTP v1)."""
import logging
import threading

import requests
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from sqlalchemy import select

from . import config
from .db import Device

log = logging.getLogger("push")
_creds, _lock = None, threading.Lock()


def _token():
    global _creds
    with _lock:
        if _creds is None:
            _creds = service_account.Credentials.from_service_account_file(
                config.FCM_SERVICE_ACCOUNT, scopes=["https://www.googleapis.com/auth/firebase.messaging"])
        if not _creds.valid:
            _creds.refresh(Request())
        return _creds.token


def ready():
    return bool(config.FCM_SERVICE_ACCOUNT and config.FIREBASE_CLIENT["projectId"])


def send(db, user_id, data: dict) -> bool:
    """True if Firebase accepted the message for at least one of the person's phones."""
    devices = db.scalars(select(Device).where(Device.user_id == user_id)).all()
    if not devices:
        return False
    if not ready():
        log.warning("Firebase is not configured; alert for user %s not sent", user_id)
        return False
    sent = False
    for d in devices:
        try:
            r = requests.post(
                f"https://fcm.googleapis.com/v1/projects/{config.FIREBASE_CLIENT['projectId']}/messages:send",
                headers={"Authorization": f"Bearer {_token()}"}, timeout=10,
                json={"message": {"token": d.token, "data": {k: str(v) for k, v in data.items()},
                                  "android": {"priority": "HIGH", "ttl": "900s"}}})
        except Exception as e:
            log.warning("push failed: %s", e)
            continue
        if r.status_code == 200:
            sent = True
        elif r.status_code == 404 or "UNREGISTERED" in r.text:
            db.delete(d)  # app was removed from that phone
        else:
            log.warning("push refused: %s %s", r.status_code, r.text[:200])
    return sent
