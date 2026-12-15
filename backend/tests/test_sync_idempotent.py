"""后端同步幂等测试（SQLite，无需 MariaDB）。

验证：
  1. 同一 session 提交两次只落 1 条，summary 只累计一次；
  2. 不同 session_start_time 正常新增，并按区间并集重算；
  3. daily 兼容接口不再覆盖服务端统计；
  4. pull 接口按 cursor 返回增量。
"""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

BACKEND_API = Path(__file__).resolve().parents[1] / "api"
sys.path.insert(0, str(BACKEND_API))

import _common  # noqa: E402

os.environ.setdefault("SECRET_KEY", "test-secret-key")

import sqlalchemy  # noqa: E402

_real_create_engine = sqlalchemy.create_engine
_db_path = _common.tmpfile("kokoro_backend_test_", ".db")
_test_engine = _real_create_engine(
    f"sqlite:///{_db_path}", connect_args={"check_same_thread": False}
)
sqlalchemy.create_engine = lambda *a, **k: _test_engine

from app import database, models, schemas, main  # noqa: E402

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


session = database.SessionLocal()
user = models.User(username="tester", hashed_password="x")
session.add(user)
session.commit()


def make_dto(start, end, focus=30, title="win"):
    return schemas.SyncProcessSession(
        uid="uid-1",
        executable_name="app.exe",
        executable_path=r"c:\app.exe",
        process_name="app.exe",
        session_start_time=start,
        session_end_time=end,
        total_lifetime_seconds=int((end - start).total_seconds()),
        total_focus_seconds=focus,
        activities=[
            schemas.SyncFocusActivity(
                window_title=title,
                focus_start_time=start,
                focus_end_time=end,
                focus_duration_seconds=focus,
            )
        ],
    )


t0 = datetime(2026, 9, 13, 10, 0, 0, 123456)
dto0 = make_dto(t0, t0 + timedelta(minutes=1))

main.sync_sessions_from_client([dto0], db=session, current_user=user)
main.sync_sessions_from_client([dto0], db=session, current_user=user)
check("重复提交只产生 1 条 session",
      session.query(models.ServerProcessSession).count() == 1)
summary = session.query(models.ServerAppUsageSummary).first()
check("summary 只累计一次 lifetime", summary.total_lifetime_seconds == 60)
check("summary 只累计一次 focus", summary.total_focus_time_seconds == 60)
check("activities 未重复", session.query(models.ServerFocusActivity).count() == 1)
check("session_uid 已落库",
      session.query(models.ServerProcessSession).first().session_uid is not None)

t1 = t0 + timedelta(minutes=5)
dto1 = make_dto(t1, t1 + timedelta(minutes=1), focus=90)
main.sync_sessions_from_client([dto1], db=session, current_user=user)
check("不同 start 产生 2 条 session",
      session.query(models.ServerProcessSession).count() == 2)
summary = session.query(models.ServerAppUsageSummary).first()
check("summary 按区间并集累计 lifetime", summary.total_lifetime_seconds == 120)
check("summary 按区间并集累计 focus", summary.total_focus_time_seconds == 120)
check("first_seen_at 为最早会话",
      summary.first_seen_at is not None
      and summary.first_seen_at.replace(microsecond=0) == t0.replace(microsecond=0))
check("last_seen_start_at 为最晚会话",
      summary.last_seen_start_at is not None
      and summary.last_seen_start_at.replace(microsecond=0) == t1.replace(microsecond=0))

pull = main.pull_sessions_from_server(
    afterId=0, limit=200, db=session, current_user=user)
check("pull 返回 2 条会话", len(pull.sessions) == 2)
check("pull cursor 正确",
      pull.next_cursor == pull.server_max_cursor and pull.has_more is False)
check("pull 带出焦点活动", len(pull.sessions[0].activities) == 1)
pull2 = main.pull_sessions_from_server(
    afterId=pull.next_cursor, limit=200, db=session, current_user=user)
check("pull 增量不重复", len(pull2.sessions) == 0)

daily_dto = schemas.SyncAppDailyUsage(
    uid="uid-1",
    date=datetime(2026, 9, 13).date(),
    lifetime_seconds=100,
    focus_seconds=50,
)
main.sync_daily_from_client([daily_dto], current_user=user)
main.sync_daily_from_client([daily_dto], current_user=user)
daily = session.query(models.ServerAppDailyUsage).filter_by(
    date=datetime(2026, 9, 13).date()).one()
check("daily 兼容接口不覆盖服务端统计",
      daily.lifetime_seconds == 120 and daily.focus_seconds == 120)

batch_date = datetime(2026, 9, 14).date()
main.sync_daily_from_client([
    schemas.SyncAppDailyUsage(
        uid="uid-1", date=batch_date,
        lifetime_seconds=200, focus_seconds=100,
    ),
], current_user=user)
check("daily 兼容接口不新增派生行",
      session.query(models.ServerAppDailyUsage).filter_by(date=batch_date).count() == 0)

dto_le = schemas.SyncProcessSession(
    uid="uid-2",
    executable_name="le-app.exe",
    executable_path=r"c:\le-app.exe",
    process_name="le-app.exe",
    launch_with_le=True,
    session_start_time=t0 + timedelta(hours=1),
    session_end_time=t0 + timedelta(hours=1, minutes=1),
    total_lifetime_seconds=60,
    total_focus_seconds=30,
    activities=[],
)
main.sync_sessions_from_client([dto_le], db=session, current_user=user)
le_app = session.query(models.ServerWatchedApplication).filter_by(
    executable_path=r"c:\le-app.exe").first()
check("launch_with_le 落库为 True", le_app is not None and le_app.launch_with_le is True)
plain_app = session.query(models.ServerWatchedApplication).filter_by(
    executable_path=r"c:\app.exe").first()
check("未勾选默认为 False", plain_app is not None and not plain_app.launch_with_le)

session.close()
try:
    os.remove(_db_path)
except OSError:
    pass

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
