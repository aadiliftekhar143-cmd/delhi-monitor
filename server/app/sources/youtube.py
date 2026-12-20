"""YouTube Data API: one cheap call per channel (its uploads playlist). Free within 10,000 units a day."""
from datetime import timedelta

import httpx

from .. import config
from ..db import add_usage
from .base import Raw, fail, http_error, ok, parse_time, since

API = "https://www.googleapis.com/youtube/v3"


def resolve(client, value):
    """Accepts @handle, a UC... channel id or a channel URL. Returns (uploads playlist, name)."""
    v = value.rstrip("/").split("/")[-1]
    key = {"id": v} if v.startswith("UC") and len(v) == 24 else {"forHandle": v if v.startswith("@") else "@" + v}
    r = client.get(f"{API}/channels", params={"part": "contentDetails,snippet", **key})
    if r.status_code != 200:
        raise RuntimeError(http_error("YouTube", r))
    items = r.json().get("items") or []
    if not items:
        raise RuntimeError("YouTube पर यह चैनल नहीं मिला")
    return items[0]["contentDetails"]["relatedPlaylists"]["uploads"], items[0]["snippet"]["title"]


def fetch(db, sources, now, client=None):
    if not config.YOUTUBE_API_KEY:
        fail(sources, "YouTube की API key सर्वर पर नहीं डली है")
        return []
    client = client or httpx.Client(timeout=20)
    client.headers["X-Goog-Api-Key"] = config.YOUTUBE_API_KEY
    out, calls = [], 0
    for s in sources:
        try:
            if not s.config.get("uploads"):
                calls += 1
                uploads, name = resolve(client, s.value)
                s.config = {**s.config, "uploads": uploads}
                s.label = s.label or name
            calls += 1
            r = client.get(f"{API}/playlistItems", params={
                "part": "snippet,contentDetails", "playlistId": s.config["uploads"], "maxResults": 10})
            if r.status_code != 200:
                raise RuntimeError(http_error("YouTube", r))
            # Videos can appear a while after their publish time, hence the wide overlap.
            start = since(s, now) - timedelta(hours=1)
            for it in r.json().get("items", []):
                vid = it["contentDetails"]["videoId"]
                when = parse_time(it["contentDetails"].get("videoPublishedAt") or it["snippet"].get("publishedAt"))
                if when and when >= start:
                    out.append(Raw("youtube", vid, s.id, s.label or s.value, it["snippet"]["title"],
                                   it["snippet"].get("description", "")[:600],
                                   f"https://youtu.be/{vid}", published=when))
            ok([s], now)
        except (RuntimeError, httpx.HTTPError, KeyError) as e:
            fail([s], e if isinstance(e, RuntimeError) else "YouTube से जवाब नहीं आया")
    add_usage(db, "youtube", calls, 0)
    return out
