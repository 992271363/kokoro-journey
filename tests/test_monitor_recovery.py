"""失败恢复：死信、退避、队列写入、检查点与真实监控循环。"""
import _common  # noqa: F401

import datetime
import json
import os
import sys

from PySide6.QtCore import QThread
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import core.monitor as m
from db.database import SessionLocal
from db.models import AppUsageSummary, ProcessSession, WatchedApplication
from util.path import normalize_exe_path

app = QApplication.instance() or QApplication(sys.argv)
_common.ensure_db()

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def reset_files():
    for path in (m._FAILED_QUEUE_PATH, m._DEAD_QUEUE_PATH, m._CHECKPOINT_PATH):
        try:
            os.remove(path)
        except OSError:
            pass


def make_item(path, start, end, retry_count=0):
    return {
        "executable_path": path,
        "executable_name": os.path.basename(path),
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "focus_intervals": [],
        "retry_count": retry_count,
        "last_error": "boom",
        "failed_at": start.isoformat(),
    }


def totals(path):
    key = normalize_exe_path(path)
    db = SessionLocal()
    try:
        w = db.query(WatchedApplication).filter_by(executable_path=key).first()
        if not w:
            return None
        s = db.query(AppUsageSummary).filter_by(application_id=w.id).first()
        return (int(s.total_focus_time_seconds or 0),
                int(s.total_lifetime_seconds or 0))
    finally:
        db.close()


def session_count(path):
    key = normalize_exe_path(path)
    db = SessionLocal()
    try:
        return (
            db.query(ProcessSession)
            .join(AppUsageSummary)
            .join(WatchedApplication)
            .filter(WatchedApplication.executable_path == key)
            .count()
        )
    finally:
        db.close()


# ---- 1) 达到上限进入死信，不再 NameError ----
reset_files()
now = datetime.datetime(2026, 1, 2, 12, 0, 0)
dead_item = make_item("c:/test/dead.exe", now, now + datetime.timedelta(seconds=10),
                      retry_count=m._MAX_RETRIES)
m._save_failed_queue([dead_item])
success, remaining = m.retry_failed_sessions()
check("最大重试进入死信", success == 0 and remaining == 0)
check("死信文件包含会话", m.get_dead_letter_count() == 1)
check("主队列已清空", m.get_failed_queue_count() == 0)

# ---- 2) 死信手动恢复：原子、去重 ----
orig_save_failed = m._save_failed_queue
m._save_failed_queue = lambda q: False
check("主队列写失败时恢复返回 0", m.restore_dead_letter_sessions() == 0)
check("写失败时死信保留", m.get_dead_letter_count() == 1)
m._save_failed_queue = orig_save_failed
restored = m.restore_dead_letter_sessions()
check("死信恢复到主队列", restored == 1 and m.get_failed_queue_count() == 1
      and m.get_dead_letter_count() == 0)
check("重复恢复不重复入队", m.restore_dead_letter_sessions() == 0
      and m.get_failed_queue_count() == 1)

# ---- 3) 队列写入失败不误报成功 ----
reset_files()
m._save_failed_queue = lambda q: False
queued = m._enqueue_failed_session(
    "c:/test/writefail.exe", "writefail.exe", now,
    now + datetime.timedelta(seconds=10), [], "db down",
)
check("队列写失败返回 False", queued is False)
m._save_failed_queue = orig_save_failed

# ---- 4) 退避：未到期跳过，到期后成功 ----
reset_files()
clock = [now]
orig_now = m._now
m._now = lambda: clock[0]
m._enqueue_failed_session(
    "c:/test/backoff.exe", "backoff.exe", now,
    now + datetime.timedelta(seconds=10), [], "db down",
)
success, remaining = m.retry_failed_sessions()
check("未到重试时间则跳过", success == 0 and remaining == 1)
clock[0] = now + datetime.timedelta(seconds=31)
success, remaining = m.retry_failed_sessions()
check("到重试时间后成功", success == 1 and remaining == 0)
check("重试成功不重复累计", totals("c:/test/backoff.exe") == (0, 10))
m._now = orig_now

# ---- 5) 重试失败写回退避时间 ----
reset_files()
clock = [now]
m._now = lambda: clock[0]
m._enqueue_failed_session(
    "c:/test/backoff_fail.exe", "backoff_fail.exe", now,
    now + datetime.timedelta(seconds=10), [], "db down",
)
clock[0] = now + datetime.timedelta(seconds=31)
import db.database as database  # noqa: E402
orig_session = database.SessionLocal
database.SessionLocal = lambda: (_ for _ in ()).throw(RuntimeError("db down"))
try:
    success, remaining = m.retry_failed_sessions()
finally:
    database.SessionLocal = orig_session
items = m._load_failed_queue()
check("重试失败保留队列", success == 0 and remaining == 1 and len(items) == 1)
check("重试失败记录次数", items and items[0].get("retry_count") == 1)
check("重试失败设置下次时间", bool(items and items[0].get("next_retry_at")))
m._now = orig_now

# ---- 6) DB 写失败时监控会话进入失败队列并发信号 ----
reset_files()
failed_events = []
worker = m.GlobalMonitorWorker([])
worker.session_save_failed.connect(lambda name, err: failed_events.append(name))
session = m.ActiveSession("savefail.exe", normalize_exe_path("c:/test/savefail.exe"),
                          now - datetime.timedelta(seconds=20))
database.SessionLocal = lambda: (_ for _ in ()).throw(RuntimeError("db down"))
try:
    saved = worker._save_session(session)
finally:
    database.SessionLocal = orig_session
check("DB 失败但成功入队", saved is True and m.get_failed_queue_count() == 1)
check("DB 失败发出信号", failed_events == ["savefail.exe"])

# ---- 7) checkpoint 恢复 DB 失败时转入失败队列 ----
reset_files()
checkpoint_item = {
    "executable_path": "c:/test/crash_queue.exe",
    "executable_name": "crash_queue.exe",
    "start_time": (now - datetime.timedelta(seconds=20)).isoformat(),
    "checkpoint_at": now.isoformat(),
    "focus_intervals": [],
}
os.makedirs(os.path.dirname(m._CHECKPOINT_PATH), exist_ok=True)
with open(m._CHECKPOINT_PATH, "w", encoding="utf-8") as f:
    json.dump([checkpoint_item], f)
database.SessionLocal = lambda: (_ for _ in ()).throw(RuntimeError("db down"))
try:
    n = m.restore_crashed_sessions()
finally:
    database.SessionLocal = orig_session
check("checkpoint DB 失败转入队列", n == 0 and m.get_failed_queue_count() == 1)
check("checkpoint 已处理并清理", not os.path.exists(m._CHECKPOINT_PATH))

# ---- 8) checkpoint 与队列都写失败时保留 checkpoint ----
reset_files()
with open(m._CHECKPOINT_PATH, "w", encoding="utf-8") as f:
    json.dump([checkpoint_item], f)
database.SessionLocal = lambda: (_ for _ in ()).throw(RuntimeError("db down"))
m._save_failed_queue = lambda q: False
try:
    n = m.restore_crashed_sessions()
finally:
    database.SessionLocal = orig_session
    m._save_failed_queue = orig_save_failed
check("队列写失败时保留 checkpoint", n == 0 and os.path.exists(m._CHECKPOINT_PATH))

# ---- 9) record_process_session 幂等去重 ----
dedupe_path = "c:/test/dedupe.exe"
start = now - datetime.timedelta(seconds=10)
end = now
from core.tracker import record_process_session  # noqa: E402

db = SessionLocal()
try:
    record_process_session(db, dedupe_path, "dedupe.exe", start, end, [])
    record_process_session(db, dedupe_path, "dedupe.exe", start, end, [])
finally:
    db.close()
check("重复写入只保留一条会话", session_count(dedupe_path) == 1)
check("重复写入只累计一次", totals(dedupe_path) == (0, 10))

# ---- 10) 真实监控线程启动/停止 ----
orig_iter = m.psutil.process_iter
orig_idle = m.get_system_idle_seconds
m.psutil.process_iter = lambda attrs=None: []
m.get_system_idle_seconds = lambda: 0.0
thread = QThread()
run_worker = m.GlobalMonitorWorker([])
run_worker.moveToThread(thread)
statuses = []
finished = []
run_worker.status_updated.connect(lambda d: statuses.append(d))
run_worker.finished.connect(lambda: finished.append(True))
thread.started.connect(run_worker.run)
run_worker.finished.connect(thread.quit)
thread.start()
try:
    QTest.qWait(1200)
    run_worker.stop()
    thread.wait(4000)
    app.processEvents()
finally:
    m.psutil.process_iter = orig_iter
    m.get_system_idle_seconds = orig_idle
check("真实监控循环发出状态", len(statuses) > 0)
check("真实监控循环可停止", bool(finished) and not thread.isRunning())

reset_files()
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
