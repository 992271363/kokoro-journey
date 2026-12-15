import datetime
from typing import Optional

from sqlalchemy.orm import Session

from db.models import (
    AppUsageSummary, FocusActivity, ProcessSession, WatchedApplication,
    generate_uid,
)
from util.path import normalize_exe_path


def _parse_utc(value) -> Optional[datetime.datetime]:
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone().replace(tzinfo=None)


def _uid_available(db: Session, uid: str, app_id: int) -> bool:
    if not uid:
        return False
    row = db.query(WatchedApplication.id).filter(
        WatchedApplication.uid == uid,
        WatchedApplication.id != app_id,
    ).first()
    return row is None


def _get_or_create_app(db: Session, dto: dict) -> WatchedApplication:
    remote_uid = (dto.get("uid") or "").strip()
    exe_path = normalize_exe_path(dto.get("executablePath") or "")
    exe_name = dto.get("executableName") or "unknown.exe"

    app = None
    if remote_uid:
        app = db.query(WatchedApplication).filter_by(uid=remote_uid).first()
    if app is None and exe_path:
        app = db.query(WatchedApplication).filter_by(
            executable_path=exe_path).first()

    if app is not None:
        if not app.uid and _uid_available(db, remote_uid, app.id):
            app.uid = remote_uid
        if db.query(AppUsageSummary).filter_by(application_id=app.id).first() is None:
            db.add(AppUsageSummary(application_id=app.id))
            db.flush()
        return app

    app = WatchedApplication(
        uid=remote_uid or generate_uid(),
        executable_name=exe_name,
        executable_path=exe_path,
        launch_path=dto.get("launchPath") or exe_path,
        is_watched=bool(dto.get("isWatched", True)),
        is_process_path_different=bool(dto.get("isProcessPathDifferent", False)),
        is_path_exist=bool(dto.get("isPathExist", True)),
        launch_with_le=bool(dto.get("launchWithLe", False)),
        created_at=datetime.datetime.now(),
    )
    db.add(app)
    db.flush()
    db.add(AppUsageSummary(application_id=app.id))
    db.flush()
    return app


def _find_legacy_session(db: Session, app_id: int,
                        start: datetime.datetime,
                        process_name: str) -> Optional[ProcessSession]:
    start = start.replace(microsecond=0)
    return db.query(ProcessSession).join(
        AppUsageSummary, ProcessSession.summary_id == AppUsageSummary.id
    ).filter(
        AppUsageSummary.application_id == app_id,
        ProcessSession.session_start_time >= start - datetime.timedelta(seconds=1),
        ProcessSession.session_start_time < start + datetime.timedelta(seconds=2),
        ProcessSession.process_name == process_name,
    ).first()


def merge_remote_session(db: Session, dto: dict) -> Optional[int]:
    app = _get_or_create_app(db, dto)
    summary = db.query(AppUsageSummary).filter_by(
        application_id=app.id).first()

    session_uid = (dto.get("sessionUid") or "").strip()
    start = _parse_utc(dto.get("sessionStartTime"))
    end = _parse_utc(dto.get("sessionEndTime"))
    if start is None:
        return None
    if end is None or end < start:
        end = start

    process_name = dto.get("processName") or app.executable_name or "unknown.exe"

    session = None
    if session_uid:
        session = db.query(ProcessSession).filter_by(
            session_uid=session_uid).first()
    if session is None:
        session = _find_legacy_session(db, app.id, start, process_name)

    if session is not None:
        changed = False
        if session_uid and session.session_uid != session_uid:
            session.session_uid = session_uid
            changed = True
        if not session.origin_device_id and dto.get("deviceId"):
            session.origin_device_id = dto["deviceId"]
        session.synced = True

        activity_count = db.query(FocusActivity.id).filter_by(
            session_id=session.id).count()
        if activity_count == 0 and dto.get("activities"):
            _add_activities(db, session.id, dto["activities"])
            changed = True
        return app.id if changed else None

    lifetime = int(dto.get("totalLifetimeSeconds") or
                   max(0, (end - start).total_seconds()))
    focus = int(dto.get("totalFocusSeconds") or 0)
    focus = max(0, min(focus, lifetime))

    session = ProcessSession(
        summary_id=summary.id,
        session_uid=session_uid or generate_uid(),
        origin_device_id=dto.get("deviceId"),
        process_name=process_name,
        session_start_time=start,
        session_end_time=end,
        total_lifetime_seconds=lifetime,
        total_focus_seconds=focus,
        synced=True,
    )
    db.add(session)
    db.flush()
    _add_activities(db, session.id, dto.get("activities") or [])
    return app.id


def _add_activities(db: Session, session_id: int, activities) -> None:
    for activity in activities:
        fstart = _parse_utc(activity.get("focusStartTime"))
        fend = _parse_utc(activity.get("focusEndTime"))
        duration = int(activity.get("focusDurationSeconds") or 0)
        if fstart is not None and fend is not None and fend < fstart:
            fend = fstart
        db.add(FocusActivity(
            session_id=session_id,
            window_title=activity.get("windowTitle") or "",
            focus_start_time=fstart,
            focus_end_time=fend,
            focus_duration_seconds=max(0, duration),
            synced=True,
        ))
    db.flush()
