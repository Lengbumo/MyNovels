#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 来源配置：CLI 默认引擎与自定义 OpenAI 兼容 API。

API Key 只写入本机 .runtime/ai-config.json，前端只能拿到 has_key 标记。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / ".runtime" / "ai-config.json"
CLI_ENGINES = ("codex", "claude", "gemini", "opencode")
ALL_ENGINES = CLI_ENGINES + ("api",)

# 常见 OpenAI 兼容平台的快捷预设：选中后自动填好地址与默认模型，用户只需要粘 Key。
# 地址与模型名按 2026-12 各平台官方文档整理，平台更新后模型名可能变化——界面允许手动修改，以官网为准。
API_PRESETS = [
    {
        "id": "deepseek",
        "name": "DeepSeek（深度求索）",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-v4-flash",
        "doc_url": "https://api-docs.deepseek.com/zh-cn/",
        "note": "默认填 deepseek-v4-flash；想用更强的可以改填 deepseek-v4-pro（以官网模型列表为准）。",
    },
    {
        "id": "qwen",
        "name": "通义千问（阿里云百炼 · OpenAI 兼容模式）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "doc_url": "https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope",
        "note": "可改填 qwen-turbo / qwen-max 等，模型名以百炼控制台为准。",
    },
    {
        "id": "moonshot",
        "name": "Kimi（月之暗面 Moonshot）",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "kimi-k3.2-flash",
        "doc_url": "https://platform.moonshot.cn/docs/api/chat",
        "note": "模型名随平台更新，可在模型一栏改成你控制台里可用的 Kimi 模型。",
    },
    {
        "id": "zhipu",
        "name": "智谱 BigModel（GLM）",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-5.4",
        "doc_url": "https://open.bigmodel.cn/dev/api/normal-model/glm-4",
        "note": "模型名以智谱开放平台为准，可在模型一栏修改。",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "deepseek-ai/DeepSeek-V4-Flash",
        "doc_url": "https://docs.siliconflow.cn/cn/api-reference/chat-completions/chat-completions",
        "note": "模型名要写全（带厂商前缀），以硅基流动模型广场为准。",
    },
]


class ConfigError(ValueError):
    """可以直接展示给用户的配置错误。"""


def _empty_api():
    return {"base_url": "", "api_key": "", "model": ""}


def _defaults():
    return {"api": _empty_api(), "default_engine": None}


def normalize_base_url(value):
    raw = str(value or "").strip()
    if not raw:
        raise ConfigError("请填写 API 地址")
    if any(ch in raw for ch in "\r\n\t"):
        raise ConfigError("API 地址里不能有换行或制表符")
    try:
        parts = urlsplit(raw)
    except ValueError:
        raise ConfigError("API 地址格式不正确")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ConfigError("API 地址需要以 http:// 或 https:// 开头")
    if parts.username or parts.password:
        raise ConfigError("API 地址里不要包含用户名或密码")
    if parts.query or parts.fragment:
        raise ConfigError("API 地址只填到接口根路径，不要带 ? 参数或 # 片段")
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def normalize_model(value):
    model = str(value or "").strip()
    if not model:
        raise ConfigError("请填写模型名称")
    if len(model) > 160 or any(ch in model for ch in "\r\n\t"):
        raise ConfigError("模型名称格式不正确")
    return model


def normalize_api_key(value):
    key = str(value or "").strip()
    if "\n" in key or "\r" in key:
        raise ConfigError("API Key 里不能有换行")
    if len(key) > 4096:
        raise ConfigError("API Key 太长了")
    return key


def load_config():
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return _defaults()
    if not isinstance(data, dict):
        return _defaults()
    raw_api = data.get("api") if isinstance(data.get("api"), dict) else {}
    selected = data.get("default_engine")
    return {
        "api": {
            "base_url": str(raw_api.get("base_url") or "").strip(),
            "api_key": str(raw_api.get("api_key") or "").strip(),
            "model": str(raw_api.get("model") or "").strip(),
        },
        "default_engine": selected if selected in ALL_ENGINES else None,
    }


def _write_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ai-config-", dir=str(CONFIG_PATH.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, CONFIG_PATH)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def api_configured(api=None):
    api = api if isinstance(api, dict) else load_config()["api"]
    return bool(str(api.get("base_url") or "").strip() and str(api.get("model") or "").strip())


def public_api(api=None):
    api = api if isinstance(api, dict) else load_config()["api"]
    return {
        "configured": api_configured(api),
        "base_url": str(api.get("base_url") or "").strip(),
        "model": str(api.get("model") or "").strip(),
        "has_key": bool(str(api.get("api_key") or "").strip()),
    }


def save_api_config(base_url, model, api_key=None, clear_key=False):
    base = normalize_base_url(base_url)
    mod = normalize_model(model)
    cfg = load_config()
    old_key = cfg["api"].get("api_key") or ""
    if clear_key:
        key = ""
    else:
        typed = normalize_api_key(api_key) if api_key is not None else ""
        key = typed or old_key
    cfg["api"] = {"base_url": base, "api_key": key, "model": mod}
    _write_config(cfg)
    return cfg


def build_api_target(base_url, model, api_key=None, clear_key=False):
    """校验并拼出一份临时 API 目标；Key 留空时沿用本机已保存的 Key。"""
    base = normalize_base_url(base_url)
    mod = normalize_model(model)
    saved_key = load_config()["api"].get("api_key") or ""
    if clear_key:
        key = ""
    else:
        typed = normalize_api_key(api_key) if api_key is not None else ""
        key = typed or saved_key
    return {"base_url": base, "model": mod, "api_key": key}


def get_api_target(cfg=None):
    cfg = cfg or load_config()
    api = cfg["api"]
    if not api_configured(api):
        raise ConfigError("请先填写并保存 API 地址和模型")
    return {
        "base_url": normalize_base_url(api["base_url"]),
        "model": normalize_model(api["model"]),
        "api_key": api.get("api_key") or "",
    }


def set_default_engine(engine_id, cfg=None):
    cfg = cfg or load_config()
    eid = str(engine_id or "").strip() or None
    if eid is not None and eid not in ALL_ENGINES:
        raise ConfigError("不认识的 AI 来源")
    if eid == "api" and not api_configured(cfg["api"]):
        raise ConfigError("请先保存 API 地址和模型")
    cfg["default_engine"] = eid
    _write_config(cfg)
    return cfg


def clear_api_config():
    cfg = load_config()
    cfg["api"] = _empty_api()
    if cfg.get("default_engine") == "api":
        cfg["default_engine"] = None
    _write_config(cfg)
    return cfg
