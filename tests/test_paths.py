# -*- coding: utf-8 -*-
"""数据目录 / 资源目录 / 旧稿迁移测试。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app_paths  # noqa: E402


class PathsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_source_mode_defaults_to_repo(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(app_paths.ENV_DATA_DIR, None)
            self.assertEqual(app_paths.resolve_data_dir(frozen=False), ROOT)
            self.assertEqual(app_paths.resource_dir(), ROOT)

    def test_env_overrides_data_dir(self):
        target = self.base / "便携数据"
        with patch.dict(os.environ, {app_paths.ENV_DATA_DIR: str(target)}):
            self.assertEqual(app_paths.resolve_data_dir(frozen=True), target.resolve())
            self.assertEqual(app_paths.resolve_data_dir(override=self.base / "x"), (self.base / "x").resolve())

    def test_frozen_default_uses_documents(self):
        home = self.base / "home"
        (home / "Documents").mkdir(parents=True)
        with patch.dict(os.environ, {}, clear=False), patch.dict(os.environ, {"HOME": str(home)}), \
             patch.object(Path, "home", return_value=home):
            os.environ.pop(app_paths.ENV_DATA_DIR, None)
            self.assertEqual(app_paths.resolve_data_dir(frozen=True), (home / "Documents" / "墨案").resolve())

    def test_migrate_legacy_copies_without_deleting(self):
        legacy = self.base / "legacy"
        (legacy / "我的书架" / "旧书").mkdir(parents=True)
        (legacy / "我的书架" / "旧书" / "00-总纲与世界观.md").write_text("旧书稿", encoding="utf-8")
        new_dir = self.base / "new"
        res = app_paths.migrate_legacy(new_dir, legacy)
        self.assertTrue(res["migrated"])
        self.assertEqual(res["books"], 1)
        self.assertTrue((new_dir / "我的书架" / "旧书" / "00-总纲与世界观.md").is_file())
        # 原目录保留
        self.assertTrue((legacy / "我的书架" / "旧书" / "00-总纲与世界观.md").is_file())
        # 再迁移一次：新目录已有书稿 → 跳过
        res2 = app_paths.migrate_legacy(new_dir, legacy)
        self.assertFalse(res2["migrated"])
        self.assertEqual(res2["books"], 0)

    def test_migrate_legacy_no_source(self):
        res = app_paths.migrate_legacy(self.base / "new", self.base / "none")
        self.assertFalse(res["migrated"])

    def test_legacy_candidates_lists_existing_dirs(self):
        here = self.base / "repo"
        home = self.base / "home"
        (here / "我的书架").mkdir(parents=True)
        (home / "Documents" / app_paths.APP_SUBTITLE).mkdir(parents=True)
        cands = app_paths.legacy_candidates(here=here, home=home)
        names = [str(p) for p in cands]
        self.assertIn(str(here), names)
        self.assertIn(str(home / "Documents" / app_paths.APP_SUBTITLE), names)


if __name__ == "__main__":
    unittest.main()
