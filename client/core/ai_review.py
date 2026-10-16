"""AI 使用评价：把本地使用统计整理成快照，调用常见 LLM 接口生成评价。

支持的接口格式（最常见的两类）：
- OpenAI 兼容：POST {base}/chat/completions，Authorization: Bearer <key>
  （覆盖 OpenAI / DeepSeek / 通义 / Moonshot / Ollama 等）
- Anthropic：POST {base}/messages，x-api-key + anthropic-version

配置存于 settings.json：aiProvider / aiBaseUrl / aiApiKey / aiModel / aiTimeout。
本模块不依赖 Qt，便于单测。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

import requests

from core.http_client import get_session
from util.config import Settings
from util.format import format_seconds_to_text

PROVIDER_OPENAI = "openai"
PROVIDER_ANTHROPIC = "anthropic"

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_TIMEOUT = 60

# 供 UI 使用的预设（切换供应商时回填默认地址/模型）
PROVIDER_PRESETS = {
    PROVIDER_OPENAI: {
        "label": "OpenAI 兼容",
        "base_url": DEFAULT_BASE_URL,
        "model": DEFAULT_MODEL,
    },
    PROVIDER_ANTHROPIC: {
        "label": "Anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-3-5-sonnet-latest",
    },
}

_MAX_APPS = 12  # 快照里最多列出多少个应用

SYSTEM_PROMPT = (
    "你是一位友好、客观的「电脑使用习惯分析师」。用户会给你一份来自本地软件的"
    "使用统计（专注时长、运行时长、常用软件/游戏、作息画像等）。请据此写一份中文评价，"
    "要求：\n"
    "1. 用 Markdown 组织，包含四个小节：『一句话总结』『使用习惯』『常用软件与游戏』『小建议』。\n"
    "2. 结合给出的具体数字（时长、占比、时段）来点评，不要编造数据里没有的信息。\n"
    "3. 常用软件与游戏：挑 3-6 个有代表性的做简短点评（可能是游戏/娱乐，也可能是生产力工具），"
    "语气轻松、不评判道德。\n"
    "4. 小建议给 2-3 条，具体、可执行，不要空泛说教。\n"
    "5. 整体口吻像朋友聊天，控制在 400 字以内。"
)


@dataclass
class AiConfig:
    provider: str = PROVIDER_OPENAI
    base_url: str = DEFAULT_BASE_URL
    api_key: str = ""
    model: str = DEFAULT_MODEL
    timeout: int = DEFAULT_TIMEOUT


def load_config() -> AiConfig:
    s = Settings()
    provider = str(s.get("aiProvider", PROVIDER_OPENAI) or PROVIDER_OPENAI)
    if provider not in PROVIDER_PRESETS:
        provider = PROVIDER_OPENAI
    return AiConfig(
        provider=provider,
        base_url=str(s.get("aiBaseUrl", DEFAULT_BASE_URL) or DEFAULT_BASE_URL).strip(),
        api_key=str(s.get("aiApiKey", "") or "").strip(),
        model=str(s.get("aiModel", DEFAULT_MODEL) or DEFAULT_MODEL).strip(),
        timeout=int(s.get("aiTimeout", DEFAULT_TIMEOUT) or DEFAULT_TIMEOUT),
    )


def save_config(cfg: AiConfig) -> None:
    s = Settings()
    s.set("aiProvider", cfg.provider)
    s.set("aiBaseUrl", cfg.base_url)
    s.set("aiApiKey", cfg.api_key)
    s.set("aiModel", cfg.model)
    s.set("aiTimeout", int(cfg.timeout))


# ---------------- 数据快照 ----------------

def _display_name_map() -> Dict[str, str]:
    """exe 名（无扩展名）-> 用户可见名称（自定义名优先）。"""
    out: Dict[str, str] = {}
    try:
        from db.repository import AppRepository
        import os
        for app in AppRepository.get_all_apps():
            key = os.path.splitext(app.exe_name or "")[0].lower()
            if key:
                out[key] = app.display_name
    except Exception:
        pass
    return out


def build_snapshot(scope: str) -> dict:
    """整理指定时间范围的使用统计（纯数据，不含文案）。"""
    from core import analysis as an

    persona = an.get_persona(scope)
    peaks = an.get_app_hour_peaks(scope)
    comparison = an.get_comparison(scope)
    hourly = an.get_hourly_focus(scope)
    ss, se = an._scope_range(scope)
    totals = an._window_totals(ss, se)

    names = _display_name_map()
    apps: List[dict] = []
    for s in peaks[:_MAX_APPS]:
        key = (s.app_name or "").lower()
        apps.append({
            "name": names.get(key, s.app_name),
            "focus_seconds": int(s.focus_seconds),
            "active_days": int(s.active_days),
            "avg_session_seconds": int(s.avg_session_seconds),
            "focus_ratio": float(s.focus_ratio),
            "peak_hour": int(s.peak_hour),
        })

    peak_hour = max(range(24), key=lambda h: hourly[h]) if any(hourly) else -1

    return {
        "scope": scope,
        "scope_label": an.SCOPE_LABELS.get(scope, scope),
        "totals": {
            "focus_seconds": int(totals["focus"]),
            "lifetime_seconds": int(totals["lifetime"]),
            "opens": int(totals["opens"]),
            "closes": int(totals["closes"]),
            "active_days": int(totals["active_days"]),
        },
        "persona": {
            "labels": list(persona.labels),
            "radar": dict(persona.radar),
            "features": dict(persona.features),
        },
        "peak_hour": peak_hour,
        "hourly": list(hourly),
        "apps": apps,
        "comparison": comparison,
    }


def format_snapshot(snap: dict) -> str:
    """把快照转成给模型看的可读文本。"""
    t = snap["totals"]
    lines: List[str] = [f"统计范围：{snap['scope_label']}"]
    lines.append(
        f"总专注时长：{format_seconds_to_text(t['focus_seconds'])}；"
        f"总运行时长：{format_seconds_to_text(t['lifetime_seconds'])}；"
        f"打开 {t['opens']} 次 / 关闭 {t['closes']} 次；活跃天数 {t['active_days']} 天。"
    )
    if t["active_days"] > 0:
        avg = t["focus_seconds"] // t["active_days"]
        lines.append(f"平均每天专注：{format_seconds_to_text(avg)}。")

    labels = snap["persona"]["labels"]
    if labels:
        lines.append("作息画像：" + "、".join(labels) + "。")
    radar = snap["persona"]["radar"]
    if radar:
        lines.append("维度评分：" + "、".join(f"{k} {v:.0f}" for k, v in radar.items()) + "。")
    if snap["peak_hour"] >= 0:
        lines.append(f"专注最多的时段：约 {snap['peak_hour']:02d} 点。")

    if snap["apps"]:
        lines.append("常用软件与游戏（按专注时长排序）：")
        for a in snap["apps"]:
            peak = f"{a['peak_hour']:02d} 点" if a["peak_hour"] >= 0 else "—"
            lines.append(
                f"- {a['name']}：专注 {format_seconds_to_text(a['focus_seconds'])}，"
                f"活跃 {a['active_days']} 天，平均单次 {format_seconds_to_text(a['avg_session_seconds'])}，"
                f"专注占比 {a['focus_ratio'] * 100:.0f}%，高峰 {peak}"
            )
    else:
        lines.append("常用软件与游戏：暂无数据。")

    cmp = snap["comparison"]
    if cmp:
        d = cmp["delta"]
        pct = "" if d["focus_pct"] is None else f"（{d['focus_pct']:+.1f}%）"
        lines.append(
            "与上一周期相比：专注 "
            f"{format_seconds_to_text(d['focus'])}{pct}，"
            f"运行 {format_seconds_to_text(d['lifetime'])}，"
            f"打开 {d['opens']:+d} 次。"
        )
    return "\n".join(lines)


def build_prompt(snap: dict) -> Tuple[str, str]:
    """返回 (system, user) 两段提示词。"""
    user = "以下是我最近的使用统计，请据此给出评价：\n\n" + format_snapshot(snap)
    return SYSTEM_PROMPT, user


# ---------------- 接口调用 ----------------

def _endpoint(base_url: str, suffix: str) -> str:
    b = (base_url or "").strip().rstrip("/")
    if b.endswith(suffix):
        return b
    return b + suffix


def _http_error(resp) -> str:
    return f"接口返回 HTTP {resp.status_code}：{(resp.text or '')[:300]}"


def _call_openai(cfg: AiConfig, system: str, user: str) -> Tuple[bool, str]:
    url = _endpoint(cfg.base_url, "/chat/completions")
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": cfg.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.6,
    }
    resp = get_session().post(url, json=payload, headers=headers, timeout=cfg.timeout)
    if resp.status_code >= 400:
        return False, _http_error(resp)
    try:
        text = resp.json()["choices"][0]["message"]["content"]
    except Exception:
        return False, f"无法解析接口响应：{(resp.text or '')[:300]}"
    return True, (text or "").strip()


def _call_anthropic(cfg: AiConfig, system: str, user: str) -> Tuple[bool, str]:
    url = _endpoint(cfg.base_url, "/messages")
    headers = {
        "x-api-key": cfg.api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    payload = {
        "model": cfg.model,
        "max_tokens": 1200,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    resp = get_session().post(url, json=payload, headers=headers, timeout=cfg.timeout)
    if resp.status_code >= 400:
        return False, _http_error(resp)
    try:
        parts = resp.json().get("content") or []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    except Exception:
        return False, f"无法解析接口响应：{(resp.text or '')[:300]}"
    if not text.strip():
        return False, f"接口未返回内容：{(resp.text or '')[:300]}"
    return True, text.strip()


def run_review(scope: str, cfg: Optional[AiConfig] = None,
               progress_cb: Optional[Callable] = None) -> Tuple[bool, str]:
    """生成评价。返回 (ok, 文本或错误信息)。可在子线程中调用。"""
    cfg = cfg or load_config()
    if not cfg.api_key:
        return False, "尚未配置 API Key，请先点右上角「设置」填写。"
    if not cfg.base_url:
        return False, "尚未配置接口地址。"
    if not cfg.model:
        return False, "尚未配置模型名称。"
    try:
        snap = build_snapshot(scope)
    except Exception as e:  # noqa: BLE001
        return False, f"统计数据整理失败：{e}"
    system, user = build_prompt(snap)
    try:
        if cfg.provider == PROVIDER_ANTHROPIC:
            return _call_anthropic(cfg, system, user)
        return _call_openai(cfg, system, user)
    except requests.exceptions.Timeout:
        return False, "请求超时，请检查网络或调大超时时间。"
    except requests.exceptions.RequestException as e:
        return False, f"网络请求失败：{e}"
    except Exception as e:  # noqa: BLE001
        return False, f"请求失败：{e}"
