"""Google News results for your keywords, through Serper (Google's own search API is closing)."""
import httpx

from .. import config
from ..db import add_usage, get_setting, used_today
from .base import Raw, fail, http_error, ok, short_hash


def fetch(db, sources, now, client=None):
    if not config.SERPER_API_KEY:
        fail(sources, "Google सर्च (Serper) की API key सर्वर पर नहीं डली है")
        return []
    client = client or httpx.Client(timeout=20)
    cap, out, seen = get_setting(db, "cap_google_day"), [], set()
    for s in sources:
        if used_today(db, "google") >= cap:
            fail([s], "आज की Google लिमिट पूरी हो गई (सेटिंग में बढ़ा सकते हैं)")
            continue
        recent = s.last_ok and (now - s.last_ok).total_seconds() < 3000
        try:
            r = client.post("https://google.serper.dev/news", headers={"X-API-KEY": config.SERPER_API_KEY},
                            json={"q": s.value, "gl": "in", "hl": s.config.get("lang", "hi"),
                                  "tbs": "qdr:h" if recent else "qdr:d"})
        except httpx.HTTPError:
            fail([s], "Google सर्च से जवाब नहीं आया")
            continue
        if r.status_code != 200:
            fail([s], http_error("Google सर्च", r))
            continue
        add_usage(db, "google", 1, config.PRICES["google_search"])
        for n in r.json().get("news", []):
            url = n.get("link", "")
            if url.startswith("http") and url not in seen:
                seen.add(url)
                out.append(Raw("google", short_hash(url), s.id, n.get("source", ""), n.get("title", ""),
                               n.get("snippet", ""), url))
        ok([s], now)
    return out
