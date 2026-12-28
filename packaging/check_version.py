#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发版版本校验（GitHub Actions 用）。

- `python packaging/check_version.py --version`：打印 app.py 里的 APP_VERSION（CI 拼 v* 发布标签用）。
- 不带参数：推 v* 标签时校验标签名和 APP_VERSION 一致，不一致返回 1。
"""
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def app_version():
    text = (ROOT / "app.py").read_text(encoding="utf-8")
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else ""


def main():
    if "--version" in sys.argv[1:]:
        print(app_version())
        return 0
    ref = os.environ.get("GITHUB_REF", "")
    if not ref.startswith("refs/tags/"):
        print("not a tag push, skip version check")
        return 0
    tag = ref.split("refs/tags/", 1)[1].strip()
    version = app_version()
    print("tag = %s | app.py APP_VERSION = %s" % (tag, version or "(not found)"))
    if tag.lstrip("vV") != version:
        print("::error::tag %s 和 app.py 里的 APP_VERSION (%s) 不一致：先改 APP_VERSION 再打 tag"
              % (tag, version or "?"))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
