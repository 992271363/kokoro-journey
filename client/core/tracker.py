import datetime
from sqlalchemy.orm import Session
from db.models import (WatchedApplication, AppUsageSummary,
                            ProcessSession, FocusActivity, AppGroup)
from core.daily_rebuild import rebuild_app_usage
from util.device import get_device_id
from util.path import app_paths_exist, normalize_exe_path


def add_or_get_watched_app(db: Session, executable_path: str, executable_name: str,
                           commit: bool = True):
    """
    检查一个应用是否已被监视。
    如果未监视，创建新记录；如果已存在，恢复监视并返回。
    同时保证每个应用都有一条 AppUsageSummary。

    commit=False 时只 flush，由调用方统一提交；用于合并导入等需要原子性的场景。
    """
    executable_path = normalize_exe_path(executable_path)

    watched_app = db.query(WatchedApplication).filter(
        WatchedApplication.executable_path == executable_path
    ).first()

    if watched_app:
        # 仅在从未设过名字时才写入（用户手动重命名后，tracker 不再覆盖）
        if not watched_app.executable_name:
            watched_app.executable_name = executable_name
        watched_app.is_watched = True
        if not watched_app.launch_path:
            watched_app.launch_path = executable_path
        if watched_app.created_at is None:
            watched_app.created_at = datetime.datetime.now()
        watched_app.is_path_exist = app_paths_exist(
            watched_app.executable_path, watched_app.launch_path)

        summary = db.query(AppUsageSummary).filter(
            AppUsageSummary.application_id == watched_app.id
        ).first()
        if not summary:
            summary = AppUsageSummary(
                application_id=watched_app.id,
            )
            db.add(summary)

        if commit:
            db.commit()
            db.refresh(watched_app)
        else:
            db.flush()
        return watched_app

    new_watched_app = WatchedApplication(
        executable_name=executable_name,
        executable_path=executable_path,
        launch_path=executable_path,
        created_at=datetime.datetime.now(),
        is_watched=True,
        is_path_exist=app_paths_exist(executable_path, executable_path),
    )
    db.add(new_watched_app)
    db.flush()

    summary = AppUsageSummary(
        application_id=new_watched_app.id,
    )
    db.add(summary)
    db.flush()

    if commit:
        db.commit()
        db.refresh(new_watched_app)
    return new_watched_app


def record_process_session(
    db: Session,
    executable_path: str,
    executable_name: str,
    start_time: datetime.datetime,
    end_time: datetime.datetime,
    focus_intervals: list,
    session_uid: str = None,
):
    """
    当一个被监视的进程结束时，调用此函数。
    它会创建一条 ProcessSession 记录，并在其下创建多条 FocusActivity 记录，
    最后更新总账 AppUsageSummary。
    """
    print(f"[Tracking Service] 正在为 '{executable_name}' @ '{executable_path}' 记录一个新会话...")

    executable_path = normalize_exe_path(executable_path)

    # 1. 获取或创建应用，并确保应用有 summary
    watched_app = add_or_get_watched_app(db, executable_path, executable_name)

    existing = None
    if session_uid:
        existing = db.query(ProcessSession).filter(
            ProcessSession.session_uid == session_uid
        ).first()
    if existing is None:
        existing = (
            db.query(ProcessSession)
            .join(AppUsageSummary)
            .filter(
                AppUsageSummary.application_id == watched_app.id,
                ProcessSession.session_start_time == start_time,
                ProcessSession.session_end_time == end_time,
            )
            .first()
        )
    if existing is not None:
        print(f"[Tracking Service] 会话已存在，跳过重复写入: {executable_name}")
        return existing

    summary = db.query(AppUsageSummary).filter(
        AppUsageSummary.application_id == watched_app.id
    ).first()
    if not summary:
        summary = AppUsageSummary(
            application_id=watched_app.id,
        )
        db.add(summary)
        db.flush()

    # 2. 计算本次会话的总时长和总焦点时长
    total_lifetime = round((end_time - start_time).total_seconds())
    total_focus_time = round(sum(iv["focus_duration_seconds"] for iv in focus_intervals))
    # 防御异常时钟/重叠区间：焦点时长不得超过总时长，否则会触发
    # ck_summary_focus_lte_lifetime，导致整段会话被丢进失败队列直至死信。
    total_focus_time = max(0, min(total_focus_time, total_lifetime))
    if total_lifetime <= 1:
        print(f"[Tracking Service] 会话时长过短 ({total_lifetime}s)，已忽略。")
        return

    # 3. 创建一条新的"会话"记录 (ProcessSession)
    session_kwargs = {
        "summary": summary,
        "origin_device_id": get_device_id(),
        "process_name": executable_name,
        "session_start_time": start_time,
        "session_end_time": end_time,
        "total_lifetime_seconds": total_lifetime,
        "total_focus_seconds": total_focus_time,
    }
    if session_uid:
        session_kwargs["session_uid"] = session_uid
    new_session = ProcessSession(**session_kwargs)
    db.add(new_session)
    print(f"[Tracking Service] -> 已创建会话记录: {start_time.strftime('%H:%M:%S')} - {end_time.strftime('%H:%M:%S')}")

    # 4. 在"会话"下为每个焦点区间创建"焦点活动"记录 (FocusActivity)
    if not focus_intervals:
        print("[Tracking Service] -> 该会话没有检测到焦点活动。")
    else:
        print(f"[Tracking Service] -> 该会话检测到 {len(focus_intervals)} 个焦点区间活动...")
        for iv in focus_intervals:
            focus_seconds_int = int(iv["focus_duration_seconds"])
            if focus_seconds_int > 0:
                activity = FocusActivity(
                    session=new_session,
                    window_title=iv["window_title"],
                    focus_start_time=iv.get("focus_start_time"),
                    focus_end_time=iv.get("focus_end_time"),
                    focus_duration_seconds=focus_seconds_int
                )
                db.add(activity)
                print(f"[Tracking Service]     - 焦点活动: '{iv['window_title']}' ({focus_seconds_int}s)")

    affected_dates = set()
    day = start_time.date()
    while day <= end_time.date():
        affected_dates.add(day)
        day += datetime.timedelta(days=1)

    # 5. 派生统计统一重算（区间并集，避免与其它设备重叠时重复累计）
    try:
        db.flush()
        rebuild_app_usage(db, [watched_app.id], dates=sorted(affected_dates))
        db.commit()
        print(f"[Tracking Service] 数据库更新成功！")
        try:
            from core.stats import clear_distinct_cache
            clear_distinct_cache()
        except Exception:
            pass
    except Exception as e:
        print(f"[Tracking Service] 数据库提交失败: {e}")
        db.rollback()
        raise
