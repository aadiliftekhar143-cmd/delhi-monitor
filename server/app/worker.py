"""Background process: scans on schedule, reads e-papers in the morning, runs the alert clock."""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from . import alerts, pipeline
from .db import Session, get_setting, init_db, set_setting, to_ist, utcnow

log = logging.getLogger("worker")


def scan_due(now, last, start, end, every, wanted):
    """Scans run on round clock times (8:00, 8:30 ...). A button press in the panel runs one at once."""
    if wanted:
        return True
    ist = to_ist(now)
    if not alerts.in_window(f"{ist:%H:%M}", start, end) and f"{ist:%H:%M}" != end:
        return False
    slot = ist.replace(minute=0, hour=0, second=0, microsecond=0)
    slot += timedelta(minutes=((ist.hour * 60 + ist.minute) // every) * every)
    return last is None or to_ist(last) < slot


def next_scan(now, start, end, every):
    """The next time on the clock at which a scheduled scan runs (naive UTC)."""
    t = to_ist(now).replace(second=0, microsecond=0)
    for _ in range(2 * 24 * 60):
        t += timedelta(minutes=1)
        clock = f"{t:%H:%M}"
        if (t.hour * 60 + t.minute) % every == 0 and (alerts.in_window(clock, start, end) or clock == end):
            break
    return t.astimezone(timezone.utc).replace(tzinfo=None)


def scan_loop():
    cleaned = None
    while True:
        try:
            now = utcnow()
            clock, day = f"{to_ist(now):%H:%M}", f"{to_ist(now):%Y-%m-%d}"
            with Session() as db:
                s = {k: get_setting(db, k) for k in ("scan_start", "scan_end", "scan_every_min", "scan_request",
                                                     "last_scan", "epaper_start", "epaper_stop")}
            last = datetime.fromisoformat(s["last_scan"]) if s["last_scan"] else None
            if alerts.in_window(clock, s["epaper_start"], s["epaper_stop"]) or pipeline.uploads_waiting(now):
                pipeline.epaper_round(now)
            if scan_due(now, last, s["scan_start"], s["scan_end"], s["scan_every_min"], s["scan_request"]):
                with Session() as db:
                    set_setting(db, "scan_request", None)
                    set_setting(db, "last_scan", now.isoformat())
                    db.commit()
                note = pipeline.scan(now)
                log.info(note)
                with Session() as db:
                    set_setting(db, "last_scan_note", note)
                    db.commit()
            if cleaned != day and clock >= "03:00":
                pipeline.cleanup(now)
                cleaned = day
        except Exception:
            log.exception("scan loop")
        time.sleep(10)


def alert_loop():
    beat = 0
    while True:
        try:
            with Session() as db:
                alerts.tick(db)
                if time.time() - beat > 30:
                    set_setting(db, "heartbeat", utcnow().isoformat())
                    db.commit()
                    beat = time.time()
        except Exception:
            log.exception("alert loop")
        time.sleep(5)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    init_db()
    threading.Thread(target=alert_loop, daemon=True).start()
    scan_loop()


if __name__ == "__main__":
    main()
