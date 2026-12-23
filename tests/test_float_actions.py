"""悬浮窗圆钮动作分发：暂停、同步、统计、设置与未登录同步。"""
import _common  # noqa: F401

import sys

_common.ensure_db()

from ui.window import Mywindow

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


class FakeFloat:
    def __init__(self):
        self.dismissed = 0

    def dismiss_actions(self):
        self.dismissed += 1


class FakeWindow:
    def __init__(self):
        self.token = "token"
        self.float_window = FakeFloat()
        self.calls = []

    def _toggle_monitor(self):
        self.calls.append("pause")

    def run_immediate_sync(self):
        self.calls.append("sync")

    def open_stats(self):
        self.calls.append("stats")

    def open_settings_dialog(self):
        self.calls.append("settings")

    def open_login_dialog(self):
        self.calls.append("login")

    def _open_quick_capture(self):
        self.calls.append("record")

    def _tray_show_window(self):
        self.calls.append("show")


win = FakeWindow()
for key in ("pause", "sync", "record", "stats"):
    Mywindow._on_float_action(win, key)
check("四个动作分发正确",
      win.calls == ["pause", "sync", "record", "show", "stats"])
check("打开记录和统计前隐藏圆钮", win.float_window.dismissed == 2)

win.token = None
Mywindow._on_float_action(win, "sync")
check("未登录同步打开登录框",
      win.calls[-1] == "login" and win.float_window.dismissed == 3)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
