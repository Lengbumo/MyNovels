#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 CHANGELOG.md 提取指定版本的更新条目（GitHub Actions 写 Release 正文用）。

用法：
- `python3 packaging/release_notes.py v0.9.2` → 打印该版本的条目正文
- 不传参数 → 取 app.py 里的 APP_VERSION
找不到对应版本时返回 1。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def app_version():
    text = (ROOT / "app.py").read_text(encoding="utf-8")
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else ""


def notes_for(version, changelog_text=None):
    """返回 `## vX.Y.Z` 到下一个 `## ` 之间的正文（去掉首尾空行）；找不到返回空字符串。"""
    if changelog_text is None:
        changelog_text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    want = str(version or "").strip().lstrip("vV")
    if not want:
        return ""
    out, inside = [], False
    for line in changelog_text.splitlines():
        if line.startswith("## "):
            if inside:
                break
            head = line[3:].strip()
            m = re.match(r"^v?(\d+(?:\.\d+)*)", head)
            if m and m.group(1) == want:
                inside = True
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    version = args[0] if args else app_version()
    body = notes_for(version)
    if not body:
        sys.stderr.write("CHANGELOG.md 里没有 v%s 的更新条目\n" % str(version).lstrip("vV"))
        return 1
    print(body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
