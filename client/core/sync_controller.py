from PySide6.QtCore import QObject, Signal, QThread, Qt
from core.sync import ApiSyncWorker
from util.shutdown import wait_for_thread
from util.config import Settings
from typing import Callable, Optional


class SyncController(QObject):
    status_updated = Signal(str)
    sync_finished = Signal(bool, str)
    auth_expired = Signal()
    _request_stop = Signal()
    _request_pause = Signal()
    _request_resume = Signal()
    _request_set_interval = Signal(int)
    _request_sync_now = Signal()

    def __init__(self, token_provider: Callable[[], Optional[str]],
                 username_provider: Optional[Callable[[], Optional[str]]] = None,
                 parent=None, token_manager=None):
        super().__init__(parent)
        self._token_provider = token_provider
        self._username_provider = username_provider
        self._token_manager = token_manager
        self._thread = None
        self._worker = None

    def start(self):
        if self._thread and self._thread.isRunning():
            return
        self._thread = QThread(self)
        worker_kwargs = {}
        if self._username_provider is not None:
            worker_kwargs["username_provider"] = self._username_provider
        if self._token_manager is not None:
            worker_kwargs["token_manager"] = self._token_manager
        self._worker = ApiSyncWorker(self._token_provider, **worker_kwargs)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.start_service)
        self._request_stop.connect(self._worker.stop, Qt.QueuedConnection)
        self._request_pause.connect(self._worker.pause, Qt.QueuedConnection)
        self._request_resume.connect(self._worker.resume, Qt.QueuedConnection)
        self._request_set_interval.connect(self._worker.set_interval, Qt.QueuedConnection)
        self._request_sync_now.connect(self._worker.perform_sync_check, Qt.QueuedConnection)
        self._worker.status_updated.connect(self.status_updated, Qt.QueuedConnection)
        self._worker.sync_finished.connect(self.sync_finished, Qt.QueuedConnection)
        self._worker.auth_expired.connect(self.auth_expired, Qt.QueuedConnection)
        self._worker.finished.connect(self._thread.quit)
        self._thread.finished.connect(self._on_thread_finished)
        self._thread.start()
        if not Settings().get("syncEnabled", True):
            self.pause()

    def stop(self, timeout_ms=3000, dialog=None, status_text=""):
        if self._worker and self._thread and self._thread.isRunning():
            print("[SyncController] 正在停止同步线程...")
            self._request_stop.emit()
            wait_for_thread(self._thread, timeout_ms, dialog, status_text)
            print("[SyncController] 同步线程已停止")

    def pause(self):
        if self._worker:
            self._request_pause.emit()

    def resume(self):
        if self._worker:
            self._request_resume.emit()

    def set_interval(self, seconds: int):
        if self._worker:
            self._request_set_interval.emit(int(seconds))

    def request_sync_now(self):
        """请求一次立即同步（在后台 worker 线程执行，不阻塞 UI）。"""
        if self._worker:
            self._request_sync_now.emit()

    def _on_thread_finished(self):
        if self._worker:
            self._worker.deleteLater()
            self._worker = None
        if self._thread:
            self._thread.deleteLater()
            self._thread = None
