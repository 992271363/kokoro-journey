"""多线程并发写入：每个线程独立会话，校验 WAL/忙等待、行数与汇总一致。"""
import _common  # noqa: F401

import datetime
import sys
import threading

from sqlalchemy import text

from core.tracker import record_process_session
from db.database import SessionLocal, engine
from db.models import (
    AppDailyUsage, AppUsageSummary, FocusActivity, ProcessSession, WatchedApplication,
)
from util.path import normalize_exe_path

_common.ensure_db()

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


N_APPS = 6
SESSIONS_PER_APP = 4
SESSION_SECONDS = 3600
FOCUS_SECONDS = 1800

barrier = threading.Barrier(N_APPS + 1)
errors = []
reader_errors = []


def writer(index):
    path = normalize_exe_path(rf"c:\test\concurrency\app{index}.exe")
    db = SessionLocal()
    try:
        barrier.wait(timeout=20)
        for k in range(SESSIONS_PER_APP):
            start = datetime.datetime(2026, 5, 1 + index, 9 + k * 2, 0)
            end = start + datetime.timedelta(seconds=SESSION_SECONDS)
            record_process_session(
                db,
                path,
                f"app{index}.exe",
                start,
                end,
                [{
                    "window_title": f"title-{k}",
                    "focus_start_time": start,
                    "focus_end_time": start + datetime.timedelta(seconds=FOCUS_SECONDS),
                    "focus_duration_seconds": FOCUS_SECONDS,
                }],
            )
    except Exception as exc:
        errors.append((index, repr(exc)))
    finally:
        db.close()


def reader():
    db = SessionLocal()
    try:
        barrier.wait(timeout=20)
        for _ in range(60):
            db.query(ProcessSession.id).count()
    except Exception as exc:
        reader_errors.append(repr(exc))
    finally:
        db.close()


threads = [threading.Thread(target=writer, args=(i,)) for i in range(N_APPS)]
reader_thread = threading.Thread(target=reader)
for t in threads:
    t.start()
reader_thread.start()
for t in threads:
    t.join(timeout=120)
reader_thread.join(timeout=120)

check("写入线程全部完成", all(not t.is_alive() for t in threads))
check("写入无异常", errors == [])
check("并发读取无异常", reader_errors == [])

db = SessionLocal()
try:
    check("WAL 模式已启用", db.execute(text("PRAGMA journal_mode")).scalar() == "wal")

    app_count = db.query(WatchedApplication).filter(
        WatchedApplication.executable_path.like(r"c:\test\concurrency\%")
    ).count()
    session_count = db.query(ProcessSession).join(
        AppUsageSummary, ProcessSession.summary_id == AppUsageSummary.id
    ).join(
        WatchedApplication, AppUsageSummary.application_id == WatchedApplication.id
    ).filter(WatchedApplication.executable_path.like(r"c:\test\concurrency\%")).count()
    activity_count = db.query(FocusActivity).join(
        ProcessSession, FocusActivity.session_id == ProcessSession.id
    ).join(
        AppUsageSummary, ProcessSession.summary_id == AppUsageSummary.id
    ).join(
        WatchedApplication, AppUsageSummary.application_id == WatchedApplication.id
    ).filter(WatchedApplication.executable_path.like(r"c:\test\concurrency\%")).count()

    check("应用数正确", app_count == N_APPS)
    check("会话数正确", session_count == N_APPS * SESSIONS_PER_APP)
    check("焦点活动数正确", activity_count == N_APPS * SESSIONS_PER_APP)

    summaries = db.query(AppUsageSummary).join(
        WatchedApplication, AppUsageSummary.application_id == WatchedApplication.id
    ).filter(WatchedApplication.executable_path.like(r"c:\test\concurrency\%")).all()
    expected_life = SESSIONS_PER_APP * SESSION_SECONDS
    expected_focus = SESSIONS_PER_APP * FOCUS_SECONDS
    check("每个应用汇总时长正确",
          len(summaries) == N_APPS and all(
              s.total_lifetime_seconds == expected_life
              and s.total_focus_time_seconds == expected_focus for s in summaries))

    daily = db.query(AppDailyUsage).join(
        WatchedApplication, AppDailyUsage.application_id == WatchedApplication.id
    ).filter(WatchedApplication.executable_path.like(r"c:\test\concurrency\%")).all()
    check("每个应用一行日统计", len(daily) == N_APPS)
    check("日统计时长正确", all(
        r.lifetime_seconds == expected_life and r.focus_seconds == expected_focus
        for r in daily))
    check("日统计总和与汇总一致",
          sum(r.lifetime_seconds for r in daily) == sum(
              s.total_lifetime_seconds for s in summaries))
finally:
    db.close()

engine.dispose()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
