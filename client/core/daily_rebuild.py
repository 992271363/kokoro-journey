"""从 process_sessions / focus_activities 重建 app_daily_usage 与 summary。

app_daily_usage 是派生汇总表，唯一权威来源是：
- process_sessions.session_start_time / session_end_time  -> lifetime_seconds
- focus_activities.focus_start_time / focus_end_time      -> focus_seconds

重叠区间按并集计算：两台设备同一时刻使用同一应用不会重复累计。
"""
import datetime
from typing import Dict, Iterable, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from db.database import SessionLocal
from db.models import AppDailyUsage, AppUsageSummary, FocusActivity, ProcessSession

Day = datetime.date
Interval = Tuple[datetime.datetime, datetime.datetime]
Bucket = Dict[Tuple[int, Day], list]


def _day_start(day: Day) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time(0, 0, 0))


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


def _add_interval(buckets: Bucket, app_id: int,
                  start: datetime.datetime, end: datetime.datetime,
                  allowed_days: Optional[set] = None) -> None:
    if start is None or end is None or end <= start:
        return
    day = start.date()
    last_day = end.date()
    while day <= last_day:
        if allowed_days is None or day in allowed_days:
            seg_start = max(start, _day_start(day))
            seg_end = min(end, _day_start(day + datetime.timedelta(days=1)))
            if seg_end > seg_start:
                buckets.setdefault((app_id, day), []).append((seg_start, seg_end))
        day += datetime.timedelta(days=1)


def rebuild_app_daily_usage(db: Optional[Session] = None,
                            application_ids: Optional[Iterable[int]] = None,
                            keep_legacy: bool = True,
                            dates: Optional[Iterable[Day]] = None) -> dict:
    own_db = db is None
    if own_db:
        db = SessionLocal()

    result = {
        "deleted": 0,
        "written": 0,
        "legacy_kept": 0,
        "lifetime_seconds": 0,
        "focus_seconds": 0,
        "focus_clamped": 0,
        "legacy_lifetime_seconds": 0,
        "legacy_focus_seconds": 0,
    }

    try:
        scoped = application_ids is not None
        ids = list(application_ids) if scoped else None
        id_set = set(ids) if scoped else None
        if scoped and not ids:
            return result

        allowed_days = set(dates) if dates is not None else None
        day_range_start = day_range_end = None
        if allowed_days:
            day_range_start = _day_start(min(allowed_days))
            day_range_end = _day_start(max(allowed_days) + datetime.timedelta(days=1))

        session_q = db.query(
            AppUsageSummary.application_id,
            ProcessSession.session_start_time,
            ProcessSession.session_end_time,
            ProcessSession.total_lifetime_seconds,
        ).join(AppUsageSummary, ProcessSession.summary_id == AppUsageSummary.id)

        focus_q = db.query(
            AppUsageSummary.application_id,
            ProcessSession.session_start_time,
            FocusActivity.focus_start_time,
            FocusActivity.focus_end_time,
            FocusActivity.focus_duration_seconds,
        ).join(ProcessSession, FocusActivity.session_id == ProcessSession.id) \
         .join(AppUsageSummary, ProcessSession.summary_id == AppUsageSummary.id)

        if ids is not None:
            session_q = session_q.filter(AppUsageSummary.application_id.in_(ids))
            focus_q = focus_q.filter(AppUsageSummary.application_id.in_(ids))

        if day_range_start is not None:
            for q in (session_q, focus_q):
                q = q.filter(ProcessSession.session_start_time < day_range_end)
                q = q.filter(
                    (ProcessSession.session_end_time >= day_range_start)
                    | (ProcessSession.session_end_time.is_(None))
                )

        lifetime: Bucket = {}
        for app_id, start, end, secs in session_q.all():
            if start is None:
                continue
            if end is None:
                end = start + datetime.timedelta(seconds=secs or 0)
            _add_interval(lifetime, app_id, start, end, allowed_days)

        focus: Bucket = {}
        focus_extra: Dict[Tuple[int, Day], int] = {}
        for app_id, sess_start, fstart, fend, secs in focus_q.all():
            if sess_start is None:
                continue
            if fstart is not None and fend is not None:
                _add_interval(focus, app_id, fstart, fend, allowed_days)
            elif secs and sess_start is not None:
                key = (app_id, sess_start.date())
                if allowed_days is None or key[1] in allowed_days:
                    focus_extra[key] = focus_extra.get(key, 0) + int(secs)

        covered = set(lifetime) | set(focus) | set(focus_extra)

        existing_rows = db.query(
            AppDailyUsage.id,
            AppDailyUsage.application_id,
            AppDailyUsage.date,
            AppDailyUsage.lifetime_seconds,
            AppDailyUsage.focus_seconds,
        ).all()
        if scoped:
            existing_rows = [r for r in existing_rows if r.application_id in id_set]
        if allowed_days is not None:
            existing_rows = [r for r in existing_rows if r.date in allowed_days]

        if allowed_days is not None:
            target_app_ids = set(ids or [])
            target_app_ids.update(r.application_id for r in existing_rows)
            target_app_ids.update(app_id for app_id, _day in covered)
            target_keys = {(app_id, day) for app_id in target_app_ids
                           for day in allowed_days}
        else:
            target_keys = set(covered)

        if keep_legacy:
            to_delete = [r for r in existing_rows
                         if (r.application_id, r.date) in target_keys]
            legacy_rows = [r for r in existing_rows
                           if (r.application_id, r.date) not in target_keys]
            result["legacy_kept"] = len(legacy_rows)
            result["legacy_lifetime_seconds"] = sum(
                r.lifetime_seconds or 0 for r in legacy_rows)
            result["legacy_focus_seconds"] = sum(
                r.focus_seconds or 0 for r in legacy_rows)
        else:
            to_delete = existing_rows

        result["deleted"] = len(to_delete)
        if to_delete:
            db.query(AppDailyUsage).filter(
                AppDailyUsage.id.in_([r.id for r in to_delete])
            ).delete(synchronize_session=False)

        for app_id, day in sorted(covered):
            key = (app_id, day)
            if key not in target_keys:
                continue
            life = union_seconds(lifetime.get(key, []))
            foc = union_seconds(focus.get(key, [])) + focus_extra.get(key, 0)
            if foc > life:
                result["focus_clamped"] += foc - life
                foc = life
            if life <= 0 and foc <= 0:
                continue
            db.add(AppDailyUsage(
                application_id=app_id,
                date=day,
                lifetime_seconds=life,
                focus_seconds=foc,
            ))
            result["written"] += 1
            result["lifetime_seconds"] += life
            result["focus_seconds"] += foc

        if own_db:
            db.commit()
        else:
            db.flush()
        return result

    except Exception:
        db.rollback()
        raise
    finally:
        if own_db:
            db.close()


def recompute_app_summary_totals(db: Session,
                                 application_ids: Optional[Iterable[int]] = None,
                                 update_seen: bool = True) -> None:
    scoped = application_ids is not None
    ids = list(application_ids) if scoped else None
    if scoped and not ids:
        return

    totals_q = db.query(
        AppDailyUsage.application_id,
        func.coalesce(func.sum(AppDailyUsage.lifetime_seconds), 0),
        func.coalesce(func.sum(AppDailyUsage.focus_seconds), 0),
    ).group_by(AppDailyUsage.application_id)
    if scoped:
        totals_q = totals_q.filter(AppDailyUsage.application_id.in_(ids))
    totals = {
        app_id: (int(lifetime or 0), int(focus or 0))
        for app_id, lifetime, focus in totals_q.all()
    }

    summary_q = db.query(AppUsageSummary)
    if scoped:
        summary_q = summary_q.filter(AppUsageSummary.application_id.in_(ids))

    for summary in summary_q.all():
        lifetime, focus = totals.get(summary.application_id, (0, 0))
        summary.total_lifetime_seconds = lifetime
        summary.total_focus_time_seconds = min(focus, lifetime)

        if not update_seen:
            continue
        first, last_start, last_end = db.query(
            func.min(ProcessSession.session_start_time),
            func.max(ProcessSession.session_start_time),
            func.max(ProcessSession.session_end_time),
        ).filter(ProcessSession.summary_id == summary.id).one()
        if first is None:
            continue
        if summary.first_seen_at is None or first < summary.first_seen_at:
            summary.first_seen_at = first
        if summary.last_seen_start_at is None or last_start > summary.last_seen_start_at:
            summary.last_seen_start_at = last_start
        end_value = last_end or last_start
        if summary.last_seen_end_at is None or end_value > summary.last_seen_end_at:
            summary.last_seen_end_at = end_value

    db.flush()


def rebuild_app_usage(db: Optional[Session] = None,
                      application_ids: Optional[Iterable[int]] = None,
                      keep_legacy: bool = True,
                      dates: Optional[Iterable[Day]] = None,
                      update_seen: bool = True) -> dict:
    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        result = rebuild_app_daily_usage(
            db=db,
            application_ids=application_ids,
            keep_legacy=keep_legacy,
            dates=dates,
        )
        recompute_app_summary_totals(
            db,
            application_ids=application_ids,
            update_seen=update_seen,
        )
        if own_db:
            db.commit()
        else:
            db.flush()
        return result
    except Exception:
        if own_db:
            db.rollback()
        raise
    finally:
        if own_db:
            db.close()
