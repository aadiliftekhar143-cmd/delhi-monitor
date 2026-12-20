"""Who is alerted, and when.

Person 1 at once, person 2 after 5 minutes, person 3 after 7, the owner after 10. A skip, or a phone
that cannot be reached, moves to the next person immediately. Pressing Share locks the report for two
minutes, so the group does not get it twice. "Sent" stops everything and clears the others' alerts.
"""
from datetime import timedelta, timezone

from sqlalchemy import or_, select, update

from . import push
from .db import Action, Report, User, get_setting, to_ist, utcnow


def in_window(clock, start, end):
    return start <= clock < end if start <= end else clock >= start or clock < end


def roster_for(db, now):
    clock = f"{to_ist(now):%H:%M}"
    order = next((s["order"] for s in get_setting(db, "shifts") if in_window(clock, s["start"], s["end"])),
                 None) or get_setting(db, "default_order")
    active = set(db.scalars(select(User.id).where(User.active)))
    return [u for u in dict.fromkeys(order) if u in active]


def log_action(db, report_id, user_id, what, now):
    db.add(Action(report_id=report_id, user_id=user_id, what=what, at=now))


def wait_for(step, delays):
    """Minutes after the report was made at which person number `step` (from 0) is alerted."""
    return delays[step] if step < len(delays) else delays[-1] + 2 * (step - len(delays) + 1)


def next_turn(db, rep):
    """(who gets it next or None for the owner, when), or None when there is nobody left to move to."""
    if rep.status != "pending":
        return None
    if rep.step < len(rep.roster):
        return rep.roster[rep.step], rep.created + timedelta(
            minutes=wait_for(rep.step, get_setting(db, "alert_delays_min")))
    if not rep.owner_alerted:
        return None, rep.created + timedelta(minutes=get_setting(db, "owner_delay_min"))
    return None


def payload(rep, until=None):
    first = rep.stories[0]["headline"] if rep.stories else ""
    title = "सुबह के अखबार तैयार हैं" if rep.kind == "morning" else "नई रिपोर्ट तैयार है"
    return {"type": "report", "report_id": rep.id, "title": first or title,
            "body": f"{title}: {len(rep.stories)} खबरें" + (f", {len(rep.images)} कटिंग" if rep.images else ""),
            "until": int(until.replace(tzinfo=timezone.utc).timestamp() * 1000) if until else 0}


def tick(db, now=None, send=push.send):
    now = now or utcnow()
    delays, lock_free = get_setting(db, "alert_delays_min"), or_(Report.lock_until.is_(None), Report.lock_until <= now)
    owner_after = timedelta(minutes=get_setting(db, "owner_delay_min"))
    missed = timedelta(minutes=get_setting(db, "missed_after_min"))
    for rep in db.scalars(select(Report).where(Report.status == "pending", lock_free).order_by(Report.id)
                          .with_for_update(skip_locked=True)).all():
        if now - rep.created > missed:
            rep.status = "missed"
            continue
        skipped = set(db.scalars(select(Action.user_id).where(Action.report_id == rep.id, Action.what == "skip")))
        while rep.step < len(rep.roster):
            if not rep.force_next and now < rep.created + timedelta(minutes=wait_for(rep.step, delays)):
                break
            uid = rep.roster[rep.step]
            if uid in skipped:  # already said no from the list, before their turn
                rep.step += 1
                rep.force_next = True
                continue
            rep.step += 1
            after = next_turn(db, rep)
            reached = send(db, uid, payload(rep, after[1] if after and after[1] > now else None))
            log_action(db, rep.id, uid, "alerted" if reached else "unreachable", now)
            rep.force_next = not reached
        if not rep.owner_alerted and (now >= rep.created + owner_after
                                      or (rep.step >= len(rep.roster) and (rep.force_next or not rep.roster))):
            for uid in db.scalars(select(User.id).where(User.role == "admin", User.active)):
                if uid not in rep.roster[:rep.step]:
                    reached = send(db, uid, payload(rep))
                    log_action(db, rep.id, uid, "alerted" if reached else "unreachable", now)
            rep.owner_alerted = True
    db.commit()


def claim(db, rep_id, user_id, now=None):
    """Lock for sharing. One atomic update, so two people cannot both win."""
    now = now or utcnow()
    n = db.execute(update(Report).where(
        Report.id == rep_id, Report.status.in_(["pending", "missed"]),
        or_(Report.lock_user.is_(None), Report.lock_user == user_id, Report.lock_until <= now),
    ).values(lock_user=user_id, lock_until=now + timedelta(minutes=get_setting(db, "lock_min")))).rowcount
    if n:
        log_action(db, rep_id, user_id, "share", now)
    db.commit()
    return bool(n)


def confirm_sent(db, rep_id, user_id, now=None, send=push.send):
    now = now or utcnow()
    n = db.execute(update(Report).where(
        Report.id == rep_id, Report.status.in_(["pending", "missed"]),
        or_(Report.lock_user.is_(None), Report.lock_user == user_id, Report.lock_until <= now),
    ).values(status="sent", sent_by=user_id, sent_at=now, lock_until=None)).rowcount
    if n:
        log_action(db, rep_id, user_id, "sent", now)
    db.commit()
    if n:
        told = set(db.scalars(select(Action.user_id).where(Action.report_id == rep_id, Action.what == "alerted")))
        for uid in told - {user_id}:
            send(db, uid, {"type": "clear", "report_id": rep_id})
        db.commit()
    return bool(n)


def skip(db, rep_id, user_id, now=None):
    now = now or utcnow()
    rep = db.scalar(select(Report).where(Report.id == rep_id).with_for_update())
    if not rep or rep.status != "pending":
        db.rollback()
        return False
    log_action(db, rep.id, user_id, "skip", now)
    if rep.lock_user == user_id:
        rep.lock_user = rep.lock_until = None
    db.flush()
    skipped = set(db.scalars(select(Action.user_id).where(
        Action.report_id == rep.id, Action.what.in_(["skip", "unreachable"]))))
    if all(u in skipped for u in rep.roster[:rep.step]):
        rep.force_next = True
    db.commit()
    return True
