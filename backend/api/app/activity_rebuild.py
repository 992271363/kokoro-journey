"""从会话/焦点事件重算服务端每日统计与总账。"""
from __future__ import annotations

import datetime
from typing import Iterable, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import models

Day = datetime.date
Interval = tuple[datetime.datetime, datetime.datetime]


def union_seconds(intervals: Iterable[Interval]) -> int:
    ordered = sorted(
        (s, e) for s, e in intervals
        if s is not None and e is not None and e > s
    )
    if not ordered:
        return 0
    total = 0
    cur_start, cur_end = ordered[0]
    for start, end in ordered[1:]:
        if start <= cur_end:
            cur_end = max(cur_end, end)
        else:
            total += int((cur_end - cur_start).total_seconds())
            cur_start, cur_end = start, end
    total += int((cur_end - cur_start).total_seconds())
    return total


def _add_interval(buckets: dict, app_id: int,
                  start: datetime.datetime, end: datetime.datetime) -> None:
    if start is None or end is None or end <= start:
        return
    day = start.date()
    last_day = end.date()
    while day <= last_day:
        day_start = datetime.datetime.combine(day, datetime.time.min)
        day_end = day_start + datetime.timedelta(days=1)
        seg_start = max(start, day_start)
        seg_end = min(end, day_end)
        if seg_end > seg_start:
            buckets.setdefault((app_id, day), []).append((seg_start, seg_end))
        day += datetime.timedelta(days=1)


def rebuild_app_activity(db: Session, app_ids: Optional[Iterable[int]] = None) -> dict:
    scoped = app_ids is not None
    ids = sorted(set(int(i) for i in app_ids)) if scoped else None
    if scoped and not ids:
        return {"deleted": 0, "written": 0, "focus_clamped": 0}

    lifetime: dict = {}
    focus: dict = {}
    focus_extra: dict = {}

    session_q = db.query(
        models.ServerAppUsageSummary.application_id,
        models.ServerProcessSession.session_start_time,
        models.ServerProcessSession.session_end_time,
        models.ServerProcessSession.total_lifetime_seconds,
    ).join(
        models.ServerAppUsageSummary,
        models.ServerProcessSession.summary_id == models.ServerAppUsageSummary.id,
    )
    focus_q = db.query(
        models.ServerAppUsageSummary.application_id,
        models.ServerProcessSession.session_start_time,
        models.ServerFocusActivity.focus_start_time,
        models.ServerFocusActivity.focus_end_time,
        models.ServerFocusActivity.focus_duration_seconds,
    ).join(
        models.ServerProcessSession,
        models.ServerFocusActivity.session_id == models.ServerProcessSession.id,
    ).join(
        models.ServerAppUsageSummary,
        models.ServerProcessSession.summary_id == models.ServerAppUsageSummary.id,
    )
    if ids is not None:
        session_q = session_q.filter(models.ServerAppUsageSummary.application_id.in_(ids))
        focus_q = focus_q.filter(models.ServerAppUsageSummary.application_id.in_(ids))

    for app_id, start, end, secs in session_q.all():
        if start is None:
            continue
        if end is None:
            end = start + datetime.timedelta(seconds=secs or 0)
        _add_interval(lifetime, app_id, start, end)

    for app_id, sess_start, fstart, fend, secs in focus_q.all():
        if fstart is not None and fend is not None:
            _add_interval(focus, app_id, fstart, fend)
        elif secs and sess_start is not None:
            key = (app_id, sess_start.date())
            focus_extra[key] = focus_extra.get(key, 0) + int(secs)

    covered = set(lifetime) | set(focus) | set(focus_extra)
    existing_q = db.query(models.ServerAppDailyUsage)
    if ids is not None:
        existing_q = existing_q.filter(models.ServerAppDailyUsage.application_id.in_(ids))
    existing = existing_q.all()
    to_delete = [r for r in existing
                 if (r.application_id, r.date) in covered]
    for row in to_delete:
        db.delete(row)
    db.flush()

    written = 0
    clamped = 0
    for app_id, day in sorted(covered):
        key = (app_id, day)
        life = union_seconds(lifetime.get(key, []))
        foc = union_seconds(focus.get(key, [])) + focus_extra.get(key, 0)
        if foc > life:
            clamped += foc - life
            foc = life
        if life <= 0 and foc <= 0:
            continue
        db.add(models.ServerAppDailyUsage(
            application_id=app_id,
            date=day,
            lifetime_seconds=life,
            focus_seconds=foc,
        ))
        written += 1
    db.flush()

    summary_q = db.query(models.ServerAppUsageSummary)
    if ids is not None:
        summary_q = summary_q.filter(models.ServerAppUsageSummary.application_id.in_(ids))
    totals_q = db.query(
        models.ServerAppDailyUsage.application_id,
        func.coalesce(func.sum(models.ServerAppDailyUsage.lifetime_seconds), 0),
        func.coalesce(func.sum(models.ServerAppDailyUsage.focus_seconds), 0),
    ).group_by(models.ServerAppDailyUsage.application_id)
    if ids is not None:
        totals_q = totals_q.filter(models.ServerAppDailyUsage.application_id.in_(ids))
    totals = {
        app_id: (int(lifetime or 0), int(focus or 0))
        for app_id, lifetime, focus in totals_q.all()
    }

    for summary in summary_q.all():
        lifetime_total, focus_total = totals.get(summary.application_id, (0, 0))
        summary.total_lifetime_seconds = lifetime_total
        summary.total_focus_time_seconds = min(focus_total, lifetime_total)
        first, last_start, last_end = db.query(
            func.min(models.ServerProcessSession.session_start_time),
            func.max(models.ServerProcessSession.session_start_time),
            func.max(models.ServerProcessSession.session_end_time),
        ).filter(
            models.ServerProcessSession.summary_id == summary.id
        ).one()
        if first is not None:
            summary.first_seen_at = first
            summary.last_seen_start_at = last_start
            summary.last_seen_end_at = last_end or last_start

    db.flush()
    return {"deleted": len(to_delete), "written": written, "focus_clamped": clamped}
