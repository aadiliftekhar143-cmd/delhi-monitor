"""scan -> save new items -> sort -> write -> report. Also the morning e-paper run."""
import logging
import re
import secrets
import shutil
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from PIL import Image
from sqlalchemy import delete, select

from . import ai, alerts, config, dedupe
from .db import (EpaperIssue, Item, Report, Session, Source, Story, get_setting, to_ist, utcnow)
from .sources import ADAPTERS, demo, epaper

log = logging.getLogger("pipeline")
SOURCE_NAMES = {"x": "X", "facebook": "Facebook", "youtube": "YouTube", "google": "", "epaper": ""}


def collect(db, now):
    """Run every adapter. One broken source never stops the others."""
    rows = db.scalars(select(Source).where(Source.active, Source.kind != "epaper").order_by(Source.id)).all()
    by_kind = defaultdict(list)
    for s in rows:
        by_kind[s.kind].append(s)
    added = 0
    for kind, sources in by_kind.items():
        if kind == "facebook" and not config.DEMO:
            gap = get_setting(db, "facebook_every_min")
            sources = [s for s in sources if not s.last_ok or now - s.last_ok >= timedelta(minutes=gap - 2)]
            if not sources:
                continue
        try:
            raws = demo.fetch(db, sources, now, kind) if config.DEMO else ADAPTERS[kind](db, sources, now)
        except Exception:
            log.exception("source %s failed", kind)
            for s in sources:
                s.last_error = "अंदरूनी गड़बड़ी, सर्वर का लॉग देखें"
            db.commit()
            continue
        added += save(db, raws)
        db.commit()
    return added


def save(db, raws):
    n, seen = 0, set()
    for r in raws:
        key = (r.kind, r.ext_id)
        if key in seen or db.scalar(select(Item.id).where(Item.kind == r.kind, Item.ext_id == r.ext_id)):
            continue
        seen.add(key)
        url = r.url if r.url.startswith(("http://", "https://")) else ""
        db.add(Item(kind=r.kind, ext_id=r.ext_id, source_id=r.source_id, author=r.author[:200], title=r.title[:500],
                    text=r.text[:4000], url=url, image=r.image, published=r.published))
        n += 1
    db.flush()
    return n


def sort_new(db, now):
    db.query(Item).filter(Item.status == "new", Item.fetched < now - timedelta(hours=12)).update({"status": "rejected"})
    items = db.scalars(select(Item).where(Item.status == "new").order_by(Item.id)).all()
    fresh, stories = dedupe.screen(db, items, now)  # free word check first: copies cost no AI
    db.commit()
    if config.DEMO:
        for i in fresh:
            i.status, i.score = "selected", 7
        return
    by_id, floor = {s.id: s for s in stories}, get_setting(db, "min_score")
    known = [{"id": s.id, "headline": s.headline} for s in stories]
    for start in range(0, len(fresh), 40):
        part = fresh[start:start + 40]
        got = ai.sort_items(db, [{"id": i.id, "source": i.author, "title": i.title, "text": i.text[:700]}
                                 for i in part], known)
        for i in part:
            if i.id not in got:
                continue
            keep, i.score, same, new_fact = got[i.id]
            story = by_id.get(same)
            if keep and story and not new_fact:
                i.status, i.story_id = "repeat", story.id
                story.repeats += 1
                story.last_seen = now
                dedupe.remember(story, f"{i.title} {i.text}")  # this wording is caught for free next time
            elif keep and i.score >= floor:
                i.status, i.story_id = "selected", story.id if story else None
            else:
                i.status = "rejected"
        db.commit()


def source_line(items):
    names = []
    for i in items:
        n = " ".join(x for x in (i.author, f"({SOURCE_NAMES[i.kind]})" if SOURCE_NAMES.get(i.kind) else "") if x)
        if n and n not in names:
            names.append(n)
    return ", ".join(names[:3]) + (f" और {len(names) - 3}" if len(names) > 3 else "")


def plain(s):
    return " ".join(str(s).replace("*", "").replace("_", " ").split())


def render(db, stories, kind, now, settings=None):
    """The message text. Links always come from saved items, never from the AI."""
    get = (lambda k: (settings or {}).get(k, get_setting(db, k)))
    t = to_ist(now)
    common = {"{date}": f"{t:%d-%m-%Y}", "{time}": f"{t:%I:%M %p}".lstrip("0"), "{count}": str(len(stories))}

    def fill(tpl, vals):
        for k, v in vals.items():
            tpl = tpl.replace(k, v)
        return tpl
    parts = [fill(get("fmt_header_morning" if kind == "morning" else "fmt_header"), common)]
    for n, s in enumerate(stories, 1):
        block = fill(get("fmt_story"), {"{n}": str(n), "{headline}": s["headline"], "{summary}": s["summary"],
                                       "{source}": s["source"], "{link}": s["link"]})
        parts.append("\n".join(line for line in block.split("\n") if line.strip()))
    parts.append(fill(get("fmt_footer"), common))
    return "\n\n".join(p.strip() for p in parts if p.strip())


def page_of(item):
    m = re.search(r"पेज (\d+)", item.author or "")
    return int(m[1]) if m else 0


def make_report(db, now, kind="update"):
    """Turns every selected, not yet reported item into one report. Returns it, or None if there is nothing."""
    items = db.scalars(select(Item).where(Item.status == "selected").order_by(Item.score.desc(), Item.id)
                       .limit(60)).all()
    if not items:
        return None
    by_id, top = {i.id: i for i in items}, get_setting(db, "max_stories") * (2 if kind == "morning" else 1)
    if config.DEMO:
        written = [{"headline": (i.title or i.text)[:70], "summary": i.text, "item_ids": [i.id]} for i in items]
    else:
        olds = {s.id: s.headline for s in db.scalars(select(Story).where(Story.id.in_({i.story_id for i in items if i.story_id})))}
        written = ai.write_stories(db, [{"id": i.id, "source": i.author, "type": i.kind, "title": i.title,
                                         "text": i.text[:1500], "score": i.score,
                                         **({"update_of": olds[i.story_id]} if i.story_id in olds else {})}
                                        for i in items], top)
    stories, used = [], set()
    for w in written[:top]:
        mine = [by_id[x] for x in dict.fromkeys(w["item_ids"]) if x in by_id and x not in used]
        if not mine:
            continue
        used.update(i.id for i in mine)
        head = plain(w["headline"])
        if any(i.story_id for i in mine) and not head.startswith("अपडेट"):
            head = "अपडेट: " + head
        stories.append({"headline": head, "summary": plain(w["summary"]),
                        "source": source_line(mine), "link": next((i.url for i in mine if i.url), ""),
                        "links": [{"name": i.author, "url": i.url} for i in mine if i.url],
                        "images": [i.image for i in mine if i.image], "item_ids": [i.id for i in mine]})
    # Every clipping of the morning papers goes out, even one the summary left out, paper by paper and
    # page by page, so that each paper's clippings can be shared to WhatsApp together.
    clipped = [i for i in items if i.image and (i.id in used or (kind == "morning" and i.kind == "epaper"))]
    clipped.sort(key=lambda i: (i.source_id or 0, page_of(i), i.id))
    clipped = clipped[:get_setting(db, "max_clippings")]
    used |= {i.id for i in clipped}
    for i in items:
        i.status = "reported" if i.id in used else "unused"
    if not stories and not clipped:
        return None
    images = [i.image for i in clipped]
    rep = Report(kind=kind, created=utcnow(), text=render(db, stories, kind, now), stories=stories, images=images,
                 roster=alerts.roster_for(db, now))
    db.add(rep)
    db.flush()
    for i in items:
        if i.id in used:
            i.report_id = rep.id
    for s in stories:  # remember what went out, so the posts that follow are held back
        mine = [i for i in items if i.id in s["item_ids"]]
        old = db.get(Story, next((i.story_id for i in mine if i.story_id), 0) or 0)
        st = old or Story(headline=s["headline"], sigs=[], report_id=rep.id, created=now)
        if old:
            old.updates += 1
        st.last_seen = now
        dedupe.remember(st, f"{s['headline']} {s['summary']}", *(f"{i.title} {i.text}" for i in mine))
        db.add(st)
    db.commit()
    return rep


def scan(now=None):
    """One full round. Returns a Hindi note for the panel."""
    now = now or utcnow()
    with Session() as db:
        added = collect(db, now)
        db.commit()
        try:
            sort_new(db, now)
            rep = make_report(db, now)
            db.commit()
        except ai.AIError as e:
            db.commit()  # items stay saved and are tried again next round
            return f"{added} नई चीज़ें मिलीं, पर रिपोर्ट नहीं बनी। {e}"
        return f"{added} नई चीज़ें मिलीं, " + (f"{len(rep.stories)} खबरों की रिपोर्ट बनी" if rep else "भेजने लायक कुछ नया नहीं")


# ---------- e-papers ----------

def issue_for(db, source_id, day):
    row = db.scalar(select(EpaperIssue).where(EpaperIssue.source_id == source_id, EpaperIssue.day == day))
    if not row:
        row = EpaperIssue(source_id=source_id, day=day)
        db.add(row)
        db.flush()
    return row


def crop(img, box, name):
    if box:
        w, h = img.size
        img = img.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    img = img.copy()
    img.thumbnail((2000, 2600))
    img.save(config.MEDIA_DIR / name, quality=88)


def process_issue(source_id, day):
    """Read every saved page of one paper and turn the relevant stories into clippings."""
    with Session() as db:
        src, issue = db.get(Source, source_id), issue_for(db, source_id, day)
        issue.tried = utcnow()
        db.commit()
        paper, files = src.label or src.value, sorted(epaper.issue_dir(source_id, day).glob("p*.jpg"))
        floor = get_setting(db, "min_score")

    def one(f):
        number = int(f.stem[1:])
        with Session() as d:
            # A page that was read in an earlier try is not paid for again.
            if d.scalar(select(Item.id).where(Item.kind == "epaper", Item.ext_id.like(f"{source_id}-{day}-{number}-%"))):
                return 0
            with Image.open(f) as im:
                im.load()
                arts = ([{"headline": f"नमूना खबर, पेज {number}", "summary": "डेमो मोड की नमूना कटिंग।", "score": 7,
                          "box": None}] if config.DEMO else ai.read_page(d, im, paper, number))
                rows = [Item(kind="epaper", ext_id=f"{source_id}-{day}-{number}-x", source_id=source_id, status="rejected")]
                for k, a in enumerate(arts):
                    if a["score"] >= floor:
                        name = f"{day}-{secrets.token_hex(8)}.jpg"
                        crop(im, a["box"], name)
                        rows.append(Item(kind="epaper", ext_id=f"{source_id}-{day}-{number}-{k}", source_id=source_id,
                                         author=f"{paper}, पेज {number}", title=a["headline"][:500],
                                         text=a["summary"][:4000], image=name, score=a["score"], status="selected"))
            d.add_all(rows)
            d.commit()
            return len(rows) - 1

    err, clips = "", 0
    with ThreadPoolExecutor(3) as pool:
        for fut in [pool.submit(one, f) for f in files]:
            try:
                clips += fut.result()
            except Exception as e:
                log.warning("page failed: %s", e)
                err = str(e) if isinstance(e, ai.AIError) else "एक पेज पढ़ा नहीं गया"
    with Session() as db:
        issue = issue_for(db, source_id, day)
        issue.pages, issue.clips = len(files), issue.clips + clips
        issue.status, issue.error = ("failed" if err else "done"), err
        if not err:
            db.get(Source, source_id).last_ok = utcnow()
            db.get(Source, source_id).last_error = ""
        db.commit()


def forget_issue(db, source_id, day):
    """Before a new upload for the same day: drop what was read from the old one and not yet reported."""
    db.execute(delete(Item).where(Item.kind == "epaper", Item.ext_id.like(f"{source_id}-{day}-%"),
                                  Item.status != "reported"))


def uploads_waiting(now):
    with Session() as db:
        return bool(db.scalar(select(EpaperIssue.id).where(
            EpaperIssue.status == "pages", EpaperIssue.day == f"{to_ist(now):%Y-%m-%d}")))


def epaper_round(now=None):
    """Called every few minutes in the morning window. Returns True when the morning report was made."""
    now = now or utcnow()
    ist = to_ist(now)
    day, clock = f"{ist:%Y-%m-%d}", f"{ist:%H:%M}"
    with Session() as db:
        papers = db.scalars(select(Source).where(Source.active, Source.kind == "epaper").order_by(Source.id)).all()
        deadline = get_setting(db, "epaper_deadline")
    for s in papers:
        with Session() as db:
            issue = issue_for(db, s.id, day)
            db.commit()
            status, tried = issue.status, issue.tried
        if status in ("waiting", "failed") and tried and now - tried < timedelta(minutes=15):
            continue
        if status == "waiting" and s.config.get("mode", "upload") == "auto":
            with Session() as db:
                row, src = issue_for(db, s.id, day), db.get(Source, s.id)
                row.tried = utcnow()
                try:
                    row.pages, row.status, row.error = epaper.capture(s, now), "pages", ""
                    src.last_error = ""
                except Exception as e:
                    log.warning("epaper %s: %s", s.value, e)
                    row.error = str(e) if isinstance(e, (RuntimeError, ValueError)) else "पेपर खोलने में गड़बड़ी, लॉग देखें"
                    src.last_error = row.error
                status = row.status
                db.commit()
        if status in ("pages", "failed"):
            process_issue(s.id, day)
    with Session() as db:
        if db.scalar(select(Report.id).where(Report.kind == "morning", Report.created >= now - timedelta(hours=14))):
            return False
        issues = [issue_for(db, s.id, day) for s in papers]
        db.commit()
        if papers and (all(i.status == "done" for i in issues)
                       or (clock >= deadline and any(i.status == "done" or i.clips for i in issues))):
            return make_report(db, now, "morning") is not None
    return False


def cleanup(now=None):
    now = now or utcnow()
    with Session() as db:
        db.execute(delete(Item).where(Item.fetched < now - timedelta(days=90)))
        db.execute(delete(Story).where(Story.last_seen < now - timedelta(days=30)))
        db.commit()
    old = (now - timedelta(days=45)).timestamp()
    for f in config.MEDIA_DIR.glob("*.jpg"):
        if f.stat().st_mtime < old:
            f.unlink()
    for d in config.EPAPER_DIR.glob("*/*"):  # full pages are only kept for 3 days
        if d.is_dir() and d.stat().st_mtime < (now - timedelta(days=3)).timestamp():
            shutil.rmtree(d, ignore_errors=True)
