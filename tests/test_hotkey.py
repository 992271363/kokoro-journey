"""全局热键：序列解析、注册/注销与冲突失败。"""
import _common  # noqa: F401

import sys

from core.hotkey import (
    GlobalHotkey,
    HotkeyError,
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    parse_hotkey,
)

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


mods, vk = parse_hotkey("Ctrl+Alt+M")
check("解析 Ctrl+Alt+M", mods == (MOD_CONTROL | MOD_ALT) and vk == ord("M"))
mods, vk = parse_hotkey("Shift+F5")
check("解析 Shift+F5", mods == MOD_SHIFT and vk == 0x74)
try:
    parse_hotkey("M")
    no_mod = False
except HotkeyError:
    no_mod = True
check("无修饰键被拒绝", no_mod)
try:
    parse_hotkey("Ctrl+Alt+Unknown")
    bad_key = False
except HotkeyError:
    bad_key = True
check("未知按键被拒绝", bad_key)


class FakeApp:
    def __init__(self):
        self.installed = []
        self.removed = []

    def installNativeEventFilter(self, flt):
        self.installed.append(flt)

    def removeNativeEventFilter(self, flt):
        self.removed.append(flt)


app = FakeApp()
registered = []
unregistered = []
hk = GlobalHotkey(
    app, "Ctrl+Alt+M",
    registrar=lambda i, m, k: registered.append((i, m, k)) or True,
    unregistrar=lambda i: unregistered.append(i) or True,
)
hk.register()
check("注册成功并安装过滤器", len(registered) == 1 and len(app.installed) == 1)
hk.register()
check("重复注册不重复登记", len(registered) == 1)
hk.unregister()
check("注销并移除过滤器", unregistered == [registered[0][0]] and len(app.removed) == 1)

failed = GlobalHotkey(
    FakeApp(), "Ctrl+Alt+M",
    registrar=lambda i, m, k: False,
)
try:
    failed.register()
    conflict = False
except HotkeyError:
    conflict = True
check("注册冲突抛出错误", conflict)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
