"""时间线核心：区间栈、节点归属、专注并集与 JSON 导入保护。"""
import _common  # noqa: F401

import datetime
import json
import os
import sys

_common.ensure_db()

from db.database import SessionLocal
from db.models import (
    AppUsageSummary,
    FocusActivity,
    ProcessSession,
    WatchedApplication,
    generate_uid,
)
from core import timeline as tl
from db import io as db_io
from util.path import normalize_exe_path

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def make_app(name):
    path = normalize_exe_path(rf"c:\test\timeline\{name}.exe")
    db = SessionLocal()
    try:
        app = WatchedApplication(
            uid=generate_uid(),
            executable_name=f"{name}.exe",
            executable_path=path,
            launch_path=path,
            created_at=datetime.datetime.now(),
        )
        db.add(app)
        db.flush()
        db.add(AppUsageSummary(application_id=app.id))
        db.commit()
        return app.id
    finally:
        db.close()


def add_session(app_id, start, end, focus_ranges):
    db = SessionLocal()
    try:
        summary = db.query(AppUsageSummary).filter_by(application_id=app_id).one()
        focus_total = sum(int((e - s).total_seconds()) for s, e in focus_ranges)
        session = ProcessSession(
            summary_id=summary.id,
            session_uid=generate_uid(),
            process_name="timeline.exe",
            session_start_time=start,
            session_end_time=end,
            total_lifetime_seconds=int((end - start).total_seconds()),
            total_focus_seconds=focus_total,
            synced=True,
        )
        db.add(session)
        db.flush()
        for s, e in focus_ranges:
            db.add(FocusActivity(
                session_id=session.id,
                window_title="win",
                focus_start_time=s,
                focus_end_time=e,
                focus_duration_seconds=int((e - s).total_seconds()),
            ))
        db.commit()
        return session.id
    finally:
        db.close()


# --- 1) 时间线 CRUD ---
t1 = tl.create_timeline("游戏记录", "测试")
t2 = tl.create_timeline("学习记录")
check("创建时间线", t1["title"] == "游戏记录" and len(tl.list_timelines()) >= 2)
updated = tl.update_timeline(t1["id"], title="游戏流程", color="#3b82f6")
check("更新时间线", updated["title"] == "游戏流程" and updated["color"] == "#3b82f6")

# --- 2) 区间栈 ---
base = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(hours=2)
parent = tl.start_interval(t1["id"], "总流程", at=base)
child = tl.start_interval(t1["id"], "第一章", at=base + datetime.timedelta(minutes=10))
check("子区间自动挂到最深活动区间", child["parent_id"] == parent["id"])
try:
    tl.end_interval(parent["id"], at=base + datetime.timedelta(minutes=20))
    blocked = False
except tl.TimelineError:
    blocked = True
check("子区间未结束时父区间不能结束", blocked)

try:
    tl.start_interval(t2["id"], "别的线", at=base + datetime.timedelta(minutes=15))
    cross_blocked = False
except tl.TimelineError:
    cross_blocked = True
check("全局只允许一个活动区间栈", cross_blocked)

try:
    tl.update_interval(child["id"], start_at=base - datetime.timedelta(minutes=1))
    parent_time_blocked = False
except tl.TimelineError:
    parent_time_blocked = True
check("子区间不能早于父区间", parent_time_blocked)

tl.end_interval(child["id"], at=base + datetime.timedelta(minutes=25))
tl.end_interval(parent["id"], at=base + datetime.timedelta(minutes=30))
check("区间栈结束后无活动区间", tl.active_interval() is None)

# --- 3) 节点归属最深层区间 ---
p2 = tl.start_interval(t1["id"], "外层", at=base + datetime.timedelta(minutes=40))
c2 = tl.start_interval(t1["id"], "内层", at=base + datetime.timedelta(minutes=45))
m = tl.add_marker(t1["id"], at=base + datetime.timedelta(minutes=46),
                 title="剧情", content="这里很好")
entries = tl.get_timeline_entries(t1["id"])


def _all_intervals(nodes):
    for node in nodes:
        yield node
        yield from _all_intervals(node["children"])


inner = next(x for x in _all_intervals(entries["intervals"]) if x["id"] == c2["id"])
check("节点归属最深区间",
      any(x["id"] == m["id"] for x in inner["markers"]))
tl.end_interval(c2["id"], at=base + datetime.timedelta(minutes=50))
tl.end_interval(p2["id"], at=base + datetime.timedelta(minutes=55))

outside = tl.add_marker(t1["id"], at=base + datetime.timedelta(hours=1),
                       content="区间外")
entries = tl.get_timeline_entries(t1["id"])
check("区间外节点进入未归属区",
      any(x["id"] == outside["id"] for x in entries["markers"]))

mood = tl.add_marker(t1["id"], title="心情", mood_type="joy", mood_score=7.26)
check("心情程度按 0.5 归一", mood["mood_score"] == 7.5)
clamped = tl.add_marker(t1["id"], title="越界", mood_type="joy", mood_score=12)
check("心情程度上限 10", clamped["mood_score"] == 10.0)
tl.update_marker(mood["id"], mood_type="")
entries = tl.get_timeline_entries(t1["id"])
cleared = next(x for x in entries["markers"] if x["id"] == mood["id"])
check("清除心情同时清空程度", cleared["mood_type"] is None
      and cleared["mood_score"] is None)

# --- 4) 专注并集 / 空档 / 按应用明细 ---
app_a = make_app("app_a")
app_b = make_app("app_b")
d = datetime.datetime(2026, 12, 22, 10, 0, 0)
sess_a = add_session(app_a, d, d + datetime.timedelta(minutes=10), [
    (d, d + datetime.timedelta(minutes=2)),
    (d + datetime.timedelta(minutes=4), d + datetime.timedelta(minutes=6)),
    (d + datetime.timedelta(minutes=5), d + datetime.timedelta(minutes=8)),
])
add_session(app_b, d + datetime.timedelta(minutes=3),
            d + datetime.timedelta(minutes=7), [
                (d + datetime.timedelta(minutes=3), d + datetime.timedelta(minutes=5)),
            ])
focus = tl.focus_for_range(d, d + datetime.timedelta(minutes=10))
check("墙钟 10 分钟", focus["wall_seconds"] == 600)
check("重叠专注按并集 = 7 分钟", focus["focus_seconds"] == 420)
check("间断 = 3 分钟", focus["gap_seconds"] == 180)
by_app = {x["app_id"]: x["seconds"] for x in focus["by_app"]}
check("应用 A 并集 6 分钟", by_app.get(app_a) == 360)
check("应用 B 并集 2 分钟", by_app.get(app_b) == 120)

point = tl.focus_for_point(d + datetime.timedelta(minutes=5, seconds=30))
check("时间点命中专注区间", point is not None and point["app_id"] == app_a)
check("时间点无记录返回 None",
      tl.focus_for_point(d - datetime.timedelta(minutes=1)) is None)

# --- 5) 会话关联与回填（按 UID，不按时间）---
db = SessionLocal()
try:
    sess_a_uid = db.query(ProcessSession.session_uid).filter_by(id=sess_a).scalar()
finally:
    db.close()
m2 = tl.add_marker(t2["id"], at=d + datetime.timedelta(minutes=5), title="关联",
                   source_session_uid=sess_a_uid)
linked = tl.reconcile_timeline_sessions(t2["id"])
check("会话关联表已补记录", linked >= 1 and sess_a in tl.timeline_session_ids(t2["id"]))
entries2 = tl.get_timeline_entries(t2["id"])
check("节点 session_id 已按 UID 回填",
      entries2["markers"][0]["session_id"] == sess_a)

m3 = tl.add_marker(t2["id"], at=d + datetime.timedelta(minutes=5), title="仅时间相同")
tl.reconcile_timeline_sessions(t2["id"])
entries3 = tl.get_timeline_entries(t2["id"])
only_time = next(x for x in entries3["markers"] if x["id"] == m3["id"])
check("仅时间重叠不会自动关联", only_time["session_id"] is None)

# --- 6) JSON 导入保护 ---
tmp = _common.tmpdir("timeline_import_")
path = os.path.join(tmp, "data.json")
with open(path, "w", encoding="utf-8") as f:
    json.dump({}, f)
ok_export, export_msg = db_io.export_data(path, "json")
check("有时间线数据时拒绝对 JSON 导出", not ok_export and "时间线" in export_msg)
ok_import, msg = db_io.import_data(path)
check("有时间线数据时拒绝对 JSON 导入", not ok_import and "时间线" in msg)
check("拒绝后时间线仍存在", len(tl.list_timelines()) >= 2)

# --- 7) 删除 ---
tl.delete_marker(m2["id"])
check("删除节点后条目减少",
      all(x["id"] != m2["id"] for x in tl.get_timeline_entries(t2["id"])["markers"]))
tl.delete_timeline(t2["id"])
check("删除时间线后列表不再显示",
      all(x["id"] != t2["id"] for x in tl.list_timelines()))

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
