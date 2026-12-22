"""时间线页面：加载、树展示、详情与区间按钮状态。"""
import _common  # noqa: F401

import datetime
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

_common.ensure_db()

from core import timeline as tl
from ui.timeline import TimelinePage, TimelineDialog

app = QApplication(sys.argv)
ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


t = tl.create_timeline("UI 时间线")
m = tl.add_marker(t["id"], at=datetime.datetime.now() - datetime.timedelta(minutes=5),
                 title="剧情节点", content="不错的演出")
iv = tl.start_interval(t["id"], "第一章",
                       at=datetime.datetime.now() - datetime.timedelta(minutes=10))
tl.end_interval(iv["id"], at=datetime.datetime.now() - datetime.timedelta(minutes=1))

page = TimelinePage()
page.reload(t["id"])
app.processEvents()

check("时间线列表已加载",
      page.list_timelines.count() >= 1
      and page.list_timelines.currentItem().data(Qt.UserRole)["id"] == t["id"])
def _walk(item):
    yield item
    for i in range(item.childCount()):
        yield from _walk(item.child(i))


all_items = []
for i in range(page.tree.topLevelItemCount()):
    all_items.extend(_walk(page.tree.topLevelItem(i)))
check("树中有区间和节点",
      any(x.data(0, Qt.UserRole)[0] == "interval" for x in all_items)
      and any(x.data(0, Qt.UserRole)[0] == "marker" for x in all_items))

marker_item = next(
    (x for x in all_items
     if x.data(0, Qt.UserRole)[0] == "marker"
     and x.data(0, Qt.UserRole)[1]["id"] == m["id"]),
    None,
)
check("找到节点项", marker_item is not None)
page.tree.setCurrentItem(marker_item)
app.processEvents()
check("详情显示节点内容",
      "剧情节点" in page.detail.text() and "不错的演出" in page.detail.text())
check("无活动区间时结束按钮禁用", not page.btn_end_interval.isEnabled())

active = tl.start_interval(t["id"], "第二章",
                           at=datetime.datetime.now() - datetime.timedelta(minutes=1))
page.reload(t["id"])
app.processEvents()
check("有活动区间时结束按钮启用", page.btn_end_interval.isEnabled())
tl.end_interval(active["id"])

dlg = TimelineDialog()
check("时间线弹窗可创建", dlg.windowTitle() == "时间线")
dlg.close()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
