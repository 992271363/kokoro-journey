"""AI 使用评价：数据快照 / 提示词 / 接口调用 / 配置读写 / 对话框（离线，不联网）。"""
import _common  # noqa: F401

import sys
from datetime import datetime

from PySide6.QtWidgets import QApplication

from db.database import SessionLocal
from db.models import (
    AppUsageSummary, FocusActivity, ProcessSession, WatchedApplication,
)
from core import analysis as an
from core import ai_review as ar

_common.ensure_db()

app = QApplication(sys.argv)

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


FIXED = datetime(2026, 5, 20, 15, 0, 0)  # 周三
an._now = lambda: FIXED

# --- 合成数据：09:00–11:00 的会话，专注 09:30–10:15 ---
db = SessionLocal()
wapp = WatchedApplication(uid="u1", executable_name="Game.exe",
                          executable_path=r"C:\games\game.exe",
                          custom_name="环神", is_watched=True)
db.add(wapp)
db.flush()
summary = AppUsageSummary(
    application_id=wapp.id, first_seen_at=FIXED, last_seen_start_at=FIXED,
    last_seen_end_at=FIXED, total_lifetime_seconds=7200, total_focus_time_seconds=2700,
)
db.add(summary)
db.flush()
sess = ProcessSession(
    summary_id=summary.id, process_name="game",
    session_start_time=datetime(2026, 5, 20, 9, 0, 0),
    session_end_time=datetime(2026, 5, 20, 11, 0, 0),
    total_lifetime_seconds=7200, total_focus_seconds=2700,
)
db.add(sess)
db.flush()
db.add(FocusActivity(
    session_id=sess.id, window_title="t",
    focus_start_time=datetime(2026, 5, 20, 9, 30, 0),
    focus_end_time=datetime(2026, 5, 20, 10, 15, 0),
    focus_duration_seconds=2700,
))
db.commit()
db.close()
an.clear_analysis_cache()

# ---- 快照 ----
snap = ar.build_snapshot(an.SCOPE_TODAY)
check("快照范围标签 = 今天", snap["scope_label"] == "今天")
check("快照总专注 = 2700", snap["totals"]["focus_seconds"] == 2700)
check("快照总运行 = 7200", snap["totals"]["lifetime_seconds"] == 7200)
check("快照活跃天数 = 1", snap["totals"]["active_days"] == 1)
check("快照应用列表非空", len(snap["apps"]) >= 1)
check("应用显示名取自定义名", snap["apps"][0]["name"] == "环神")
check("快照含画像标签", isinstance(snap["persona"]["labels"], list))

text = ar.format_snapshot(snap)
check("提示文本含总专注", "总专注时长" in text)
check("提示文本含应用小节", "常用软件与游戏" in text)
check("提示文本含自定义名", "环神" in text)

system, user = ar.build_prompt(snap)
check("系统提示词非空", bool(system.strip()))
check("用户提示词含统计", "使用统计" in user and "环神" in user)

# ---- 接口地址拼接 ----
check("openai 端点拼接", ar._endpoint("https://x/v1", "/chat/completions")
      == "https://x/v1/chat/completions")
check("端点不重复拼接", ar._endpoint("https://x/v1/chat/completions", "/chat/completions")
      == "https://x/v1/chat/completions")
check("anthropic 端点", ar._endpoint("https://a/v1/", "/messages") == "https://a/v1/messages")


# ---- 假 Session 验证请求构造 / 解析 ----
class _FakeResp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeSession:
    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.resp


_real_get_session = ar.get_session

f = _FakeSession(_FakeResp(200, {"choices": [{"message": {"content": "# 你好"}}]}))
ar.get_session = lambda: f
cfg = ar.AiConfig(api_key="k", base_url="https://x/v1", model="m")
okc, got = ar._call_openai(cfg, "sys", "usr")
check("openai 解析成功", okc and got == "# 你好")
check("openai URL 正确", f.calls[0][0] == "https://x/v1/chat/completions")
check("openai 鉴权头", f.calls[0][1]["headers"]["Authorization"] == "Bearer k")
check("openai 模型入参", f.calls[0][1]["json"]["model"] == "m")
check("openai 含 system+user",
      [m["role"] for m in f.calls[0][1]["json"]["messages"]] == ["system", "user"])

f = _FakeSession(_FakeResp(200, {"content": [{"type": "text", "text": "评价A"}]}))
ar.get_session = lambda: f
acfg = ar.AiConfig(provider=ar.PROVIDER_ANTHROPIC, api_key="k",
                   base_url="https://a/v1", model="claude")
okc, got = ar._call_anthropic(acfg, "sys", "usr")
check("anthropic 解析成功", okc and got == "评价A")
check("anthropic URL 正确", f.calls[0][0] == "https://a/v1/messages")
check("anthropic 头正确",
      f.calls[0][1]["headers"]["x-api-key"] == "k"
      and "anthropic-version" in f.calls[0][1]["headers"])

f = _FakeSession(_FakeResp(401, None, "unauthorized"))
ar.get_session = lambda: f
okc, got = ar._call_openai(cfg, "s", "u")
check("openai HTTP 错误被捕获", not okc and "401" in got)

# ---- run_review ----
okc, got = ar.run_review(an.SCOPE_TODAY, ar.AiConfig(api_key=""))
check("缺 API Key 报错", not okc and "API Key" in got)

f = _FakeSession(_FakeResp(200, {"choices": [{"message": {"content": "OK"}}]}))
ar.get_session = lambda: f
okc, got = ar.run_review(an.SCOPE_TODAY, cfg)
check("run_review 端到端成功", okc and got == "OK")

ar.get_session = _real_get_session

# ---- 配置读写 ----
ar.save_config(ar.AiConfig(provider=ar.PROVIDER_ANTHROPIC, base_url="https://a/v1",
                           api_key="kk", model="mm"))
cfg = ar.load_config()
check("配置 provider 回读", cfg.provider == ar.PROVIDER_ANTHROPIC)
check("配置 base_url 回读", cfg.base_url == "https://a/v1")
check("配置 api_key 回读", cfg.api_key == "kk")
check("配置 model 回读", cfg.model == "mm")

# ---- 对话框 ----
ar.save_config(ar.AiConfig())  # 复位为默认，确保对话框读到默认值
from ui.ai_review import AiReviewDialog

dlg = AiReviewDialog()
check("对话框默认范围 = 本周", dlg._scope == an.SCOPE_WEEK)
check("输出只读", dlg.output.isReadOnly())
check("供应商选项数正确", dlg.combo_provider.count() == len(ar.PROVIDER_PRESETS))
check("未配置 Key 时展开设置", dlg.btn_config.isChecked())

idx = dlg.combo_provider.findData(ar.PROVIDER_ANTHROPIC)
dlg.combo_provider.setCurrentIndex(idx)
check("切换供应商回填地址", "anthropic" in dlg.edit_base.text())
check("切换供应商回填模型",
      dlg.edit_model.text() == ar.PROVIDER_PRESETS[ar.PROVIDER_ANTHROPIC]["model"])
dlg.close()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
