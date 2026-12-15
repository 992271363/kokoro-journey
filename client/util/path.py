import os


def normalize_exe_path(path: str) -> str:
    if not path:
        return ""
    return os.path.normcase(os.path.normpath(path.strip()))


def app_paths_exist(executable_path: str, launch_path: str = None) -> bool:
    """本机事实判断：追踪路径和实际启动路径都必须存在。"""
    exe_path = normalize_exe_path(executable_path)
    if not exe_path or not os.path.isfile(exe_path):
        return False
    effective_launch = normalize_exe_path(launch_path) if launch_path else exe_path
    return os.path.isfile(effective_launch)


def app_location_dir(executable_path: str, launch_path: str = None) -> str:
    """返回“打开到游戏所在位置”应打开的目录：启动路径优先，缺失回退追踪路径。"""
    launch = normalize_exe_path(launch_path) if launch_path else ""
    if launch and os.path.isfile(launch):
        return os.path.dirname(launch)
    exe = normalize_exe_path(executable_path)
    if exe and os.path.isfile(exe):
        return os.path.dirname(exe)
    return ""


import sys
import json


def _program_dir() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _settings_dir() -> str:
    """settings.json 的固定位置（始终在 AppData，不随程序位置变化）。"""
    local_appdata = os.environ.get("LOCALAPPDATA")
    if not local_appdata:
        local_appdata = os.path.expanduser("~\\AppData\\Local")
    return os.path.join(local_appdata, "Kokoro Journey")


def _from_cmdline() -> str | None:
    for arg in sys.argv[1:]:
        if arg.startswith("--data-dir="):
            return os.path.normpath(arg.split("=", 1)[1].strip().strip('"'))
    return None


def _from_portable() -> str | None:
    if os.path.exists(os.path.join(_program_dir(), "portable.txt")):
        return os.path.join(_program_dir(), "data")
    return None


def _from_settings_json() -> str | None:
    path = os.path.join(_settings_dir(), "settings.json")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            d = data.get("dataDirectory")
            if d and os.path.isdir(d):
                return os.path.normpath(d)
        except Exception:
            pass
    return None


def _default_appdata() -> str:
    return os.path.join(_settings_dir(), "data")


def get_data_dir() -> str:
    for fn in (_from_cmdline, _from_portable, _from_settings_json, _default_appdata):
        d = fn()
        if d:
            return d
    return _default_appdata()


def data_dir_source() -> str:
    """返回当前数据目录的解析来源，便于启动日志排查。"""
    if _from_cmdline():
        return "--data-dir 命令行"
    if _from_portable():
        return "portable.txt"
    if _from_settings_json():
        return "settings.json"
    return "默认 AppData"


def is_data_dir_configured() -> bool:
    """只要 settings.json/portable 给出了有效数据目录即视为已配置。

    不再要求 local_client.db 已存在——缺失时由 create_db_and_tables() 新建，
    避免“更改存储位置到新目录后重启又弹向导、选择被改回默认”。
    """
    return (_from_settings_json() or _from_portable()) is not None
