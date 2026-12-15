"""设置页活动同步面板：登录/开关状态、立即同步、完成回调与上次同步展示。"""
import _common  # noqa: F401

import sys

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from ui.settings import SettingsDialog
from core import sync_state

_common.ensure_db()

app = QApplication(sys.argv)
ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


class FakeController(QObject):
    status_updated = Signal(str)
    sync_finished = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.requested = 0

    def request_sync_now(self):
        self.requested += 1


class FakeParent(QWidget):
    def __init__(self):
        super().__init__()
        self.token = "token"
        self.username = "user"
        self.sync_controller = FakeController()
        self.immediate_calls = 0

    def run_immediate_sync(self):
        self.immediate_calls += 1


parent = FakeParent()
dlg = SettingsDialog(parent, None, 0)
app.processEvents()

check("同步复选框有活动数据文案", "活动数据" in dlg.check_sync_enabled.text())
check("已登录时可立即同步", dlg.btn_sync_now.isEnabled())

parent.sync_controller.status_updated.emit("正在拉取服务端会话")
check("状态文字实时更新", "正在拉取" in dlg._sync_status_label.text())

dlg.btn_sync_now.click()
app.processEvents()
check("点击立即同步复用主窗口入口", parent.immediate_calls == 1)
check("同步进行中按钮禁用", not dlg.btn_sync_now.isEnabled())

parent.sync_controller.sync_finished.emit(True, "同步完成")
check("同步完成后按钮恢复", dlg.btn_sync_now.isEnabled())

parent.token = None
dlg._refresh_sync_panel()
check("未登录时按钮禁用", not dlg.btn_sync_now.isEnabled())
check("未登录状态提示", "未登录" in dlg._sync_status_label.text())

parent.token = "token"
dlg.check_sync_enabled.setChecked(False)
app.processEvents()
check("关闭同步后按钮禁用", not dlg.btn_sync_now.isEnabled())
check("关闭同步状态提示", "已关闭" in dlg._sync_status_label.text())

dlg.check_sync_enabled.setChecked(True)
sync_state.record_activity_sync_result(False, "网络失败")
dlg._refresh_sync_panel()
check("上次同步显示失败原因",
      "失败" in dlg._sync_last_label.text() and "网络失败" in dlg._sync_last_label.text())

dlg.done(0)
dlg.deleteLater()
parent.deleteLater()
app.processEvents()
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
