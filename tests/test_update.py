# -*- coding: utf-8 -*-
"""检查更新测试：版本比较、未配置、有新版、无新版与网络失败。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402


class UpdateCheckTests(unittest.TestCase):
    def test_disabled_when_env_missing(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MYNOVELS_UPDATE_URL", None)
            res = appmod.check_update()
        self.assertFalse(res["enabled"])
        self.assertEqual(res["current"], appmod.APP_VERSION)

    def test_newer_version_detected(self):
        fake = {"version": "9.9.9", "url": "https://example.com/download", "notes": "修复了一些问题"}
        with patch.dict(os.environ, {"MYNOVELS_UPDATE_URL": "https://example.com/update.json"}), \
             patch.object(appmod, "_fetch_update_json", return_value=fake):
            res = appmod.check_update()
        self.assertTrue(res["enabled"])
        self.assertTrue(res["has_update"])
        self.assertEqual(res["latest"], "9.9.9")
        self.assertEqual(res["url"], "https://example.com/download")
        self.assertIn("修复", res["notes"])

    def test_same_or_older_version_no_update(self):
        with patch.dict(os.environ, {"MYNOVELS_UPDATE_URL": "https://example.com/update.json"}):
            for ver in (appmod.APP_VERSION, "0.0.1"):
                with patch.object(appmod, "_fetch_update_json", return_value={"version": ver}):
                    res = appmod.check_update()
                self.assertFalse(res["has_update"], ver)

    def test_network_error_returns_error_not_raise(self):
        with patch.dict(os.environ, {"MYNOVELS_UPDATE_URL": "https://example.com/update.json"}), \
             patch.object(appmod, "_fetch_update_json", side_effect=OSError("boom")):
            res = appmod.check_update()
        self.assertTrue(res["enabled"])
        self.assertIn("检查更新失败", res["error"])
        self.assertFalse(res["has_update"])

    def test_bad_env_url(self):
        with patch.dict(os.environ, {"MYNOVELS_UPDATE_URL": "ftp://x/update.json"}):
            res = appmod.check_update()
        self.assertFalse(res["enabled"])
        self.assertIn("格式不正确", res["error"])

    def test_version_tuple(self):
        self.assertGreater(appmod._version_tuple("0.10.0"), appmod._version_tuple("0.9.9"))
        self.assertEqual(appmod._version_tuple("v0.9"), (0, 9, 0))


if __name__ == "__main__":
    unittest.main()
