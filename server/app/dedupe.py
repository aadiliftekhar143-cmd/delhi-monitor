"""Repeat filter. Once a piece of news has gone out, the many posts about it afterwards stay out.

Step 1 (free, no AI): word overlap. Retweets, copied posts and the same headline from many sites are
caught here, both against news already sent (stories) and against each other within one scan.
Step 2 (cheap AI): what is left goes to the sorting model with the list of stories already sent. It
says whether an item is the same story, and if so whether it carries a real new fact. Only a new fact
goes out again, written as an update.
"""
import re
import unicodedata
from datetime import timedelta

from sqlalchemy import select

from .db import Story, get_setting

STOP = set("""का की के को में से पर ने है हैं था थी थे और या भी ही तो यह ये वह वो इस उस एक कर करने किया किए करते
गया गई गए लिए साथ बाद अब नहीं हो रहा रही रहे जो कि जब तक कुछ सभी बहुत आज कल दिल्ली खबर न्यूज़ ब्रेकिंग वीडियो
लाइव देखें पढ़ें the a an of to in on for and is are was were be with by at from this that it as rt via delhi
news breaking live video watch read update""".split())
SAME_STORY, SAME_SCAN, MIN_WORDS, KEEP_SIGS = 0.6, 0.7, 5, 12


def words(text):
    t = unicodedata.normalize("NFC", (text or "").lower())
    t = re.sub(r"https?://\S+|@\w+", " ", t)
    return {w for w in re.findall(r"[a-z0-9\u0900-\u097f]+", t) if len(w) > 1 and w not in STOP}


def overlap(a, b):
    """Share of the smaller set found in the other. 0 when either is too short to judge."""
    if min(len(a), len(b)) < MIN_WORDS:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def active(db, now):
    hours = get_setting(db, "repeat_window_hours")
    return db.scalars(select(Story).where(Story.last_seen >= now - timedelta(hours=hours))
                      .order_by(Story.last_seen.desc()).limit(150)).all()


def match(story, w):
    return max((overlap(w, set(s)) for s in story.sigs), default=0.0)


def remember(story, *texts):
    for t in texts:
        w = sorted(words(t))
        if len(w) >= MIN_WORDS and w not in story.sigs:
            story.sigs = (story.sigs + [w[:60]])[-KEEP_SIGS:]


def screen(db, items, now):
    """Step 1. Marks repeats in place and returns the items that still need the AI."""
    stories, seen, fresh = active(db, now), [], []
    for i in items:
        w = words(f"{i.title} {i.text}")
        hit = next((s for s in stories if match(s, w) >= SAME_STORY), None)
        if hit:
            i.status, i.story_id = "repeat", hit.id
            hit.repeats += 1
            hit.last_seen = now
            continue
        if any(overlap(w, x) >= SAME_SCAN for x in seen):
            i.status = "repeat"
            continue
        seen.append(w)
        fresh.append(i)
    return fresh, stories
