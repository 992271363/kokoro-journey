"""同步 401：worker 发信号、停止后续每日同步、UI 清理登录态。"""
import _common  # noqa: F401

import sys

_common.ensure_db()

from PySide6.QtWidgets import QApplication

import core.sync as sync
from core.sync import ApiSyncWorker
from ui.window import Mywindow

app = QApplication.instance() or QApplication(sys.argv)
ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


orig_prepare = sync.get_and_prepare_sync_data
orig_daily = sync.get_and_prepare_daily_data
orig_batched = sync.sync_sessions_batched
orig_send = sync.send_data_to_api
orig_get = sync.get_data_from_api

try:
    # 会话 401：发 auth_expired，且不再请求每日统计
    daily_calls = []
    sync.get_and_prepare_sync_data = lambda: ([{"x": 1}], [object()])
    sync.get_and_prepare_daily_data = lambda: (daily_calls.append(1) or ([], []))
    sync.sync_sessions_batched = (
        lambda data, sessions, token, progress_cb=None, on_auth_expired=None,
        token_manager=None:
        (on_auth_expired(), (False, 0))[1]
    )
    worker = ApiSyncWorker(lambda: "tok")
    worker._running = True
    expired = []
    worker.auth_expired.connect(lambda: expired.append(True))
    worker.perform_sync_check()
    check("会话 401 发出登录过期信号", expired == [True])
    check("会话 401 后跳过每日同步", daily_calls == [])
finally:
    sync.get_and_prepare_sync_data = orig_prepare
    sync.get_and_prepare_daily_data = orig_daily
    sync.sync_sessions_batched = orig_batched

try:
    # 每日同步 401：同样发信号
    sync.get_and_prepare_sync_data = lambda: ([], [])
    sync.get_data_from_api = (
        lambda endpoint, token, params=None, timeout=30,
        on_auth_expired=None, device_id=None, token_manager=None:
        (on_auth_expired(), (False, None, 401))[1]
    )
    worker = ApiSyncWorker(lambda: "tok")
    worker._running = True
    expired = []
    worker.auth_expired.connect(lambda: expired.append(True))
    worker.perform_sync_check()
    check("每日同步 401 发登录过期信号", expired == [True])
finally:
    sync.get_and_prepare_sync_data = orig_prepare
    sync.get_data_from_api = orig_get

try:
    # 分批上传把回调透传给 send_data_to_api
    passed = []
    sync.send_data_to_api = (
        lambda data, endpoint, token, on_auth_expired=None, **kwargs:
        (passed.append(on_auth_expired), on_auth_expired(), False)[2]
    )
    expired = []
    ok_upload, uploaded = sync.sync_sessions_batched(
        [{"x": 1}], [object()], "tok",
        on_auth_expired=lambda: expired.append(True),
    )
    check("分批上传透传 401 回调", expired == [True] and callable(passed[0]))
    check("401 批次不上传后续", ok_upload is False and uploaded == 0)
finally:
    sync.send_data_to_api = orig_send

# UI：清 token、提示、打开登录框；重复信号不重复弹窗
class FakeButton:
    text = None
    props = {}

    def setText(self, text):
        self.text = text

    def setProperty(self, key, value):
        self.props[key] = value

    def style(self):
        return self

    def unpolish(self, *args):
        pass

    def polish(self, *args):
        pass


class FakeWindow:
    token = "tok"
    username = "user"
    status = []
    dialogs = 0
    account_button = FakeButton()

    def _clear_login_state(self):
        Mywindow._clear_login_state(self)

    def update_status_bar(self, text):
        self.status.append(text)

    def open_login_dialog(self):
        self.dialogs += 1


fake = FakeWindow()
Mywindow._on_sync_auth_expired(fake)
check("401 清空 token", fake.token is None and fake.username is None)
check("401 复位账号按钮", fake.account_button.text == "登录"
      and fake.account_button.props.get("logged") is False)
check("401 提示重新登录", bool(fake.status))
check("401 打开登录框", fake.dialogs == 1)
Mywindow._on_sync_auth_expired(fake)
check("重复 401 不重复弹窗", fake.dialogs == 1)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
