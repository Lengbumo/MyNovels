#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""整库 zip 备份与恢复：含 manifest 校验（SHA-256）与安全解压。

只依赖 Python 标准库。备份只读取书稿；恢复前会先校验，覆盖同名作品时把旧稿移进回收站。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import core

BACKUP_VERSION = 1
LIB_PREFIX = "我的书架/"
MANIFEST_NAME = "manifest.json"
MAX_FILES = 20000
MAX_UNCOMPRESSED = 600 * 1024 * 1024
_NAME_RE = re.compile(r"^[A-Za-z0-9._\-]+\.zip$")


def backup_dir() -> Path:
    """整库备份目录：跟历史备份放在同一层（测试里也会被临时目录隔离）。"""
    return core.BACKUP_DIR.parent / "整库备份"


def _now():
    return datetime.datetime.now()


def _sha256_file(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def _library_files():
    """遍历书稿目录，返回 [(archive_path, real_path)]。跳过符号链接、隐藏文件和缓存目录。"""
    core.ensure_dirs()
    lib = core.LIB_DIR
    out = []
    if not lib.is_dir():
        return out
    for root, dirs, files in os.walk(str(lib)):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__")
        root_path = Path(root)
        for fname in sorted(files):
            if fname.startswith("."):
                continue
            p = root_path / fname
            if p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(lib).as_posix()
            out.append((LIB_PREFIX + rel, p))
    return out


AUTO_KEEP = 7
AUTO_SUFFIX = "-auto"


def create_library_backup(note="", auto=False):
    """把整个「我的书架」打包成一个 zip，写进整库备份目录。"""
    core.ensure_dirs()
    bdir = backup_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    files = _library_files()
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    tag = AUTO_SUFFIX if auto else ""
    name = f"mynovels-backup-{stamp}{tag}.zip"
    n = 1
    while (bdir / name).exists():
        name = f"mynovels-backup-{stamp}-{n}{tag}.zip"
        n += 1
    dest = bdir / name
    entries = []
    total = 0
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-backup-", suffix=".zip", dir=str(bdir))
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_name, "w", zipfile.ZIP_DEFLATED) as zf:
            for arc, real in files:
                size = real.stat().st_size
                total += size
                entries.append({"path": arc, "size": size, "sha256": _sha256_file(real)})
                zf.write(str(real), arc)
            books = sorted({arc[len(LIB_PREFIX):].split("/")[0] for arc, _ in files if "/" in arc[len(LIB_PREFIX):]})
            manifest = {
                "app": "mynovels",
                "version": BACKUP_VERSION,
                "created_at": _now().strftime("%Y-%m-%d %H:%M:%S"),
                "note": (note or "").strip()[:200],
                "books": books,
                "book_count": len(books),
                "file_count": len(entries),
                "total_bytes": total,
                "files": entries,
            }
            zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=1))
        os.replace(tmp_name, str(dest))
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    return _backup_meta(dest, manifest, _sha256_file(dest))


def _backup_meta(path: Path, manifest=None, sha=None):
    st = path.stat()
    if manifest is None:
        manifest = _read_manifest(path) or {}
    return {
        "name": path.name,
        "size": st.st_size,
        "created_at": manifest.get("created_at") or datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "note": manifest.get("note", ""),
        "book_count": manifest.get("book_count", 0),
        "file_count": manifest.get("file_count", 0),
        "total_bytes": manifest.get("total_bytes", 0),
        "books": manifest.get("books", []),
        "auto": path.name.endswith(AUTO_SUFFIX + ".zip"),
        "sha256": sha or "",
    }


def _safe_member(name: str):
    """只接受 manifest.json 或位于 我的书架/ 下的相对路径。"""
    n = (name or "").replace("\\", "/")
    if n == MANIFEST_NAME:
        return True
    if n.startswith("/") or n.startswith("../") or "/../" in n or n.endswith("/.."):
        return False
    if not n.startswith(LIB_PREFIX):
        return False
    parts = [p for p in n[len(LIB_PREFIX):].split("/") if p]
    if not parts:
        return False
    for p in parts:
        if p in (".", "..") or p.startswith("."):
            return False
    return True


def _read_manifest(path: Path):
    try:
        with zipfile.ZipFile(str(path)) as zf:
            raw = zf.read(MANIFEST_NAME)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return None


def verify_library_backup(path):
    """校验一个备份 zip：manifest 是否完整、每个文件的大小和 SHA-256 是否一致。"""
    path = Path(path)
    errors = []
    if not path.is_file():
        return {"ok": False, "errors": ["找不到备份文件"], "manifest": None, "file_count": 0}
    try:
        zf = zipfile.ZipFile(str(path))
    except (zipfile.BadZipFile, OSError):
        return {"ok": False, "errors": ["这不是一个有效的 zip 备份文件"], "manifest": None, "file_count": 0}
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            errors.append("备份文件数量过多")
        total = sum(i.file_size for i in infos)
        if total > MAX_UNCOMPRESSED:
            errors.append("备份解压后体积过大")
        names = [i.filename for i in infos]
        if MANIFEST_NAME not in names:
            errors.append("备份里缺少 manifest.json")
            return {"ok": False, "errors": errors, "manifest": None, "file_count": 0}
        for n in names:
            if not _safe_member(n):
                errors.append("备份里有不安全的文件路径：" + n)
        try:
            manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            errors.append("manifest.json 内容损坏")
            manifest = None
        if not isinstance(manifest, dict):
            errors.append("manifest.json 格式不正确")
            return {"ok": False, "errors": errors, "manifest": None, "file_count": 0}
        if manifest.get("app") != "mynovels" or manifest.get("version") != BACKUP_VERSION:
            errors.append("不是 MyNovels 的整库备份，或版本不支持")
        listed = manifest.get("files")
        if not isinstance(listed, list):
            errors.append("manifest 缺少文件清单")
            listed = []
        name_set = set(names)
        file_count = 0
        for item in listed:
            arc = item.get("path") if isinstance(item, dict) else None
            if not arc or not _safe_member(arc):
                errors.append("清单里有不合法的路径")
                continue
            if arc not in name_set:
                errors.append("备份里缺少文件：" + arc)
                continue
            try:
                data = zf.read(arc)
            except (zipfile.BadZipFile, OSError):
                errors.append("读取文件失败：" + arc)
                continue
            if len(data) != int(item.get("size", -1)):
                errors.append("文件大小不一致：" + arc)
            elif hashlib.sha256(data).hexdigest() != item.get("sha256"):
                errors.append("文件校验和不一致：" + arc)
            file_count += 1
        extra = [n for n in names if n != MANIFEST_NAME and n not in {it.get("path") for it in listed if isinstance(it, dict)}]
        if extra:
            errors.append("备份里有清单之外的文件：" + extra[0])
    return {
        "ok": not errors,
        "errors": errors[:20],
        "manifest": manifest,
        "file_count": file_count,
        "sha256": _sha256_file(path),
    }


def list_library_backups():
    bdir = backup_dir()
    if not bdir.is_dir():
        return []
    items = []
    for f in bdir.iterdir():
        if not f.is_file() or f.suffix.lower() != ".zip" or f.name.startswith("."):
            continue
        items.append(_backup_meta(f))
    items.sort(key=lambda x: x["created_at"], reverse=True)
    return items


def _auto_backups():
    bdir = backup_dir()
    if not bdir.is_dir():
        return []
    out = []
    for f in bdir.iterdir():
        if f.is_file() and f.name.startswith("mynovels-backup-") and f.name.endswith(AUTO_SUFFIX + ".zip"):
            out.append(f)
    out.sort(key=lambda p: p.name)
    return out


def last_auto_backup_name():
    autos = _auto_backups()
    return autos[-1].name if autos else ""


def maybe_daily_backup():
    """当天第一次调用时做一份自动整库备份；自动备份只保留最近 AUTO_KEEP 份。"""
    core.ensure_dirs()
    today = _now().strftime("%Y%m%d")
    bdir = backup_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    for f in _auto_backups():
        if f.name.startswith(f"mynovels-backup-{today}-"):
            return None
    try:
        meta = create_library_backup("每日自动备份", auto=True)
    except OSError:
        return None
    autos = _auto_backups()
    for old in autos[:-AUTO_KEEP]:
        try:
            old.unlink()
        except OSError:
            pass
    return meta


def get_backup_path(name):
    name = (name or "").strip()
    if not _NAME_RE.match(name):
        raise core.UserError("备份文件名不正确")
    p = backup_dir() / name
    if not p.is_file():
        raise core.NotFound("找不到这份备份")
    return p


def delete_library_backup(name):
    p = get_backup_path(name)
    p.unlink()
    return {"ok": True}


def _restore_from_zip(zip_path, on_conflict="overwrite", origin_name=""):
    report = verify_library_backup(zip_path)
    if not report["ok"]:
        raise core.UserError("备份校验失败：" + "；".join(report["errors"][:3]))
    manifest = report["manifest"] or {}
    core.ensure_dirs()
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    trashed = []
    restored = []
    skipped = []
    file_count = 0
    with zipfile.ZipFile(str(zip_path)) as zf:
        # 先按书分组，逐本处理
        by_book = {}
        for item in manifest.get("files", []):
            arc = item.get("path", "")
            if not _safe_member(arc) or not arc.startswith(LIB_PREFIX):
                continue
            rest = arc[len(LIB_PREFIX):]
            if "/" not in rest:
                continue
            book, inner = rest.split("/", 1)
            by_book.setdefault(book, []).append((arc, inner))
        for book in sorted(by_book):
            try:
                core._safe_book_name(book)
            except core.UserError:
                skipped.append(book)
                continue
            target_dir = core.LIB_DIR / book
            if target_dir.exists():
                if on_conflict == "skip":
                    skipped.append(book)
                    continue
                dest = core.TRASH_DIR / f"{book}-恢复前-{stamp}"
                n = 1
                while dest.exists():
                    dest = core.TRASH_DIR / f"{book}-恢复前-{stamp}-{n}"
                    n += 1
                shutil.move(str(target_dir), str(dest))
                trashed.append(dest.name)
            for arc, inner in by_book[book]:
                parts = [p for p in inner.split("/") if p]
                if not parts or any(p in (".", "..") or p.startswith(".") for p in parts):
                    continue
                dest_file = target_dir.joinpath(*parts)
                dest_file.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(arc) as src, open(str(dest_file), "wb") as out:
                    shutil.copyfileobj(src, out)
                file_count += 1
            restored.append(book)
    return {
        "ok": True,
        "restored": restored,
        "skipped": skipped,
        "trashed": trashed,
        "file_count": file_count,
        "source": origin_name or Path(zip_path).name,
        "books_in_backup": manifest.get("books", []),
    }


def restore_library_backup(name, on_conflict="overwrite"):
    """从整库备份目录里的一份备份恢复。"""
    path = get_backup_path(name)
    return _restore_from_zip(path, on_conflict=on_conflict, origin_name=name)


def restore_uploaded_backup(data, filename="upload.zip", on_conflict="overwrite"):
    """从浏览器上传的 zip 字节恢复：先落临时文件校验，再恢复。"""
    if not data:
        raise core.UserError("上传的备份是空的")
    if len(data) > 600 * 1024 * 1024:
        raise core.UserError("备份文件太大了")
    tmp_dir = Path(tempfile.mkdtemp(prefix="restore-", dir=str(core.BACKUP_DIR.parent)))
    tmp = tmp_dir / "upload.zip"
    try:
        tmp.write_bytes(data)
        if not zipfile.is_zipfile(str(tmp)):
            raise core.UserError("上传的不是有效的 zip 备份文件")
        return _restore_from_zip(tmp, on_conflict=on_conflict, origin_name=filename or "upload.zip")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
