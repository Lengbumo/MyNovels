# -*- coding: utf-8 -*-
"""Release 说明提取测试：按版本从 CHANGELOG.md 取正文，且当前版本必须有条目。"""
import contextlib
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))
import app as appmod  # noqa: E402
import release_notes  # noqa: E402

SAMPLE = """# 更新日志

## v0.9.3

- 第一条新功能
- 第二条修复

## v0.9.2

- 旧版本条目

## v0.9.0（种子内测版）

- 更老的条目
"""


class ReleaseNotesTests(unittest.TestCase):
    def test_extracts_exact_version_section(self):
        body = release_notes.notes_for("0.9.3", SAMPLE)
        self.assertEqual(body, "- 第一条新功能\n- 第二条修复")

    def test_accepts_v_prefix(self):
        self.assertEqual(release_notes.notes_for("v0.9.2", SAMPLE), "- 旧版本条目")

    def test_handles_heading_with_suffix(self):
        self.assertEqual(release_notes.notes_for("0.9.0", SAMPLE), "- 更老的条目")

    def test_missing_version_returns_empty(self):
        self.assertEqual(release_notes.notes_for("1.2.3", SAMPLE), "")
        self.assertEqual(release_notes.notes_for("0.9", SAMPLE), "")
        self.assertEqual(release_notes.notes_for("", SAMPLE), "")

    def test_changelog_has_entry_for_current_version(self):
        body = release_notes.notes_for(appmod.APP_VERSION)
        self.assertTrue(body, "CHANGELOG.md 里缺少当前版本 v%s 的更新条目" % appmod.APP_VERSION)

    def test_main_returns_nonzero_for_missing_version(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(release_notes.main(["9.9.9"]), 1)


if __name__ == "__main__":
    unittest.main()
