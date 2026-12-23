import os
import json
import psutil
import datetime
import threading
import time
import uuid
import win32gui
import win32process
from PySide6.QtCore import QObject, Signal, QMutex, QMutexLocker
from typing import List, Dict, TypedDict
from util.path import normalize_exe_path
from util.path import get_data_dir
from util.idle import get_system_idle_seconds
from util.config import Settings

# --- 失败队列文件路径 ---
_FAILED_QUEUE_DIR = get_data_dir()
os.makedirs(_FAILED_QUEUE_DIR, exist_ok=True)
_FAILED_QUEUE_PATH = os.path.join(_FAILED_QUEUE_DIR, "failed_sessions.json")
_DEAD_QUEUE_PATH = os.path.join(_FAILED_QUEUE_DIR, "failed_sessions_dead.json")
# 进行中会话的检查点：崩溃/断电后下次启动据此补录，避免整段会话丢失。
_CHECKPOINT_PATH = os.path.join(_FAILED_QUEUE_DIR, "active_sessions_checkpoint.json")
_CHECKPOINT_INTERVAL_TICKS = 30   # run() 每秒一个 tick，约 30s 落一次
_CHECKPOINT_LOCK = threading.Lock()
_MAX_RETRIES = 10
_RETRY_BASE_DELAY_SECONDS = 30
_RETRY_MAX_DELAY_SECONDS = 6 * 60 * 60


def _now() -> datetime.datetime:
    return datetime.datetime.now()


def _retry_delay_seconds(retry_count: int) -> int:
    exponent = max(1, int(retry_count)) - 1
    return min(_RETRY_BASE_DELAY_SECONDS * (2 ** exponent),
               _RETRY_MAX_DELAY_SECONDS)


def _session_key(item: dict) -> tuple:
    return (
        normalize_exe_path(str(item.get("executable_path", ""))),
        str(item.get("start_time", "")),
        str(item.get("end_time", "")),
    )


def _atomic_write_json(path: str, data) -> None:
    """先写临时文件再原子替换，避免崩溃/断电留下半截 JSON。"""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _quarantine_corrupt(path: str, err: Exception) -> None:
    """把损坏的队列文件改名保留，避免随后写入把旧数据彻底抹掉。"""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base, ext = os.path.splitext(path)
    dest = f"{base}.corrupt-{stamp}{ext}"
    try:
        os.replace(path, dest)
        print(f"[Failed Queue] 队列文件损坏，已备份到 {dest}: {err}")
    except Exception as e:
        print(f"[Failed Queue] 队列文件损坏且备份失败（保留原文件）: {e}")


def _load_json_list(path: str) -> List[dict]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("队列根节点不是数组")
        return data
    except Exception as e:
        _quarantine_corrupt(path, e)
        return []


def _load_failed_queue() -> List[dict]:
    return _load_json_list(_FAILED_QUEUE_PATH)


def _save_failed_queue(queue: List[dict]) -> bool:
    try:
        _atomic_write_json(_FAILED_QUEUE_PATH, queue)
        return True
    except Exception as e:
        print(f"[Failed Queue] 写入队列文件失败: {e}")
        return False


def _load_dead_queue() -> List[dict]:
    return _load_json_list(_DEAD_QUEUE_PATH)


def _save_dead_queue(queue: List[dict]) -> bool:
    try:
        _atomic_write_json(_DEAD_QUEUE_PATH, queue)
        return True
    except Exception as e:
        print(f"[Failed Queue] 写入死信文件失败: {e}")
        return False


def _remove_checkpoint() -> None:
    try:
        if os.path.exists(_CHECKPOINT_PATH):
            os.remove(_CHECKPOINT_PATH)
    except Exception:
        pass


def _as_datetime(value):
    if isinstance(value, datetime.datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.datetime.fromisoformat(value)
        except Exception:
            return None
    return None


def _serialize_intervals(intervals) -> list:
    out = []
    for iv in intervals or []:
        st = iv.get("focus_start_time")
        en = iv.get("focus_end_time")
        out.append({
            "window_title": iv.get("window_title"),
            "focus_start_time": st.isoformat() if isinstance(st, datetime.datetime) else st,
            "focus_end_time": en.isoformat() if isinstance(en, datetime.datetime) else en,
            "focus_duration_seconds": iv.get("focus_duration_seconds"),
        })
    return out


def restore_crashed_sessions() -> int:
    """把上次异常退出时留下的进行中会话补录进库，返回恢复条数。

    正常退出时检查点会被删除，因此这里只会拿到真正的“崩溃残留”。
    """
    data = _load_json_list(_CHECKPOINT_PATH)
    if not data:
        _remove_checkpoint()
        return 0

    from db.database import SessionLocal
    from core.tracker import record_process_session

    restored = 0
    unhandled = []
    for item in data:
        start = None
        end = None
        intervals = []
        try:
            start = _as_datetime(item.get("start_time"))
            end = _as_datetime(item.get("checkpoint_at"))
            if not start or not end or end <= start:
                if not _archive_to_dead_letter(item):
                    unhandled.append(item)
                continue

            for iv in item.get("focus_intervals") or []:
                st = _as_datetime(iv.get("focus_start_time"))
                en = _as_datetime(iv.get("focus_end_time"))
                dur = iv.get("focus_duration_seconds")
                if st and en and dur and dur > 0:
                    intervals.append({
                        "window_title": iv.get("window_title"),
                        "focus_start_time": st,
                        "focus_end_time": en,
                        "focus_duration_seconds": dur,
                    })

            # 检查点时仍在进行中的焦点区间：闭合到检查点时刻。
            title = item.get("open_focus_title")
            open_start = _as_datetime(item.get("open_focus_start"))
            if title and open_start and end > open_start:
                intervals.append({
                    "window_title": title,
                    "focus_start_time": open_start,
                    "focus_end_time": end,
                    "focus_duration_seconds": round((end - open_start).total_seconds()),
                })

            db = None
            try:
                db = SessionLocal()
                record_process_session(
                    db,
                    item.get("executable_path", ""),
                    item.get("executable_name", ""),
                    start,
                    end,
                    intervals,
                    session_uid=item.get("session_uid"),
                )
                restored += 1
            except Exception as e:
                print(f"[Checkpoint] restore failed, queueing: {e}")
                if not _enqueue_failed_session(
                    item.get("executable_path", ""),
                    item.get("executable_name", ""),
                    start,
                    end,
                    intervals,
                    str(e),
                    session_uid=item.get("session_uid"),
                ):
                    unhandled.append(item)
            finally:
                if db is not None:
                    db.close()
        except Exception as e:
            print(f"[Checkpoint] 恢复会话失败: {e}")
            try:
                queued = False
                if start and end and end > start:
                    queued = _enqueue_failed_session(
                        item.get("executable_path", ""),
                        item.get("executable_name", ""),
                        start,
                        end,
                        intervals,
                        str(e),
                        session_uid=item.get("session_uid"),
                    )
                if not queued and not _archive_to_dead_letter(item):
                    unhandled.append(item)
            except Exception as persist_error:
                print(f"[Checkpoint] 失败会话仍无法持久化: {persist_error}")
                unhandled.append(item)

    if unhandled:
        try:
            with _CHECKPOINT_LOCK:
                _atomic_write_json(_CHECKPOINT_PATH, unhandled)
        except Exception as e:
            print(f"[Checkpoint] failed to keep unhandled sessions: {e}")
    else:
        _remove_checkpoint()
    return restored


def _archive_to_dead_letter(item: dict) -> bool:
    dead = _load_dead_queue()
    key = _session_key(item)
    if any(_session_key(existing) == key for existing in dead):
        return True
    dead.append(item)
    if not _save_dead_queue(dead):
        return False
    print(f"[Failed Queue] 会话已归档到冷存储，当前死信数量: {len(dead)}")

    return True


def _enqueue_failed_session(
    exe_path: str,
    exe_name: str,
    start_time: datetime.datetime,
    end_time: datetime.datetime,
    focus_intervals: list,
    error: str,
    session_uid: str = None,
) -> bool:
    now = _now()
    queue = _load_failed_queue()
    queue.append({
        "executable_path": exe_path,
        "executable_name": exe_name,
        "session_uid": session_uid,
        "start_time": start_time.isoformat(),
        "end_time": end_time.isoformat(),
        "focus_intervals": _serialize_intervals(focus_intervals),
        "retry_count": 0,
        "last_error": str(error),
        "failed_at": now.isoformat(),
        "next_retry_at": (now + datetime.timedelta(
            seconds=_retry_delay_seconds(0))).isoformat(),
    })
    if not _save_failed_queue(queue):
        print("[Failed Queue] queue write failed; session was not persisted")
        return False
    print(f"[Failed Queue] 会话已入队，当前队列长度: {len(queue)}")

    return True


def retry_failed_sessions() -> tuple[int, int]:
    """
    在主线程中调用，重试队列中的失败会话。
    返回 (成功数, 剩余数)。
    """
    from db.database import SessionLocal
    from core.tracker import record_process_session

    queue = _load_failed_queue()
    if not queue:
        return 0, 0

    success_count = 0
    remaining = []

    now = _now()
    for item in queue:
        if item.get("retry_count", 0) >= _MAX_RETRIES:
            print(f"[Failed Queue] 会话达到最大重试次数，归档到冷存储: {item['executable_name']}")
            if not _archive_to_dead_letter(item):
                remaining.append(item)
            continue

        next_retry = _as_datetime(item.get("next_retry_at"))
        if next_retry and next_retry > now:
            remaining.append(item)
            continue

        item["retry_count"] = item.get("retry_count", 0) + 1

        db = None
        try:
            db = SessionLocal()
            focus_intervals = item.get("focus_intervals")
            if focus_intervals is None:
                # 兼容旧格式：focus_details 字典 {标题: 秒数}，无起止时间
                focus_intervals = [
                    {"window_title": title, "focus_start_time": None, "focus_end_time": None, "focus_duration_seconds": int(seconds)}
                    for title, seconds in item.get("focus_details", {}).items()
                    if int(seconds) > 0
                ]
            else:
                # 新格式：把序列化的 ISO 字符串转回 datetime
                converted = []
                for iv in focus_intervals:
                    cv = dict(iv)
                    cv["focus_start_time"] = datetime.datetime.fromisoformat(cv["focus_start_time"]) if cv.get("focus_start_time") else None
                    cv["focus_end_time"] = datetime.datetime.fromisoformat(cv["focus_end_time"]) if cv.get("focus_end_time") else None
                    converted.append(cv)
                focus_intervals = converted
            record_process_session(
                db=db,
                executable_path=item["executable_path"],
                executable_name=item["executable_name"],
                start_time=datetime.datetime.fromisoformat(item["start_time"]),
                end_time=datetime.datetime.fromisoformat(item["end_time"]),
                focus_intervals=focus_intervals,
                session_uid=item.get("session_uid"),
            )
            success_count += 1
            print(f"[Failed Queue] 重试成功: {item['executable_name']}")
        except Exception as e:
            if db is not None:
                db.rollback()
            retry_count = int(item.get("retry_count", 0))
            item["last_error"] = str(e)
            item["failed_at"] = now.isoformat()
            item["next_retry_at"] = (now + datetime.timedelta(
                seconds=_retry_delay_seconds(retry_count))).isoformat()
            remaining.append(item)
            print(f"[Failed Queue] 重试失败 ({item['retry_count']}/{_MAX_RETRIES}): {item['executable_name']} - {e}")
        finally:
            if db is not None:
                db.close()

    if success_count:
        try:
            from core.stats import clear_distinct_cache
            clear_distinct_cache()
        except Exception:
            pass

    if not _save_failed_queue(remaining):
        print("[Failed Queue] failed to persist remaining sessions")
    return success_count, len(remaining)


def get_failed_queue_count() -> int:
    return len(_load_failed_queue())


def get_dead_letter_count() -> int:
    return len(_load_dead_queue())


def restore_dead_letter_sessions() -> int:
    """
    手动调用：把冷存储的死信捞回主队列重新重试。
    死信的 retry_count 会被重置为 0；主队列写入成功后清空冷存储。
    返回本次新捞回的会话数量（主队列已有的重复项会被跳过）。
    """
    dead = _load_dead_queue()
    if not dead:
        return 0
    main_queue = _load_failed_queue()
    existing_keys = {_session_key(item) for item in main_queue}
    now = _now()
    restored = 0
    for item in dead:
        key = _session_key(item)
        if key in existing_keys:
            continue
        item["retry_count"] = 0
        item["next_retry_at"] = now.isoformat()
        item["failed_at"] = now.isoformat()
        main_queue.append(item)
        existing_keys.add(key)
        restored += 1
    if not _save_failed_queue(main_queue):
        print("[Failed Queue] failed to restore dead letters; kept cold storage")
        return 0
    if not _save_dead_queue([]):
        print("[Failed Queue] restored queued items but failed to clear cold storage")
        return restored
    print(f"[Failed Queue] 已从冷存储捞回 {len(dead)} 条死信会话到主队列")
    return restored


# --- 基础类型 ---
class ProcessInfo(TypedDict):
    pid: int
    name: str
    exe: str

# --- 获取进程列表 (保留原逻辑) ---
def get_process_list() -> List[ProcessInfo]:
    attrs = ['pid', 'name', 'exe']
    process_data: List[ProcessInfo] = []
    path_separator = os.sep
    for proc in psutil.process_iter(attrs=attrs):
        try:
            proc_info = {
                'pid': proc.info['pid'],
                'name': proc.info['name'],
                'exe': proc.info['exe'] or 'N/A'
            }
            if not proc_info['exe'] or path_separator not in proc_info['exe'] or proc_info['pid'] in [0, 4]:
                continue
            process_data.append(proc_info)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass
    return process_data

# --- 全局监控 Worker ---
class ActiveSession:
    def __init__(self, exe_name, exe_path, start_time, session_uid=None):
        self.exe_name = exe_name
        self.exe_path = exe_path
        self.start_time = start_time
        self.session_uid = session_uid or uuid.uuid4().hex
        self.focus_seconds = 0.0
        self.focus_intervals = []
        self._current_focus_title = None
        self._current_focus_start = None
        self.is_focused = False

class GlobalMonitorWorker(QObject):
    status_updated = Signal(dict)
    session_finished = Signal(str, str, int)
    session_save_failed = Signal(str, str)
    user_went_idle = Signal()
    user_came_back = Signal()
    finished = Signal()

    def __init__(self, watched_apps_info: List[tuple]):
        """
        watched_apps_info: List[(exe_path, exe_name), ...]
        """
        super().__init__()
        self._target_apps = {
            normalize_exe_path(path): (normalize_exe_path(path), name)
            for path, name in watched_apps_info
        }
        self._running = True
        self._paused = False
        self._mutex = QMutex()
        self._active_sessions: Dict[str, ActiveSession] = {}
        self._pid_to_path: Dict[int, str] = {}
        self._was_user_present = True

    def update_watch_list(self, new_list: List[tuple]):
        """
        new_list: List[(exe_path, exe_name), ...]
        """
        with QMutexLocker(self._mutex):
            self._target_apps = {
                normalize_exe_path(path): (normalize_exe_path(path), name)
                for path, name in new_list
            }

    def force_stop_tracking(self, exe_path: str):
        path_key = normalize_exe_path(exe_path)
        with QMutexLocker(self._mutex):
            self._target_apps.pop(path_key, None)
            session = self._active_sessions.pop(path_key, None)
            stale_pids = [pid for pid, p in self._pid_to_path.items() if p == path_key]
            for pid in stale_pids:
                del self._pid_to_path[pid]
        # 取消监控一个正在运行的应用也要落库，不能静默丢弃已累计的使用时长。
        if session is not None:
            self._save_session(session)

    def stop(self):
        self._running = False

    def pause(self):
        with QMutexLocker(self._mutex):
            self._paused = True
            sessions = list(self._active_sessions.values())
            self._active_sessions.clear()
            self._pid_to_path.clear()
        for session in sessions:
            self._save_session(session)

    def resume(self):
        with QMutexLocker(self._mutex):
            self._paused = False
        # 恢复后重新起算 tick，避免把暂停时长算进专注。
        self._last_focus_tick = None

    @property
    def is_paused(self):
        return self._paused

    def run(self):
        print("[Global Monitor] 服务启动...")
        tick = 0
        while self._running:
            try:
                if not self._paused:
                    self._check_processes_lifecycle_nonblocking()
                    self._check_focus_nonblocking()
                self._emit_status()

                tick += 1
                if tick % _CHECKPOINT_INTERVAL_TICKS == 0:
                    self._write_checkpoint()

                # 灵敏等待，每 0.1 秒检查一次是否停止，总共 1 秒
                for _ in range(10):
                    if not self._running:
                        break
                    time.sleep(0.1)

            except Exception as e:
                print(f"[Global Monitor] 异常: {e}")
                time.sleep(0.1)

        self._force_close_all()
        self.finished.emit()

    def _check_processes_lifecycle_nonblocking(self):
        # 锁外：遍历进程（耗时），仅收集存活进程的 (pid, exe)
        proc_list = []
        for proc in psutil.process_iter(['pid', 'name', 'exe']):
            if not self._running:
                break
            try:
                if not proc.info['exe']:
                    continue
                proc_list.append((proc.info['pid'], proc.info['exe']))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        sessions_to_save = []
        with QMutexLocker(self._mutex):
            alive_paths = set()
            alive_pids = set()
            for p_pid, p_path in proc_list:
                p_path_key = normalize_exe_path(p_path)
                alive_pids.add(p_pid)
                if p_path_key in self._target_apps:
                    matched_path, matched_name = self._target_apps[p_path_key]
                    alive_paths.add(p_path_key)
                    self._pid_to_path[p_pid] = p_path_key
                    if p_path_key not in self._active_sessions:
                        self._active_sessions[p_path_key] = ActiveSession(matched_name, matched_path, datetime.datetime.now())
            # 清理已退出进程的 pid→path 缓存，避免长时间运行时无限增长。
            for pid in [p for p in self._pid_to_path if p not in alive_pids]:
                del self._pid_to_path[pid]
            for path in list(self._active_sessions.keys()):
                if path not in alive_paths:
                    sessions_to_save.append(self._active_sessions[path])
                    del self._active_sessions[path]

        # 锁外：数据库写入（耗时）
        for session in sessions_to_save:
            self._save_session(session)

    @staticmethod
    def _tick_delta(last_tick, now_tick) -> float:
        """单调时钟间隔：回拨不产生负值，睡眠唤醒的超长间隔钳制到 5s。"""
        if last_tick is None:
            return 1.0
        return min(max(now_tick - last_tick, 0.0), 5.0)

    def _check_focus_nonblocking(self, delta_seconds: float = None):
        if not self._running:
            return
        try:
            # 用单调时钟计算实际间隔：避免系统时间回拨导致负数/跳变；
            # 睡眠唤醒后的长间隔做上限钳制，避免一次性灌入大量专注时长。
            now_tick = time.monotonic()
            last_tick = getattr(self, "_last_focus_tick", None)
            self._last_focus_tick = now_tick
            if delta_seconds is None:
                delta_seconds = self._tick_delta(last_tick, now_tick)
            # 锁外：检测用户是否暂离（无键鼠输入超过阈值）
            threshold = Settings().get("idleThresholdSeconds", 300)
            user_present = True
            if threshold and threshold > 0:
                user_present = get_system_idle_seconds() <= threshold
            # 检测状态变化：在位 → 暂离 / 暂离 → 在位
            if self._was_user_present and not user_present:
                self.user_went_idle.emit()
            elif not self._was_user_present and user_present:
                self.user_came_back.emit()
            self._was_user_present = user_present
            # 锁外：获取前台窗口信息（win32 调用）
            fg_window = win32gui.GetForegroundWindow()
            fg_pid = None
            window_title = "未知窗口"
            if fg_window:
                _, fg_pid = win32process.GetWindowThreadProcessId(fg_window)
                window_title = win32gui.GetWindowText(fg_window) or "未知窗口"
            # 锁内：更新共享会话状态
            now = datetime.datetime.now()
            with QMutexLocker(self._mutex):
                for session in self._active_sessions.values():
                    session.is_focused = False
                # 用户暂离时不累加专注时间，并关闭所有正在进行的焦点区间
                if not user_present:
                    for session in self._active_sessions.values():
                        self._close_focus_interval(session, now)
                    return
                focused_session = None
                if fg_pid is not None:
                    path = self._pid_to_path.get(fg_pid)
                    if path and path in self._active_sessions:
                        focused_session = self._active_sessions[path]
                # 失去焦点的会话关闭其焦点区间
                for session in self._active_sessions.values():
                    if session is not focused_session:
                        self._close_focus_interval(session, now)
                if focused_session is not None:
                    focused_session.is_focused = True
                    focused_session.focus_seconds += delta_seconds
                    # 焦点窗口标题变化时，关闭旧区间并开启新区间
                    if focused_session._current_focus_title != window_title:
                        self._close_focus_interval(focused_session, now)
                        focused_session._current_focus_title = window_title
                        focused_session._current_focus_start = now
        except Exception:
            pass

    def _close_focus_interval(self, session: ActiveSession, now: datetime.datetime):
        if session._current_focus_title is not None and session._current_focus_start is not None:
            duration = (now - session._current_focus_start).total_seconds()
            if duration > 0:
                session.focus_intervals.append({
                    "window_title": session._current_focus_title,
                    "focus_start_time": session._current_focus_start,
                    "focus_end_time": now,
                    "focus_duration_seconds": round(duration),
                })
            session._current_focus_title = None
            session._current_focus_start = None

    def _checkpoint_snapshot(self) -> list:
        now = datetime.datetime.now()
        with QMutexLocker(self._mutex):
            return [
                {
                    "executable_path": s.exe_path,
                    "executable_name": s.exe_name,
                    "session_uid": s.session_uid,
                    "start_time": s.start_time.isoformat(),
                    "focus_intervals": _serialize_intervals(s.focus_intervals),
                    "open_focus_title": s._current_focus_title,
                    "open_focus_start": (s._current_focus_start.isoformat()
                                         if s._current_focus_start else None),
                    "checkpoint_at": now.isoformat(),
                }
                for s in self._active_sessions.values()
            ]

    def _write_checkpoint(self, extra: list = None) -> None:
        try:
            snap = self._checkpoint_snapshot()
            if extra:
                snap.extend(extra)
            with _CHECKPOINT_LOCK:
                if snap:
                    _atomic_write_json(_CHECKPOINT_PATH, snap)
                else:
                    _remove_checkpoint()
        except Exception as e:
            print(f"[Checkpoint] 写入检查点失败: {e}")

    def _save_session(self, session: ActiveSession, update_checkpoint: bool = True) -> bool:
        from db.database import SessionLocal
        from core.tracker import record_process_session
        end_time = datetime.datetime.now()
        # 先结束仍在进行的焦点区间：否则最后一段专注（进程关闭/暂停/取消监控时）
        # 不会进入 focus_intervals，会被 record_process_session 直接丢弃。
        self._close_focus_interval(session, end_time)
        if (end_time - session.start_time).total_seconds() < 2:
            if update_checkpoint:
                self._write_checkpoint()
            return True
        db = None
        queued = False
        persisted = False
        try:
            db = SessionLocal()
            record_process_session(db=db,
                                   executable_path=session.exe_path,
                                   executable_name=session.exe_name,
                                   start_time=session.start_time,
                                   end_time=end_time,
                                   focus_intervals=session.focus_intervals,
                                   session_uid=session.session_uid)
            persisted = True
            self.session_finished.emit(session.exe_path, session.exe_name,
                                       int((end_time - session.start_time).total_seconds()))
        except Exception as e:
            # 不再静默吞掉：写入文件队列，并通知 UI
            if db is not None:
                db.rollback()
            queued = _enqueue_failed_session(
                session.exe_path,
                session.exe_name,
                session.start_time,
                end_time,
                session.focus_intervals,
                str(e),
            )
            self.session_save_failed.emit(session.exe_name, str(e))
            print(f"[DB Save Error] {e} — 已入队稍后重试")
        finally:
            if db is not None:
                db.close()
            # 已落库/入队的会话从检查点移除，避免重启后重复补录。
            if update_checkpoint:
                extra = []
                if not persisted and not queued:
                    extra.append({
                        "executable_path": session.exe_path,
                        "executable_name": session.exe_name,
                        "start_time": session.start_time.isoformat(),
                        "focus_intervals": _serialize_intervals(
                            session.focus_intervals),
                        "open_focus_title": None,
                        "open_focus_start": None,
                        "checkpoint_at": end_time.isoformat(),
                    })
                self._write_checkpoint(extra or None)
        return persisted or queued

    def _force_close_all(self):
        snapshot = self._checkpoint_snapshot()
        with QMutexLocker(self._mutex):
            sessions = list(self._active_sessions.values())
            self._active_sessions.clear()
            self._pid_to_path.clear()
        all_saved = True
        for session in sessions:
            all_saved = self._save_session(
                session, update_checkpoint=False) and all_saved
        if all_saved:
            _remove_checkpoint()
        elif snapshot:
            try:
                with _CHECKPOINT_LOCK:
                    _atomic_write_json(_CHECKPOINT_PATH, snapshot)
            except Exception as e:
                print(f"[Checkpoint] failed to preserve sessions: {e}")

    def _emit_status(self):
        status_data = {}
        now = datetime.datetime.now()
        with QMutexLocker(self._mutex):
            for path, session in self._active_sessions.items():
                runtime = int((now - session.start_time).total_seconds())
                status_data[path] = {
                    "name": session.exe_name,
                    "pid": 0,
                    "session_uid": session.session_uid,
                    "start_time": session.start_time.isoformat(),
                    "focus": int(session.focus_seconds),
                    "runtime_seconds": runtime,
                    "start_str": session.start_time.strftime("%H:%M:%S"),
                    "is_focused": session.is_focused,
                }
        self.status_updated.emit(status_data)
