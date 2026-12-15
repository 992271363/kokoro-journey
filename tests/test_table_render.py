"""表格单元格渲染矩阵：名称/路径/布尔/分组/汇总/会话行/状态图标。"""
import _common  # noqa: F401

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTableWidget

from db.database import SessionLocal
from db.models import AppGroup
from db.repository import AppInfo
from ui.table import AppTableManager
from util.config import Settings

_common.ensure_db()

qt_app = QApplication(sys.argv)
manager = AppTableManager(QTableWidget(), None, Settings())

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


db = SessionLocal()
try:
    group = AppGroup(name="测试组", sort_order=1)
    db.add(group)
    db.commit()
    group_id = group.id
finally:
    db.close()


def make_app(path, **kwargs):
    values = dict(
        exe_path=path,
        launch_path=path,
        exe_name=Path(path).name,
        total_focus_seconds=0,
        total_lifetime_seconds=0,
        last_start_at="",
        first_seen_at="",
        added_at="",
    )
    values.update(kwargs)
    return AppInfo(**values)


main_path = r"c:\render\main.exe"
unwatched_path = r"c:\render\unwatched.exe"
missing_path = r"c:\render\missing.exe"
apps = [
    make_app(
        main_path,
        launch_path=r"c:\render\launch.exe",
        exe_name="main.exe",
        total_focus_seconds=3600,
        total_lifetime_seconds=7200,
        last_start_at="2026-01-01 10:00",
        first_seen_at="2026-01-01 09:00",
        added_at="2026-01-01 08:00",
        last_start_at_ts=100.0,
        first_seen_at_ts=90.0,
        added_at_ts=80.0,
        last_ended_at="2026-01-01 11:00",
        last_ended_at_ts=110.0,
        custom_name="我的游戏",
        launch_with_le=True,
        group_ids=[group_id],
        color_tags=["#ff0000", "#00ff00"],
    ),
    make_app(
        unwatched_path,
        exe_name="unwatched.exe",
        is_watched=False,
        launch_path="",
    ),
    make_app(missing_path, exe_name="missing.exe", is_path_exist=False),
]
manager.refresh(apps)
st = manager._rows[main_path]
st_unwatched = manager._rows[unwatched_path]
st_missing = manager._rows[missing_path]


def text(cid, row_state):
    return manager._render_cell(cid, row_state).text()


def role(cid, row_state):
    return manager._render_cell(cid, row_state).data(Qt.UserRole)


# --- 名称/颜色标签 ---
name_text = text("name", st)
check("自定义名显示", "我的游戏" in name_text)
check("颜色标签渲染为圆点", "#ff0000" in name_text and "#00ff00" in name_text)
check("无自定义名回退 EXE 名（去扩展名）", text("name", st_unwatched) == "unwatched")
check("名称携带路径 UserRole", role("name", st) == main_path)

# --- EXE 名/路径/启动路径 ---
check("EXE 名", text("exe_name", st) == "main.exe" and role("exe_name", st) == "main.exe")
check("追踪路径与提示", text("exe_path", st) == main_path
      and manager._render_cell("exe_path", st).toolTip() == main_path)
check("启动路径", text("launch_path", st) == r"c:\render\launch.exe")
check("空启动路径显示占位", text("launch_path", st_unwatched) == "—")

# --- 布尔列 ---
check("LE 列: 是", text("launch_with_le", st) == "是" and role("launch_with_le", st) == 1)
check("LE 列: 否", text("launch_with_le", st_unwatched) == "否"
      and role("launch_with_le", st_unwatched) == 0)
check("监视列: 是/否", text("is_watched", st) == "是"
      and text("is_watched", st_unwatched) == "否")

# --- 分组 ---
check("分组名", text("groups", st) == "测试组" and role("groups", st) == "测试组")
check("无分组显示占位", text("groups", st_unwatched) == "—")

# --- 汇总/占比/时间 ---
check("焦点占比", text("focus_ratio", st) == "50%" and role("focus_ratio", st) == 0.5)
check("零时长占比", text("focus_ratio", st_unwatched) == "0%")
check("总焦点 UserRole", role("total_focus", st) == 3600 and text("total_focus", st) != "")
check("总时长 UserRole", role("total_lifetime", st) == 7200 and text("total_lifetime", st) != "")
check("最后启动时间", text("last_started_at", st) == "2026-01-01 10:00"
      and role("last_started_at", st) == 100.0)
check("首次启动时间", text("first_seen_at", st) == "2026-01-01 09:00"
      and role("first_seen_at", st) == 90.0)
check("添加日期", text("added_date", st) == "2026-01-01 08:00"
      and role("added_date", st) == 80.0)
check("无添加日期显示占位", text("added_date", st_unwatched) == "—"
      and role("added_date", st_unwatched) == 0)
check("最后结束时间", text("last_ended_at", st) == "2026-01-01 11:00"
      and role("last_ended_at", st) == 110.0)
check("无结束时间显示占位", text("last_ended_at", st_unwatched) == "—"
      and role("last_ended_at", st_unwatched) == 0)
check("占位列显示占位", text("developer", st) == "—")

# --- 状态初始值 ---
check("未运行状态", st.status_value == 0 and st.status_text == "未运行")
check("状态单元格文本为空 + 提示", text("status", st) == ""
      and manager._render_cell("status", st).toolTip() == "未运行")
check("状态图标非空", not manager._render_cell("status", st).icon().isNull())
check("未监视状态", st_unwatched.status_value == -1 and st_unwatched.status_text == "未监视")
check("路径不存在状态", st_missing.status_value == -2 and st_missing.status_text == "路径不存在")
check("会话单元格未运行时为空", text("session_focus", st) == ""
      and role("session_focus", st) == -1)
check("会话时长未运行时为空", text("session_lifetime", st) == ""
      and role("session_lifetime", st) == -1)

# --- 运行中：实时值 ---
manager.update_status({main_path: {"focus": 30, "runtime_seconds": 90, "is_focused": True}})
check("聚焦状态值/提示", st.status_value == 2
      and manager._render_cell("status", st).toolTip() == "已聚焦")
check("会话焦点/时长写入", role("session_focus", st) == 30 and role("session_lifetime", st) == 90)
check("运行中总焦点叠加", role("total_focus", st) == 3630)
check("运行中总时长叠加", role("total_lifetime", st) == 7290)
check("运行中占比重新计算", text("focus_ratio", st) == "50%")

manager.update_status({main_path: {"focus": 30, "runtime_seconds": 90, "is_focused": False}})
check("运行未聚焦状态值/提示", st.status_value == 1
      and manager._render_cell("status", st).toolTip() == "运行中")

# --- 会话结束：结算进基准值并清空会话列 ---
manager.update_status({})
check("结算后回到未运行", st.status_value == 0 and st.running is False)
check("结算后基准值累加", st.base_focus == 3630 and st.base_lifetime == 7290)
check("结算后会话列清空", role("session_focus", st) == -1 and role("session_lifetime", st) == -1)
check("结算后总焦点保持", role("total_focus", st) == 3630)

# --- 负的实时值不扣减基准 ---
st.running = True
st.session_focus = -5
st.session_lifetime = -10
check("负会话值被钳到 0", manager._live_total(st, "focus") == 3630
      and manager._live_total(st, "lifetime") == 7290)
st.running = False
st.session_focus = -1
st.session_lifetime = -1

# --- 未监视/路径不存在的行忽略运行状态 ---
manager.update_status({unwatched_path: {"focus": 99, "runtime_seconds": 99}})
check("未监视行不显示运行状态", st_unwatched.status_value == -1
      and st_unwatched.running is False)
manager.update_status({missing_path: {"focus": 99, "runtime_seconds": 99}})
check("路径不存在行不显示运行状态", st_missing.status_value == -2
      and st_missing.running is False)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
