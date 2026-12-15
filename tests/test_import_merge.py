"""合并导入：校验/试运行不改库/新增与去重/日统计由会话重建。"""
import _common  # noqa: F401

import copy
import datetime
import json
import os
import sys

from db.database import SessionLocal
from db.io import merge_import_json
from db.models import (
    AppDailyUsage, AppUsageSummary, FocusActivity, ProcessSession, WatchedApplication,
)
from util.path import normalize_exe_path

_common.ensure_db()

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


root = _common.tmpdir("kokoro_merge_")
exe_path = normalize_exe_path(r"c:\test\merge\merge.exe")


def write_json(name, payload):
    path = os.path.join(root, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    return path


def app_count():
    db = SessionLocal()
    try:
        return db.query(WatchedApplication).filter_by(executable_path=exe_path).count()
    finally:
        db.close()


def session_count():
    db = SessionLocal()
    try:
        return db.query(ProcessSession).join(
            AppUsageSummary, ProcessSession.summary_id == AppUsageSummary.id
        ).join(
            WatchedApplication, AppUsageSummary.application_id == WatchedApplication.id
        ).filter(WatchedApplication.executable_path == exe_path).count()
    finally:
        db.close()


def fetch(path=exe_path):
    db = SessionLocal()
    try:
        app = db.query(WatchedApplication).filter_by(executable_path=path).first()
        if not app:
            return None
        summary = db.query(AppUsageSummary).filter_by(application_id=app.id).first()
        daily = db.query(AppDailyUsage).filter_by(application_id=app.id) \
            .order_by(AppDailyUsage.date).all()
        acts = db.query(FocusActivity).join(
            ProcessSession, FocusActivity.session_id == ProcessSession.id
        ).filter(ProcessSession.summary_id == summary.id).count()
        return {
            "app": app,
            "summary": summary,
            "daily": [(r.date, r.lifetime_seconds, r.focus_seconds) for r in daily],
            "activities": acts,
        }
    finally:
        db.close()


payload = {
    "export_info": {"version": "2.0"},
    "applications": [{
        "name": "merge",
        "exe_name": "merge.exe",
        "custom_name": "合并游戏",
        "uid": "uid-merge-1",
        "executable_path": r"C:\Test\Merge\merge.exe",
        "launch_path": r"C:\Test\Merge\merge.exe",
        "is_watched": False,
        "is_process_path_different": True,
        "is_path_exist": True,
        "launch_with_le": True,
        "total_focus_hours": 1.0,
        "total_lifetime_hours": 2.0,
        "first_seen": "2026-01-01 09:00:00",
        "last_seen": "2026-01-02 12:00:00",
        "daily_usage": [{"date": "2026-01-02", "focus_hours": 99}],
        "sessions": [{
            "start_time": "2026-01-01T23:00:00",
            "end_time": "2026-01-02T01:00:00",
            "focus_hours": 1.0,
            "lifetime_hours": 2.0,
            "window_activities": [{
                "window_title": "窗口",
                "focus_start_time": "2026-01-01T23:30:00",
                "focus_end_time": "2026-01-02T00:30:00",
                "focus_hours": 1.0,
            }],
        }],
    }],
}

okk, stats = merge_import_json(os.path.join(root, "missing.json"))
check("文件不存在时报错", okk is False and stats.get("error") == "文件不存在")

bad = os.path.join(root, "bad.json")
with open(bad, "w", encoding="utf-8") as f:
    f.write("{ not json")
okk, stats = merge_import_json(bad)
check("JSON 解析失败时报错", okk is False and "JSON 解析失败" in stats.get("error", ""))

empty = write_json("empty.json", {"applications": []})
okk, stats = merge_import_json(empty)
check("无应用数据时报错", okk is False and stats.get("error") == "JSON 中无应用数据")

path = write_json("merge.json", payload)
okk, stats = merge_import_json(path, dry_run=True)
check("试运行成功", okk is True)
check("试运行统计新增 1 应用/1 会话",
      stats["apps_added"] == 1 and stats["sessions_added"] == 1)
check("试运行不写库", app_count() == 0 and session_count() == 0)
check("试运行不生成备份", stats["bak_path"] == "")

okk, stats = merge_import_json(path)
check("正式导入成功", okk is True)
check("正式导入统计", stats["apps_added"] == 1 and stats["apps_updated"] == 0
      and stats["uid_conflicts"] == 0)
check("正式导入生成备份", bool(stats["bak_path"]) and os.path.exists(stats["bak_path"]))
check("导入后只有 1 个会话/1 条焦点", session_count() == 1 and fetch()["activities"] == 1)

data = fetch()
app, summary = data["app"], data["summary"]
check("应用字段写入", app.custom_name == "合并游戏" and app.uid == "uid-merge-1")
check("布尔/路径字段写入",
      app.is_watched is False and app.launch_with_le is True
      and app.is_process_path_different is True)
check("汇总时长来自 JSON", summary.total_focus_time_seconds == 3600
      and summary.total_lifetime_seconds == 7200)
check("首次/最后时间写入",
      summary.first_seen_at.strftime("%Y-%m-%d %H:%M") == "2026-01-01 09:00"
      and summary.last_seen_end_at.strftime("%Y-%m-%d %H:%M") == "2026-01-02 12:00")
check("日统计忽略 JSON 的 daily_usage，由会话重建",
      data["daily"] == [
          (datetime.date(2026, 1, 1), 3600, 1800),
          (datetime.date(2026, 1, 2), 3600, 1800),
      ])
check("日统计写入行数", stats["daily_upserted"] == 2 and stats["focus_clamped"] == 0)

okk, stats = merge_import_json(path, dry_run=True)
check("已存在应用的试运行统计更新", okk is True and stats["apps_updated"] == 1
      and stats["sessions_added"] == 0)
check("已存在应用的试运行不改库",
      session_count() == 1 and len(fetch()["daily"]) == 2)

okk, stats = merge_import_json(path)
check("重复导入成功", okk is True)
check("重复导入更新而非新增",
      stats["apps_added"] == 0 and stats["apps_updated"] == 1)
check("重复导入会话去重",
      stats["sessions_added"] == 0 and session_count() == 1)
check("重复导入日统计仍为 2 行", stats["daily_upserted"] == 2)

changed_uid = copy.deepcopy(payload)
changed_uid["applications"][0]["uid"] = "uid-should-not-apply"
okk, stats = merge_import_json(write_json("merge_changed_uid.json", changed_uid))
check("已存在应用不覆盖本机 uid",
      okk is True and fetch()["app"].uid == "uid-merge-1")

other_path = normalize_exe_path(r"c:\test\merge\other.exe")
conflict_payload = {
    "applications": [{
        "exe_name": "other.exe",
        "uid": "uid-merge-1",
        "executable_path": r"C:\Test\Merge\other.exe",
    }],
}
okk, stats = merge_import_json(write_json("merge_uid_conflict.json", conflict_payload))
other = fetch(other_path)["app"]
check("uid 冲突时保留自动生成值且导入不中断",
      okk is True and stats["uid_conflicts"] == 1
      and other is not None and other.uid != "uid-merge-1" and bool(other.uid))

third_path = normalize_exe_path(r"c:\test\merge\third.exe")
long_uid_payload = {
    "applications": [{
        "exe_name": "third.exe",
        "uid": "x" * 65,
        "executable_path": r"C:\Test\Merge\third.exe",
    }],
}
okk, stats = merge_import_json(write_json("merge_uid_too_long.json", long_uid_payload))
third = fetch(third_path)["app"]
check("超长 uid 回退且导入不中断",
      okk is True and stats["uid_conflicts"] == 1
      and third is not None and third.uid != "x" * 65 and bool(third.uid))

# ---- 合并导入失败时必须整体回滚，不能留下部分应用/会话 ----
atomic_a = normalize_exe_path(r"c:\test\merge\atomic_a.exe")
atomic_b = normalize_exe_path(r"c:\test\merge\atomic_b.exe")
atomic_payload = {
    "applications": [
        {
            "exe_name": "atomic_a.exe",
            "uid": "uid-atomic-a",
            "executable_path": r"C:\Test\Merge\atomic_a.exe",
            "sessions": [{
                "start_time": "2026-01-01T10:00:00",
                "end_time": "2026-01-01T11:00:00",
                "lifetime_hours": 1.0,
                "focus_hours": 0.5,
                "window_activities": [],
            }],
        },
        {
            "exe_name": "atomic_b.exe",
            "uid": "uid-atomic-b",
            "executable_path": r"C:\Test\Merge\atomic_b.exe",
            "sessions": [{"start_time": "not-a-date"}],
        },
    ],
}
okk, stats = merge_import_json(write_json("merge_atomic_fail.json", atomic_payload))
check("导入中途失败返回错误", okk is False and "error" in stats)
check("导入中途失败不留下第一个应用", fetch(atomic_a) is None)
check("导入中途失败不留下第二个应用", fetch(atomic_b) is None)

# 已存在应用先被更新，随后失败：汇总也必须回到导入前
before_guard = fetch()
atomic_c = normalize_exe_path(r"c:\test\merge\atomic_c.exe")
guard_payload = {
    "applications": [
        {
            "exe_name": "merge.exe",
            "uid": "uid-merge-1",
            "executable_path": r"C:\Test\Merge\merge.exe",
            "total_focus_hours": 99,
            "total_lifetime_hours": 99,
            "sessions": [],
        },
        {
            "exe_name": "atomic_c.exe",
            "uid": "uid-atomic-c",
            "executable_path": r"C:\Test\Merge\atomic_c.exe",
            "sessions": [{"start_time": "not-a-date"}],
        },
    ],
}
okk, stats = merge_import_json(write_json("merge_atomic_guard.json", guard_payload))
after_guard = fetch()
check("导入中途失败不修改已有汇总",
      okk is False
      and after_guard["summary"].total_focus_time_seconds
      == before_guard["summary"].total_focus_time_seconds
      and after_guard["summary"].total_lifetime_seconds
      == before_guard["summary"].total_lifetime_seconds)
check("导入中途失败不留下新增应用", fetch(atomic_c) is None)

# commit=False 只 flush；调用方 rollback 后不得持久化
from core.tracker import add_or_get_watched_app  # noqa: E402

deferred_path = normalize_exe_path(r"c:\test\merge\deferred.exe")
db = SessionLocal()
try:
    deferred_app = add_or_get_watched_app(
        db, deferred_path, "deferred.exe", commit=False)
    check("commit=False 后应用在会话内可见", deferred_app.id is not None)
    db.rollback()
finally:
    db.close()
check("commit=False 后 rollback 不持久化", fetch(deferred_path) is None)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
