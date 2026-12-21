import io
import json
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

from app import ai, alerts, config, dedupe, main, pipeline, worker
from app.db import Action, EpaperIssue, Item, Report, Source, Story, get_setting, set_setting, used_today, utcnow
from app.sources import epaper, facebook, google, x, youtube

NOW = datetime(2026, 12, 21, 5, 0)  # 10:30 IST


# ---------- alert order ----------

class Phone:
    def __init__(self, dead=()):
        self.got, self.dead = [], dead

    def __call__(self, db, uid, data):
        if uid in self.dead:
            return False
        self.got.append((uid, data["type"]))
        return True


def report(db, team, **kw):
    r = Report(text="t", stories=[{"headline": "h"}], created=NOW, roster=[u.id for u in team[1:]], **kw)
    db.add(r)
    db.commit()
    return r


def at(m):
    return NOW + timedelta(minutes=m)


def test_order_0_5_7_then_owner(db, team):
    r, p = report(db, team), Phone()
    owner, a, b, c = [u.id for u in team]
    seen = {}
    for half in range(0, 30):
        before = len(p.got)
        alerts.tick(db, at(half / 2), p)
        for uid, _ in p.got[before:]:
            seen[uid] = half / 2
    assert seen == {a: 0, b: 5, c: 7, owner: 10}
    assert len(p.got) == 4


def test_share_stops_the_rest_and_clears(db, team):
    r, p = report(db, team), Phone()
    owner, a, b, c = [u.id for u in team]
    alerts.tick(db, at(0), p)
    alerts.tick(db, at(5), p)
    assert alerts.confirm_sent(db, r.id, a, at(5.5), p)
    alerts.tick(db, at(30), p)
    assert p.got == [(a, "report"), (b, "report"), (b, "clear")]
    assert not alerts.confirm_sent(db, r.id, b, at(6), p)


def test_skip_moves_on_at_once(db, team):
    r, p = report(db, team), Phone()
    owner, a, b, c = [u.id for u in team]
    alerts.tick(db, at(0), p)
    alerts.skip(db, r.id, a, at(1))
    alerts.tick(db, at(1), p)
    assert [u for u, _ in p.got] == [a, b]
    alerts.tick(db, at(2), p)
    assert len(p.got) == 2
    alerts.skip(db, r.id, b, at(2))
    alerts.tick(db, at(2), p)
    alerts.skip(db, r.id, c, at(3))
    alerts.tick(db, at(3), p)
    assert [u for u, _ in p.got] == [a, b, c, owner]


def test_skip_before_own_alert(db, team):
    r, p = report(db, team), Phone()
    owner, a, b, c = [u.id for u in team]
    alerts.tick(db, at(0), p)
    alerts.skip(db, r.id, b, at(1))
    alerts.tick(db, at(1), p)
    assert [u for u, _ in p.got] == [a]
    alerts.tick(db, at(5), p)
    assert [u for u, _ in p.got] == [a, c]


def test_unreachable_phone_goes_to_next(db, team):
    owner, a, b, c = [u.id for u in team]
    report(db, team)
    p = Phone(dead=(a,))
    alerts.tick(db, at(0), p)
    assert [u for u, _ in p.got] == [b]


def test_lock(db, team):
    r, p = report(db, team), Phone()
    owner, a, b, c = [u.id for u in team]
    alerts.tick(db, at(0), p)
    assert alerts.claim(db, r.id, a, at(4))
    assert not alerts.claim(db, r.id, b, at(5))
    assert not alerts.confirm_sent(db, r.id, b, at(5), p)
    alerts.tick(db, at(5), p)
    assert len(p.got) == 1  # held while the first person is sharing
    alerts.tick(db, at(6.1), p)
    assert [u for u, _ in p.got] == [a, b]  # not confirmed, so it moves on
    assert alerts.claim(db, r.id, b, at(6.2))


def test_no_team_goes_to_owner_and_missed(db, team):
    r, p = report(db, team), Phone()
    r.roster = []
    db.commit()
    alerts.tick(db, at(0), p)
    assert p.got == [(team[0].id, "report")]
    alerts.tick(db, at(181), p)
    assert r.status == "missed"


def test_shift_order(db, team):
    ids = [u.id for u in team]
    set_setting(db, "shifts", [{"name": "रात", "start": "16:00", "end": "02:00", "order": [ids[3], ids[1]]}])
    team[1].active = False
    db.commit()
    assert alerts.roster_for(db, NOW) == ids[2:]
    assert alerts.roster_for(db, datetime(2026, 12, 21, 19, 30)) == [ids[3]]  # 01:00 IST


def test_scan_clock():
    due = lambda h, m, last=None, want=None: worker.scan_due(datetime(2026, 12, 21, h, m), last, "08:00", "23:00", 30, want)
    assert not due(2, 29) and due(2, 30)  # 07:59 / 08:00 IST
    assert not due(2, 59, datetime(2026, 12, 21, 2, 30)) and due(3, 0, datetime(2026, 12, 21, 2, 30))
    assert due(17, 30, datetime(2026, 12, 21, 17, 0)) and not due(17, 31)  # 23:00 / 23:01
    assert due(20, 0, None, "x")


# ---------- sources ----------

def client(fn):
    return httpx.Client(transport=httpx.MockTransport(fn))


def src(db, kind, *vals, **kw):
    s = [Source(kind=kind, value=v, label="", config={}, **kw) for v in vals]
    db.add_all(s)
    db.commit()
    return s


def test_x(db):
    s = src(db, "x", "INCDelhi", "nahi_hai")
    calls = []

    def web(req):
        calls.append(req)
        if req.url.path.endswith("/users/by"):
            return httpx.Response(200, json={"data": [{"id": "7", "username": "incdelhi"}]})
        q = dict(req.url.params)
        assert q["query"] == "(from:INCDelhi) -is:retweet -is:reply" and "expansions" not in q
        if "next_token" in q:
            return httpx.Response(200, json={"data": [{"id": "2", "author_id": "7", "text": "b"}], "meta": {}})
        return httpx.Response(200, json={"data": [{"id": "3", "author_id": "7", "text": "a", "created_at": "2026-12-21T04:50:00.000Z"}],
                                         "meta": {"next_token": "n"}})
    got = x.fetch(db, s, NOW, client(web))
    assert [g.ext_id for g in got] == ["3", "2"] and got[0].url == "https://x.com/INCDelhi/status/3"
    assert s[0].last_ok == NOW and "नहीं मिला" in s[1].last_error
    assert used_today(db, "x") == 2
    set_setting(db, "cap_x_posts_day", 5)
    n = len(calls)
    x.fetch(db, s[:1], NOW, client(web))
    assert len(calls) == n and "लिमिट" in s[0].last_error


def test_x_hundred_handles_fit_and_errors(db):
    s = src(db, "x", *[f"handle_number{i}" for i in range(100)])
    for i, r in enumerate(s):
        r.config = {"user_id": str(i)}
    groups = list(x.chunks(s))
    assert sum(map(len, groups)) == 100
    assert all(len("(" + " OR ".join(f"from:{r.value}" for r in g) + ")" + x.SUFFIX) <= 512 for g in groups)
    x.fetch(db, s, NOW, client(lambda r: httpx.Response(402, json={})))
    assert "रिचार्ज" in s[0].last_error and s[0].last_ok is None


def test_youtube(db):
    s = src(db, "youtube", "@aajtak")

    def web(req):
        if req.url.path.endswith("/channels"):
            return httpx.Response(200, json={"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}, "snippet": {"title": "आज तक"}}]})
        mk = lambda v, t: {"contentDetails": {"videoId": v, "videoPublishedAt": t}, "snippet": {"title": v}}
        return httpx.Response(200, json={"items": [mk("new", "2026-12-21T04:40:00Z"), mk("old", "2026-12-19T04:40:00Z")]})
    got = youtube.fetch(db, s, NOW, client(web))
    assert [g.ext_id for g in got] == ["new"] and s[0].label == "आज तक"


def test_google(db):
    s = src(db, "google", "दिल्ली MCD", "दिल्ली पानी")
    seen = []

    def web(req):
        seen.append(json.loads(req.content)["tbs"])
        return httpx.Response(200, json={"news": [{"title": "T", "link": "https://n.in/1", "source": "N"}, {"title": "bad", "link": "javascript:1"}]})
    s[0].last_ok = NOW - timedelta(minutes=30)
    assert len(google.fetch(db, s, NOW, client(web))) == 1 and seen == ["qdr:h", "qdr:d"]


def test_facebook(db):
    s = src(db, "facebook", "INCDelhi", "BJP4Delhi")

    def web(req):
        b = json.loads(req.content)
        assert len(b["startUrls"]) == 2 and "t" in req.headers["authorization"]
        return httpx.Response(201, json=[{"postId": "9", "text": "hi", "url": "https://www.facebook.com/BJP4Delhi/posts/9", "time": "2026-12-21T04:00:00.000Z"}, {"error": "x"}])
    got = facebook.fetch(db, s, NOW, client(web))
    assert len(got) == 1 and got[0].source_id == s[1].id


# ---------- pipeline ----------

def test_scan_to_report(db, team, monkeypatch):
    s = src(db, "google", "k")[0]
    for i, t in enumerate(["MCD हंगामा", "वही खबर", "क्रिकेट", "पुरानी"]):
        db.add(Item(kind="google", ext_id=str(i), title=t, author=f"S{i}", url=f"https://n.in/{i}", source_id=s.id))
    s.active = False
    db.add(Story(headline="पहले जा चुकी", sigs=[], last_seen=NOW))
    db.commit()

    def fake(db_, model, system, content, schema, max_tokens=0, prefix=()):
        data = json.loads(content)
        if model == config.FILTER_MODEL:
            ids = [i["id"] for i in data["आइटम"]]
            old = data["पहले भेजी जा चुकी"][0]["id"]
            return {"results": [{"id": ids[0], "relevant": True, "score": 8, "same_story": 0, "new_fact": False},
                                {"id": ids[1], "relevant": True, "score": 7, "same_story": 0, "new_fact": False},
                                {"id": ids[2], "relevant": False, "score": 0, "same_story": 0, "new_fact": False},
                                {"id": ids[3], "relevant": True, "score": 9, "same_story": old, "new_fact": False}]}
        return {"stories": [{"headline": "*बड़ी* खबर", "summary": "सार", "item_ids": [i["id"] for i in data] + [999]},
                            {"headline": "मनगढ़ंत", "summary": "x", "item_ids": [12345]}]}
    monkeypatch.setattr(ai, "call", fake)
    assert "1 खबरों" in pipeline.scan(NOW)
    r = db.scalar(select(Report))
    assert len(r.stories) == 1 and "मनगढ़ंत" not in r.text and "https://n.in/0" in r.text and "S0, S1" in r.text
    assert r.roster == [u.id for u in team[1:]]
    db.expire_all()
    assert [i.status for i in db.scalars(select(Item).order_by(Item.id))] == ["reported", "reported", "rejected", "repeat"]
    assert "कुछ नया नहीं" in pipeline.scan(NOW)


def test_ai_down_keeps_items(db, monkeypatch):
    db.add(Item(kind="google", ext_id="1", title="t"))
    db.commit()
    monkeypatch.setattr(ai, "call", lambda *a, **k: (_ for _ in ()).throw(ai.AIError("बंद है")))
    assert "बंद है" in pipeline.scan(NOW)
    db.expire_all()
    assert db.scalar(select(Item.status)) == "new"


def pdf(n):
    b = io.BytesIO()
    Image.new("RGB", (900, 1500), "white").save(b, "PDF", save_all=True, append_images=[Image.new("RGB", (900, 1500), "gray")] * (n - 1))
    return b.getvalue()


def test_epaper_morning(db, team, monkeypatch):
    s = src(db, "epaper", "Hindustan", "Bhaskar")
    s[0].config = {"mode": "upload", "pages": "1-2,4"}
    db.commit()
    morning = datetime(2026, 12, 21, 0, 45)  # 06:15 IST
    day = "2026-12-21"
    assert epaper.save_upload(s[0], day, [("a.pdf", pdf(5))]) == 3
    pipeline.issue_for(db, s[0].id, day).status = "pages"
    db.commit()
    reads = []

    def page(d, img, paper, n):
        reads.append(n)
        if n == 4 and reads.count(4) == 1:
            raise ai.AIError("एक बार फेल")
        return [{"headline": f"खबर {n}", "summary": "s", "score": 8 if n != 2 else 2, "box": (0.1, 0.1, 0.6, 0.4)}]
    monkeypatch.setattr(ai, "read_page", page)
    monkeypatch.setattr(ai, "write_stories", lambda d, items, m: [{"headline": i["title"], "summary": i["text"], "item_ids": [i["id"]]} for i in items])
    assert not pipeline.epaper_round(morning)
    db.expire_all()
    i = db.scalar(select(EpaperIssue).where(EpaperIssue.source_id == s[0].id))
    assert i.status == "failed" and i.clips == 1
    i.tried = morning - timedelta(hours=1)
    db.commit()
    assert not pipeline.epaper_round(morning)  # second paper has not come, 7:00 not reached
    assert sorted(reads) == [1, 2, 4, 4]  # only the failed page is read again
    assert pipeline.epaper_round(datetime(2026, 12, 21, 1, 30))
    r = db.scalar(select(Report))
    assert r.kind == "morning" and len(r.images) == 2 and "पेज 4" in r.text
    assert Image.open(config.MEDIA_DIR / r.images[0]).size[1] > 300
    assert not pipeline.epaper_round(datetime(2026, 12, 21, 1, 40))


def test_boxes_and_pages():
    assert ai.clean_box(10, 10, 12, 900, 1000, 1000) is None
    assert ai.clean_box(500, 100, 100, 900, 1000, 1000) is None
    assert ai.clean_box(0, 0, 1000, 1000, 1000, 1000) == (0, 0, 1, 1)
    w, h = ai.fit_for_vision(Image.new("RGB", (2520, 4200))).size
    assert max(w, h) <= 2576 and -(-w // 28) * -(-h // 28) <= 4784
    assert epaper.page_numbers("1-3, 9", 8) == [1, 2, 3]
    with pytest.raises(ValueError):
        epaper.page_numbers("abc", 5)


# ---------- web ----------

def web(phone=None, pin=None):
    c = TestClient(main.app, headers={"X-App": "1"})
    if phone:
        assert c.post("/api/login", json={"phone": phone, "secret": pin}).status_code == 200
    return c


def test_access(db, team):
    out = web()
    for u in ("/api/me", "/api/reports", "/api/admin/settings", "/media/a.jpg"):
        assert out.get(u).status_code == 401
    staff = web("9000000001", "111111")
    for u in ("overview", "settings", "team", "sources"):
        assert staff.get("/api/admin/" + u).status_code == 403
    assert staff.get("/api/admin/epapers").status_code == 200
    assert TestClient(main.app).post("/api/login", json={"phone": "1", "secret": "1"}).status_code == 403  # no X-App header
    assert staff.get("/media/..%2f..%2ft.db").status_code == 404


def test_login_lockout(db, team):
    c = web()
    for _ in range(5):
        assert c.post("/api/login", json={"phone": "9000000001", "secret": "000000"}).status_code == 401
    assert "15 मिनट" in c.post("/api/login", json={"phone": "9000000001", "secret": "111111"}).json()["detail"]


def test_share_flow(db, team):
    r = report(db, team)
    r.created = utcnow()
    db.commit()
    a, b = web("9000000001", "111111"), web("+91 90000 00002", "222222")
    assert a.get(f"/api/reports/{r.id}").json()["text"] == "t"
    assert a.post(f"/api/reports/{r.id}/share").status_code == 200
    x_ = b.post(f"/api/reports/{r.id}/share")
    assert x_.status_code == 409 and "अमित" in x_.json()["detail"]
    assert a.post(f"/api/reports/{r.id}/sent").status_code == 200
    assert "भेज चुके" in b.post(f"/api/reports/{r.id}/sent").json()["detail"]
    assert b.get("/api/reports").json()[0]["sent_by"] == "अमित"


def test_admin(db, team):
    c = web("9000000000", "lambapassword")
    assert c.post("/api/admin/sources", json={"kind": "x", "values": ["@INCDelhi", "https://x.com/incdelhi?s=1", "", "BJP4Delhi"]}).json()["added"] == 2
    assert c.post("/api/admin/sources", json={"kind": "x", "values": ["गलत हैंडल"]}).status_code == 422
    assert c.post("/api/admin/sources", json={"kind": "facebook", "values": ["https://www.facebook.com/INCDelhi/"]}).json()["added"] == 1
    assert c.put("/api/admin/settings", json={"alert_delays_min": [7, 5, 0]}).status_code == 422
    assert c.put("/api/admin/settings", json={"heartbeat": "x"}).status_code == 422
    assert c.put("/api/admin/settings", json={"alert_delays_min": [0, 3, 6], "scan_start": "07:30"}).status_code == 200
    assert "{headline}" not in c.post("/api/admin/preview", json={}).json()["text"]
    n = c.post("/api/admin/team", json={"name": "नया", "phone": "9111111111", "secret": "123456"})
    assert n.status_code == 200
    assert c.post("/api/admin/team", json={"name": "x", "phone": "9111111112", "secret": "12"}).status_code == 422
    new = web("9111111111", "123456")
    assert c.put(f"/api/admin/team/{n.json()['id']}", json={"name": "नया", "phone": "9111111111", "active": False}).status_code == 200
    assert new.get("/api/me").status_code == 401
    assert c.get("/api/admin/overview").json()["worker"] is False
    c.post("/api/admin/sources", json={"kind": "epaper", "values": ["Hindustan"]})
    sid = c.get("/api/admin/epapers").json()[0]["id"]
    assert c.post(f"/api/admin/epapers/{sid}/upload", files={"files": ("a.pdf", pdf(2))}).json()["pages"] == 2
    assert c.post(f"/api/admin/epapers/{sid}/upload", files={"files": ("a.pdf", b"junk")}).status_code == 422
    assert c.post(f"/api/admin/epapers/{sid}/session", files={"file": ("s.json", b"{}")}).status_code == 422
    assert c.delete(f"/api/admin/sources/{sid}").status_code == 200
    assert get_setting(db, "scan_start") == "07:30"


# ---------- real request shapes, against local stand-ins ----------

@pytest.fixture
def local_site():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            logged = "ok=1" in (self.headers.get("Cookie") or "")
            html = ("""<div id=pg style="width:800px;height:1200px;border:1px solid"></div><button id=nx>next</button><script>
              let n=1;const d=()=>{pg.textContent='PAGE '+n;nx.disabled=n>=4};nx.onclick=()=>{n++;d()};d()</script>"""
                    if logged else "<form id=login>login</form>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html)

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            out = json.dumps({"id": "m", "type": "message", "role": "assistant", "model": "x", "stop_reason": "end_turn", "stop_sequence": None,
                              "content": [{"type": "text", "text": json.dumps({"articles": [{"headline": "h", "summary": "s", "score": 99, "x0": 100, "y0": 100, "x1": 800, "y1": 900}]})}],
                              "usage": {"input_tokens": 1000, "output_tokens": 100}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(out)
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", seen
    s.shutdown()


def test_claude_request(db, local_site, monkeypatch):
    url, seen = local_site
    monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
    set_setting(db, "brief", "सिर्फ MCD")
    got = ai.read_page(db, Image.new("RGB", (2520, 4200), "white"), "अखबार", 1)
    assert seen[0]["system"][0]["text"].endswith("सिर्फ MCD") and seen[0]["system"][0]["cache_control"]["type"] == "ephemeral"
    assert seen[0]["output_config"]["format"]["type"] == "json_schema" and seen[0]["model"] == config.WRITER_MODEL
    assert got[0]["score"] == 10 and got[0]["box"][0] > 0.04
    assert abs(used_today(db, "ai", "usd") - 0.003) < 1e-9
    set_setting(db, "cap_ai_usd_day", 0)
    with pytest.raises(ai.AIError):
        ai.read_page(db, Image.new("RGB", (100, 100)), "अखबार", 1)


def test_epaper_auto(db, local_site):
    pytest.importorskip("playwright")
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception:
        pytest.skip("chromium is not installed here")
    url, _ = local_site
    s = src(db, "epaper", "P")[0]
    s.config = {"mode": "auto", "start_url": url + "/{yyyy}{mm}{dd}", "page_selector": "#pg", "next_selector": "#nx",
                "login_selector": "#login", "wait_ms": 100, "pages": "1-2,4-9"}
    cookie = {"name": "ok", "value": "1", "domain": "127.0.0.1", "path": "/", "expires": -1, "httpOnly": False, "secure": False, "sameSite": "Lax"}
    epaper.session_file(s.id).write_text(json.dumps({"cookies": [cookie], "origins": []}))
    assert epaper.capture(s, NOW) == 3
    assert [f.name for f in sorted(epaper.issue_dir(s.id, "2026-12-21").glob("*.jpg"))] == ["p001.jpg", "p002.jpg", "p004.jpg"]
    epaper.session_file(s.id).write_text(json.dumps({"cookies": [], "origins": []}))
    with pytest.raises(RuntimeError, match="लॉगिन खत्म"):
        epaper.capture(s, NOW)


# ---------- the app's first screen ----------

def test_home_turns(db, team):
    r = report(db, team)
    r.created = utcnow()
    r.images = ["a.jpg"]
    r.stories = [{"headline": "h", "summary": "s", "source": "अखबार, पेज 1", "link": "", "images": ["a.jpg"]}]
    db.commit()
    p, start = Phone(), r.created
    alerts.tick(db, start, p)
    a, b, boss = web("9000000001", "111111"), web("9000000002", "222222"), web("9000000000", "lambapassword")
    x_ = a.get("/api/home").json()["reports"][0]
    assert x_["my_turn"] and x_["next_name"] == "बीना" and x_["clips"][0]["url"] == "/media/a.jpg" and x_["text"] == "t"
    assert datetime.fromisoformat(x_["turn_end"][:-1]) - datetime.fromisoformat(x_["turn_start"][:-1]) == timedelta(minutes=5)
    y = b.get("/api/home").json()["reports"][0]
    assert not y["my_turn"] and y["holder"] == "अमित"
    a.post(f"/api/reports/{r.id}/skip")
    db.expire_all()  # the worker opens a new session on every tick
    alerts.tick(db, start + timedelta(minutes=1), p)
    assert not a.get("/api/home").json()["reports"][0]["my_turn"]
    y = b.get("/api/home").json()["reports"][0]
    assert y["my_turn"] and y["next_name"] == "चंदन"
    alerts.confirm_sent(db, r.id, team[2].id, start + timedelta(minutes=3), p)
    h = b.get("/api/home").json()
    assert h["mine_today"] == 1 and h["reports"][0]["took_sec"] == 120 and h["reports"][0]["sent_me"] and "team" not in h
    t = boss.get("/api/home").json()
    assert t["sent_today"] == 1 and {q["name"]: (q["sent"], q["skip"]) for q in t["team"]}["अमित"] == (0, 1)


def test_home_after_everyone(db, team):
    r = report(db, team)
    r.created = utcnow() - timedelta(minutes=11)
    db.commit()
    alerts.tick(db, utcnow(), Phone())
    x_ = web("9000000000", "lambapassword").get("/api/home").json()["reports"][0]
    assert x_["my_turn"] and x_["turn_end"] is None and x_["next_name"] is None


def test_alert_message(db, team):
    got = []
    r = report(db, team)
    alerts.tick(db, NOW, lambda d_, u, m: got.append(m) or True)
    assert got[0]["title"] == "h" and got[0]["until"] == int((NOW - datetime(1970, 1, 1) + timedelta(minutes=5)).total_seconds() * 1000)


def test_next_scan():
    f = lambda h, m: worker.next_scan(datetime(2026, 12, 21, h, m), "08:00", "23:00", 30)
    assert f(4, 35) == datetime(2026, 12, 21, 5, 0)  # 10:05 -> 10:30 IST
    assert f(17, 10) == datetime(2026, 12, 21, 17, 30)  # 22:40 -> 23:00
    assert f(17, 30) == datetime(2026, 12, 22, 2, 30)  # 23:00 -> 08:00


def test_app_files():
    c = web()
    assert c.get("/sw.js").status_code == 200 and c.get("/font-hi.woff2").content[:4] == b"wOF2"
    assert c.get("/font-xx.woff2").status_code == 422


def test_brief(db, team, monkeypatch):
    c, staff = web("9000000000", "lambapassword"), web("9000000001", "111111")
    assert staff.post("/api/admin/brief", json={"text": "x"}).status_code == 403
    rules = {"summary": "s", "take": ["MCD"], "priority": ["DY"], "ignore": ["क्रिकेट"], "keywords": ["दिल्ली MCD"]}
    monkeypatch.setattr(ai, "understand_brief", lambda d_, t: rules)
    long = "MCD की हर खबर उठाओ। " * 20000  # well past any old limit
    r = c.post("/api/admin/brief", json={"text": long}).json()
    assert r["rules"] == rules and len(r["text"]) > 300000 and "brief" not in c.get("/api/admin/settings").json()
    seen = {}

    def fake(d_, model, system, content, schema, max_tokens=0, prefix=()):
        seen["prefix"], seen["system"] = prefix, system
        return {"results": []}
    monkeypatch.setattr(ai, "call", fake)
    ai.sort_items(db, [{"id": 1, "source": "", "title": "t", "text": ""}], [])
    assert "MCD की हर खबर" in seen["prefix"][0]["text"] and seen["prefix"][0]["cache_control"]
    assert "छोड़ो: क्रिकेट" in seen["prefix"][0]["text"] and "ब्रीफ" in seen["system"]
    monkeypatch.setattr(ai, "understand_brief", lambda d_, t: (_ for _ in ()).throw(ai.AIError("बंद")))
    assert "सेव हो गया" in c.post("/api/admin/brief", json={"text": "नया"}).json()["detail"]
    assert c.get("/api/admin/brief").json()["text"] == "नया"
    c.post("/api/admin/brief", json={"text": ""})
    ai.sort_items(db, [{"id": 1, "source": "", "title": "t", "text": ""}], [])
    assert seen["prefix"] == [] and "हमारे काम की खबर" in seen["system"]


def test_morning_all_clippings_by_paper(db, team, monkeypatch):
    p1, p2 = src(db, "epaper", "Hindustan", "Bhaskar")
    for p, n in ((p2, 3), (p1, 8)):
        for k in range(n):
            name = f"{p.id}-{k}.jpg"
            Image.new("RGB", (40, 60)).save(config.MEDIA_DIR / name)
            db.add(Item(kind="epaper", ext_id=f"{p.id}-{k}", source_id=p.id, author=f"{p.value}, पेज {8 - k}",
                        title=f"t{k}", text="s", image=name, score=7, status="selected"))
    db.commit()
    # the summary keeps only one story, but all 11 clippings must still go out
    monkeypatch.setattr(ai, "write_stories", lambda d_, items, m: [{"headline": "h", "summary": "s", "item_ids": [items[0]["id"]]}])
    r = pipeline.make_report(db, NOW, "morning")
    assert len(r.images) == 11
    out = web("9000000001", "111111").get(f"/api/reports/{r.id}").json()["clips"]
    assert [c["paper"] for c in out] == ["Hindustan"] * 8 + ["Bhaskar"] * 3
    assert [c["source"] for c in out[:2]] == ["Hindustan, पेज 1", "Hindustan, पेज 2"]
    assert all(i.status == "reported" for i in db.scalars(select(Item)))


# ---------- repeat filter ----------

def test_one_accident_many_posts(db, team, monkeypatch):
    first = "मुंडका में फैक्ट्री में आग, 5 लोगों की मौत, दमकल की 20 गाड़ियां मौके पर पहुंचीं"
    ai_calls = []

    def fake(db_, model, system, content, schema, max_tokens=0, prefix=()):
        data = json.loads(content)
        ai_calls.append(model)
        if model == config.FILTER_MODEL:
            known = {k["headline"]: k["id"] for k in data["पहले भेजी जा चुकी"]}
            out = []
            for it in data["आइटम"]:
                old = next(iter(known.values()), 0) if "मुंडका" in it["text"] else 0
                out.append({"id": it["id"], "relevant": True, "score": 8, "same_story": old, "new_fact": "गिरफ्तार" in it["text"]})
            return {"results": out}
        return {"stories": [{"headline": "मुंडका फैक्ट्री में आग", "summary": d["text"][:60], "item_ids": [d["id"]]} for d in data]}
    monkeypatch.setattr(ai, "call", fake)
    add = lambda n, t: db.add(Item(kind="x", ext_id=n, title="", text=t, author="@a", url="https://x.com/" + n))
    add("1", first)
    add("2", "RT " + first + " https://t.co/abc")      # copy in the same scan
    db.commit()
    pipeline.scan(NOW)
    assert db.scalar(select(func.count()).select_from(Report)) == 1
    assert [i.status for i in db.scalars(select(Item).order_by(Item.id))] == ["reported", "repeat"]
    # an hour later: a flood of posts about the same fire
    n = len(ai_calls)
    for k in range(10):
        add(f"r{k}", f"@user{k} " + first + " बहुत दुखद")
    add("p", "मुंडका आग पर विपक्ष ने दुख जताया, सरकार से जवाब मांगा")   # different words, same story
    db.commit()
    assert "कुछ नया नहीं" in pipeline.scan(NOW + timedelta(hours=1))
    assert ai_calls[n:] == [config.FILTER_MODEL]   # the 10 copies never reached the AI
    st = db.scalar(select(Story).where(Story.headline.like("मुंडका%")))
    db.refresh(st)
    assert st.repeats == 11
    # a real new fact goes out once, as an update
    add("u", "मुंडका आग: फैक्ट्री मालिक गिरफ्तार, पुलिस ने FIR दर्ज की")
    db.commit()
    pipeline.scan(NOW + timedelta(hours=2))
    last = db.scalar(select(Report).order_by(Report.id.desc()))
    assert last.stories[0]["headline"].startswith("अपडेट:")
    # after the window it may go out again as new
    set_setting(db, "repeat_window_hours", 6)
    db.commit()
    assert dedupe.active(db, NOW + timedelta(hours=10)) == []


def test_words():
    a = dedupe.words("RT @x: दिल्ली में MCD की बैठक में सफाई बजट पर हंगामा https://t.co/z")
    assert "rt" not in a and "दिल्ली" not in a and "सफाई" in a and "हंगामा" in a and not any("t.co" in w for w in a)
    assert dedupe.overlap({"a", "b"}, {"a", "b"}) == 0  # too short to judge
