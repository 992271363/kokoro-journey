"""快速记录窗口：节点、开始区间、结束区间。"""
import _common  # noqa: F401

import datetime
import sys

from PySide6.QtWidgets import QApplication, QDialog

_common.ensure_db()

from core import timeline as tl
from db.database import SessionLocal
from db.models import AppUsageSummary, ProcessSession, WatchedApplication, generate_uid
from ui.timeline_capture import TimelineCaptureDialog
from util.path import normalize_exe_path

app = QApplication(sys.argv)
ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


t = tl.create_timeline("记录测试")


def select_timeline(dlg):
    for i in range(dlg.combo_timeline.count()):
        if dlg.combo_timeline.itemData(i) == t["id"]:
            dlg.combo_timeline.setCurrentIndex(i)
            return


dlg = TimelineCaptureDialog()
select_timeline(dlg)
dlg.edit_title.setText("时间点")
dlg.edit_content.setPlainText("留言")
dlg.mood_picker._buttons["joy"].click()
dlg.stars.set_value(7.5)
dlg.btn_clear_score.click()
check("清除程度保留心情",
      dlg.stars.value() == 0 and dlg.mood_picker.selected_mood() == "joy")
dlg.stars.set_value(7.5)
dlg._save()
check("保存时间节点", dlg.result() == QDialog.Accepted and "时间节点" in dlg.saved_message)
entries = tl.get_timeline_entries(t["id"])
saved_marker = next(x for x in entries["markers"] if x["title"] == "时间点")
check("节点已写入", saved_marker is not None)
check("心情与程度已保存",
      saved_marker["mood_type"] == "joy" and saved_marker["mood_score"] == 7.5)

dlg = TimelineCaptureDialog()
select_timeline(dlg)
dlg.combo_mode.setCurrentIndex(1)
check("开始区间时禁用心情", not dlg._mood_section.isEnabled())
dlg.edit_title.setText("第一章")
dlg._save()
active = tl.active_interval()
check("开始区间", dlg.result() == QDialog.Accepted and active is not None
      and active["title"] == "第一章")

dlg = TimelineCaptureDialog()
select_timeline(dlg)
dlg.combo_mode.setCurrentIndex(2)
dlg.edit_title.setText("章节结束")
dlg._save()
check("结束区间", dlg.result() == QDialog.Accepted and tl.active_interval() is None)
entries = tl.get_timeline_entries(t["id"])
check("结束留言写成节点",
      any(x["title"] == "章节结束" for x in entries["markers"]))

# 正在运行的会话：先存 UID，会话入库后精确回填。
live_uid = "live-session-uid"
dlg = TimelineCaptureDialog(live_session={
    "session_uid": live_uid,
    "name": "进行中的游戏",
    "runtime_seconds": 125,
})
select_timeline(dlg)
_session_choice = dlg.combo_session.currentData()
check("可选当前运行会话",
      _session_choice and _session_choice[0] == "live"
      and _session_choice[1] == live_uid)
dlg.edit_title.setText("运行中打点")
dlg._save()

db = SessionLocal()
try:
    path = normalize_exe_path(r"c:\test\timeline\live.exe")
    app = WatchedApplication(
        uid=generate_uid(), executable_name="live.exe",
        executable_path=path, launch_path=path,
        created_at=datetime.datetime.now())
    db.add(app)
    db.flush()
    summary = AppUsageSummary(application_id=app.id)
    db.add(summary)
    db.flush()
    now = datetime.datetime.now()
    session = ProcessSession(
        summary_id=summary.id,
        session_uid=live_uid,
        process_name="live.exe",
        session_start_time=now - datetime.timedelta(minutes=5),
        session_end_time=now + datetime.timedelta(minutes=5),
        total_lifetime_seconds=600,
        total_focus_seconds=0,
        synced=True,
    )
    db.add(session)
    db.commit()
    live_session_id = session.id
finally:
    db.close()

tl.reconcile_timeline_sessions(t["id"])
entries = tl.get_timeline_entries(t["id"])
live_marker = next(x for x in entries["markers"] if x["title"] == "运行中打点")
check("运行中会话按 UID 回填", live_marker["session_id"] == live_session_id)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
