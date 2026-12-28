#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""创作总控提示词装配：把 prompts/ 下的精简规则按任务自动注入写作包。"""
from __future__ import annotations

from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

MODE_ALIASES = {
    "continue": "draft",
    "polish": "revision",
    "rewrite": "revision",
    "docedit": "revision",
    "summary": "archive",
    "volume": "outline",
}

MODE_SPECS = {
    "inspiration": {
        "heading": "## 1. 灵感模式",
        "label": "灵感模式",
        "modules": [],
    },
    "planning": {
        "heading": "## 2. 策划模式",
        "label": "策划模式",
        "modules": [("## E. 题材适配模块", "题材适配")],
    },
    "outline": {
        "heading": "## 3. 大纲模式",
        "label": "大纲模式",
        "modules": [
            ("## B. 爽点与节奏模块", "爽点与节奏"),
            ("## C. 连续性校验模块", "连续性校验"),
        ],
    },
    "draft": {
        "heading": "## 4. 正文模式",
        "label": "正文模式",
        "modules": [
            ("## C. 连续性校验模块", "连续性校验"),
            ("## B. 爽点与节奏模块", "爽点与节奏"),
        ],
    },
    "archive": {
        "heading": "## 5. 档案模式",
        "label": "档案模式",
        "modules": [],
    },
    "review": {
        "heading": "## 6. 复盘模式",
        "label": "复盘模式",
        "modules": [
            ("## A. 审稿模块", "审稿"),
            ("## C. 连续性校验模块", "连续性校验"),
        ],
    },
    "revision": {
        "heading": "## 7. 修改模式",
        "label": "修改模式",
        "modules": [],
    },
    "resume": {
        "heading": "## 8. 续写恢复模式",
        "label": "续写恢复模式",
        "modules": [("## D. 续写恢复包模块", "续写恢复包")],
    },
}


def _read_prompt(filename):
    try:
        return (PROMPTS_DIR / filename).read_text(encoding="utf-8")
    except OSError:
        return ""


def _strip_title(markdown):
    lines = (markdown or "").strip().splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    return "\n".join(lines).strip()


def _extract_section(markdown, heading):
    lines = (markdown or "").splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip() == heading:
            start = i
            break
    if start is None:
        return ""
    out = [lines[start]]
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        out.append(line)
    return "\n".join(out).strip()


def build_control_guidance(kind):
    """返回当前任务需要注入的全局规则、模式、按需模块和来源清单。"""
    key = MODE_ALIASES.get(kind, kind)
    spec = MODE_SPECS.get(key)
    empty = {"global": "", "mode": "", "modules": "", "text": "", "sources": []}
    if not spec:
        return empty

    global_text = _strip_title(_read_prompt("00-全局规则.md"))
    mode_text = _extract_section(_read_prompt("10-任务模式.md"), spec["heading"])
    modules_md = _read_prompt("30-按需模块.md")
    module_parts = []
    sources = []

    if global_text:
        sources.append({
            "path": "prompts/00-全局规则.md",
            "label": "创作总控·全局规则",
            "chars": len(global_text),
        })
    if mode_text:
        sources.append({
            "path": "prompts/10-任务模式.md",
            "label": "创作总控·" + spec["label"],
            "chars": len(mode_text),
        })
    for heading, label in spec.get("modules", []):
        section = _extract_section(modules_md, heading)
        if section:
            module_parts.append(section)
            sources.append({
                "path": "prompts/30-按需模块.md",
                "label": "创作总控·" + label,
                "chars": len(section),
            })

    modules_text = "\n\n".join(module_parts).strip()
    combined = "\n\n".join(part for part in (global_text, mode_text, modules_text) if part).strip()
    return {
        "global": global_text,
        "mode": mode_text,
        "modules": modules_text,
        "text": combined,
        "sources": sources,
    }
