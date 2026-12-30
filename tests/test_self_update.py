# -*- coding: utf-8 -*-
"""应用内自动更新测试：下载回退、解压校验（含符号链接）、换包脚本、状态机。"""
import base64
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import self_update  # noqa: E402


class _Resp:
    """假的 urllib 响应：支持 with、read(n)、headers['Content-Length']。"""

    def __init__(self, data, length=None):
        self._data = data
        self._pos = 0
        self.headers = {"Content-Length": str(len(data) if length is None else length)}

    def read(self, n=-1):
        if self._pos >= len(self._data):
            return b""
        chunk = self._data[self._pos:self._pos + (n if n and n > 0 else len(self._data))]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _entry(zf, name, data=b"", mode=0o644):
    info = zipfile.ZipInfo(name)
    info.external_attr = (mode & 0xFFFF) << 16
    zf.writestr(info, data)


def make_macos_zip(folder, version="9.9.9", with_symlink=True):
    path = Path(folder) / "mokean-macos.zip"
    plist = plistlib.dumps({"CFBundleShortVersionString": version})
    with zipfile.ZipFile(path, "w") as zf:
        _entry(zf, "墨案.app/Contents/Info.plist", plist, 0o644)
        _entry(zf, "墨案.app/Contents/MacOS/墨案", b"#!/bin/sh\necho mokean\n", 0o755)
        _entry(zf, "墨案.app/Contents/Resources/static/index.html", b"<html>ok</html>", 0o644)
        if with_symlink:
            _entry(zf, "墨案.app/Contents/Frameworks/static", b"../Resources/static",
                   stat.S_IFLNK | 0o777)
    return path


def make_windows_zip(folder):
    path = Path(folder) / "mokean-windows.zip"
    with zipfile.ZipFile(path, "w") as zf:
        _entry(zf, "墨案/墨案.exe", b"MZ", 0o755)
        _entry(zf, "墨案/_internal/library.zip", b"x", 0o644)
    return path


class SelfUpdateTests(unittest.TestCase):
    def setUp(self):
        self_update.reset_state()
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self_update.reset_state()
        self._tmp.cleanup()

    # ---------- 平台与入口 ----------

    def test_source_run_cannot_install(self):
        self.assertFalse(self_update.can_install())
        res = self_update.start({"has_update": True, "latest": "9.9.9",
                                 "url": "https://example.com/mokean-macos.zip"})
        self.assertFalse(res["ok"])
        self.assertIn("源码", res["reason"])

    def test_start_rejects_when_no_update(self):
        with patch.object(self_update, "install_block_reason", return_value=""):
            res = self_update.start({"has_update": False, "latest": "9.9.9"})
        self.assertFalse(res["ok"])
        self.assertIn("最新", res["reason"])

    def test_start_rejects_non_zip_url(self):
        with patch.object(self_update, "install_block_reason", return_value=""):
            res = self_update.start({"has_update": True, "latest": "9.9.9",
                                     "url": "https://github.com/x/y/releases/tag/v9.9.9",
                                     "page_url": "https://github.com/x/y/releases/tag/v9.9.9"})
        self.assertFalse(res["ok"])
        self.assertIn("地址不可用", res["reason"])

    def test_current_target_macos_bundle(self):
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "executable", "/Applications/墨案.app/Contents/MacOS/墨案"), \
             patch.object(sys, "platform", "darwin"):
            self.assertEqual(self_update.current_target(), Path("/Applications/墨案.app"))

    def test_current_target_windows_dir(self):
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "executable", "C:/Apps/墨案/墨案.exe"), \
             patch.object(sys, "platform", "win32"):
            self.assertEqual(self_update.current_target(), Path("C:/Apps/墨案"))

    def test_member_name_fixes_cp437_mojibake(self):
        class Info:
            filename = "墨案.app/Contents/x".encode("utf-8").decode("cp437")
            flag_bits = 0

        self.assertEqual(self_update._member_name(Info()), "墨案.app/Contents/x")

        class Utf8Info:
            filename = "墨案.app/x"
            flag_bits = 0x800

        self.assertEqual(self_update._member_name(Utf8Info()), "墨案.app/x")

    # ---------- 下载 ----------

    def test_download_falls_back_to_second_url(self):
        dest = self.base / "update.zip"
        data = b"zip-bytes" * 10
        calls = []

        def fake_open(url):
            calls.append(url)
            if len(calls) == 1:
                raise OSError("blocked")
            return _Resp(data)

        progress = []
        used = self_update.download_zip(
            ["https://direct/update.zip", "https://mirror/update.zip"], str(dest),
            on_progress=lambda got, total: progress.append((got, total)), open_url=fake_open,
        )
        self.assertEqual(used, "https://mirror/update.zip")
        self.assertEqual(dest.read_bytes(), data)
        self.assertEqual(progress[-1], (len(data), len(data)))
        self.assertEqual(len(calls), 2)

    def test_download_rejects_truncated_body(self):
        dest = self.base / "update.zip"

        def fake_open(url):
            return _Resp(b"short", length=100)

        with self.assertRaises(RuntimeError) as ctx:
            self_update.download_zip(["https://a/update.zip"], str(dest), open_url=fake_open)
        self.assertIn("下载更新包失败", str(ctx.exception))
        self.assertFalse(dest.exists())

    # ---------- 解压与校验 ----------

    def test_prepare_zip_macos_keeps_symlink_and_exec_bit(self):
        zip_path = make_macos_zip(self.base)
        staged = self_update.prepare_zip(zip_path, self.base / "staged", "macos", "9.9.9")
        self.assertEqual(staged.name, "墨案.app")
        link = staged / "Contents" / "Frameworks" / "static"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), "../Resources/static")
        exe = staged / "Contents" / "MacOS" / "墨案"
        self.assertTrue(os.access(exe, os.X_OK))
        self.assertEqual(self_update.staged_version(staged), "9.9.9")

    def test_prepare_zip_macos_rejects_version_mismatch(self):
        zip_path = make_macos_zip(self.base, version="9.9.9")
        with self.assertRaises(ValueError) as ctx:
            self_update.prepare_zip(zip_path, self.base / "staged", "macos", "1.0.0")
        self.assertIn("版本不一致", str(ctx.exception))

    def test_prepare_zip_windows_finds_exe_dir(self):
        zip_path = make_windows_zip(self.base)
        staged = self_update.prepare_zip(zip_path, self.base / "staged", "windows")
        self.assertEqual(staged.name, "墨案")
        self.assertTrue((staged / "墨案.exe").is_file())

    def test_prepare_zip_rejects_bad_zip(self):
        bad = self.base / "bad.zip"
        bad.write_bytes(b"not a zip at all")
        with self.assertRaises(ValueError) as ctx:
            self_update.prepare_zip(bad, self.base / "staged", "macos", "9.9.9")
        self.assertIn("zip", str(ctx.exception))

    def test_prepare_zip_rejects_zip_without_app(self):
        path = self.base / "empty.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("readme.txt", "hello")
        with self.assertRaises(ValueError) as ctx:
            self_update.prepare_zip(path, self.base / "staged", "macos", "9.9.9")
        self.assertIn("没有找到可安装的程序", str(ctx.exception))

    def test_prepare_zip_rejects_parent_traversal(self):
        path = self.base / "evil.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("../escape.txt", "x")
        with self.assertRaises(ValueError) as ctx:
            self_update.prepare_zip(path, self.base / "staged", "macos", "9.9.9")
        self.assertIn("非法路径", str(ctx.exception))
        self.assertFalse((self.base / "escape.txt").exists())

    # ---------- 换包 helper ----------

    def _dead_pid(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        return proc.pid

    def test_posix_helper_swaps_app_and_cleans_up(self):
        target = self.base / "墨案.app"
        (target / "Contents").mkdir(parents=True)
        (target / "Contents" / "marker.txt").write_text("old", encoding="utf-8")
        tmp_dir = self.base / "update-tmp"
        staged = tmp_dir / "staged" / "墨案.app"
        (staged / "Contents").mkdir(parents=True)
        (staged / "Contents" / "marker.txt").write_text("new", encoding="utf-8")
        script = self.base / "helper.sh"
        script.write_text(
            self_update.build_posix_helper(target, staged, tmp_dir, self._dead_pid(), open_cmd=":"),
            encoding="utf-8",
        )
        code = subprocess.run(["/bin/sh", str(script)], timeout=20).returncode
        self.assertEqual(code, 0)
        self.assertEqual((target / "Contents" / "marker.txt").read_text(encoding="utf-8"), "new")
        self.assertFalse((self.base / "墨案.app.old").exists())
        self.assertFalse(tmp_dir.exists())

    def test_posix_helper_rolls_back_when_staged_missing(self):
        target = self.base / "墨案.app"
        target.mkdir()
        (target / "marker.txt").write_text("old", encoding="utf-8")
        tmp_dir = self.base / "update-tmp"
        tmp_dir.mkdir()
        script = self.base / "helper.sh"
        script.write_text(
            self_update.build_posix_helper(target, tmp_dir / "missing.app", tmp_dir,
                                           self._dead_pid(), open_cmd=":"),
            encoding="utf-8",
        )
        code = subprocess.run(["/bin/sh", str(script)], timeout=20).returncode
        self.assertEqual(code, 1)
        self.assertEqual((target / "marker.txt").read_text(encoding="utf-8"), "old")
        self.assertFalse((self.base / "墨案.app.old").exists())
        self.assertFalse(tmp_dir.exists())

    def test_windows_helper_script_and_encoding(self):
        text = self_update.build_windows_helper(
            r"C:\O'Brien\墨案", r"C:\Temp\staged\墨案", r"C:\Temp\upd", 4321,
        )
        self.assertIn("$appPid = 4321", text)
        self.assertIn(r"$target = 'C:\O''Brien\墨案'", text)
        self.assertIn("Wait-Process -Id $appPid -Timeout 60", text)
        self.assertIn("Move-Item -LiteralPath $target -Destination $old", text)
        self.assertIn("Move-Item -LiteralPath $staged -Destination $target", text)
        self.assertIn("Move-Item -LiteralPath $old -Destination $target", text)
        self.assertIn("Start-Process -FilePath $exe", text)
        argv = self_update.windows_helper_argv("C:/Apps/墨案", "C:/tmp/墨案", "C:/tmp/upd", 4321)
        self.assertEqual(argv[:6], ["powershell", "-NoProfile", "-NonInteractive",
                                    "-WindowStyle", "Hidden", "-EncodedCommand"])
        decoded = base64.b64decode(argv[-1]).decode("utf-16-le")
        self.assertIn("Move-Item -LiteralPath $target -Destination $old", decoded)
        self.assertIn("墨案.exe", decoded)

    # ---------- 状态机 ----------

    def test_worker_success_reaches_applying(self):
        zip_bytes = make_macos_zip(self.base).read_bytes()
        target = self.base / "墨案.app"
        target.mkdir()
        seen = {}

        def spawn_fn(t, s, tmp_dir):
            seen["target"] = t
            seen["staged"] = Path(s)
            seen["tmp"] = Path(tmp_dir)
            self.assertTrue(Path(s).is_dir())
            self.assertTrue((Path(s) / "Contents" / "MacOS" / "墨案").is_file())

        exited = []
        with patch.object(self_update, "platform_kind", return_value="macos"), \
             patch.object(self_update, "current_target", return_value=target):
            self_update._worker(
                ["https://example.com/mokean-macos.zip"], "9.9.9",
                open_url=lambda url: _Resp(zip_bytes), spawn_fn=spawn_fn,
                exit_fn=lambda: exited.append(True), exit_delay=0,
            )
        st = self_update.status()
        self.assertEqual(st["state"], "applying")
        self.assertEqual(st["version"], "9.9.9")
        self.assertEqual(st["percent"], 100)
        self.assertEqual(st["error"], "")
        self.assertEqual(seen["target"], target)
        self.assertTrue(exited)
        shutil.rmtree(seen["tmp"], ignore_errors=True)

    def test_worker_download_error_sets_error_state(self):
        def boom(url):
            raise OSError("网络断了")

        with patch.object(self_update, "platform_kind", return_value="macos"):
            self_update._worker(
                ["https://example.com/mokean-macos.zip"], "9.9.9",
                open_url=boom, spawn_fn=lambda *a: None, exit_fn=lambda: None, exit_delay=0,
            )
        st = self_update.status()
        self.assertEqual(st["state"], "error")
        self.assertIn("下载更新包失败", st["error"])
        self.assertIn("网络断了", st["error"])

    def test_status_starts_idle(self):
        st = self_update.status()
        self.assertEqual(st["state"], "idle")
        self.assertEqual(st["percent"], 0)


if __name__ == "__main__":
    unittest.main()
