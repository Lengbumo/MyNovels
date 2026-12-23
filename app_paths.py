#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""墨案 · 数据目录与资源目录解析（源码直跑 / 打包冻结两种环境）。

- 源码直跑：数据目录 = 仓库目录（保持与旧版完全一致，零迁移）。
- 打包（PyInstaller frozen）：数据目录 = 用户文档目录下的「墨案」，书稿可读写、升级不丢；
  只读资源（static/templates/prompts）在 sys._MEIPASS。
- 可用环境变量 MOKEAN_DATA_DIR 强制指定数据目录（测试/便携模式）。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "墨案"
APP_SUBTITLE = "本地 AI 长篇写作台"
ENV_DATA_DIR = "MOKEAN_DATA_DIR"


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def resource_dir():
    """只读资源（static / templates / prompts）所在目录。"""
    if is_frozen():
        base = getattr(sys, "_MEIPASS", None)
        if base:
            return Path(base)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resolve_data_dir(override=None, frozen=None):
    """数据目录优先级：override → 环境变量 MOKEAN_DATA_DIR → 冻结环境用户文档目录 → 仓库目录。"""
    if override:
        return Path(override).expanduser().resolve()
    env = (os.environ.get(ENV_DATA_DIR) or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    use_frozen = is_frozen() if frozen is None else bool(frozen)
    if use_frozen:
        home = Path.home()
        docs = home / "Documents"
        return ((docs if docs.is_dir() else home) / APP_NAME).resolve()
    return Path(__file__).resolve().parent


def legacy_candidates(here=None, home=None):
    """可能存有旧书稿的目录：仓库目录、用户文档下的旧名字。"""
    here = Path(here) if here else Path(__file__).resolve().parent
    home = Path(home) if home else Path.home()
    out = [here, home / "Documents" / APP_SUBTITLE, home / APP_SUBTITLE, home / "Documents" / "MyNovels", home / "MyNovels"]
    seen, result = set(), []
    for p in out:
        try:
            key = str(p.resolve()) if p.exists() else str(p)
        except OSError:
            key = str(p)
        if key in seen:
            continue
        seen.add(key)
        if p.is_dir():
            result.append(p)
    return result


def migrate_legacy(new_dir, legacy_dir):
    """首次运行迁移：新数据目录还没有书稿、旧目录有时，就复制一份「我的书架」过来（只复制不删原文件）。"""
    new_dir = Path(new_dir)
    legacy_dir = Path(legacy_dir)
    old_lib = legacy_dir / "我的书架"
    new_lib = new_dir / "我的书架"
    empty = {"migrated": False, "books": 0, "from": str(legacy_dir), "to": str(new_dir)}
    if not old_lib.is_dir():
        return dict(empty, reason="旧目录里没有「我的书架」")
    if new_lib.exists() and any(p.is_dir() and not p.name.startswith(".") for p in new_lib.iterdir()):
        return dict(empty, reason="新数据目录里已经有书稿")
    new_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(str(old_lib), str(new_lib), dirs_exist_ok=True)
    books = [p for p in new_lib.iterdir() if p.is_dir() and not p.name.startswith(".")]
    return {"migrated": True, "books": len(books), "from": str(legacy_dir), "to": str(new_dir)}
