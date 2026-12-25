import datetime
import json

from PySide6.QtCore import QObject, Signal, Slot, QTimer, Qt
from sqlalchemy.orm import joinedload, Session
from db.database import SessionLocal
from db.models import ProcessSession, AppUsageSummary, AppDailyUsage
from core import sync_merge, sync_state
from core.api import get_data_from_api, send_data_to_api
from core.daily_rebuild import rebuild_app_usage
from util.device import get_device_id
from util.path import app_paths_exist
from typing import List


def _to_utc_iso(dt):
    """把 naive 本地时间转为 UTC 的 ISO 字符串；None 原样返回。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        local_tz = datetime.datetime.now(datetime.timezone.utc).astimezone().tzinfo
        dt = dt.replace(tzinfo=local_tz)
    return dt.astimezone(datetime.timezone.utc).isoformat()

def get_and_prepare_sync_data():
    db = SessionLocal()
    try:
        sessions_to_sync = db.query(ProcessSession).options(
            joinedload(ProcessSession.activities),
            joinedload(ProcessSession.summary).joinedload(AppUsageSummary.application)
        ).filter(ProcessSession.synced == False).all()

        if not sessions_to_sync:
            return [], []

        data_to_send = []
        for session in sessions_to_sync:
            app = session.summary.application
            activities_data = []
            for activity in session.activities:
                activities_data.append({
                    "windowTitle": activity.window_title,
                    "focusStartTime": _to_utc_iso(activity.focus_start_time),
                    "focusEndTime": _to_utc_iso(activity.focus_end_time),
                    "focusDurationSeconds": activity.focus_duration_seconds
                })
            data_to_send.append({
                "sessionUid": session.session_uid,
                "uid": app.uid,
                "executableName": app.executable_name,
                "executablePath": app.executable_path,
                "launchPath": app.launch_path,
                "isWatched": app.is_watched,
                "isProcessPathDifferent": app.is_process_path_different,
                "isPathExist": app_paths_exist(app.executable_path, app.launch_path),
                "launchWithLe": bool(app.launch_with_le),
                "processName": session.process_name,
                "sessionStartTime": _to_utc_iso(session.session_start_time),
                "sessionEndTime": _to_utc_iso(session.session_end_time),
                "totalLifetimeSeconds": session.total_lifetime_seconds,
                "totalFocusSeconds": session.total_focus_seconds,
                "activities": activities_data
            })

        print(f"[Sync Util] 发现 {len(data_to_send)} 个会话包含未同步数据，准备上传...")
        return data_to_send, sessions_to_sync
    finally:
        db.close()

def get_pending_sync_count() -> int:
    db = SessionLocal()
    try:
        return int(
            db.query(ProcessSession)
            .filter(ProcessSession.synced == False)
            .count()
        )
    finally:
        db.close()


def mark_sessions_as_synced(sessions: List[ProcessSession]):
    if not sessions:
        return
    db = SessionLocal()
    try:
        session_ids = [s.id for s in sessions]
        db.query(ProcessSession).filter(ProcessSession.id.in_(session_ids)).update({"synced": True})
        db.commit()
        print(f"[Sync Util] 已将 {len(session_ids)} 个会话标记为已同步。")
    except Exception as e:
        print(f"[Sync Util] 标记同步状态时出错: {e}")
        db.rollback()
    finally:
        db.close()


def _estimate_size(item) -> int:
    """估算单条数据序列化后的字节数（用于按大小分批）。"""
    return len(json.dumps(item, ensure_ascii=False).encode("utf-8"))


def sync_sessions_batched(data_list, sessions_list, token,
                          batch_size: int = 200,
                          max_bytes: int = 4 * 1024 * 1024,
                          progress_cb=None,
                          on_auth_expired=None,
                          token_manager=None):
    """按“条数 / 字节上限”分批上传会话，每批成功即标记为已同步。

    - 任一批失败则停止，返回 (False, 已成功条数)，未成功的留待下一轮重试；
    - 返回 (True, 总条数) 表示全部成功。
    """
    total = len(data_list)
    if total == 0:
        return True, 0

    uploaded = 0
    i = 0
    while i < total:
        j = i
        size = 0
        while j < total and (j - i) < batch_size:
            item_size = _estimate_size(data_list[j])
            if j > i and size + item_size > max_bytes:
                break
            size += item_size
            j += 1

        chunk = data_list[i:j]
        chunk_sessions = sessions_list[i:j]
        send_kwargs = {"device_id": get_device_id()}
        if on_auth_expired is not None:
            send_kwargs["on_auth_expired"] = on_auth_expired
        if token_manager is not None:
            send_kwargs["token_manager"] = token_manager
        if not send_data_to_api(chunk, "/sync/sessions/", token, **send_kwargs):
            print(f"[Sync Util] 分批上传在第 {uploaded} 条后失败，剩余将在下一轮重试。")
            return False, uploaded

        mark_sessions_as_synced(chunk_sessions)
        uploaded += len(chunk)
        print(f"[Sync Util] 已上传 {uploaded}/{total} 条会话。")
        if progress_cb:
            try:
                progress_cb(uploaded, total)
            except Exception:
                pass
        i = j

    return True, uploaded


def get_and_prepare_daily_data():
    db = SessionLocal()
    try:
        daily_to_sync = db.query(AppDailyUsage).options(
            joinedload(AppDailyUsage.application)
        ).filter(AppDailyUsage.synced == False).all()

        if not daily_to_sync:
            return [], []

        data_to_send = []
        for d in daily_to_sync:
            data_to_send.append({
                "uid": d.application.uid,
                "date": d.date.isoformat(),
                "lifetimeSeconds": d.lifetime_seconds,
                "focusSeconds": d.focus_seconds
            })

        print(f"[Sync Util] 发现 {len(data_to_send)} 条每日统计待同步，准备上传...")
        return data_to_send, daily_to_sync
    finally:
        db.close()


def mark_daily_as_synced(daily_list: List[AppDailyUsage]):
    if not daily_list:
        return
    db = SessionLocal()
    try:
        daily_ids = [d.id for d in daily_list]
        db.query(AppDailyUsage).filter(AppDailyUsage.id.in_(daily_ids)).update({"synced": True})
        db.commit()
        print(f"[Sync Util] 已将 {len(daily_ids)} 条每日统计标记为已同步。")
    except Exception as e:
        print(f"[Sync Util] 标记每日同步状态时出错: {e}")
        db.rollback()
    finally:
        db.close()


def pull_sessions_from_server(token: str, username: str,
                              on_auth_expired=None,
                              progress_cb=None,
                              token_manager=None):
    cursor = sync_state.get_activity_cursor(username)
    pulled = 0
    reset_checked = False

    while True:
        ok, payload, status_code = get_data_from_api(
            "/sync/sessions/",
            token,
            params={"afterId": cursor, "limit": 200},
            device_id=get_device_id(),
            on_auth_expired=on_auth_expired,
            token_manager=token_manager,
        )
        if not ok:
            if status_code == 404:
                return "unsupported", pulled
            return "failed", pulled
        if not isinstance(payload, dict):
            return "failed", pulled

        sessions = payload.get("sessions") or []
        server_max = int(payload.get("serverMaxCursor") or 0)

        if cursor > server_max and not reset_checked:
            cursor = 0
            sync_state.set_activity_cursor(username, cursor)
            reset_checked = True
            continue

        db = SessionLocal()
        next_cursor = cursor
        try:
            affected_app_ids = set()
            for dto in sessions:
                app_id = sync_merge.merge_remote_session(db, dto)
                if app_id is not None:
                    affected_app_ids.add(app_id)

            if affected_app_ids:
                rebuild_app_usage(db, sorted(affected_app_ids))

            next_cursor = int(payload.get("nextCursor") or cursor)
            sync_state.set_activity_cursor(username, next_cursor, db=db)
            db.commit()
        except Exception as e:
            db.rollback()
            print(f"[Sync Util] 合并服务端会话失败: {e}")
            return "failed", pulled
        finally:
            db.close()

        previous_cursor = cursor
        pulled += len(sessions)
        cursor = next_cursor
        if progress_cb:
            try:
                progress_cb(pulled)
            except Exception:
                pass

        if not payload.get("hasMore") or cursor >= server_max:
            break
        if not sessions and next_cursor <= previous_cursor:
            break

    return "ok", pulled


class ApiSyncWorker(QObject):
    finished = Signal()
    status_updated = Signal(str)
    sync_finished = Signal(bool, str)
    auth_expired = Signal()

    def __init__(self, token_provider, interval_seconds: int = 60,
                 username_provider=None, token_manager=None):
        super().__init__()
        self._token_provider = token_provider
        self._username_provider = username_provider
        self._token_manager = token_manager
        self.interval = interval_seconds * 1000
        self._timer = None
        self._running = False
        self._paused = False

    @Slot()
    def pause(self):
        if self._timer and self._timer.isActive():
            self._timer.stop()
            self._paused = True
            print("[Sync Service] 后台同步已暂停。")
        elif not self._timer and self._running:
            self._paused = True

    @Slot()
    def resume(self):
        self._paused = False
        if self._timer and not self._timer.isActive():
            self._timer.start()
            print(f"[Sync Service] 后台同步已恢复，每 {self.interval // 1000} 秒检查一次。")

    @Slot(int)
    def set_interval(self, seconds: int):
        self.interval = seconds * 1000
        if self._timer:
            self._timer.setInterval(self.interval)

    @Slot()
    def start_service(self):
        """在 worker 线程中被调用，创建并启动 QTimer（QTimer 必须在这里创建）"""
        print(f"[Sync Service] QTimer 服务已在后台线程启动，每 {self.interval // 1000} 秒检查一次。")
        self._running = True
        self._paused = False
        self._timer = QTimer()
        self._timer.setInterval(self.interval)
        self._timer.timeout.connect(self.perform_sync_check)
        self._timer.start()
        # 立即触发一次检查（可选）
        self.perform_sync_check()

    def _finish_sync(self, ok: bool, message: str, record: bool = True):
        if record:
            try:
                sync_state.record_activity_sync_result(ok, message)
            except Exception as e:
                print(f"[Sync Service] 记录同步结果失败: {e}")
        self.status_updated.emit(message)
        self.sync_finished.emit(ok, message)

    @Slot()
    def perform_sync_check(self):
        # 早退条件：如果已停止或已暂停则不执行
        if not self._running or self._paused:
            return
        print("\n--- [Sync Service] QTimer 触发新一轮后台同步检查 ---")
        token = self._token_provider() if self._token_provider else None
        if not token:
            self._finish_sync(False, "未登录，跳过后台同步。", record=False)
            return

        auth_state = {"expired": False}

        def _on_auth_expired():
            if not auth_state["expired"]:
                auth_state["expired"] = True
                self.auth_expired.emit()

        username = self._username_provider() if self._username_provider else None
        if username:
            account = sync_state.get_activity_account()
            if account and account != username:
                if sync_state.count_local_sessions() > 0:
                    self._finish_sync(
                        False,
                        f"本地活动数据属于账号 {account}，当前登录 {username}，已暂停同步。",
                        record=False,
                    )
                    return
            if account != username:
                sync_state.set_activity_account(username)

        try:
            data_to_send, sessions_to_mark = get_and_prepare_sync_data()
            upload_ok = True
            total = len(data_to_send)
            if not data_to_send:
                self.status_updated.emit("后台检查：没有新会话需要上传。")
            else:
                self.status_updated.emit(f"后台发现 {total} 个新会话，分批上传中...")

                def _progress(done, tot):
                    self.status_updated.emit(f"后台同步进度：{done}/{tot}")

                upload_ok, uploaded = sync_sessions_batched(
                    data_to_send, sessions_to_mark, token, progress_cb=_progress,
                    on_auth_expired=_on_auth_expired,
                    token_manager=self._token_manager,
                )
                if upload_ok:
                    self.status_updated.emit(f"后台成功上传 {uploaded} 个会话。")
                elif uploaded > 0:
                    self.status_updated.emit(
                        f"后台上传部分成功（{uploaded}/{total}），剩余将在下一周期重试。"
                    )
                else:
                    self.status_updated.emit("后台上传失败，将在下一周期重试。")

            if auth_state["expired"]:
                self._finish_sync(False, "登录已过期，请重新登录。")
                return

            def _pull_progress(count):
                self.status_updated.emit(f"后台正在拉取服务端会话：已合并 {count} 条")

            pull_status, pulled = pull_sessions_from_server(
                token,
                username or "default",
                on_auth_expired=_on_auth_expired,
                progress_cb=_pull_progress,
                token_manager=self._token_manager,
            )
            if pull_status == "ok":
                message = f"后台同步完成，拉取 {pulled} 条服务端会话。"
                ok = upload_ok
            elif pull_status == "unsupported":
                message = "服务端不支持拉取，当前仅上传本地会话。"
                ok = upload_ok
            else:
                message = "后台拉取失败，将在下一周期重试。"
                ok = False
            if not upload_ok and pull_status == "failed":
                message = "后台上传和拉取均未完全成功，将在下一周期重试。"
            elif not upload_ok:
                message = "后台上传未全部成功，剩余将在下一周期重试。"
            self._finish_sync(ok, message)
        except Exception as e:
            print(f"[Sync Service] 同步异常: {e}")
            self._finish_sync(False, f"后台同步异常: {e}")

    @Slot()  # 这个 stop 必须在 worker 线程中运行（通过 queued connection 调用）
    def stop(self):
        print("[Sync Service] 收到停止信号（slot），准备停止 QTimer ...")
        # 标志位先关
        self._running = False
        # 在本线程安全停止 timer
        if self._timer and self._timer.isActive():
            try:
                self._timer.stop()
                print("[Sync Service] QTimer 已停止。")
            except Exception as e:
                print("[Sync Service] 停止定时器时异常:", e)
        # 清理 timer 对象
        if self._timer:
            # 添加安全延迟，确保定时器完全停止
            QTimer.singleShot(100, self._safe_delete_timer)
        else:
            self.finished.emit()

        # 告诉外界我们已经完成，触发 thread.quit()（由 main 端连接）
    @Slot()
    def _safe_delete_timer(self):
        """确保在定时器完全停止后安全删除"""
        if self._timer:
            self._timer.deleteLater()
            self._timer = None
        self.finished.emit()
