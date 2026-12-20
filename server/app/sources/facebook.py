"""Facebook public Pages, with two interchangeable routes set by FACEBOOK_MODE:

  apify  a paid data service reads public Pages. Nobody's Facebook login is used. Meta does not
         permit automated collection, so this route can stop working at any time.
  graph  Meta's own Graph API. Needs an app approved for "Page Public Content Access".

Personal profiles are not supported by either route.
"""
import re

import httpx

from .. import config
from ..db import add_usage, get_setting, used_today
from .base import Raw, fail, http_error, iso, ok, parse_time, short_hash, since


def slug(url: str) -> str:
    m = re.search(r"facebook\.com/(?:pages/[^/]+/|profile\.php\?id=)?([^/?#]+)", url, re.I)
    return (m.group(1) if m else url).strip("/@ ").lower()


def via_apify(db, sources, now, client, cap_left):
    per_page = max(1, min(10, cap_left // len(sources)))
    r = client.post(
        f"https://api.apify.com/v2/acts/{config.APIFY_ACTOR}/run-sync-get-dataset-items",
        headers={"Authorization": f"Bearer {config.APIFY_TOKEN}"}, timeout=310,
        json={"startUrls": [{"url": f"https://www.facebook.com/{s.value}"} for s in sources],
              "resultsLimit": per_page, "onlyPostsNewerThan": iso(min(since(s, now) for s in sources))})
    if r.status_code not in (200, 201):
        raise RuntimeError(http_error("Facebook डेटा सर्विस", r))
    by_slug = {slug(s.value): s for s in sources}
    out, rows = [], [p for p in r.json() if isinstance(p, dict)]
    for p in rows:
        url = p.get("url") or p.get("postUrl") or p.get("facebookUrl") or ""
        if p.get("error") or not url:
            continue
        s = next((by_slug[k] for k in (slug(str(p.get(f) or "")) for f in
                  ("inputUrl", "facebookUrl", "pageUrl", "url")) if k in by_slug), None)
        out.append(Raw("facebook", str(p.get("postId") or short_hash(url))[:120], s.id if s else None,
                       (s.label if s else "") or p.get("pageName") or (s.value if s else ""), "",
                       p.get("text") or p.get("message") or "", url,
                       published=parse_time(p.get("time") or p.get("timestamp"))))
    add_usage(db, "facebook", len(rows), len(rows) * config.PRICES["facebook_post"])
    ok(sources, now)
    return out


def via_graph(db, sources, now, client, cap_left):
    out = []
    for s in sources:
        r = client.get(f"https://graph.facebook.com/{config.META_GRAPH_VERSION}/{slug(s.value)}/posts",
                       headers={"Authorization": f"Bearer {config.META_ACCESS_TOKEN}"}, timeout=30,
                       params={"fields": "id,message,created_time,permalink_url", "limit": 10,
                               "since": iso(since(s, now))})
        if r.status_code != 200:
            fail([s], http_error("Facebook", r))
            continue
        for p in r.json().get("data", []):
            if p.get("message"):
                out.append(Raw("facebook", p["id"], s.id, s.label or s.value, "", p["message"],
                               p.get("permalink_url", ""), published=parse_time(p.get("created_time"))))
        ok([s], now)
    add_usage(db, "facebook", len(out), 0)
    return out


def fetch(db, sources, now, client=None):
    graph = config.FACEBOOK_MODE == "graph"
    if not (config.META_ACCESS_TOKEN if graph else config.APIFY_TOKEN):
        fail(sources, "Facebook की API key सर्वर पर नहीं डली है")
        return []
    left = get_setting(db, "cap_facebook_posts_day") - used_today(db, "facebook")
    if left < len(sources):
        fail(sources, "आज की Facebook लिमिट पूरी हो गई (सेटिंग में बढ़ा सकते हैं)")
        return []
    try:
        return (via_graph if graph else via_apify)(db, sources, now, client or httpx.Client(), left)
    except (RuntimeError, httpx.HTTPError, ValueError) as e:
        fail(sources, e if isinstance(e, RuntimeError) else "Facebook डेटा सर्विस से जवाब नहीं आया")
        return []
