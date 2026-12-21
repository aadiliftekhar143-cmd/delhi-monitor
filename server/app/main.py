"""Web side: the private panel, the screens inside the Android app, and their API."""
import json
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from . import ai, alerts, auth, config, pipeline, push
from .db import (DEFAULTS, Action, Device, EpaperIssue, Item, Login, Report, Session, Source, Usage, User,
                 get_setting, init_db, ist_day_start, set_setting, to_ist, utcnow)
from .sources import KINDS, epaper
from .worker import next_scan
from .sources.facebook import slug

STATIC = (__import__("pathlib").Path(__file__).parent / "static")
APK = config.DATA_DIR / "app.apk"
COOKIE = "dm_session"


@asynccontextmanager
async def lifespan(_):
    init_db()
    yield


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method not in ("GET", "HEAD") and request.headers.get("x-app") != "1":
        return JSONResponse({"detail": "रिक्वेस्ट सही जगह से नहीं आई"}, 403)
    r = await call_next(request)
    r.headers.update({"X-Robots-Tag": "noindex, nofollow", "X-Frame-Options": "DENY",
                      "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})
    if request.url.path.startswith("/api"):
        r.headers["Cache-Control"] = "no-store"
    return r


def get_db():
    with Session() as db:
        yield db


def me(request: Request, db=Depends(get_db)) -> User:
    user = auth.user_for(db, request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "लॉगिन करें")
    return user


def admin(user: User = Depends(me)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "यह सिर्फ एडमिन के लिए है")
    return user


def z(d):
    return d.isoformat() + "Z" if d else None


# ---------- pages ----------

@app.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return "User-agent: *\nDisallow: /\n"


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/app", response_class=HTMLResponse)
def app_page():
    return (STATIC / "app.html").read_text("utf-8")


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/font-{part}.woff2")
def font(part: Literal["hi", "en"]):
    return FileResponse(STATIC / f"font-{part}.woff2", media_type="font/woff2",
                        headers={"Cache-Control": "public, max-age=31536000"})


@app.get(config.PANEL_PATH, response_class=HTMLResponse)
def panel_page():
    return (STATIC / "panel.html").read_text("utf-8")


@app.get("/media/{name}")
def media(name: str, _=Depends(me)):
    if not re.fullmatch(r"[\w-]+\.jpg", name) or not (config.MEDIA_DIR / name).exists():
        raise HTTPException(404, "फोटो नहीं मिली")
    return FileResponse(config.MEDIA_DIR / name, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


@app.get("/download/app.apk")
def download_apk():
    if not APK.exists():
        raise HTTPException(404, "ऐप अभी अपलोड नहीं हुआ है")
    return FileResponse(APK, media_type="application/vnd.android.package-archive", filename="delhi-monitor.apk")


# ---------- login and phone ----------

class LoginIn(BaseModel):
    phone: str = Field(max_length=20)
    secret: str = Field(max_length=200)


@app.post("/api/login")
def login(body: LoginIn, request: Request, response: Response, db=Depends(get_db)):
    token, user = auth.login(db, body.phone, body.secret, request.client.host if request.client else "")
    if not token:
        raise HTTPException(401, user)
    response.set_cookie(COOKIE, token, max_age=60 * 86400, httponly=True, secure=config.COOKIE_SECURE, samesite="lax")
    return {"name": user.name, "role": user.role}


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=400)


@app.post("/api/logout")
def logout(request: Request, response: Response, db=Depends(get_db), user=Depends(me), token: str = ""):
    if token and (d := db.get(Device, token)) and d.user_id == user.id:
        db.delete(d)
    auth.logout(db, request.cookies.get(COOKIE))
    db.commit()
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/me")
def whoami(user=Depends(me), db=Depends(get_db)):
    return {"id": user.id, "name": user.name, "role": user.role,
            "phones": db.scalar(select(func.count()).select_from(Device).where(Device.user_id == user.id)),
            "firebase": config.FIREBASE_CLIENT if all(config.FIREBASE_CLIENT.values()) else None,
            "app_version": get_setting(db, "app_version"), "app_version_name": get_setting(db, "app_version_name"),
            "panel": config.PANEL_PATH}


@app.post("/api/device")
def device(body: TokenIn, user=Depends(me), db=Depends(get_db)):
    d = db.get(Device, body.token) or Device(token=body.token)
    d.user_id, d.updated = user.id, utcnow()
    db.add(d)
    db.commit()
    return {"ok": True}


@app.post("/api/test-alert")
def test_alert(user=Depends(me), db=Depends(get_db)):
    good = push.send(db, user.id, {"type": "test", "title": "टेस्ट अलर्ट", "body": "अलर्ट ठीक काम कर रहा है"})
    db.commit()
    if not good:
        raise HTTPException(409, "अलर्ट नहीं गया। " + ("इस नंबर पर कोई फोन जुड़ा नहीं है, ऐप में लॉगिन करें।"
                                                     if push.ready() else "सर्वर पर Firebase सेट नहीं है।"))
    return {"ok": True}


# ---------- reports ----------

def took(db, rep):
    """Seconds from the sender's own alert (or from the start, if they sent it unasked) to sending."""
    at = db.scalar(select(func.min(Action.at)).where(
        Action.report_id == rep.id, Action.user_id == rep.sent_by, Action.what == "alerted"))
    return max(0, int((rep.sent_at - (at or rep.created)).total_seconds()))


def report_json(db, rep, names, user, full=False):
    now = utcnow()
    locked = rep.status == "pending" and rep.lock_user and rep.lock_until and rep.lock_until > now
    out = {"id": rep.id, "kind": rep.kind, "created": z(rep.created), "status": rep.status,
           "count": len(rep.stories), "first": rep.stories[0]["headline"] if rep.stories else "",
           "images": len(rep.images), "sent_by": names.get(rep.sent_by), "sent_me": rep.sent_by == user.id, "sent_at": z(rep.sent_at),
           "locked_by": names.get(rep.lock_user, "कोई") if locked and rep.lock_user != user.id else None,
           "mine": bool(rep.lock_user == user.id and rep.status != "sent")}
    if rep.status == "pending":
        acts = db.execute(select(Action.user_id, Action.what, Action.at).where(Action.report_id == rep.id)
                          .order_by(Action.id)).all()
        skipped = {u for u, what, _ in acts if what == "skip"}
        alerted = [(u, at) for u, what, at in acts if what == "alerted"]
        after = alerts.next_turn(db, rep)
        holder = next((u for u, _ in reversed(alerted) if u not in skipped), None)
        out.update(
            my_turn=user.id not in skipped and (user.id in rep.roster[:rep.step]
                                                or (user.role == "admin" and rep.owner_alerted)),
            holder=names.get(holder), holder_me=holder == user.id,
            my_start=z(next((at for u, at in alerted if u == user.id), None)),
            turn_start=z(alerted[-1][1] if alerted else rep.created), turn_end=z(after[1]) if after else None,
            next_name=(names.get(after[0]) or "एडमिन") if after else None)
    else:
        out["took_sec"] = took(db, rep) if rep.status == "sent" else None
    if full:
        found = {i.image: i for i in db.scalars(select(Item).where(Item.image.in_(rep.images)))} if rep.images else {}
        clips = []
        for n in rep.images:
            it = found.get(n)
            src = it.author if it else next((s["source"] for s in rep.stories if n in s.get("images", [])), "")
            clips.append({"url": f"/media/{n}", "title": it.title if it else "", "source": src,
                          "paper": src.split(", पेज")[0] or "अखबार"})
        out.update(clips=clips, text=rep.text, stories=rep.stories, image_urls=[f"/media/{n}" for n in rep.images])
    return out


def names_of(db):
    return dict(db.execute(select(User.id, User.name)).all())


@app.get("/api/reports")
def reports(user=Depends(me), db=Depends(get_db), before: int = 0):
    q = select(Report).order_by(Report.id.desc()).limit(40)
    if before:
        q = q.where(Report.id < before)
    names = names_of(db)
    return [report_json(db, r, names, user) for r in db.scalars(q)]


@app.get("/api/home")
def home(user=Depends(me), db=Depends(get_db)):
    """Everything the app's first screen needs, with reports still to be sent in full so they open at once."""
    now, names, day = utcnow(), names_of(db), ist_day_start()
    rows = db.scalars(select(Report).order_by(Report.id.desc()).limit(30)).all()
    mine = select(func.count()).select_from(Report).where(Report.sent_by == user.id)
    out = {"now": z(now), "reports": [report_json(db, r, names, user, full=r.status == "pending") for r in rows],
           "mine_today": db.scalar(mine.where(Report.sent_at >= day)),
           "mine_yesterday": db.scalar(mine.where(Report.sent_at >= day - timedelta(days=1), Report.sent_at < day)),
           "next_scan": z(next_scan(now, get_setting(db, "scan_start"), get_setting(db, "scan_end"),
                                    get_setting(db, "scan_every_min")))}
    if user.role == "admin":
        today = db.scalars(select(Report).where(Report.created >= day)).all()
        per = {}
        for r in today:
            if r.status == "sent":
                per.setdefault(r.sent_by, []).append(took(db, r))
        skips = dict(db.execute(select(Action.user_id, func.count()).where(Action.at >= day, Action.what == "skip")
                                .group_by(Action.user_id)).all())
        staff = db.scalars(select(User).where(User.active).order_by(User.id)).all()
        out["team"] = [{"name": u.name, "sent": len(per.get(u.id, [])), "skip": skips.get(u.id, 0),
                        "avg_sec": sum(per[u.id]) // len(per[u.id]) if u.id in per else None}
                       for u in staff if u.role == "staff" or u.id in per]
        out["sent_today"] = sum(r.status == "sent" for r in today)
        out["missed_today"] = [z(r.created) for r in today if r.status == "missed"]
    return out


def find_report(db, rid):
    rep = db.get(Report, rid)
    if not rep:
        raise HTTPException(404, "यह रिपोर्ट नहीं मिली")
    return rep


@app.get("/api/reports/{rid}")
def report(rid: int, user=Depends(me), db=Depends(get_db)):
    rep = find_report(db, rid)
    if rep.status == "pending" and not db.scalar(select(Action.id).where(
            Action.report_id == rid, Action.user_id == user.id, Action.what == "opened")):
        alerts.log_action(db, rid, user.id, "opened", utcnow())
        db.commit()
    return report_json(db, rep, names_of(db), user, full=True)


def refused(db, rid, user):
    db.expire_all()
    r = report_json(db, find_report(db, rid), names_of(db), user)
    why = (f"यह रिपोर्ट {r['sent_by']} भेज चुके हैं" if r["status"] == "sent"
           else f"अभी {r['locked_by']} भेज रहे हैं" if r["locked_by"] else "यह रिपोर्ट अब नहीं भेजी जा सकती")
    raise HTTPException(409, why)


@app.post("/api/reports/{rid}/share")
def share(rid: int, user=Depends(me), db=Depends(get_db)):
    find_report(db, rid)
    return {"ok": True} if alerts.claim(db, rid, user.id) else refused(db, rid, user)


@app.post("/api/reports/{rid}/sent")
def sent(rid: int, user=Depends(me), db=Depends(get_db)):
    find_report(db, rid)
    return {"ok": True} if alerts.confirm_sent(db, rid, user.id) else refused(db, rid, user)


@app.post("/api/reports/{rid}/skip")
def skip(rid: int, user=Depends(me), db=Depends(get_db)):
    find_report(db, rid)
    return {"ok": True} if alerts.skip(db, rid, user.id) else refused(db, rid, user)


# ---------- panel ----------

@app.get("/api/admin/overview")
def overview(_=Depends(admin), db=Depends(get_db)):
    now, day = utcnow(), ist_day_start()
    month = to_ist(now).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month = (month - timedelta(hours=5, minutes=30)).replace(tzinfo=None)

    def spend(start):
        return {k: round(v * config.USD_INR, 1) for k, v in db.execute(
            select(Usage.service, func.sum(Usage.usd)).where(Usage.at >= start).group_by(Usage.service))}
    beat = get_setting(db, "heartbeat")
    srcs = db.scalars(select(Source).where(Source.active)).all()
    return {
        "worker": bool(beat and now - datetime.fromisoformat(beat) < timedelta(minutes=2)), "demo": config.DEMO,
        "last_scan": (get_setting(db, "last_scan") or "") + "Z" if get_setting(db, "last_scan") else None,
        "last_note": get_setting(db, "last_scan_note"),
        "repeats_today": db.scalar(select(func.count()).select_from(Item).where(Item.fetched >= day, Item.status == "repeat")),
        "items_today": db.scalar(select(func.count()).select_from(Item).where(Item.fetched >= day, Item.title + Item.text != "")),
        "reports_today": dict(db.execute(select(Report.status, func.count()).where(Report.created >= day)
                                         .group_by(Report.status)).all()),
        "spend_today": spend(day), "spend_month": spend(month),
        "keys": {"Claude (AI)": bool(config.ANTHROPIC_API_KEY), "X": bool(config.X_BEARER_TOKEN),
                 "YouTube": bool(config.YOUTUBE_API_KEY), "Google सर्च": bool(config.SERPER_API_KEY),
                 "Facebook": bool(config.META_ACCESS_TOKEN if config.FACEBOOK_MODE == "graph" else config.APIFY_TOKEN),
                 "Firebase अलर्ट": push.ready() and all(config.FIREBASE_CLIENT.values())},
        "problems": [{"kind": s.kind, "value": s.label or s.value, "error": s.last_error} for s in srcs if s.last_error],
    }


@app.post("/api/admin/scan")
def scan_now(_=Depends(admin), db=Depends(get_db)):
    set_setting(db, "scan_request", utcnow().isoformat())
    db.commit()
    return {"ok": True}


def clean_value(kind, v):
    v = v.strip()
    if kind == "x":
        v = re.sub(r"^https?://(www\.)?(x|twitter)\.com/", "", v, flags=re.I).split("?")[0].strip("/@ ")
        if not re.fullmatch(r"\w{1,15}", v, re.ASCII):
            raise HTTPException(422, f"X हैंडल ठीक नहीं है: {v[:40]}")
    elif kind == "facebook":
        if "/groups/" in v:
            raise HTTPException(422, "Facebook ग्रुप नहीं जुड़ सकते, सिर्फ पब्लिक पेज")
        v = slug(v)
        if not re.fullmatch(r"[\w.\-]{2,100}", v):
            raise HTTPException(422, f"Facebook पेज ठीक नहीं है: {v[:40]}")
    elif kind == "youtube":
        v = v.split("?")[0].rstrip("/").split("/")[-1]
        if not re.fullmatch(r"@?[\w.\-·]{2,60}", v):
            raise HTTPException(422, f"YouTube चैनल ठीक नहीं है: {v[:40]}")
        v = v if v.startswith(("@", "UC")) else "@" + v
    if not 1 <= len(v) <= 200:
        raise HTTPException(422, "नाम खाली है या बहुत लंबा है")
    return v


def source_json(s):
    return {"id": s.id, "kind": s.kind, "value": s.value, "label": s.label, "active": s.active, "config": s.config,
            "last_ok": z(s.last_ok), "last_error": s.last_error,
            "session": s.kind == "epaper" and epaper.session_file(s.id).exists()}


@app.get("/api/admin/sources")
def sources(_=Depends(admin), db=Depends(get_db)):
    return [source_json(s) for s in db.scalars(select(Source).order_by(Source.kind, Source.id))]


class SourcesIn(BaseModel):
    kind: str
    values: list[str] = Field(max_length=300)


@app.post("/api/admin/sources")
def add_sources(body: SourcesIn, _=Depends(admin), db=Depends(get_db)):
    if body.kind not in KINDS:
        raise HTTPException(422, "सोर्स का प्रकार गलत है")
    have = {v.lower() for v in db.scalars(select(Source.value).where(Source.kind == body.kind))}
    added = 0
    for raw in body.values:
        if not raw.strip():
            continue
        v = clean_value(body.kind, raw)
        if v.lower() not in have:
            have.add(v.lower())
            db.add(Source(kind=body.kind, value=v,
                          config={"mode": "upload", "pages": "1-6"} if body.kind == "epaper" else {}))
            added += 1
    db.commit()
    return {"added": added}


class SourceEdit(BaseModel):
    active: bool | None = None
    label: str | None = Field(None, max_length=120)
    config: dict | None = None


EPAPER_KEYS = {"mode", "pages", "start_url", "page_selector", "next_selector", "login_selector", "wait_ms", "max_pages"}


@app.patch("/api/admin/sources/{sid}")
def edit_source(sid: int, body: SourceEdit, _=Depends(admin), db=Depends(get_db)):
    s = db.get(Source, sid) or refuse_404()
    if body.active is not None:
        if body.active and not s.active:
            s.last_ok, s.last_error = None, ""  # start fresh, do not pay for the gap
        s.active = body.active
    if body.label is not None:
        s.label = body.label.strip()
    if body.config is not None and s.kind == "epaper":
        c = {k: v for k, v in body.config.items() if k in EPAPER_KEYS and v not in ("", None)}
        try:
            epaper.page_numbers(str(c.get("pages", "")), 60)
            for k in ("wait_ms", "max_pages"):
                if k in c:
                    c[k] = max(1, min(60000 if k == "wait_ms" else 60, int(c[k])))
        except ValueError as e:
            raise HTTPException(422, str(e) if "पेज" in str(e) else "नंबर ठीक से भरें") from e
        if c.get("start_url") and not c["start_url"].startswith("https://"):
            raise HTTPException(422, "पेपर का पता https:// से शुरू होना चाहिए")
        s.config = c
    db.commit()
    return source_json(s)


def refuse_404():
    raise HTTPException(404, "यह नहीं मिला")


@app.delete("/api/admin/sources/{sid}")
def del_source(sid: int, _=Depends(admin), db=Depends(get_db)):
    s = db.get(Source, sid) or refuse_404()
    db.query(Item).filter(Item.source_id == sid).update({"source_id": None})
    db.query(EpaperIssue).filter(EpaperIssue.source_id == sid).delete()
    epaper.session_file(sid).unlink(missing_ok=True)
    db.delete(s)
    db.commit()
    return {"ok": True}


@app.get("/api/admin/epapers")
def epapers(_=Depends(me), db=Depends(get_db)):
    day = f"{to_ist(utcnow()):%Y-%m-%d}"
    got = {i.source_id: i for i in db.scalars(select(EpaperIssue).where(EpaperIssue.day == day))}
    return [{**source_json(s), "today": ({"status": i.status, "pages": i.pages, "clips": i.clips, "error": i.error}
                                        if (i := got.get(s.id)) else None)}
            for s in db.scalars(select(Source).where(Source.kind == "epaper").order_by(Source.id))]


@app.post("/api/admin/epapers/{sid}/upload")
def upload_epaper(sid: int, files: list[UploadFile] = File(), _=Depends(me), db=Depends(get_db)):
    s = db.get(Source, sid)
    if not s or s.kind != "epaper":
        refuse_404()
    data = [(f.filename or "", f.file.read(200_000_001)) for f in files[:60]]
    if sum(len(b) for _, b in data) > 200_000_000:
        raise HTTPException(413, "फाइल 200 MB से छोटी रखें")
    day = f"{to_ist(utcnow()):%Y-%m-%d}"
    try:
        n = epaper.save_upload(s, day, data)
    except Exception as e:
        raise HTTPException(422, "फाइल नहीं खुली। PDF या पेज की फोटो (JPG, PNG) डालें।") from e
    if not n:
        raise HTTPException(422, "चुने हुए पेज इस फाइल में नहीं हैं")
    pipeline.forget_issue(db, sid, day)
    i = pipeline.issue_for(db, sid, day)
    i.status, i.pages, i.clips, i.error, i.tried = "pages", n, 0, "", None
    db.commit()
    return {"pages": n}


@app.post("/api/admin/epapers/{sid}/session")
def upload_session(sid: int, file: UploadFile = File(), _=Depends(admin), db=Depends(get_db)):
    s = db.get(Source, sid)
    if not s or s.kind != "epaper":
        refuse_404()
    raw = file.file.read(5_000_001)
    try:
        j = json.loads(raw)
        assert len(raw) <= 5_000_000 and isinstance(j["cookies"], list)
    except Exception as e:
        raise HTTPException(422, "यह सेशन फाइल सही नहीं है") from e
    f = epaper.session_file(sid)
    f.write_bytes(raw)
    f.chmod(0o600)
    s.last_error = ""
    db.commit()
    return {"ok": True}


class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(max_length=20)
    role: str = "staff"
    secret: str = Field("", max_length=200)
    active: bool = True


@app.get("/api/admin/team")
def team(_=Depends(admin), db=Depends(get_db)):
    month = utcnow() - timedelta(days=30)
    counts = {}
    for uid, what, n in db.execute(select(Action.user_id, Action.what, func.count(func.distinct(Action.report_id)))
                                   .where(Action.at >= month).group_by(Action.user_id, Action.what)):
        counts.setdefault(uid, {})[what] = n
    mins = {}
    for rep in db.scalars(select(Report).where(Report.sent_by.is_not(None), Report.created >= month)):
        mins.setdefault(rep.sent_by, []).append(took(db, rep) / 60)
    phones = dict(db.execute(select(Device.user_id, func.count()).group_by(Device.user_id)).all())
    return [{"id": u.id, "name": u.name, "phone": u.phone, "role": u.role, "active": u.active,
             "phones": phones.get(u.id, 0), "counts": counts.get(u.id, {}),
             "avg_min": round(sum(mins[u.id]) / len(mins[u.id]), 1) if u.id in mins else None}
            for u in db.scalars(select(User).order_by(User.id))]


def save_user(db, u, body, new):
    phone = auth.normal_phone(body.phone)
    if len(phone) != 10:
        raise HTTPException(422, "10 अंकों का मोबाइल नंबर डालें")
    if body.role not in ("staff", "admin"):
        raise HTTPException(422, "रोल गलत है")
    other = db.scalar(select(User).where(User.phone == phone))
    if other and other.id != u.id:
        raise HTTPException(409, "यह नंबर पहले से जुड़ा है")
    if new or body.secret or body.role != u.role:
        if p := auth.secret_problem(body.role, body.secret):
            raise HTTPException(422, p)
    if body.secret:
        u.secret = auth.hash_secret(body.secret)
    if not new and (body.secret or not body.active):
        db.query(Login).filter(Login.user_id == u.id).delete()
    if not body.active:
        db.query(Device).filter(Device.user_id == u.id).delete()
    u.name, u.phone, u.role, u.active = body.name.strip(), phone, body.role, body.active
    db.add(u)
    db.commit()
    return {"id": u.id}


@app.post("/api/admin/team")
def add_user(body: UserIn, _=Depends(admin), db=Depends(get_db)):
    out = save_user(db, User(), body, True)
    if body.role == "staff":
        set_setting(db, "default_order", get_setting(db, "default_order") + [out["id"]])
        db.commit()
    return out


@app.put("/api/admin/team/{uid}")
def edit_user(uid: int, body: UserIn, who=Depends(admin), db=Depends(get_db)):
    u = db.get(User, uid) or refuse_404()
    if uid == who.id and (not body.active or body.role != "admin"):
        raise HTTPException(422, "अपना एडमिन लॉगिन खुद बंद नहीं कर सकते")
    return save_user(db, u, body, False)


CLOCKS = {"scan_start", "scan_end", "epaper_start", "epaper_deadline", "epaper_stop"}
RANGES = {"scan_every_min": (15, 240), "facebook_every_min": (15, 1440), "owner_delay_min": (1, 120),
          "lock_min": (1, 15), "missed_after_min": (15, 720), "min_score": (0, 10), "max_stories": (1, 20),
          "max_clippings": (1, 100), "repeat_window_hours": (6, 168), "cap_x_posts_day": (0, 100000), "cap_facebook_posts_day": (0, 100000),
          "cap_google_day": (0, 50000), "cap_ai_usd_day": (0, 500), "app_version": (0, 10**6)}
TEXTS = {"focus", "style", "fmt_header", "fmt_header_morning", "fmt_story", "fmt_footer", "app_version_name"}
HHMM = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def check_setting(db, k, v):
    good = False
    ids = set(db.scalars(select(User.id)))
    if k in CLOCKS:
        good = isinstance(v, str) and bool(HHMM.fullmatch(v))
    elif k in RANGES:
        good = type(v) in (int, float) and RANGES[k][0] <= v <= RANGES[k][1] and (type(v) is int or k == "cap_ai_usd_day")
    elif k in TEXTS:
        good = isinstance(v, str) and len(v) <= 4000 and (k != "fmt_story" or "{headline}" in v)
    elif k == "alert_delays_min":
        good = (isinstance(v, list) and 1 <= len(v) <= 10 and all(type(x) is int and 0 <= x <= 120 for x in v)
                and v == sorted(v))
    elif k == "default_order":
        good = isinstance(v, list) and all(x in ids for x in v)
    elif k == "shifts":
        good = isinstance(v, list) and len(v) <= 10 and all(
            isinstance(s, dict) and set(s) == {"name", "start", "end", "order"} and isinstance(s["name"], str)
            and HHMM.fullmatch(str(s["start"])) and HHMM.fullmatch(str(s["end"]))
            and isinstance(s["order"], list) and all(x in ids for x in s["order"]) for s in v)
    if not good:
        raise HTTPException(422, "अलर्ट के मिनट छोटे से बड़े क्रम में डालें" if k == "alert_delays_min"
                            else f"यह सेटिंग ठीक नहीं है: {k}")


@app.get("/api/admin/settings")
def settings(_=Depends(admin), db=Depends(get_db)):
    return {k: get_setting(db, k) for k in DEFAULTS if k not in (
        "scan_request", "heartbeat", "last_scan", "last_scan_note", "brief", "brief_rules", "brief_at")}


class BriefIn(BaseModel):
    text: str = Field(max_length=500_000)


def brief_json(db):
    return {"text": get_setting(db, "brief"), "rules": get_setting(db, "brief_rules"), "at": get_setting(db, "brief_at")}


@app.get("/api/admin/brief")
def get_brief(_=Depends(admin), db=Depends(get_db)):
    return brief_json(db)


@app.post("/api/admin/brief")
def save_brief(body: BriefIn, _=Depends(admin), db=Depends(get_db)):
    """Saved first, understood second: if the AI is down the brief is still used when sorting."""
    text = body.text.strip()
    for k, v in (("brief", text), ("brief_rules", None), ("brief_at", utcnow().isoformat() + "Z")):
        set_setting(db, k, v)
    db.commit()
    if text:
        try:
            set_setting(db, "brief_rules", ai.understand_brief(db, text))
        except ai.AIError as e:
            db.commit()
            raise HTTPException(503, f"ब्रीफ सेव हो गया, पर AI उसे समझा नहीं पाया ({e})। खबरें छांटते समय "
                                     "पूरा ब्रीफ फिर भी पढ़ा जाएगा। बाद में दोबारा सेव करें।") from e
        db.commit()
    return brief_json(db)


@app.put("/api/admin/settings")
def put_settings(body: dict, _=Depends(admin), db=Depends(get_db)):
    for k, v in body.items():
        check_setting(db, k, v)
        set_setting(db, k, v)
    db.commit()
    return {"ok": True}


@app.post("/api/admin/preview")
def preview(body: dict, _=Depends(admin), db=Depends(get_db)):
    s = {k: str(v)[:4000] for k, v in body.items() if k.startswith("fmt_")}
    sample = [{"headline": "नमूना हेडलाइन: MCD की बैठक में सफाई बजट पर हंगामा", "link": "https://example.com/1",
               "summary": "विपक्ष ने खर्च का हिसाब मांगा। मेयर ने अगली बैठक में रिपोर्ट देने को कहा।", "source": "नमूना न्यूज़, @namuna (X)"},
              {"headline": "नमूना हेडलाइन: तीन गलियों में चार दिन से पानी नहीं", "link": "",
               "summary": "लोगों ने जल बोर्ड दफ्तर के बाहर प्रदर्शन किया।", "source": "नमूना अखबार, पेज 3"}]
    return {"text": pipeline.render(db, sample, "update", utcnow(), s)}


@app.post("/api/admin/apk")
def upload_apk(file: UploadFile = File(), version: int = Form(ge=1), name: str = Form(max_length=20),
               _=Depends(admin), db=Depends(get_db)):
    raw = file.file.read(100_000_001)
    if raw[:2] != b"PK" or len(raw) > 100_000_000:
        raise HTTPException(422, "यह APK फाइल नहीं है")
    tmp = APK.with_suffix(".tmp")
    tmp.write_bytes(raw)
    tmp.replace(APK)
    set_setting(db, "app_version", version)
    set_setting(db, "app_version_name", name)
    db.commit()
    return {"ok": True}
