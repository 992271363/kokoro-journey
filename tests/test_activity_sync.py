"""活动同步：区间并集、远端会话合并、游标拉取。"""
import _common  # noqa: F401

import datetime
import sys

import core.sync as sync
from core.daily_rebuild import rebuild_app_usage
from core.sync_merge import merge_remote_session
from db.database import SessionLocal
from db.models import (
    AppUsageSummary, FocusActivity, ProcessSession, WatchedApplication,
    generate_uid,
)
from util.path import normalize_exe_path

_common.ensure_db()

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def make_app(name):
    path = normalize_exe_path(rf"c:\test\activity_sync\{name}.exe")
    db = SessionLocal()
    try:
        app = WatchedApplication(executable_name=f"{name}.exe",
                                 executable_path=path,
                                 launch_path=path)
        db.add(app)
        db.flush()
        db.add(AppUsageSummary(application_id=app.id))
        db.commit()
        return app.id
    finally:
        db.close()


def add_session(app_id, start, end, activities=(), session_uid=None):
    db = SessionLocal()
    try:
        summary = db.query(AppUsageSummary).filter_by(application_id=app_id).one()
        lifetime = int((end - start).total_seconds())
        focus = sum(max(0, int((fe - fs).total_seconds())) for fs, fe in activities)
        session = ProcessSession(
            summary_id=summary.id,
            session_uid=session_uid or generate_uid(),
            process_name="activity.exe",
            session_start_time=start,
            session_end_time=end,
            total_lifetime_seconds=lifetime,
            total_focus_seconds=min(focus, lifetime),
        )
        db.add(session)
        db.flush()
        for fstart, fend in activities:
            db.add(FocusActivity(
                session_id=session.id,
                window_title="win",
                focus_start_time=fstart,
                focus_end_time=fend,
                focus_duration_seconds=int((fend - fstart).total_seconds()),
            ))
        db.commit()
        return session.id
    finally:
        db.close()


def daily(app_id):
    from db.models import AppDailyUsage
    db = SessionLocal()
    try:
        row = db.query(AppDailyUsage).filter_by(application_id=app_id).one()
        return int(row.lifetime_seconds), int(row.focus_seconds)
    finally:
        db.close()


# --- 1) 重叠会话/焦点按并集统计 ---
union_app = make_app("union")
add_session(
    union_app,
    datetime.datetime(2026, 5, 1, 10, 0),
    datetime.datetime(2026, 5, 1, 11, 0),
    [(datetime.datetime(2026, 5, 1, 10, 0),
      datetime.datetime(2026, 5, 1, 11, 0))],
)
add_session(
    union_app,
    datetime.datetime(2026, 5, 1, 10, 30),
    datetime.datetime(2026, 5, 1, 11, 30),
    [(datetime.datetime(2026, 5, 1, 10, 15),
      datetime.datetime(2026, 5, 1, 10, 45))],
)
rebuild_app_usage(application_ids=[union_app])
check("重叠会话 lifetime 取并集", daily(union_app) == (5400, 3600))
db = SessionLocal()
try:
    summary = db.query(AppUsageSummary).filter_by(application_id=union_app).one()
    check("summary 与 daily 一致",
          summary.total_lifetime_seconds == 5400
          and summary.total_focus_time_seconds == 3600)
finally:
    db.close()


# --- 2) 远端会话按 uid 幂等合并 ---
def remote_dto(path, uid="remote-app-uid", session_uid="remote-session-uid",
               start="2026-05-02T10:00:00Z", end="2026-05-02T11:00:00Z",
               process_name="remote.exe"):
    return {
        "sessionUid": session_uid,
        "deviceId": "device-b",
        "uid": uid,
        "executableName": "remote.exe",
        "executablePath": path,
        "launchPath": path,
        "isWatched": True,
        "isProcessPathDifferent": False,
        "isPathExist": True,
        "launchWithLe": False,
        "processName": process_name,
        "sessionStartTime": start,
        "sessionEndTime": end,
        "totalLifetimeSeconds": 3600,
        "totalFocusSeconds": 1800,
        "activities": [{
            "windowTitle": "remote win",
            "focusStartTime": start,
            "focusEndTime": end,
            "focusDurationSeconds": 1800,
        }],
    }


merge_path = r"C:\Test\ActivitySync\remote.exe"
dto = remote_dto(merge_path)
db = SessionLocal()
try:
    first = merge_remote_session(db, dto)
    second = merge_remote_session(db, dto)
    db.commit()
    check("首次合并返回应用 id", first is not None)
    check("重复合并不重复写入", second is None)
finally:
    db.close()

db = SessionLocal()
try:
    app = db.query(WatchedApplication).filter_by(
        executable_path=normalize_exe_path(merge_path)).one()
    sessions = db.query(ProcessSession).join(AppUsageSummary).filter(
        AppUsageSummary.application_id == app.id).all()
    check("远端应用/会话各 1 条",
          len(sessions) == 1 and sessions[0].session_uid == "remote-session-uid")
    check("远端会话标记已同步并带设备", sessions[0].synced is True
          and sessions[0].origin_device_id == "device-b")
    expected = datetime.datetime(2026, 5, 2, 10, tzinfo=datetime.timezone.utc) \
        .astimezone().replace(tzinfo=None)
    check("UTC 转为本地 naive 时间",
          sessions[0].session_start_time == expected)
    check("焦点活动已合并",
          db.query(FocusActivity).filter_by(session_id=sessions[0].id).count() == 1)
finally:
    db.close()


# --- 3) 旧会话无 uid 时按自然键兜底 ---
legacy_app = make_app("legacy_merge")
local_start = datetime.datetime(2026, 5, 3, 10, 0)
local_uid = generate_uid()
add_session(legacy_app, local_start, local_start + datetime.timedelta(hours=1),
            session_uid=local_uid)
utc_start = local_start.astimezone(datetime.timezone.utc)
legacy_dto = remote_dto(
    r"C:\Test\activity_sync\legacy_merge.exe",
    uid="legacy-remote-app",
    session_uid="legacy-remote-session",
    start=utc_start.isoformat(),
    end=(utc_start + datetime.timedelta(hours=1)).isoformat(),
    process_name="activity.exe",
)
db = SessionLocal()
try:
    merge_remote_session(db, legacy_dto)
    db.commit()
finally:
    db.close()
db = SessionLocal()
try:
    rows = db.query(ProcessSession).join(AppUsageSummary).filter(
        AppUsageSummary.application_id == legacy_app).all()
    check("旧会话按自然键合并且不重复", len(rows) == 1)
    check("旧会话补写远端 uid", rows[0].session_uid == "legacy-remote-session")
finally:
    db.close()


# --- 4) 拉取游标：第一页合并，第二页从 cursor 继续 ---
pull_path = r"C:\Test\ActivitySync\pull.exe"
pull_dto = remote_dto(pull_path, uid="pull-app-uid",
                      session_uid="pull-session-uid")
calls = []


def fake_get(endpoint, token, params=None, timeout=30,
             on_auth_expired=None, device_id=None, token_manager=None):
    calls.append(dict(params or {}))
    after = int((params or {}).get("afterId") or 0)
    if after == 0:
        return True, {"sessions": [pull_dto], "nextCursor": 7,
                      "serverMaxCursor": 7, "hasMore": False}, 200
    return True, {"sessions": [], "nextCursor": after,
                  "serverMaxCursor": 7, "hasMore": False}, 200


orig_get = sync.get_data_from_api
sync.get_data_from_api = fake_get
try:
    result1 = sync.pull_sessions_from_server("tok", "pull-user")
    result2 = sync.pull_sessions_from_server("tok", "pull-user")
finally:
    sync.get_data_from_api = orig_get

check("首次拉取成功合并 1 条", result1 == ("ok", 1))
check("第二次从游标继续", result2 == ("ok", 0) and calls[-1].get("afterId") == 7)
check("拉取后游标已持久化", 7 == sync.sync_state.get_activity_cursor("pull-user"))

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
