import copy
from datetime import datetime, timedelta, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint, create_engine, event, func, select)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from . import config

IST = timezone(timedelta(hours=5, minutes=30))


def utcnow() -> datetime:
    """All times are stored as naive UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_ist(d: datetime) -> datetime:
    return d.replace(tzinfo=timezone.utc).astimezone(IST)


engine = create_engine(config.DATABASE_URL, pool_pre_ping=True,
                       connect_args={"timeout": 30} if config.DATABASE_URL.startswith("sqlite") else {})
if config.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _wal(conn, _):
        conn.execute("PRAGMA journal_mode=WAL")
Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str] = mapped_column(String(15), unique=True)
    secret: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(10), default="staff")  # staff | admin
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Login(Base):
    __tablename__ = "logins"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    expires: Mapped[datetime] = mapped_column(DateTime)


class Device(Base):
    __tablename__ = "devices"
    token: Mapped[str] = mapped_column(String(400), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    updated: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("kind", "value"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12))  # x facebook youtube google epaper
    value: Mapped[str] = mapped_column(String(300))  # handle, page URL, channel, keyword, paper name
    label: Mapped[str] = mapped_column(String(120), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    last_ok: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str] = mapped_column(Text, default="")


class Item(Base):
    __tablename__ = "items"
    __table_args__ = (UniqueConstraint("kind", "ext_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(12))
    ext_id: Mapped[str] = mapped_column(String(120))
    author: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(Text, default="")
    image: Mapped[str] = mapped_column(String(200), default="")
    published: Mapped[datetime | None] = mapped_column(DateTime)
    fetched: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    # new -> selected | rejected | repeat ; selected -> reported | unused
    status: Mapped[str] = mapped_column(String(10), default="new", index=True)
    score: Mapped[int] = mapped_column(Integer, default=0)
    report_id: Mapped[int | None] = mapped_column(Integer)
    story_id: Mapped[int | None] = mapped_column(Integer, index=True)


class Story(Base):
    """One piece of news that has gone out, kept for the repeat filter."""
    __tablename__ = "stories"
    id: Mapped[int] = mapped_column(primary_key=True)
    headline: Mapped[str] = mapped_column(Text)
    sigs: Mapped[list] = mapped_column(JSON, default=list)  # word lists of what was sent and seen
    report_id: Mapped[int | None] = mapped_column(Integer)
    created: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    repeats: Mapped[int] = mapped_column(Integer, default=0)
    updates: Mapped[int] = mapped_column(Integer, default=0)


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10), default="update")  # update | morning
    created: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    text: Mapped[str] = mapped_column(Text)
    stories: Mapped[list] = mapped_column(JSON, default=list)
    images: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending sent missed
    roster: Mapped[list] = mapped_column(JSON, default=list)  # user ids, in alert order
    step: Mapped[int] = mapped_column(Integer, default=0)  # how many of the roster were alerted
    force_next: Mapped[bool] = mapped_column(Boolean, default=False)
    owner_alerted: Mapped[bool] = mapped_column(Boolean, default=False)
    lock_user: Mapped[int | None] = mapped_column(Integer)
    lock_until: Mapped[datetime | None] = mapped_column(DateTime)
    sent_by: Mapped[int | None] = mapped_column(Integer)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)


class Action(Base):
    __tablename__ = "actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(Integer)
    what: Mapped[str] = mapped_column(String(12))  # alerted unreachable opened share skip sent
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EpaperIssue(Base):
    __tablename__ = "epaper_issues"
    __table_args__ = (UniqueConstraint("source_id", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    day: Mapped[str] = mapped_column(String(10))  # IST date
    status: Mapped[str] = mapped_column(String(10), default="waiting")  # waiting pages done failed
    pages: Mapped[int] = mapped_column(Integer, default=0)
    clips: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    tried: Mapped[datetime | None] = mapped_column(DateTime)


class Usage(Base):
    __tablename__ = "usage"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    service: Mapped[str] = mapped_column(String(20))  # x google facebook youtube ai
    units: Mapped[int] = mapped_column(Integer, default=0)
    usd: Mapped[float] = mapped_column(Float, default=0)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[object] = mapped_column(JSON)


DEFAULTS = {
    "scan_start": "08:00", "scan_end": "23:00", "scan_every_min": 30,
    "facebook_every_min": 30,
    "epaper_start": "05:30", "epaper_deadline": "07:00", "epaper_stop": "10:00",
    "alert_delays_min": [0, 5, 7], "owner_delay_min": 10, "lock_min": 2, "missed_after_min": 180,
    "min_score": 6, "repeat_window_hours": 48, "max_stories": 8, "max_clippings": 40,
    "cap_x_posts_day": 600, "cap_facebook_posts_day": 400, "cap_google_day": 800, "cap_ai_usd_day": 6,
    "default_order": [],
    "shifts": [],  # [{"name","start","end","order":[user ids]}]
    "focus": ("दिल्ली की राजनीति और शासन: दिल्ली सरकार, MCD, LG, विधानसभा, कांग्रेस, भाजपा, आप, "
              "प्रदूषण, पानी, यमुना, कूड़ा, सीवर, सड़क, महंगाई, कानून व्यवस्था, अतिक्रमण और बुलडोज़र, "
              "स्कूल, अस्पताल, DTC और मेट्रो, दिल्ली के चुनाव और दल-बदल। "
              "पूरे देश की खबर तभी लें जब उसका दिल्ली से सीधा संबंध हो।"),
    "style": "हर खबर की एक छोटी हेडलाइन और 1-2 लाइन की समरी। आसान हिंदी। सिर्फ तथ्य, अपनी राय नहीं।",
    "fmt_header": "*दिल्ली न्यूज़ अपडेट*\n{date}, {time}\n",
    "fmt_header_morning": "*सुबह के अखबार: दिल्ली*\n{date}\n",
    "fmt_story": "*{n}. {headline}*\n{summary}\nस्रोत: {source}\n{link}\n",
    "fmt_footer": "",
    "brief": "", "brief_rules": None, "brief_at": None,
    "app_version": 0, "app_version_name": "",
    "scan_request": None, "heartbeat": None, "last_scan": None, "last_scan_note": "",
}


def get_setting(db, key):
    row = db.get(Setting, key)
    return copy.deepcopy(DEFAULTS[key]) if row is None else row.value


def set_setting(db, key, value):
    if key not in DEFAULTS:
        raise KeyError(key)
    row = db.get(Setting, key)
    if row:
        row.value = value
    else:
        db.add(Setting(key=key, value=value))


def add_usage(db, service, units, usd):
    if units or usd:
        db.add(Usage(service=service, units=int(units), usd=float(usd)))
        db.flush()


def ist_day_start(now=None) -> datetime:
    d = to_ist(now or utcnow()).replace(hour=0, minute=0, second=0, microsecond=0)
    return d.astimezone(timezone.utc).replace(tzinfo=None)


def used_today(db, service, col="units"):
    c = getattr(Usage, col)
    return db.scalar(select(func.coalesce(func.sum(c), 0)).where(
        Usage.service == service, Usage.at >= ist_day_start())) or 0


def init_db():
    Base.metadata.create_all(engine)
