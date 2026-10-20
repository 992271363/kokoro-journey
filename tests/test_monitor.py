"""核心监控：会话落库 / 取消监控不丢数据 / 失败队列抗损坏。"""
import _common  # noqa: F401

import datetime
import glob
import json
import os
import psutil
import sys

from PySide6.QtWidgets import QApplication

from core.monitor import (GlobalMonitorWorker, ActiveSession,
                          _FAILED_QUEUE_PATH, _CHECKPOINT_PATH,
                          _load_failed_queue, _save_failed_queue,
                          restore_crashed_sessions)
from db.database import SessionLocal
from db.models import AppUsageSummary, WatchedApplication
from util.path import normalize_exe_path

app = QApplication.instance() or QApplication(sys.argv)
_common.ensure_db()

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def totals(path):
    key = normalize_exe_path(path)
    db = SessionLocal()
    try:
        w = db.query(WatchedApplication).filter(
            WatchedApplication.executable_path == key).first()
        if not w:
            return None
        s = db.query(AppUsageSummary).filter(
            AppUsageSummary.application_id == w.id).first()
        if not s:
            return (0, 0)
        return (int(s.total_focus_time_seconds or 0),
                int(s.total_lifetime_seconds or 0))
    finally:
        db.close()


def make_session(path, name, age_seconds, open_focus_seconds=None):
    now = datetime.datetime.now()
    s = ActiveSession(name, normalize_exe_path(path),
                      now - datetime.timedelta(seconds=age_seconds))
    if open_focus_seconds is not None:
        s._current_focus_title = "窗口标题"
        s._current_focus_start = now - datetime.timedelta(seconds=open_focus_seconds)
    return s


# ---- 1) 进程关闭时，仍在进行的焦点区间也要落库 ----
w = GlobalMonitorWorker([])
w._save_session(make_session("c:/test/close.exe", "close.exe", 64, open_focus_seconds=60))
t = totals("c:/test/close.exe")
check("会话已入库", t is not None)
check("最后一段焦点未丢失（约 60s）", t is not None and 55 <= t[0] <= 62)
check("会话时长约 64s", t is not None and 60 <= t[1] <= 67)

# ---- 2) 取消监控（force_stop_tracking）也要落库 ----
path_force = "c:/test/forced.exe"
w2 = GlobalMonitorWorker([(path_force, "forced.exe")])
key = normalize_exe_path(path_force)
w2._active_sessions[key] = make_session(path_force, "forced.exe", 30, open_focus_seconds=25)
w2.force_stop_tracking(path_force)
check("取消监控后不再保留活跃会话", key not in w2._active_sessions)
t = totals(path_force)
check("取消监控的会话已落库", t is not None and t[1] >= 25)

# ---- 3) 失败队列：损坏文件被隔离，不会被静默覆盖 ----
os.makedirs(os.path.dirname(_FAILED_QUEUE_PATH), exist_ok=True)
_qbase, _qext = os.path.splitext(_FAILED_QUEUE_PATH)
for old in glob.glob(f"{_qbase}.corrupt-*{_qext}"):
    os.remove(old)
with open(_FAILED_QUEUE_PATH, "w", encoding="utf-8") as f:
    f.write("{ this is not json")

check("损坏队列读取返回空列表", _load_failed_queue() == [])
quarantined = glob.glob(f"{_qbase}.corrupt-*{_qext}")
check("损坏队列被隔离保留", len(quarantined) == 1 and os.path.exists(quarantined[0]))
check("原队列文件已让位（可重建）", not os.path.exists(_FAILED_QUEUE_PATH))

_save_failed_queue([{"executable_name": "x"}])
with open(_FAILED_QUEUE_PATH, "r", encoding="utf-8") as f:
    check("隔离后可写入新队列", json.load(f) == [{"executable_name": "x"}])
check("原子写入不留临时文件",
      not glob.glob(f"{_FAILED_QUEUE_PATH}.*.tmp"))

# ---- 4) 焦点时长超过会话时长时被钳制，不触发 CHECK 约束 ----
from core.tracker import record_process_session  # noqa: E402

db = SessionLocal()
clamp_ok = True
try:
    now = datetime.datetime.now()
    record_process_session(
        db, "c:/test/clamp.exe", "clamp.exe",
        now - datetime.timedelta(seconds=10), now,
        [{"window_title": "w",
          "focus_start_time": now - datetime.timedelta(seconds=30),
          "focus_end_time": now,
          "focus_duration_seconds": 30}],
    )
except Exception as e:  # 约束冲突会在这里暴露
    clamp_ok = False
    print(f"clamp error: {e}")
finally:
    db.close()
check("焦点超过总时长时不触发约束", clamp_ok)
t = totals("c:/test/clamp.exe")
check("钳制后 focus 不超过 lifetime", t is not None and t[0] == t[1] == 10)

# ---- 5) 崩溃检查点：异常退出后进行中会话可补录 ----
w3 = GlobalMonitorWorker([])
w3._active_sessions[normalize_exe_path("c:/test/crash.exe")] = make_session(
    "c:/test/crash.exe", "crash.exe", 20, open_focus_seconds=18)
w3._write_checkpoint()
check("进行中会话检查点已写入", os.path.exists(_CHECKPOINT_PATH))
n_restored = restore_crashed_sessions()
check("崩溃残留会话被补录", n_restored == 1)
t = totals("c:/test/crash.exe")
check("补录内容正确（运行约 20s）", t is not None and t[1] >= 18)
check("补录后检查点已清理", not os.path.exists(_CHECKPOINT_PATH))

# ---- 6) PID 缓存清理 + 单调时钟（回拨/睡眠） ----
w4 = GlobalMonitorWorker([("c:/test/keep.exe", "keep.exe")])
w4._pid_to_path[999999] = normalize_exe_path("c:/test/dead.exe")


class _FakeProc:
    def __init__(self, pid, exe):
        self.info = {"pid": pid, "name": "keep.exe", "exe": exe}


_orig_iter = psutil.process_iter
psutil.process_iter = lambda attrs=None: [_FakeProc(1234, "c:/test/keep.exe")]
try:
    w4._check_processes_lifecycle_nonblocking()
finally:
    psutil.process_iter = _orig_iter
check("已退出进程的 pid 缓存被清理", 999999 not in w4._pid_to_path)
check("存活进程的 pid 缓存保留",
      w4._pid_to_path.get(1234) == normalize_exe_path("c:/test/keep.exe"))
check("时钟回拨不产生负增量", GlobalMonitorWorker._tick_delta(100.0, 90.0) == 0.0)
check("睡眠唤醒的增量被钳制到 5s", GlobalMonitorWorker._tick_delta(0.0, 1000.0) == 5.0)

# ---- 7) 空闲检测可用（Windows API） ----
from util.idle import get_system_idle_seconds

v = get_system_idle_seconds()
check("空闲秒数为非负浮点", isinstance(v, float) and v >= 0.0)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
