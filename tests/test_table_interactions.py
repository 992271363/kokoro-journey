"""主界面列表交互：双击动作分发 / 重命名期间忽略 / LE 一次性入口的显示条件。"""
import _common  # noqa: F401

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTableWidget

from db.repository import AppInfo
from ui.table import AppTableManager, should_offer_le_launch
from util.config import Settings

_common.ensure_db()

app = QApplication(sys.argv)
settings = Settings()

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def make_app(path: str, with_le: bool = False) -> AppInfo:
    return AppInfo(
        exe_path=path,
        launch_path=path,
        exe_name=Path(path).name,
        total_focus_seconds=0,
        total_lifetime_seconds=0,
        last_start_at="",
        first_seen_at="",
        launch_with_le=with_le,
    )


table = QTableWidget()
manager = AppTableManager(table, None, settings)

apps = [make_app(r"c:\games\a.exe", with_le=False), make_app(r"c:\games\b.exe", with_le=True)]
manager.refresh(apps)
settings.set("tableDoubleClickAction", "launch")

events = []
manager.detail_requested.connect(lambda path: events.append(("detail", path)))
manager.launch_requested.connect(lambda path, force: events.append(("launch", path, force)))

model = table.model()
name_col = manager.col_index("name")


def dbl(row: int):
    events.clear()
    manager._on_double_clicked(model.index(row, name_col))


# 默认：双击 = 启动游戏
settings.set("tableDoubleClickAction", "launch")
dbl(0)
check("默认双击 → 启动", events == [("launch", r"c:\games\a.exe", False)])

# 设置为查看详情
settings.set("tableDoubleClickAction", "detail")
dbl(1)
check("切到详情 → 打开详情", events == [("detail", r"c:\games\b.exe")])

# 重命名进行中：双击不触发
settings.set("tableDoubleClickAction", "launch")
manager._editing_rename = True
dbl(0)
check("重命名进行中双击被忽略", events == [])
manager._editing_rename = False

# 另一个应用（勾了 LE）也能正常分发
dbl(1)
check("第二行也能启动", events == [("launch", r"c:\games\b.exe", False)])

# 找不到路径的行：不触发
empty_row = table.rowCount()
table.setRowCount(empty_row + 1)
events.clear()
manager._on_double_clicked(model.index(empty_row, name_col))
check("空行不触发", events == [])

# LE 一次性入口的显示条件：已勾选则不再提供
check("未勾选 LE → 提供一次性入口", should_offer_le_launch(False) is True)
check("已勾选 LE → 不提供一次性入口", should_offer_le_launch(True) is False)
check("按路径取到应用信息", manager._app_for_path(r"c:\games\b.exe").launch_with_le is True)

# P2-1：状态未变化的行不重绘；图标按颜色/尺寸缓存
rendered = []
orig_render = manager._render_cell


def counting_render(cid, st):
    rendered.append(cid)
    return orig_render(cid, st)


manager._render_cell = counting_render
status = {r"c:\games\a.exe": {"focus": 10, "runtime_seconds": 20, "is_focused": False}}
manager.update_status(status)
first = len(rendered)
manager.update_status(status)
second = len(rendered) - first
manager.update_status({r"c:\games\a.exe": {"focus": 11, "runtime_seconds": 21,
                                          "is_focused": False}})
third = len(rendered) - first - second
manager._render_cell = orig_render
check("状态未变化时不重绘", first > 0 and second == 0)
check("状态变化时重绘该行", third > 0)

icon_a = manager._create_status_icon("#E76F51")
icon_b = manager._create_status_icon("#E76F51")
check("状态图标缓存命中同一对象", icon_a is icon_b)


settings.set("tableDoubleClickAction", "launch")

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
