"""TokenManager：临近过期主动刷新、401 单飞刷新、失败触发登录过期。"""
import _common  # noqa: F401

import base64
import json
import sys
import time

import core.api as api
import core.token_manager as tm
from util import credentials


def make_jwt(exp):
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": exp}).encode("utf-8")).decode("ascii").rstrip("=")
    return f"hdr.{payload}.sig"


ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


check("解析 JWT exp", tm._access_expiry(make_jwt(1234)) == 1234.0)
check("畸形 token 无 exp", tm._access_expiry("bad") is None)

orig_refresh = api.api_refresh
orig_save = credentials.save_refresh_token
orig_clear = credentials.clear_refresh_token
api.api_refresh = lambda raw, device=None: (True, make_jwt(time.time() + 1800), "ref2")
credentials.save_refresh_token = lambda u, t: None
credentials.clear_refresh_token = lambda u: None

try:
    expired = []
    updated = []
    manager = tm.TokenManager(
        on_auth_expired=lambda: expired.append(True),
        remember_provider=lambda: True,
        device_id_provider=lambda: "dev-a",
        on_tokens_updated=updated.append,
    )
    manager.set_tokens(make_jwt(time.time() + 1800), "ref1", "alice", remember=True)
    check("未临近过期不刷新", manager.get_access_token() == manager.access_token)
    check("401 非当前令牌不刷新", manager.handle_401("stale") == manager.access_token)

    manager.set_tokens(make_jwt(time.time() + 30), "ref1", "alice", remember=True)
    before = manager.access_token
    fresh = manager.get_access_token()
    check("临近过期主动刷新", fresh != before and manager.refresh_token == "ref2")

    check("401 单飞刷新成功", manager.handle_401(fresh) == manager.access_token)
    check("刷新未触发登录过期", expired == [])
    check("令牌更新回调已调用", bool(updated))

    api.api_refresh = lambda raw, device=None: (False, None, None)
    check("刷新失败返回 None", manager.handle_401(manager.access_token, force=True) is None)
    check("刷新失败触发登录过期", expired == [True])
    check("刷新失败清空令牌", manager.access_token is None and manager.refresh_token is None)
finally:
    api.api_refresh = orig_refresh
    credentials.save_refresh_token = orig_save
    credentials.clear_refresh_token = orig_clear

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
