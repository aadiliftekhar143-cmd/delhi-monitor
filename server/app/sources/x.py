"""X (Twitter): official API v2 recent search. No login, no scrolling.

Handles are packed into "from:a OR from:b" queries. Only new original posts are read, since each
returned post is billed. Author expansions are not requested, as those are billed too; the
handle-to-id lookup is done once per handle and stored.
"""
import httpx

from .. import config
from ..db import add_usage, get_setting, used_today
from .base import Raw, fail, http_error, iso, ok, parse_time, since

API = "https://api.x.com/2"
SUFFIX = " -is:retweet -is:reply"
MAX_QUERY = 500


def chunks(sources):
    group, size = [], 0
    for s in sorted(sources, key=lambda s: (s.last_ok is not None, s.last_ok)):
        n = len(f"from:{s.value} OR ")
        if group and (size + n + len(SUFFIX) + 2 > MAX_QUERY or (group[0].last_ok is None) != (s.last_ok is None)):
            yield group
            group, size = [], 0
        group.append(s)
        size += n
    if group:
        yield group


def resolve_ids(db, client, sources):
    todo = [s for s in sources if not s.config.get("user_id")]
    for i in range(0, len(todo), 100):
        part = todo[i:i + 100]
        r = client.get(f"{API}/users/by", params={"usernames": ",".join(s.value for s in part)})
        if r.status_code != 200:
            fail(part, http_error("X", r))
            continue
        found = {u["username"].lower(): u["id"] for u in r.json().get("data", [])}
        add_usage(db, "x_user", len(found), len(found) * config.PRICES["x_user"])
        for s in part:
            if s.value.lower() in found:
                s.config = {**s.config, "user_id": found[s.value.lower()]}
            else:
                fail([s], "X पर यह हैंडल नहीं मिला, स्पेलिंग देखें")
    return [s for s in sources if s.config.get("user_id")]


def fetch(db, sources, now, client=None):
    if not config.X_BEARER_TOKEN:
        fail(sources, "X की API key सर्वर पर नहीं डली है")
        return []
    client = client or httpx.Client(timeout=30)
    client.headers["Authorization"] = f"Bearer {config.X_BEARER_TOKEN}"
    out = []
    cap = get_setting(db, "cap_x_posts_day")
    field_param = "tweet.fields"
    for group in chunks(resolve_ids(db, client, sources)):
        by_id = {s.config["user_id"]: s for s in group}
        params = {"query": "(" + " OR ".join(f"from:{s.value}" for s in group) + ")" + SUFFIX,
                  "start_time": iso(min(since(s, now) for s in group)), "sort_order": "recency"}
        note = ""
        while True:
            left = cap - used_today(db, "x")
            if left < 10:
                note = "आज की X लिमिट पूरी हो गई (सेटिंग में बढ़ा सकते हैं)"
                break
            params["max_results"] = min(100, left)
            params[field_param] = "created_at,author_id"
            r = client.get(f"{API}/tweets/search/recent", params=params)
            if r.status_code == 400 and field_param == "tweet.fields" and "tweet.fields" in r.text:
                params.pop(field_param)
                field_param = "post.fields"
                continue
            if r.status_code != 200:
                note = http_error("X", r)
                break
            body = r.json()
            posts = body.get("data", [])
            add_usage(db, "x", len(posts), len(posts) * config.PRICES["x_post"])
            for p in posts:
                s = by_id.get(p.get("author_id"))
                out.append(Raw("x", p["id"], s.id if s else None, f"@{s.value}" if s else "", "",
                               p.get("text", ""), f"https://x.com/{s.value if s else 'i'}/status/{p['id']}",
                               published=parse_time(p.get("created_at"))))
            token = body.get("meta", {}).get("next_token")
            if not token:
                break
            params["next_token"] = token
        fail(group, note) if note else ok(group, now)
    return out
