# -*- coding: utf-8 -*-
"""M5 整库备份与恢复测试：zip 校验、覆盖恢复、跳过、上传恢复与接口。"""
import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402
import backup  # noqa: E402
import core  # noqa: E402


class BackupTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._orig = (core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR)
        core.LIB_DIR = self.base / "我的书架"
        core.TRASH_DIR = self.base / "回收站"
        core.BACKUP_DIR = self.base / ".历史备份"
        core.ensure_dirs()
        core.create_book(title="备份之书", genre="都市", idea="整库备份测试", target_words=2000)
        doc = core.create_chapter("备份之书", "开场")
        core.write_doc("备份之书", doc["path"], doc["text"].rstrip() + "\n\n第一章正文。\n")
        core.create_book(title="第二本", genre="", idea="", target_words=2000)

    def tearDown(self):
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
        self._tmp.cleanup()


class BackupCoreTests(BackupTestBase):
    def test_create_list_and_verify(self):
        meta = backup.create_library_backup("第一次备份")
        self.assertTrue(meta["name"].endswith(".zip"))
        self.assertEqual(meta["book_count"], 2)
        self.assertGreaterEqual(meta["file_count"], 15)
        items = backup.list_library_backups()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["note"], "第一次备份")
        report = backup.verify_library_backup(backup.get_backup_path(meta["name"]))
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["file_count"], meta["file_count"])

    def test_verify_detects_tampered_content(self):
        meta = backup.create_library_backup()
        path = backup.get_backup_path(meta["name"])
        tampered = backup.backup_dir() / "tampered.zip"
        with zipfile.ZipFile(str(path)) as zin, zipfile.ZipFile(str(tampered), "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename.endswith("04-正文/第01章-开场.md"):
                    data = data.replace("第一章正文".encode("utf-8"), "被改过的正文".encode("utf-8"))
                zout.writestr(info.filename, data)
        report = backup.verify_library_backup(tampered)
        self.assertFalse(report["ok"])
        self.assertTrue(any("不一致" in e for e in report["errors"]))

    def test_verify_rejects_traversal_entries(self):
        backup.backup_dir().mkdir(parents=True, exist_ok=True)
        bad = backup.backup_dir() / "bad.zip"
        with zipfile.ZipFile(str(bad), "w") as zf:
            zf.writestr("manifest.json", json.dumps({"app": "mynovels", "version": 1, "files": []}))
            zf.writestr("我的书架/../evil.md", "x")
        report = backup.verify_library_backup(bad)
        self.assertFalse(report["ok"])
        self.assertTrue(any("不安全" in e for e in report["errors"]))

    def test_restore_into_empty_library_then_continue_writing(self):
        meta = backup.create_library_backup()
        shutil.rmtree(core.LIB_DIR)
        core.ensure_dirs()
        result = backup.restore_library_backup(meta["name"])
        self.assertTrue(result["ok"])
        self.assertEqual(sorted(result["restored"]), ["备份之书", "第二本"])
        book = core.get_book("备份之书")
        self.assertEqual(book["chapter_count"], 1)
        doc = core.read_doc("备份之书", book["chapters"][0]["path"])
        self.assertIn("第一章正文。", doc["text"])
        # 恢复后可以继续写
        core.write_doc("备份之书", book["chapters"][0]["path"], doc["text"] + "\n续写内容。\n")
        self.assertIn("续写内容。", core.read_doc("备份之书", book["chapters"][0]["path"])["text"])

    def test_restore_overwrite_moves_old_book_to_trash(self):
        meta = backup.create_library_backup()
        doc = core.read_doc("备份之书", core.get_book("备份之书")["chapters"][0]["path"])
        core.write_doc("备份之书", doc["path"], doc["text"] + "\n备份之后新写的字。\n")
        result = backup.restore_library_backup(meta["name"], on_conflict="overwrite")
        self.assertTrue(result["trashed"])
        self.assertTrue(any("备份之书-恢复前" in t for t in result["trashed"]))
        restored = core.read_doc("备份之书", doc["path"])["text"]
        self.assertNotIn("备份之后新写的字", restored)
        self.assertTrue((core.TRASH_DIR / result["trashed"][0]).is_dir())

    def test_restore_skip_keeps_current(self):
        meta = backup.create_library_backup()
        doc = core.read_doc("备份之书", core.get_book("备份之书")["chapters"][0]["path"])
        core.write_doc("备份之书", doc["path"], doc["text"] + "\n新版内容。\n")
        result = backup.restore_library_backup(meta["name"], on_conflict="skip")
        self.assertIn("备份之书", result["skipped"])
        self.assertIn("新版内容。", core.read_doc("备份之书", doc["path"])["text"])
        self.assertFalse(result["trashed"])

    def test_restore_rejects_bad_zip_bytes(self):
        with self.assertRaises(core.UserError):
            backup.restore_uploaded_backup(b"not a zip", "bad.zip")

    def test_delete_backup(self):
        meta = backup.create_library_backup()
        backup.delete_library_backup(meta["name"])
        self.assertEqual(backup.list_library_backups(), [])

    def test_get_backup_path_rejects_traversal(self):
        with self.assertRaises(core.UserError):
            backup.get_backup_path("../evil.zip")


class BackupApiTests(BackupTestBase):
    def setUp(self):
        super().setUp()
        self._ai_orig = appmod.ai_config.CONFIG_PATH
        appmod.ai_config.CONFIG_PATH = self.base / "ai-config.json"
        self._task_orig = appmod.TASK_LOG_PATH
        appmod.TASK_LOG_PATH = self.base / "ai-tasks.json"
        self.server = appmod.ThreadingHTTPServer(("127.0.0.1", 0), appmod.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        appmod.ai_config.CONFIG_PATH = self._ai_orig
        appmod.TASK_LOG_PATH = self._task_orig
        super().tearDown()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def post_json(self, path, body):
        req = urllib.request.Request(
            self.url(path), data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_backup_verify_download_and_restore_api(self):
        code, data = self.post_json("/api/backup", {"note": "接口备份"})
        self.assertEqual(code, 200)
        name = data["backup"]["name"]
        self.assertEqual(data["backup"]["book_count"], 2)
        with urllib.request.urlopen(self.url("/api/backup"), timeout=10) as resp:
            listing = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(listing["items"][0]["name"], name)
        code, verify = self.post_json("/api/backup/verify", {"name": name})
        self.assertEqual(code, 200)
        self.assertTrue(verify["ok"])
        with urllib.request.urlopen(self.url("/api/backup/download?name=" + urllib.parse.quote(name)), timeout=10) as resp:
            self.assertIn("attachment", resp.headers.get("Content-Disposition", ""))
            zip_bytes = resp.read()
        self.assertEqual(zip_bytes[:2], b"PK")
        # 删掉一本书，再从上传的 zip 恢复
        core.delete_book("第二本")
        req = urllib.request.Request(
            self.url("/api/backup/restore"), data=zip_bytes, method="POST",
            headers={"Content-Type": "application/zip", "X-Backup-Name": urllib.parse.quote("上传备份.zip")},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            restored = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(restored["result"]["ok"])
        self.assertIn("第二本", restored["result"]["restored"])
        names = [b["name"] for b in restored["books"]]
        self.assertIn("第二本", names)
        # 再从备份目录恢复一次（JSON 方式，跳过冲突）
        code, res = self.post_json("/api/backup/restore", {"name": name, "on_conflict": "skip"})
        self.assertEqual(code, 200)
        self.assertTrue(res["result"]["ok"])


if __name__ == "__main__":
    unittest.main()


class AutoBackupThrottleTests(BackupTestBase):
    def test_first_check_runs_even_when_monotonic_is_small(self):
        """回归：有的环境（如刚开机 / 打包版 Python 3.9）time.monotonic() 小于 3600，首次检查不能被跳过。"""
        import app as appmod
        from unittest.mock import patch
        appmod._LAST_AUTO_BACKUP_CHECK = None
        appmod._LAST_AUTO_BACKUP_ERROR = ""
        with patch.object(appmod.time, "monotonic", return_value=0.5):
            meta = appmod._maybe_auto_backup()
        self.assertIsNotNone(meta)
        self.assertTrue(meta["name"].endswith("-auto.zip"))
        # 一小时内第二次不再重复备份
        with patch.object(appmod.time, "monotonic", return_value=100.0):
            self.assertIsNone(appmod._maybe_auto_backup())
        appmod._LAST_AUTO_BACKUP_CHECK = None


class AutoBackupTests(BackupTestBase):
    def test_maybe_daily_backup_once_per_day(self):
        first = backup.maybe_daily_backup()
        self.assertIsNotNone(first)
        self.assertTrue(first["name"].endswith("-auto.zip"))
        self.assertTrue(first["auto"])
        second = backup.maybe_daily_backup()
        self.assertIsNone(second)
        self.assertEqual(backup.last_auto_backup_name(), first["name"])
        autos = [b for b in backup.list_library_backups() if b.get("auto")]
        self.assertEqual(len(autos), 1)
        z = backup.get_backup_path(first["name"])
        report = backup.verify_library_backup(z)
        self.assertTrue(report["ok"], report["errors"])

    def test_auto_backup_keeps_latest_seven(self):
        backup.backup_dir().mkdir(parents=True, exist_ok=True)
        for i in range(1, 9):
            (backup.backup_dir() / f"mynovels-backup-2026010{i}-000000-auto.zip").write_bytes(b"x")
        meta = backup.maybe_daily_backup()
        self.assertIsNotNone(meta)
        autos = sorted(p.name for p in backup.backup_dir().glob("*-auto.zip"))
        self.assertEqual(len(autos), backup.AUTO_KEEP)
        self.assertIn(meta["name"], autos)
        self.assertNotIn("mynovels-backup-20260101-000000-auto.zip", autos)

    def test_manual_backup_not_marked_auto(self):
        meta = backup.create_library_backup("手动")
        self.assertFalse(meta["auto"])
        self.assertFalse(meta["name"].endswith("-auto.zip"))
