"""从会话/焦点事件重算服务端每日统计与总账。"""
from __future__ import annotations

import datetime
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from . import models


def union_seconds(intervals: Iterable[tuple]) -> int:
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
    """重算每日统计与总账。

    所有读取必须用 FOR UPDATE（当前读）：调用方已持有用户级同步锁，
    MariaDB REPEATABLE READ 下普通 SELECT 会沿用旧快照，看不到锁等待期间
    其它事务刚提交的会话，导致最后一次重算覆盖丢失更新。
    """
    scoped = app_ids is not None
    ids = sorted(set(int(i) for i in app_ids)) if scoped else None
    if scoped and not ids:
        return {"deleted": 0, "written": 0, "focus_clamped": 0}

    lifetime: dict = {}
    focus: dict = {}
    focus_extra: dict = {}
    session_first: dict = {}
    session_last_start: dict = {}
    session_last_end: dict = {}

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

    for app_id, start, end, secs in session_q.with_for_update().all():
        if start is None:
            continue
        if end is None:
            end = start + datetime.timedelta(seconds=secs or 0)
        _add_interval(lifetime, app_id, start, end)
        if app_id not in session_first or start < session_first[app_id]:
            session_first[app_id] = start
        if app_id not in session_last_start or start > session_last_start[app_id]:
            session_last_start[app_id] = start
        end_value = end or start
        if app_id not in session_last_end or end_value > session_last_end[app_id]:
            session_last_end[app_id] = end_value

    for app_id, sess_start, fstart, fend, secs in focus_q.with_for_update().all():
        if fstart is not None and fend is not None:
            _add_interval(focus, app_id, fstart, fend)
        elif secs and sess_start is not None:
            key = (app_id, sess_start.date())
            focus_extra[key] = focus_extra.get(key, 0) + int(secs)

    covered = set(lifetime) | set(focus) | set(focus_extra)
    existing_q = db.query(models.ServerAppDailyUsage)
    if ids is not None:
        existing_q = existing_q.filter(models.ServerAppDailyUsage.application_id.in_(ids))
    existing = existing_q.with_for_update().all()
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

    daily_q = db.query(
        models.ServerAppDailyUsage.application_id,
        models.ServerAppDailyUsage.lifetime_seconds,
        models.ServerAppDailyUsage.focus_seconds,
    )
    if ids is not None:
        daily_q = daily_q.filter(models.ServerAppDailyUsage.application_id.in_(ids))
    totals: dict = {}
    for app_id, life, foc in daily_q.with_for_update().all():
        cur_life, cur_foc = totals.get(app_id, (0, 0))
        totals[app_id] = (cur_life + int(life or 0), cur_foc + int(foc or 0))

    summary_q = db.query(models.ServerAppUsageSummary)
    if ids is not None:
        summary_q = summary_q.filter(models.ServerAppUsageSummary.application_id.in_(ids))
    for summary in summary_q.with_for_update().all():
        lifetime_total, focus_total = totals.get(summary.application_id, (0, 0))
        summary.total_lifetime_seconds = lifetime_total
        summary.total_focus_time_seconds = min(focus_total, lifetime_total)
        first = session_first.get(summary.application_id)
        last_start = session_last_start.get(summary.application_id)
        last_end = session_last_end.get(summary.application_id)
        if first is not None:
            summary.first_seen_at = first
            summary.last_seen_start_at = last_start
            summary.last_seen_end_at = last_end or last_start

    db.flush()
    return {"deleted": len(to_delete), "written": written, "focus_clamped": clamped}
