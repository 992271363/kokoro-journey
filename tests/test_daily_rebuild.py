"""日统计重建：跨午夜拆分、焦点钳制、遗留行保留、应用范围过滤。"""
import _common  # noqa: F401

import datetime
import sys

from core.daily_rebuild import rebuild_app_daily_usage
from db.database import SessionLocal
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


def make_app(name):
    path = normalize_exe_path(rf"c:\test\rebuild\{name}.exe")
    db = SessionLocal()
    try:
        app = WatchedApplication(executable_path=path, executable_name=f"{name}.exe")
        db.add(app)
        db.flush()
        db.add(AppUsageSummary(application_id=app.id))
        db.commit()
        return app.id
    finally:
        db.close()


def add_session(app_id, start, end, activities=()):
    db = SessionLocal()
    try:
        summary = db.query(AppUsageSummary).filter_by(application_id=app_id).first()
        lifetime = int((end - start).total_seconds())
        focus = sum(a[2] for a in activities)
        session = ProcessSession(
            summary_id=summary.id,
            process_name="rebuild.exe",
            session_start_time=start,
            session_end_time=end,
            total_lifetime_seconds=lifetime,
            total_focus_seconds=min(focus, lifetime),
        )
        db.add(session)
        db.flush()
        for fstart, fend, secs in activities:
            db.add(FocusActivity(
                session_id=session.id,
                window_title="test",
                focus_start_time=fstart,
                focus_end_time=fend,
                focus_duration_seconds=secs,
            ))
        db.commit()
    finally:
        db.close()


def add_legacy_row(app_id, day, life, focus):
    db = SessionLocal()
    try:
        db.add(AppDailyUsage(application_id=app_id, date=day,
                             lifetime_seconds=life, focus_seconds=focus))
        db.commit()
    finally:
        db.close()


def daily_rows(app_id):
    db = SessionLocal()
    try:
        rows = db.query(AppDailyUsage).filter_by(application_id=app_id) \
            .order_by(AppDailyUsage.date).all()
        return [(r.date, int(r.lifetime_seconds or 0), int(r.focus_seconds or 0))
                for r in rows]
    finally:
        db.close()


d1, d2 = datetime.date(2026, 1, 1), datetime.date(2026, 1, 2)
cross = make_app("cross")
add_session(
    cross,
    datetime.datetime(2026, 1, 1, 23, 0),
    datetime.datetime(2026, 1, 2, 1, 0),
    [(datetime.datetime(2026, 1, 1, 23, 30),
      datetime.datetime(2026, 1, 2, 0, 30), 3600)],
)
res = rebuild_app_daily_usage(application_ids=[cross])
check("跨午夜：拆成两行", res["written"] == 2)
check("跨午夜：会话时长按天拆分", daily_rows(cross) == [(d1, 3600, 1800), (d2, 3600, 1800)])
check("跨午夜：返回汇总正确",
      res["lifetime_seconds"] == 7200 and res["focus_seconds"] == 3600)
check("跨午夜：无遗留行", res["legacy_kept"] == 0 and res["deleted"] == 0)

clamp = make_app("clamp")
add_session(
    clamp,
    datetime.datetime(2026, 2, 1, 10, 0),
    datetime.datetime(2026, 2, 1, 11, 0),
    [(datetime.datetime(2026, 2, 1, 10, 0),
      datetime.datetime(2026, 2, 1, 12, 0), 7200)],
)
res = rebuild_app_daily_usage(application_ids=[clamp])
check("焦点超过会话时长被钳制", res["focus_clamped"] == 3600 and res["focus_seconds"] == 3600)
check("钳制后行内焦点=会话时长",
      daily_rows(clamp) == [(datetime.date(2026, 2, 1), 3600, 3600)])

legacy = make_app("legacy")
add_legacy_row(legacy, datetime.date(2020, 5, 5), 500, 200)
res = rebuild_app_daily_usage(application_ids=[legacy])
check("遗留行默认保留", res["legacy_kept"] == 1 and res["written"] == 0)
check("遗留行内容未变", daily_rows(legacy) == [(datetime.date(2020, 5, 5), 500, 200)])
check("遗留行时长计入统计",
      res["legacy_lifetime_seconds"] == 500 and res["legacy_focus_seconds"] == 200)
res = rebuild_app_daily_usage(application_ids=[legacy], keep_legacy=False)
check("keep_legacy=False 删除遗留行", res["deleted"] == 1 and daily_rows(legacy) == [])

scoped_a = make_app("scoped_a")
scoped_b = make_app("scoped_b")
for app_id in (scoped_a, scoped_b):
    add_session(
        app_id,
        datetime.datetime(2026, 3, 1, 9, 0),
        datetime.datetime(2026, 3, 1, 10, 0),
        [(datetime.datetime(2026, 3, 1, 9, 0),
          datetime.datetime(2026, 3, 1, 9, 30), 1800)],
    )
rebuild_app_daily_usage(application_ids=[scoped_a])
check("范围重建：目标应用已写入", len(daily_rows(scoped_a)) == 1)
check("范围重建：其他应用不受影响", daily_rows(scoped_b) == [])

no_times = make_app("no_times")
add_session(
    no_times,
    datetime.datetime(2026, 4, 1, 8, 0),
    datetime.datetime(2026, 4, 1, 9, 0),
    [(None, None, 600)],
)
rebuild_app_daily_usage(application_ids=[no_times])
check("无起止时间的旧焦点记到会话日期",
      daily_rows(no_times) == [(datetime.date(2026, 4, 1), 3600, 600)])

check("空应用列表不做任何事", rebuild_app_daily_usage(application_ids=[])["written"] == 0)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
