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
            os.environ.pop("MYNOVELS_UPDATE_REPO", None)
            with patch.object(appmod, "_build_meta", return_value={}):
                res = appmod.check_update()
        self.assertFalse(res["enabled"])
        self.assertEqual(res["current"], appmod.APP_VERSION)

    def test_github_release_source(self):
        fake = {
            "tag_name": "v9.9.9",
            "body": "修复了一些问题",
            "html_url": "https://github.com/acme/MyNovels/releases/tag/v9.9.9",
            "assets": [
                {"name": "墨案-windows.zip", "browser_download_url": "https://example.com/win.zip"},
                {"name": "墨案-macos.zip", "browser_download_url": "https://example.com/mac.zip"},
            ],
        }
        with patch.dict(os.environ, {"MYNOVELS_UPDATE_REPO": "acme/MyNovels"}), \
             patch.object(appmod, "_fetch_github_release", return_value=fake) as m:
            res = appmod.check_update()
        self.assertEqual(m.call_count, 1)
        self.assertTrue(m.call_args[0][0].endswith("/repos/acme/MyNovels/releases/latest"))
        self.assertTrue(res["enabled"])
        self.assertTrue(res["has_update"])
        self.assertEqual(res["latest"], "9.9.9")
        self.assertEqual(res["notes"], "修复了一些问题")
        self.assertTrue(res["url"].startswith("https://"))
        self.assertIn("github.com", res["page_url"])

    def test_github_uses_build_meta_repo(self):
        fake = {"tag_name": "v0.0.1", "assets": []}
        env = {k: v for k, v in os.environ.items() if k not in ("MYNOVELS_UPDATE_URL", "MYNOVELS_UPDATE_REPO")}
        with patch.dict(os.environ, env, clear=True), \
             patch.object(appmod, "_build_meta", return_value={"repo": "acme/MyNovels"}), \
             patch.object(appmod, "_fetch_github_release", return_value=fake) as m:
            res = appmod.check_update()
        self.assertEqual(m.call_count, 1)
        self.assertTrue(m.call_args[0][0].endswith("/repos/acme/MyNovels/releases/latest"))
        self.assertFalse(res["has_update"])

    def test_github_network_error_returns_error(self):
        with patch.dict(os.environ, {"MYNOVELS_UPDATE_REPO": "acme/MyNovels"}), \
             patch.object(appmod, "_fetch_github_release", side_effect=OSError("boom")):
            res = appmod.check_update()
        self.assertTrue(res["enabled"])
        self.assertIn("检查更新失败", res["error"])
        self.assertFalse(res["has_update"])

    def test_github_falls_back_to_mirror(self):
        fake = {
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/acme/MyNovels/releases/tag/v9.9.9",
            "assets": [],
        }
        calls = []

        def side(url):
            calls.append(url)
            if len(calls) == 1:
                raise OSError("blocked")
            return fake

        with patch.dict(os.environ, {"MYNOVELS_UPDATE_REPO": "acme/MyNovels"}), \
             patch.object(appmod, "_fetch_github_release", side_effect=side):
            res = appmod.check_update()
        self.assertTrue(res["has_update"])
        self.assertEqual(calls[0], "https://api.github.com/repos/acme/MyNovels/releases/latest")
        self.assertTrue(calls[1].startswith("https://gh-proxy.com/https://api.github.com/"))
        self.assertTrue(res["url_mirror"].startswith("https://gh-proxy.com/https://github.com/"))

    def test_update_mirror_env_is_used(self):
        calls = []

        def side(url):
            calls.append(url)
            raise OSError("x")

        env = {"MYNOVELS_UPDATE_REPO": "acme/MyNovels",
               "MYNOVELS_UPDATE_MIRROR": "https://my.mirror/{url}"}
        with patch.dict(os.environ, env), \
             patch.object(appmod, "_fetch_github_release", side_effect=side):
            appmod.check_update()
        self.assertIn("https://my.mirror/https://api.github.com/repos/acme/MyNovels/releases/latest", calls)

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
