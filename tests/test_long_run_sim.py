"""模拟长跑：假时钟推进 24 小时，验证专注累计/跨天分片/检查点规模。

不依赖真实时间，几秒内完成；能覆盖逻辑漂移，但不能替代真机泄漏测试。
"""
import _common  # noqa: F401

import datetime
import json
import sys
import time
import tracemalloc

from PySide6.QtWidgets import QApplication

import core.monitor as monitor
from core.monitor import ActiveSession, GlobalMonitorWorker
from db.database import SessionLocal
from db.models import (
    AppDailyUsage, AppUsageSummary, FocusActivity, ProcessSession, WatchedApplication,
)
from util.path import normalize_exe_path

app = QApplication.instance() or QApplication(sys.argv)
_common.ensure_db()

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


_REAL_DATETIME = datetime.datetime
_REAL_TIMEDELTA = datetime.timedelta
_REAL_DATE = datetime.date


class FakeClock:
    current = _REAL_DATETIME(2026, 1, 1, 8, 0, 0)

    @classmethod
    def now(cls):
        return cls.current

    @classmethod
    def advance(cls, seconds):
        cls.current += _REAL_TIMEDELTA(seconds=seconds)


class FakeDateTimeModule:
    datetime = FakeClock
    timedelta = _REAL_TIMEDELTA
    date = _REAL_DATE


class FakeSettings:
    def get(self, key, default=None):
        return 0


# 只替换监控循环用到的外部输入，保留真实的会话累计/检查点逻辑。
monitor.datetime = FakeDateTimeModule
monitor.Settings = lambda: FakeSettings()
monitor.win32gui.GetForegroundWindow = lambda: 100
monitor.win32process.GetWindowThreadProcessId = lambda hwnd: (1, 4242)
title = {"value": "窗口-0"}
monitor.win32gui.GetWindowText = lambda hwnd: title["value"]

exe_path = normalize_exe_path(r"c:\test\soak\soak.exe")
worker = GlobalMonitorWorker([])
session = ActiveSession("soak.exe", exe_path, FakeClock.now())
worker._active_sessions[exe_path] = session
worker._pid_to_path[4242] = exe_path

tracemalloc.start()
base_mem = tracemalloc.get_traced_memory()[0]
started = time.perf_counter()

for i in range(86400):
    if i and i % 3600 == 0:
        title["value"] = f"窗口-{i // 3600}"
    worker._check_focus_nonblocking(delta_seconds=1.0)
    FakeClock.advance(1)

elapsed = time.perf_counter() - started
mem_growth = tracemalloc.get_traced_memory()[0] - base_mem
tracemalloc.stop()

check("24 小时累计专注 86400 秒", session.focus_seconds == 86400)

# 检查点序列化内部用 isinstance(..., datetime.datetime) 判断，
# 这里临时恢复真实模块，避免假时钟类型影响序列化。
monitor.datetime = datetime
snap_list = worker._checkpoint_snapshot()
monitor.datetime = FakeDateTimeModule

check("检查点只有 1 个活跃会话", len(snap_list) == 1)

snap = snap_list[0]
check("检查点保留活动会话 UID", snap.get("session_uid") == session.session_uid)
check("检查点保留 23 段已闭合区间 + 1 段进行中",
      len(snap["focus_intervals"]) == 23 and snap["open_focus_title"] == "窗口-23")
check("检查点体积不随运行时长膨胀",
      len(json.dumps(snap, ensure_ascii=False).encode("utf-8")) < 16384)
check("24 小时模拟在 20 秒内完成", elapsed < 20.0)
check("24 小时模拟内存增长 < 8MB", mem_growth < 8 * 1024 * 1024)

statuses = []
worker.status_updated.connect(lambda data: statuses.append(data))
worker._emit_status()
check("状态数据带活动会话 UID",
      bool(statuses) and statuses[-1][exe_path].get("session_uid") == session.session_uid)

worker._save_session(session)

db = SessionLocal()
try:
    watched = db.query(WatchedApplication).filter_by(executable_path=exe_path).first()
    summary = db.query(AppUsageSummary).filter_by(application_id=watched.id).first()
    daily = db.query(AppDailyUsage).filter_by(application_id=watched.id) \
        .order_by(AppDailyUsage.date).all()
    saved_session = db.query(ProcessSession).filter_by(summary_id=summary.id).first()
    activities = db.query(FocusActivity).join(
        ProcessSession, FocusActivity.session_id == ProcessSession.id
    ).filter(ProcessSession.summary_id == summary.id).count()
    lifetimes = [r.lifetime_seconds for r in daily]
    focuses = [r.focus_seconds for r in daily]
finally:
    db.close()

check("会话总时长 24 小时", summary.total_lifetime_seconds == 86400)
check("会话总专注 24 小时", summary.total_focus_time_seconds == 86400)
check("跨午夜拆为 2 天", [r.date for r in daily] == [
    datetime.date(2026, 1, 1), datetime.date(2026, 1, 2)])
check("跨天时长按 16h/8h 拆分", lifetimes == [57600, 28800])
check("跨天专注按时长比例拆分", focuses == [57600, 28800])
check("日统计总和与会话一致",
      sum(lifetimes) == 86400 and sum(focuses) == 86400)
check("24 段焦点区间全部落库", activities == 24)
check("入库会话沿用活动会话 UID",
      saved_session is not None and saved_session.session_uid == session.session_uid)

print(f"[INFO] 模拟耗时 {elapsed:.2f}s，内存增长 {mem_growth / 1024 / 1024:.2f}MB")
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
