#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发版校验：推 v* 标签时，标签名必须和 app.py 里的 APP_VERSION 一致（GitHub Actions 用）。"""
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    ref = os.environ.get("GITHUB_REF", "")
    if not ref.startswith("refs/tags/"):
        print("not a tag push, skip version check")
        return 0
    tag = ref.split("refs/tags/", 1)[1].strip()
    text = (ROOT / "app.py").read_text(encoding="utf-8")
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
    version = m.group(1) if m else ""
    print("tag = %s | app.py APP_VERSION = %s" % (tag, version or "(not found)"))
    if tag.lstrip("vV") != version:
        print("::error::tag %s 和 app.py 里的 APP_VERSION (%s) 不一致：先改 APP_VERSION 再打 tag"
              % (tag, version or "?"))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
