"""登录与同步请求：错误分类、5xx 有界重试、401 回调、畸形响应。"""
import _common  # noqa: F401

import sys

import requests

import core.api as api

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


class Resp:
    def __init__(self, status_code=200, payload=None, text="", json_error=False):
        self.status_code = status_code
        self.payload = payload
        self.text = text
        self.json_error = json_error

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(
                f"HTTP {self.status_code}", response=self)

    def json(self):
        if self.json_error:
            raise ValueError("bad json")
        return self.payload


class FakeSession:
    def __init__(self, results):
        self.results = list(results)
        self.calls = 0

    def post(self, *a, **k):
        self.calls += 1
        item = self.results.pop(0) if self.results else Resp(200, {})
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, *a, **k):
        return self.post(*a, **k)


orig_get_session = api.get_session
orig_backoff = api.RETRY_BACKOFF_SECONDS
api.RETRY_BACKOFF_SECONDS = (0, 0)


def use(*results):
    fake = FakeSession(results)
    api.get_session = lambda: fake
    return fake


try:
    fake = use(Resp(200, {"access_token": "tok", "refresh_token": "ref"}))
    status, token, refresh = api.api_login("u", "p")
    check("登录成功且返回令牌对", status == api.LoginStatus.SUCCESS
          and token == "tok" and refresh == "ref" and fake.calls == 1)

    fake = use(Resp(200, {"access_token": "new-tok", "refresh_token": "new-ref"}))
    ok, new_access, new_refresh = api.api_refresh("ref", "dev-a")
    check("刷新返回新令牌对", ok and new_access == "new-tok"
          and new_refresh == "new-ref" and fake.calls == 1)
    fake = use(Resp(401, {"detail": "expired"}))
    check("刷新 401 返回失败", api.api_refresh("old") == (False, None, None))
    fake = use(Resp(204))
    check("登出成功", api.api_logout("tok", "ref", "dev-a") is True)

    fake = use(Resp(400, {"detail": "bad"}))
    status, token, _refresh = api.api_login("u", "p")
    check("400 凭证错误", status == api.LoginStatus.INVALID_CREDENTIALS
          and token is None and fake.calls == 1)

    fake = use(Resp(401, {"detail": "bad"}))
    status, _token, _refresh = api.api_login("u", "p")
    check("401 凭证错误", status == api.LoginStatus.INVALID_CREDENTIALS
          and fake.calls == 1)

    fake = use(Resp(500, text="err"), Resp(200, {"access_token": "tok2"}))
    status, token, _refresh = api.api_login("u", "p")
    check("登录 5xx 重试后成功", status == api.LoginStatus.SUCCESS
          and token == "tok2" and fake.calls == 2)

    fake = use(Resp(500), Resp(502), Resp(503))
    status, token, _refresh = api.api_login("u", "p")
    check("登录 5xx 三次后失败", status == api.LoginStatus.NETWORK_ERROR
          and token is None and fake.calls == 3)

    fake = use(requests.Timeout("t"), requests.Timeout("t"), requests.Timeout("t"))
    status, _token, _refresh = api.api_login("u", "p")
    check("登录超时三次后失败", status == api.LoginStatus.NETWORK_ERROR
          and fake.calls == 3)

    fake = use(Resp(200, {"other": 1}))
    status, token, _refresh = api.api_login("u", "p")
    check("成功响应缺 token", status == api.LoginStatus.UNKNOWN_ERROR
          and token is None)

    fake = use(Resp(200, None, json_error=True))
    status, token, _refresh = api.api_login("u", "p")
    check("畸形 JSON 返回未知错误", status == api.LoginStatus.UNKNOWN_ERROR
          and token is None)

    expired = []
    fake = use(Resp(401, {"detail": "expired"}))
    sent = api.send_data_to_api([{"x": 1}], "/sync/sessions/", "tok",
                                on_auth_expired=lambda: expired.append(True))
    check("同步 401 返回失败并回调", sent is False and expired == [True]
          and fake.calls == 1)

    fake = use(Resp(500), Resp(200, {"ok": True}))
    sent = api.send_data_to_api([{"x": 1}], "/sync/sessions/", "tok")
    check("同步 5xx 重试后成功", sent is True and fake.calls == 2)

    fake = use(Resp(500), Resp(500), Resp(500))
    sent = api.send_data_to_api([{"x": 1}], "/sync/sessions/", "tok")
    check("同步 5xx 三次后失败", sent is False and fake.calls == 3)

    fake = use(Resp(400, {"detail": "bad"}))
    sent = api.send_data_to_api([{"x": 1}], "/sync/sessions/", "tok")
    check("同步 400 不重试", sent is False and fake.calls == 1)

    check("空数据不发请求", api.send_data_to_api([], "/sync/sessions/", "tok") is True)
finally:
    api.get_session = orig_get_session
    api.RETRY_BACKOFF_SECONDS = orig_backoff

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
