"""路径存在性：本机事实判断、路径变更、导入/导出不信任旧标记。"""
import _common  # noqa: F401

import json
import os
import sys

from db import io
from db.database import SessionLocal
from db.io import merge_import_json
from db.models import WatchedApplication
from db.repository import AppRepository
from util.path import app_location_dir, app_paths_exist, normalize_exe_path

_common.ensure_db()

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


root = _common.tmpdir("kokoro_paths_")
exe = os.path.join(root, "tracked.exe")
launch = os.path.join(root, "launch.exe")
exe2 = os.path.join(root, "tracked2.exe")
missing = os.path.join(root, "missing.exe")
for path in (exe, launch, exe2):
    with open(path, "w", encoding="utf-8") as f:
        f.write("x")

check("追踪路径与启动路径都存在", app_paths_exist(exe, launch) is True)
check("启动路径缺失", app_paths_exist(exe, missing) is False)
check("追踪路径缺失", app_paths_exist(missing, launch) is False)
check("空启动路径回退追踪路径", app_paths_exist(exe, "") is True)
check("打开位置优先启动路径",
      normalize_exe_path(app_location_dir(exe, launch)) == normalize_exe_path(root))
check("打开位置回退追踪路径",
      normalize_exe_path(app_location_dir(exe, missing)) == normalize_exe_path(root))
check("两个路径都不存在时无打开位置", app_location_dir(missing, missing) == "")

exe_norm = normalize_exe_path(exe)
AppRepository.add_app(exe_norm, "tracked.exe")
info = next((a for a in AppRepository.get_all_apps() if a.exe_path == exe_norm), None)
check("新应用按事实显示存在", info is not None and info.is_path_exist is True)
check("新应用带添加日期", info is not None and bool(info.added_at))

check("改启动路径为缺失", AppRepository.set_launch_path(exe_norm, missing))
info = next((a for a in AppRepository.get_all_apps() if a.exe_path == exe_norm), None)
check("启动路径缺失立即变红", info is not None and info.is_path_exist is False)

check("改启动路径为存在", AppRepository.set_launch_path(exe_norm, launch))
info = next((a for a in AppRepository.get_all_apps() if a.exe_path == exe_norm), None)
check("启动路径恢复后变绿", info is not None and info.is_path_exist is True)

ok_change, _err = AppRepository.change_tracking_path(exe_norm, missing)
check("改追踪路径为缺失", ok_change)
missing_norm = normalize_exe_path(missing)
info = next((a for a in AppRepository.get_all_apps() if a.exe_path == missing_norm), None)
check("追踪路径缺失立即变红", info is not None and info.is_path_exist is False)

ok_change, _err = AppRepository.change_tracking_path(missing_norm, exe2)
check("改追踪路径为存在", ok_change)
exe2_norm = normalize_exe_path(exe2)
info = next((a for a in AppRepository.get_all_apps() if a.exe_path == exe2_norm), None)
check("追踪路径恢复后变绿", info is not None and info.is_path_exist is True)

db = SessionLocal()
try:
    app = db.query(WatchedApplication).filter_by(executable_path=exe2_norm).first()
    app.is_path_exist = False
    db.commit()
finally:
    db.close()
info = next((a for a in AppRepository.get_all_apps() if a.exe_path == exe2_norm), None)
check("列表忽略数据库旧标记", info is not None and info.is_path_exist is True)

payload = {
    "applications": [{
        "exe_name": "tracked2.exe",
        "executable_path": exe2,
        "launch_path": launch,
        "is_path_exist": False,
    }],
}
payload_path = os.path.join(root, "merge.json")
with open(payload_path, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False)
ok_merge, _stats = merge_import_json(payload_path)
db = SessionLocal()
try:
    app = db.query(WatchedApplication).filter_by(executable_path=exe2_norm).first()
    check("合并导入按本机事实重算", ok_merge and app is not None and app.is_path_exist is True)
finally:
    db.close()

export_path = os.path.join(root, "export.json")
ok_export, _msg = io.export_data(export_path, "json")
with open(export_path, encoding="utf-8") as f:
    exported = json.load(f)
entry = next((a for a in exported["applications"] if a["executable_path"] == exe2_norm), None)
check("导出按本机事实重算", ok_export and entry is not None and entry["is_path_exist"] is True)

AppRepository.delete_app_completely(exe2_norm)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
