"""时间线核心服务：时间线、区间栈、节点与专注数据只读关联。

UI 只调用本模块，不直接拼 SQL；专注数据始终只读。
"""
import datetime
from typing import Optional

from sqlalchemy import func

from db.database import SessionLocal
from db.models import (
    AppUsageSummary,
    FocusActivity,
    ProcessSession,
    Timeline,
    TimelineInterval,
    TimelineMarker,
    TimelineSession,
    WatchedApplication,
)
from core.daily_rebuild import union_seconds


STATUS_ACTIVE = "active"
STATUS_COMPLETED = "completed"
STATUS_CANCELLED = "cancelled"

SOURCE_MANUAL = "manual"
SOURCE_SESSION = "session"


class TimelineError(Exception):
    pass


def _now() -> datetime.datetime:
    return datetime.datetime.now()


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _normalize_mood_score(value) -> Optional[float]:
    if value is None:
        return None
    score = round(float(value) * 2) / 2.0
    return max(1.0, min(10.0, score))


def _timeline_dict(row: Timeline) -> dict:
    return {
        "id": row.id,
        "uid": row.uid,
        "title": row.title,
        "description": row.description,
        "color": row.color,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _marker_dict(row: TimelineMarker) -> dict:
    return {
        "id": row.id,
        "uid": row.uid,
        "timeline_id": row.timeline_id,
        "session_id": row.session_id,
        "source_session_uid": row.source_session_uid,
        "occurred_at": row.occurred_at,
        "title": row.title,
        "content": row.content,
        "color": row.color,
        "mood_type": row.mood_type,
        "mood_level": row.mood_level,
        "mood_score": (row.mood_score if row.mood_score is not None
                       else (float(row.mood_level) if row.mood_level is not None else None)),
        "mood_custom": row.mood_custom,
        "screenshot_path": row.screenshot_path,
        "source": row.source,
    }


def _interval_dict(row: TimelineInterval) -> dict:
    return {
        "id": row.id,
        "uid": row.uid,
        "timeline_id": row.timeline_id,
        "parent_id": row.parent_id,
        "session_id": row.session_id,
        "source_session_uid": row.source_session_uid,
        "title": row.title,
        "description": row.description,
        "start_at": row.start_at,
        "end_at": row.end_at,
        "color": row.color,
        "status": row.status,
        "source": row.source,
    }


def _get_timeline(db, timeline_id: int) -> Timeline:
    row = db.query(Timeline).filter(
        Timeline.id == timeline_id,
        Timeline.deleted_at.is_(None),
    ).first()
    if row is None:
        raise TimelineError("时间线不存在")
    return row


def _get_interval(db, interval_id: int) -> TimelineInterval:
    row = db.query(TimelineInterval).filter(
        TimelineInterval.id == interval_id,
        TimelineInterval.deleted_at.is_(None),
    ).first()
    if row is None:
        raise TimelineError("区间不存在")
    return row


def _get_marker(db, marker_id: int) -> TimelineMarker:
    row = db.query(TimelineMarker).filter(
        TimelineMarker.id == marker_id,
        TimelineMarker.deleted_at.is_(None),
    ).first()
    if row is None:
        raise TimelineError("节点不存在")
    return row


def _session_exists(db, session_id: Optional[int]) -> bool:
    if not session_id:
        return False
    return db.query(ProcessSession.id).filter(ProcessSession.id == session_id).first() is not None


def _link_session(db, timeline_id: int, session_id: Optional[int]) -> None:
    if not _session_exists(db, session_id):
        return
    row = db.query(TimelineSession).filter_by(
        timeline_id=timeline_id,
        session_id=session_id,
    ).first()
    if row is None:
        db.add(TimelineSession(timeline_id=timeline_id, session_id=session_id))


def _active_intervals(db):
    return db.query(TimelineInterval).join(
        Timeline, TimelineInterval.timeline_id == Timeline.id
    ).filter(
        TimelineInterval.end_at.is_(None),
        TimelineInterval.status == STATUS_ACTIVE,
        TimelineInterval.deleted_at.is_(None),
        Timeline.deleted_at.is_(None),
    ).order_by(TimelineInterval.start_at.asc(), TimelineInterval.id.asc()).all()


def _interval_depth(db, row: TimelineInterval) -> int:
    depth = 0
    current = row
    seen = set()
    while current.parent_id and current.id not in seen:
        seen.add(current.id)
        current = db.query(TimelineInterval).filter_by(id=current.parent_id).first()
        if current is None:
            break
        depth += 1
    return depth


def list_timelines() -> list:
    db = SessionLocal()
    try:
        rows = db.query(Timeline).filter(
            Timeline.deleted_at.is_(None)
        ).order_by(Timeline.updated_at.desc(), Timeline.id.desc()).all()
        return [_timeline_dict(row) for row in rows]
    finally:
        db.close()


def create_timeline(title: Optional[str] = None, description: Optional[str] = None,
                    color: Optional[str] = None) -> dict:
    db = SessionLocal()
    try:
        row = Timeline(
            title=_clean(title) or "默认时间线",
            description=_clean(description),
            color=_clean(color),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return _timeline_dict(row)
    finally:
        db.close()


def update_timeline(timeline_id: int, title: Optional[str] = None,
                    description: Optional[str] = None,
                    color: Optional[str] = None) -> dict:
    db = SessionLocal()
    try:
        row = _get_timeline(db, timeline_id)
        if title is not None:
            row.title = _clean(title) or row.title
        row.description = _clean(description)
        row.color = _clean(color)
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _timeline_dict(row)
    finally:
        db.close()


def delete_timeline(timeline_id: int) -> None:
    db = SessionLocal()
    try:
        row = _get_timeline(db, timeline_id)
        now = _now()
        row.deleted_at = now
        db.query(TimelineInterval).filter_by(timeline_id=timeline_id).update(
            {"deleted_at": now})
        db.query(TimelineMarker).filter_by(timeline_id=timeline_id).update(
            {"deleted_at": now})
        db.commit()
    finally:
        db.close()


def ensure_default_timeline() -> dict:
    rows = list_timelines()
    return rows[0] if rows else create_timeline("默认时间线")


def latest_session_id(within_minutes: int = 10) -> Optional[int]:
    db = SessionLocal()
    try:
        cutoff = _now() - datetime.timedelta(minutes=within_minutes)
        row = db.query(ProcessSession.id).filter(
            (ProcessSession.session_end_time >= cutoff)
            | (ProcessSession.session_end_time.is_(None))
        ).order_by(ProcessSession.session_start_time.desc()).first()
        return row[0] if row else None
    finally:
        db.close()


def link_session(timeline_id: int, session_id: int) -> None:
    db = SessionLocal()
    try:
        _get_timeline(db, timeline_id)
        _link_session(db, timeline_id, session_id)
        db.commit()
    finally:
        db.close()


def timeline_session_ids(timeline_id: int) -> list:
    db = SessionLocal()
    try:
        rows = db.query(TimelineSession.session_id).filter_by(
            timeline_id=timeline_id
        ).order_by(TimelineSession.id.asc()).all()
        return [row[0] for row in rows]
    finally:
        db.close()


def reconcile_timeline_sessions(timeline_id: int) -> int:
    """按 source_session_uid 精确回填节点/区间的 session_id。"""
    db = SessionLocal()
    try:
        _get_timeline(db, timeline_id)
        owners = list(db.query(TimelineMarker).filter_by(
            timeline_id=timeline_id, deleted_at=None).all())
        owners += list(db.query(TimelineInterval).filter_by(
            timeline_id=timeline_id, deleted_at=None).all())

        linked = 0
        for owner in owners:
            session = None
            if owner.source_session_uid:
                session = db.query(ProcessSession).filter(
                    ProcessSession.session_uid == owner.source_session_uid
                ).first()
            if session is None and owner.session_id:
                session = db.query(ProcessSession).filter(
                    ProcessSession.id == owner.session_id).first()
            if session is None:
                continue
            owner.session_id = session.id
            exists = db.query(TimelineSession.id).filter_by(
                timeline_id=timeline_id, session_id=session.id).first()
            if exists is None:
                db.add(TimelineSession(timeline_id=timeline_id, session_id=session.id))
                linked += 1
        db.commit()
        return linked
    finally:
        db.close()


def active_interval() -> Optional[dict]:
    db = SessionLocal()
    try:
        rows = _active_intervals(db)
        if not rows:
            return None
        row = max(rows, key=lambda r: (_interval_depth(db, r), r.start_at, r.id))
        return _interval_dict(row)
    finally:
        db.close()


def start_interval(timeline_id: int, title: Optional[str] = None,
                   description: Optional[str] = None, color: Optional[str] = None,
                   at: Optional[datetime.datetime] = None,
                   session_id: Optional[int] = None,
                   parent_id: Optional[int] = None,
                   source_session_uid: Optional[str] = None) -> dict:
    db = SessionLocal()
    try:
        _get_timeline(db, timeline_id)
        start = at or _now()
        active = _active_intervals(db)
        if active and active[0].timeline_id != timeline_id:
            raise TimelineError("已有其他时间线正在进行中的区间，请先结束")
        if active:
            deepest = max(active, key=lambda r: (_interval_depth(db, r), r.start_at, r.id))
            if deepest.start_at > start:
                raise TimelineError("开始时间不能早于父区间")
            parent_id = parent_id or deepest.id

        parent = None
        if parent_id is not None:
            parent = _get_interval(db, parent_id)
            if parent.timeline_id != timeline_id:
                raise TimelineError("父区间不属于同一时间线")
            if parent.end_at is not None and start > parent.end_at:
                raise TimelineError("开始时间超出父区间")

        row = TimelineInterval(
            timeline_id=timeline_id,
            parent_id=parent_id,
            session_id=session_id if _session_exists(db, session_id) else None,
            source_session_uid=_clean(source_session_uid),
            title=_clean(title),
            description=_clean(description),
            start_at=start,
            color=_clean(color),
            status=STATUS_ACTIVE,
            source=SOURCE_SESSION if session_id else SOURCE_MANUAL,
        )
        db.add(row)
        db.flush()
        _link_session(db, timeline_id, row.session_id)
        db.commit()
        db.refresh(row)
        return _interval_dict(row)
    finally:
        db.close()


def end_interval(interval_id: int, at: Optional[datetime.datetime] = None,
                 description: Optional[str] = None) -> dict:
    db = SessionLocal()
    try:
        row = _get_interval(db, interval_id)
        if row.end_at is not None:
            raise TimelineError("区间已结束")
        end = at or _now()
        if end < row.start_at:
            raise TimelineError("结束时间不能早于开始时间")
        active_child = db.query(TimelineInterval).filter(
            TimelineInterval.parent_id == row.id,
            TimelineInterval.end_at.is_(None),
            TimelineInterval.status == STATUS_ACTIVE,
            TimelineInterval.deleted_at.is_(None),
        ).first()
        if active_child is not None:
            raise TimelineError("请先结束子区间")
        last_child_end = db.query(func.max(TimelineInterval.end_at)).filter(
            TimelineInterval.parent_id == row.id,
            TimelineInterval.deleted_at.is_(None),
        ).scalar()
        if last_child_end and end < last_child_end:
            raise TimelineError("结束时间不能早于子区间")
        row.end_at = end
        row.status = STATUS_COMPLETED
        if description is not None:
            row.description = _clean(description)
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _interval_dict(row)
    finally:
        db.close()


def update_interval(interval_id: int, title: Optional[str] = None,
                    description: Optional[str] = None, color: Optional[str] = None,
                    start_at: Optional[datetime.datetime] = None,
                    end_at: Optional[datetime.datetime] = None) -> dict:
    db = SessionLocal()
    try:
        row = _get_interval(db, interval_id)
        new_start = start_at or row.start_at
        new_end = end_at if end_at is not None else row.end_at
        if new_end is not None and new_end < new_start:
            raise TimelineError("结束时间不能早于开始时间")
        if row.parent_id:
            parent = _get_interval(db, row.parent_id)
            if new_start < parent.start_at:
                raise TimelineError("开始时间不能早于父区间")
            if parent.end_at is not None and (new_end is None or new_end > parent.end_at):
                raise TimelineError("结束时间不能超出父区间")
        child = db.query(TimelineInterval).filter(
            TimelineInterval.parent_id == row.id,
            TimelineInterval.deleted_at.is_(None),
        ).order_by(TimelineInterval.start_at.asc()).first()
        if child is not None:
            if new_start > child.start_at:
                raise TimelineError("开始时间不能晚于子区间")
            child_end = db.query(func.max(TimelineInterval.end_at)).filter(
                TimelineInterval.parent_id == row.id,
                TimelineInterval.deleted_at.is_(None),
            ).scalar()
            if child_end and (new_end is None or new_end < child_end):
                raise TimelineError("结束时间不能早于子区间")

        if title is not None:
            row.title = _clean(title)
        row.description = _clean(description)
        row.color = _clean(color)
        row.start_at = new_start
        row.end_at = new_end
        if new_end is not None and row.status == STATUS_ACTIVE:
            row.status = STATUS_COMPLETED
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _interval_dict(row)
    finally:
        db.close()


def delete_interval(interval_id: int) -> None:
    db = SessionLocal()
    try:
        row = _get_interval(db, interval_id)
        child = db.query(TimelineInterval.id).filter(
            TimelineInterval.parent_id == row.id,
            TimelineInterval.deleted_at.is_(None),
        ).first()
        if child is not None:
            raise TimelineError("请先删除子区间")
        row.deleted_at = _now()
        db.commit()
    finally:
        db.close()


def add_marker(timeline_id: int, at: Optional[datetime.datetime] = None,
               title: Optional[str] = None, content: Optional[str] = None,
               color: Optional[str] = None,
               session_id: Optional[int] = None,
               source_session_uid: Optional[str] = None,
               screenshot_path: Optional[str] = None,
               mood_type: Optional[str] = None,
               mood_level: Optional[int] = None,
               mood_score: Optional[float] = None,
               mood_custom: Optional[str] = None) -> dict:
    db = SessionLocal()
    try:
        _get_timeline(db, timeline_id)
        if mood_level is not None:
            mood_level = max(1, min(5, int(mood_level)))
        row = TimelineMarker(
            timeline_id=timeline_id,
            session_id=session_id if _session_exists(db, session_id) else None,
            source_session_uid=_clean(source_session_uid),
            occurred_at=at or _now(),
            title=_clean(title),
            content=_clean(content),
            color=_clean(color),
            screenshot_path=_clean(screenshot_path),
            mood_type=_clean(mood_type),
            mood_level=mood_level,
            mood_score=_normalize_mood_score(mood_score),
            mood_custom=_clean(mood_custom),
        )
        db.add(row)
        db.flush()
        _link_session(db, timeline_id, row.session_id)
        db.commit()
        db.refresh(row)
        return _marker_dict(row)
    finally:
        db.close()


def update_marker(marker_id: int, at: Optional[datetime.datetime] = None,
                  title: Optional[str] = None, content: Optional[str] = None,
                  color: Optional[str] = None,
                  session_id: Optional[int] = None,
                  screenshot_path: Optional[str] = None,
                  mood_type: Optional[str] = None,
                  mood_level: Optional[int] = None,
                  mood_score: Optional[float] = None,
                  mood_custom: Optional[str] = None) -> dict:
    db = SessionLocal()
    try:
        row = _get_marker(db, marker_id)
        if at is not None:
            row.occurred_at = at
        if title is not None:
            row.title = _clean(title)
        if content is not None:
            row.content = _clean(content)
        if color is not None:
            row.color = _clean(color)
        if session_id is not None:
            row.session_id = session_id if _session_exists(db, session_id) else None
            _link_session(db, row.timeline_id, row.session_id)
        if screenshot_path is not None:
            row.screenshot_path = _clean(screenshot_path)
        if mood_type is not None:
            row.mood_type = _clean(mood_type)
            if not row.mood_type:
                row.mood_score = None
                row.mood_custom = None
        if mood_level is not None:
            row.mood_level = max(1, min(5, int(mood_level)))
        if mood_score is not None:
            row.mood_score = _normalize_mood_score(mood_score)
        if mood_custom is not None:
            row.mood_custom = _clean(mood_custom)
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _marker_dict(row)
    finally:
        db.close()


def delete_marker(marker_id: int) -> None:
    db = SessionLocal()
    try:
        row = _get_marker(db, marker_id)
        row.deleted_at = _now()
        db.commit()
    finally:
        db.close()


def get_timeline_entries(timeline_id: int) -> dict:
    db = SessionLocal()
    try:
        _get_timeline(db, timeline_id)
        interval_rows = db.query(TimelineInterval).filter(
            TimelineInterval.timeline_id == timeline_id,
            TimelineInterval.deleted_at.is_(None),
        ).order_by(TimelineInterval.start_at.asc(), TimelineInterval.id.asc()).all()
        marker_rows = db.query(TimelineMarker).filter(
            TimelineMarker.timeline_id == timeline_id,
            TimelineMarker.deleted_at.is_(None),
        ).order_by(TimelineMarker.occurred_at.asc(), TimelineMarker.id.asc()).all()

        by_id = {}
        for row in interval_rows:
            data = _interval_dict(row)
            data["children"] = []
            data["markers"] = []
            by_id[row.id] = data

        roots = []
        for row in interval_rows:
            data = by_id[row.id]
            parent = by_id.get(row.parent_id)
            if parent is None:
                roots.append(data)
            else:
                parent["children"].append(data)

        now = _now()
        loose = []
        for marker in marker_rows:
            data = _marker_dict(marker)
            containing = []
            for row in interval_rows:
                end = row.end_at or now
                if row.start_at <= marker.occurred_at < end:
                    containing.append(row)
            target = None
            if containing:
                target = max(containing, key=lambda r: (
                    _interval_depth(db, r), r.start_at, r.id))
            if target is not None:
                by_id[target.id]["markers"].append(data)
            else:
                loose.append(data)

        return {"intervals": roots, "markers": loose}
    finally:
        db.close()


def focus_for_point(at: datetime.datetime) -> Optional[dict]:
    db = SessionLocal()
    try:
        row = db.query(
            FocusActivity.id,
            FocusActivity.session_id,
            FocusActivity.focus_start_time,
            FocusActivity.focus_end_time,
            FocusActivity.focus_duration_seconds,
            WatchedApplication.id,
            WatchedApplication.executable_name,
            WatchedApplication.custom_name,
            WatchedApplication.executable_path,
        ).join(
            ProcessSession, FocusActivity.session_id == ProcessSession.id
        ).join(
            AppUsageSummary, ProcessSession.summary_id == AppUsageSummary.id
        ).join(
            WatchedApplication, AppUsageSummary.application_id == WatchedApplication.id
        ).filter(
            FocusActivity.focus_start_time <= at,
            FocusActivity.focus_end_time > at,
        ).order_by(FocusActivity.id.desc()).first()
        if row is None:
            return None
        return {
            "activity_id": row[0],
            "session_id": row[1],
            "start": row[2],
            "end": row[3],
            "seconds": int(row[4] or 0),
            "app_id": row[5],
            "app_name": row[7] or row[6],
            "app_path": row[8],
        }
    finally:
        db.close()


def focus_for_range(start: datetime.datetime, end: datetime.datetime) -> dict:
    if end < start:
        start, end = end, start
    wall = int((end - start).total_seconds())
    db = SessionLocal()
    try:
        rows = db.query(
            FocusActivity.focus_start_time,
            FocusActivity.focus_end_time,
            FocusActivity.focus_duration_seconds,
            ProcessSession.session_start_time,
            WatchedApplication.id,
            WatchedApplication.executable_name,
            WatchedApplication.custom_name,
        ).join(
            ProcessSession, FocusActivity.session_id == ProcessSession.id
        ).join(
            AppUsageSummary, ProcessSession.summary_id == AppUsageSummary.id
        ).join(
            WatchedApplication, AppUsageSummary.application_id == WatchedApplication.id
        ).filter(
            (FocusActivity.focus_start_time < end)
            | (FocusActivity.focus_start_time.is_(None)),
            (FocusActivity.focus_end_time > start)
            | (FocusActivity.focus_end_time.is_(None)),
        ).all()

        per_app = {}
        all_intervals = []
        for fstart, fend, secs, sess_start, app_id, exe_name, custom in rows:
            if fstart is None or fend is None:
                if sess_start is None:
                    continue
                fstart = sess_start
                fend = sess_start + datetime.timedelta(seconds=int(secs or 0))
            s = max(fstart, start)
            e = min(fend, end)
            if e <= s:
                continue
            all_intervals.append((s, e))
            per_app.setdefault((app_id, custom or exe_name), []).append((s, e))

        focus = union_seconds(all_intervals)
        by_app = [
            {"app_id": app_id, "app_name": name, "seconds": union_seconds(items)}
            for (app_id, name), items in per_app.items()
        ]
        by_app.sort(key=lambda item: item["seconds"], reverse=True)
        return {
            "wall_seconds": wall,
            "focus_seconds": focus,
            "gap_seconds": max(0, wall - focus),
            "by_app": by_app,
        }
    finally:
        db.close()
