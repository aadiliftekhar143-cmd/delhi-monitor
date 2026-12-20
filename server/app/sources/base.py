"""The source model. Each source type is one adapter with the same contract:

    fetch(db, sources, now) -> list[Raw]

`sources` are the active rows of that type. The adapter reads what is new since each row's
last_ok, sets last_ok / last_error on each row, and records paid units with add_usage.
Items are de-duplicated later on (kind, ext_id), so a small time overlap is safe.
"""
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass
class Raw:
    kind: str
    ext_id: str
    source_id: int | None = None
    author: str = ""
    title: str = ""
    text: str = ""
    url: str = ""
    image: str = ""
    published: datetime | None = None


class LimitReached(Exception):
    pass


def since(src, now, first_min=60, overlap_min=2, max_hours=24):
    start = src.last_ok - timedelta(minutes=overlap_min) if src.last_ok else now - timedelta(minutes=first_min)
    return max(start, now - timedelta(hours=max_hours))


def iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(v):
    if v in (None, ""):
        return None
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v, timezone.utc).replace(tzinfo=None)
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00").replace("+0000", "+00:00"))
        return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d
    except (ValueError, OSError, OverflowError):
        return None


def short_hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:40]


def ok(sources, now):
    for s in sources:
        s.last_ok, s.last_error = now, ""


def fail(sources, msg):
    for s in sources:
        s.last_error = str(msg)[:300]


def http_error(service, r) -> str:
    why = {400: "रिक्वेस्ट गलत है", 401: "API key गलत है या खत्म हो गई", 402: "क्रेडिट खत्म है, रिचार्ज करें",
           403: "इस अकाउंट को इजाज़त नहीं है", 429: "लिमिट पूरी हो गई, अगली बार फिर कोशिश होगी"}
    return f"{service}: {why.get(r.status_code, 'सर्विस ने जवाब नहीं दिया')} ({r.status_code})"
