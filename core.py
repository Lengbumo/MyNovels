#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MyNovels 业务核心：书架、章节、保存、写作包与 AI 结果应用。

只依赖 Python 标准库，兼容 Python 3.9+。
数据全部是本地 Markdown 文件，放在 ./我的书架/ 下。
"""
from __future__ import annotations

import datetime
import difflib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import writing_control

BASE_DIR = Path(__file__).resolve().parent
LIB_DIR = BASE_DIR / "我的书架"
TRASH_DIR = BASE_DIR / "回收站"
BACKUP_DIR = BASE_DIR / ".历史备份"
TEMPLATE_DIR = BASE_DIR / "templates"

CORE_FILES = [
    ("00-总纲与世界观.md", "总纲与世界观"),
    ("01-人物状态卡.md", "人物状态卡"),
    ("02-伏笔与时间线.md", "伏笔与时间线"),
    ("03-当前进度.md", "当前进度"),
    ("05-写作规则.md", "写作规则"),
    ("06-章节摘要.md", "章节摘要"),
    ("07-卷章规划.md", "卷章规划"),
]
PACK_BUDGET_CHARS = 16000
CHAPTER_DIR = "04-正文"

FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n?", re.S)
MD_NOISE_RE = re.compile(r"[#>*`_\-\[\]()|~]")
CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
CN_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
CHAPTER_NAME_RE = re.compile(r"^第\s*0*(\d+)\s*章[\s\-_·]*([^/\\]*?)(?:\.md)?$")
FORBIDDEN_NAME_RE = re.compile(r'[\\/:*?"<>|]')
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}
FORESHADOW_ID_RE = re.compile(r"^[A-Za-z]{0,3}\d+$")
KINDS = {
    "outline": "出下一章细纲",
    "continue": "续写本章正文",
    "polish": "润色本章",
    "review": "审稿本章",
    "rewrite": "改写选中片段",
    "summary": "生成本章摘要",
    "archive": "提取档案变更候选",
    "resume": "生成续写恢复包",
    "volume": "出分卷卷纲",
    "inspiration": "生成灵感方向",
    "planning": "生成策划案",
    "docedit": "按你的话改这份档案",
}
PLAN_TABLE_GUIDE = [
    "- 在策划案最后，请附带以下五张 Markdown 表格（标题、列名、顺序必须完全一致；表格里只放数据，不要加粗、不要合并单元格）：",
    "  - `## 人物档案`：| 姓名 | 定位 | 身份 | 欲望 / 目标 | 性格底色 | 致命弱点 | OOC 红线 |（定位只填 主角 或 重要角色）",
    "  - `## 人物关系`：| 人物 A | 人物 B | 关系类型 | 信任 / 利益 | 当前状态 | 最近变化章节 |",
    "  - `## 伏笔账本`：| 编号 | 伏笔内容 | 埋设章节 | 计划回收窗口 | 状态 | 关联 / 回收说明 |",
    "  - `## 故事时间线`：| 故事时间 | 对应章节 | 地点 | 关键事件 | 影响的人物 |",
    "  - `## 分卷规划`：| 卷 | 卷名 | 核心目标 | 章节范围 | 阶段冲突 | 状态 |",
    "- 格式要求：伏笔编号写 `F01` 这种（字母+数字，不带连字符）；「埋设章节 / 对应章节 / 最近变化章节」只写 `第 N 章`（回忆写 `第 N 章（回忆）`），不要写第几卷；人物关系表的 A/B 只填人物档案里出现过的人名，不要填「系统 / 搭档 / 路人」这类非人物；状态列只填 `待回收` / `已铺垫推进` / `已回收` / `已废弃`。",
    "- 没想好的格子留空，不要删列，也不要写「（建议/待确认）」这类占位行；分卷只写已经确认的卷。",
]
REWRITE_ACTIONS = {
    "expand": "扩写",
    "compress": "压缩",
    "rewrite": "改写",
    "deai": "去 AI 腔",
    "custom": "按要求修改",
    "row": "重写表格行",
}


class UserError(Exception):
    """可以直接展示给用户的错误。"""


class NotFound(UserError):
    pass


class Conflict(UserError):
    pass


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def ensure_dirs():
    for d in (LIB_DIR, TRASH_DIR, BACKUP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def now_iso():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def _stamp():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def strip_frontmatter(text):
    """返回 (frontmatter 原始串, 正文)。"""
    m = FRONTMATTER_RE.match(text or "")
    if not m:
        return "", text or ""
    return text[: m.end()], text[m.end():]


def parse_frontmatter(text):
    raw, body = strip_frontmatter(text)
    data = {}
    if raw:
        inner = FRONTMATTER_RE.match(raw).group(1)
        for line in inner.splitlines():
            if not line.strip() or line.startswith((" ", "\t", "-")):
                continue
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            data[k.strip()] = v
    return data, body


def _int(value, default=0):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def count_words(text):
    """中文小说常用字数：去掉 frontmatter、代码块、Markdown 标记与空白后的字符数。"""
    _, body = strip_frontmatter(text or "")
    body = CODE_BLOCK_RE.sub("", body)
    body = MD_NOISE_RE.sub("", body)
    body = re.sub(r"\s+", "", body)
    return len(body)


def count_cn(text):
    _, body = strip_frontmatter(text or "")
    return len(CN_CHAR_RE.findall(body))


def clean_ai_text(text):
    t = (text or "").strip()
    m = re.match(r"^```(?:markdown|md|text)?\s*\n([\s\S]*?)\n```\s*$", t)
    if m:
        t = m.group(1).strip()
    return t


def _atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _version(path: Path):
    try:
        return int(path.stat().st_mtime_ns)
    except OSError:
        return 0


# --------------------------------------------------------------------------
# 路径与校验
# --------------------------------------------------------------------------

def _safe_book_name(name):
    # Windows 不允许文件夹名以点或空格结尾，这里统一去掉
    name = (name or "").strip().rstrip(". ")
    if not name:
        raise UserError("请填写作品名")
    if len(name) > 40:
        raise UserError("作品名太长了，控制在 40 个字以内")
    if name.startswith((".", "_")):
        raise UserError("作品名不能以下划线或小圆点开头")
    if FORBIDDEN_NAME_RE.search(name) or name in ("回收站",):
        raise UserError("作品名里不能有 / \\ : * ? \" < > | 这些符号")
    if name.upper() in WINDOWS_RESERVED_NAMES:
        raise UserError("这个书名是系统保留名，换一个吧")
    return name


def _book_dir(name):
    ensure_dirs()
    d = LIB_DIR / name
    if not d.is_dir():
        raise NotFound("找不到这本作品，可能已被删除或改名")
    return d


def _rel_parts(rel):
    rel = (rel or "").replace("\\", "/").strip()
    parts = [p for p in rel.split("/") if p != ""]
    if not parts:
        raise UserError("文件路径为空")
    for p in parts:
        if p in (".", "..") or p.startswith("."):
            raise UserError("不支持的文件路径")
    return parts


def _doc_path(book, rel):
    """把相对路径解析为作品目录内的真实路径，并阻止目录穿越。"""
    root = _book_dir(book).resolve()
    parts = _rel_parts(rel)
    if not parts[-1].lower().endswith(".md"):
        raise UserError("只能读写 Markdown 文件")
    path = root.joinpath(*parts)
    try:
        resolved = path.resolve()
    except OSError:
        raise UserError("文件路径不受支持")
    if root != resolved and root not in resolved.parents:
        raise UserError("文件路径不受支持")
    if path.exists() and (path.is_symlink() or not path.is_file()):
        raise UserError("文件路径不受支持")
    return path


def _chapter_dir(book_dir):
    return book_dir / CHAPTER_DIR


# --------------------------------------------------------------------------
# 伏笔解析
# --------------------------------------------------------------------------

def parse_foreshadows(text):
    rows = []
    for line in (text or "").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        if set(s) <= set("|:- "):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 6:
            continue
        # 兼容模型习惯写的 F-01 / F_01：归一化成 F01 再匹配
        fid = re.sub(r"[-_－—]", "", cells[0])
        if not FORESHADOW_ID_RE.match(fid):
            continue
        rows.append({
            "id": fid,
            "content": cells[1],
            "planted": cells[2],
            "window": cells[3],
            "status": cells[4] or "待回收",
            "note": cells[5],
        })
    return rows


def pending_foreshadows(rows):
    return [r for r in rows if r.get("status") not in ("已回收", "已废弃")]


# --------------------------------------------------------------------------
# 章节解析
# --------------------------------------------------------------------------

def _chapter_meta(path: Path):
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    fm, body = parse_frontmatter(raw)
    m = CHAPTER_NAME_RE.match(path.name)
    num = _int(fm.get("chapter"), 0)
    title = ""
    if m:
        num = num or _int(m.group(1), 0)
        title = m.group(2).strip()
    heading = ""
    rest_lines = body.splitlines(keepends=True)
    idx = 0
    while idx < len(rest_lines) and not rest_lines[idx].strip():
        idx += 1
    if idx < len(rest_lines) and rest_lines[idx].startswith("# "):
        heading = rest_lines[idx].rstrip("\r\n")[2:].strip()
        rest = "".join(rest_lines[idx + 1:])
        if rest.startswith("\r\n"):
            rest = rest[2:]
        elif rest.startswith("\n"):
            rest = rest[1:]
    else:
        rest = body
    if heading:
        # 标题形如「第 1 章 雾起西市」时取后面的部分更友好，否则整行用
        hm = re.match(r"^第\s*\d+\s*章[\s·\-—:：]*", heading)
        if hm:
            title = heading[hm.end():].strip() or title
        else:
            title = heading
    if not title:
        title = "未命名"
    if not num:
        num = 0
    return {
        "num": num,
        "title": title,
        "status": fm.get("status", "草稿") or "草稿",
        "words": count_words(rest),
        "cn": count_cn(rest),
        "updated_at": _version(path),
    }


def _list_chapters(book_dir: Path):
    cdir = _chapter_dir(book_dir)
    items = []
    if not cdir.is_dir():
        return items
    for f in sorted(cdir.iterdir()):
        if f.is_symlink() or not f.is_file() or f.suffix.lower() != ".md" or f.name.startswith("."):
            continue
        meta = _chapter_meta(f)
        meta.update({"path": f"{CHAPTER_DIR}/{f.name}", "filename": f.name})
        items.append(meta)
    items.sort(key=lambda x: (x["num"], x["filename"]))
    return items


# --------------------------------------------------------------------------
# 作品概览
# --------------------------------------------------------------------------

def _book_summary(book_dir: Path, chapters=None):
    bible_path = book_dir / "00-总纲与世界观.md"
    fm, _ = parse_frontmatter(bible_path.read_text(encoding="utf-8-sig", errors="replace")) if bible_path.is_file() else ({}, "")
    if chapters is None:
        chapters = _list_chapters(book_dir)
    ledger_text = ""
    ledger_path = book_dir / "02-伏笔与时间线.md"
    if ledger_path.is_file():
        ledger_text = ledger_path.read_text(encoding="utf-8-sig", errors="replace")
    fores = parse_foreshadows(ledger_text)
    progress_text = ""
    progress_path = book_dir / "03-当前进度.md"
    if progress_path.is_file():
        progress_text = progress_path.read_text(encoding="utf-8-sig", errors="replace")
    pfm, _ = parse_frontmatter(progress_text)
    latest = _int(pfm.get("latest_chapter"), 0)
    next_ch = _int(pfm.get("next_chapter"), 0)
    if not next_ch:
        next_ch = max([c["num"] for c in chapters] + [latest]) + 1
    latest_done = max([c["num"] for c in chapters if c["status"] == "定稿"] or [latest])
    if not latest_done:
        latest_done = latest
    mtimes = []
    for f in book_dir.rglob("*.md"):
        try:
            mtimes.append(f.stat().st_mtime)
        except OSError:
            pass
    updated_ts = max(mtimes) if mtimes else 0
    return {
        "name": book_dir.name,
        "title": fm.get("book") or book_dir.name,
        "genre": fm.get("genre") or "未定题材",
        "status": fm.get("status") or "筹备中",
        "target_words": _int(fm.get("target_words_per_chapter"), 3000) or 3000,
        "chapter_count": len(chapters),
        "total_words": sum(c["words"] for c in chapters),
        "latest_chapter": latest_done,
        "next_chapter": next_ch,
        "pending_foreshadows": len(pending_foreshadows(fores)),
        "updated_at": int(updated_ts),
        "updated_text": _human_time(updated_ts),
    }


def _human_time(ts):
    if not ts:
        return "还没有内容"
    if ts > 1e12:  # 纳秒时间戳换算成秒
        ts = ts / 1e9
    dt = datetime.datetime.fromtimestamp(ts)
    now = datetime.datetime.now()
    delta = now - dt
    if delta.total_seconds() < 60:
        return "刚刚"
    if delta.total_seconds() < 3600:
        return f"{int(delta.total_seconds() // 60)} 分钟前"
    if dt.date() == now.date():
        return f"今天 {dt.strftime('%H:%M')}"
    if dt.date() == (now - datetime.timedelta(days=1)).date():
        return f"昨天 {dt.strftime('%H:%M')}"
    return dt.strftime("%Y-%m-%d")


def list_books():
    ensure_dirs()
    out = []
    for d in LIB_DIR.iterdir():
        if not d.is_dir() or d.is_symlink() or d.name.startswith((".", "_")):
            continue
        out.append(_book_summary(d))
    out.sort(key=lambda b: b["updated_at"], reverse=True)
    return out


def get_book(name):
    bdir = _book_dir(name)
    chapters = _list_chapters(bdir)
    summary = _book_summary(bdir, chapters)
    core = []
    for fname, label in CORE_FILES:
        p = bdir / fname
        if p.is_file():
            raw = p.read_text(encoding="utf-8-sig", errors="replace")
            _, body = parse_frontmatter(raw)
            core.append({"path": fname, "label": label, "words": count_words(body), "version": str(_version(p))})
    ledger_path = bdir / "02-伏笔与时间线.md"
    ledger_text = ledger_path.read_text(encoding="utf-8-sig", errors="replace") if ledger_path.is_file() else ""
    fores = parse_foreshadows(ledger_text)
    summary.update({
        "core": core,
        "chapters": chapters,
        "foreshadows": fores,
        "pending_foreshadows_list": pending_foreshadows(fores),
    })
    return summary


# --------------------------------------------------------------------------
# 新建 / 删除作品
# --------------------------------------------------------------------------

def _render_template(fname, mapping):
    src = TEMPLATE_DIR / fname
    text = src.read_text(encoding="utf-8")
    for k, v in mapping.items():
        text = text.replace("{{" + k + "}}", v)
    return text


def create_book(title, genre="", idea="", target_words=3000, name=None):
    """新建作品。name 用于测试或导入；正常由 title 生成目录名。"""
    title = (title or "").strip()
    book_name = _safe_book_name(name or title)
    ensure_dirs()
    bdir = LIB_DIR / book_name
    if bdir.exists():
        raise UserError("书架上已经有同名作品了，换个名字试试")
    genre = (genre or "").strip() or "未定题材"
    idea = (idea or "").strip() or "（在这里用一两句话写清楚：主角是谁、想要什么、最大的阻碍是什么。）"
    tw = _int(target_words, 3000) or 3000
    if tw < 300 or tw > 20000:
        raise UserError("单章目标字数请填 300 到 20000 之间")
    mapping = {"BOOK_TITLE": title, "GENRE": genre, "IDEA": idea, "TARGET_WORDS": str(tw)}
    bdir.mkdir(parents=True)
    (bdir / CHAPTER_DIR).mkdir()
    for fname, _ in CORE_FILES:
        text = _render_template(fname, mapping)
        _atomic_write(bdir / fname, text)
    return get_book(book_name)


def delete_book(name):
    bdir = _book_dir(name)
    ensure_dirs()
    dest = TRASH_DIR / f"{bdir.name}-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"
    shutil.move(str(bdir), str(dest))
    return {"ok": True, "moved_to": dest.name}


def get_book_path(name, sub=""):
    bdir = _book_dir(name)
    if sub:
        return _doc_path(name, sub)
    return bdir


# --------------------------------------------------------------------------
# 读写文档
# --------------------------------------------------------------------------

def _doc_payload(book, rel, path: Path):
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    prefix, body = strip_frontmatter(raw)
    is_chapter = rel.startswith(CHAPTER_DIR + "/")
    heading = ""
    editor_body = body
    if is_chapter:
        lines = body.splitlines(keepends=True)
        idx = 0
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
        if idx < len(lines) and lines[idx].startswith("# "):
            heading = lines[idx].rstrip("\r\n")
            rest = "".join(lines[idx + 1:])
            if rest.startswith("\r\n"):
                rest = rest[2:]
            elif rest.startswith("\n"):
                rest = rest[1:]
            editor_body = rest
    return {
        "book": book,
        "path": rel,
        "is_chapter": is_chapter,
        "text": raw,
        "prefix": prefix,
        "heading": heading,
        "body": editor_body,
        "version": str(_version(path)),
        "words": count_words(editor_body if is_chapter else body),
        "cn": count_cn(editor_body if is_chapter else body),
        "updated_at": _human_time(_version(path)),
    }


def read_doc(book, rel):
    path = _doc_path(book, rel)
    if not path.is_file():
        raise NotFound("找不到这个文档")
    return _doc_payload(book, "/".join(_rel_parts(rel)), path)


def _backup_before_write(book, rel, path: Path):
    if not path.is_file():
        return
    safe_rel = rel.replace("/", "__")
    target_dir = BACKUP_DIR / book / safe_rel
    target_dir.mkdir(parents=True, exist_ok=True)
    base = _stamp()
    dest = target_dir / f"{base}.md"
    n = 1
    while dest.exists():
        dest = target_dir / f"{base}-{n}.md"
        n += 1
    try:
        shutil.copy2(str(path), str(dest))
        # 每个文件只保留最近 30 份快照
        olds = sorted(target_dir.glob("*.md"))
        for old in olds[:-30]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def write_doc(book, rel, text, base_version=None):
    if not isinstance(text, str):
        raise UserError("保存内容不正确")
    if len(text) > 4 * 1024 * 1024:
        raise UserError("这个文档太大了（超过 4MB）")
    path = _doc_path(book, rel)
    rel_norm = "/".join(_rel_parts(rel))
    current = _version(path) if path.exists() else 0
    if base_version not in (None, "", 0, "0") and path.exists():
        if str(base_version) != str(current):
            raise Conflict("这个文件刚刚在别处被改过了。请先重新载入最新内容，再决定要不要覆盖。")
    before_words = 0
    if rel_norm.startswith(CHAPTER_DIR + "/") and path.exists():
        try:
            before_words = count_words(path.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            before_words = 0
    _backup_before_write(book, rel_norm, path)
    _atomic_write(path, text)
    if rel_norm.startswith(CHAPTER_DIR + "/"):
        try:
            _record_words(book, rel_norm, before_words, count_words(text))
        except Exception:  # noqa: BLE001
            pass
    payload = _doc_payload(book, rel_norm, path)
    return payload


# --------------------------------------------------------------------------
# 章节操作
# --------------------------------------------------------------------------

def _next_outline_target(chapters, meta):
    """出细纲的目标章：从当前进度往后找，只跳过已经写了正文或已定稿的章节。

    空白占位章节（只有 frontmatter/标题、words == 0）仍是待写章节，
    应当作为细纲目标，而不是被误跳过。
    """
    target = _int(meta.get("next_chapter"), 1) or 1

    def has_content(ch):
        return bool(ch.get("num")) and (ch.get("words", 0) > 0 or ch.get("status") == "定稿")

    written = {c["num"] for c in chapters if has_content(c)}
    while target in written:
        target += 1
    prev = [c for c in chapters if has_content(c) and c["num"] < target]
    return target, (prev[-1] if prev else None)


def _next_chapter_num(bdir):
    chapters = _list_chapters(bdir)
    nums = [c["num"] for c in chapters if c["num"]]
    progress_path = bdir / "03-当前进度.md"
    pfm = {}
    if progress_path.is_file():
        pfm, _ = parse_frontmatter(progress_path.read_text(encoding="utf-8-sig", errors="replace"))
    nxt = _int(pfm.get("next_chapter"), 0)
    if nums:
        if nxt and nxt > max(nums):
            return nxt
        return max(nums) + 1
    return nxt or 1


def _clean_chapter_title(title):
    title = re.sub(r"\s+", " ", (title or "").strip())
    title = FORBIDDEN_NAME_RE.sub("", title).strip()
    return title[:40]


def create_chapter(book, title="", num=None):
    bdir = _book_dir(book)
    cdir = _chapter_dir(bdir)
    cdir.mkdir(exist_ok=True)
    title = _clean_chapter_title(title)
    if not title:
        raise UserError("请先给这一章起个标题")
    n = _int(num, 0) or _next_chapter_num(bdir)
    filename = f"第{n:02d}章-{title}.md"
    path = cdir / filename
    if path.exists():
        raise UserError(f"第 {n} 章已经存在了，换一章吧")
    fm = f'---\ntype: novel-chapter\nbook: "{book}"\nchapter: {n}\nstatus: 草稿\n---\n\n'
    body = f"# 第 {n} 章 {title}\n\n"
    _atomic_write(path, fm + body)
    rel = f"{CHAPTER_DIR}/{filename}"
    return read_doc(book, rel)


def _split_chapter_raw(raw):
    prefix, body = strip_frontmatter(raw)
    lines = body.splitlines(keepends=True)
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    heading = ""
    if idx < len(lines) and lines[idx].startswith("# "):
        heading = lines[idx].rstrip("\r\n")
        rest = "".join(lines[idx + 1:])
        if rest.startswith("\r\n"):
            rest = rest[2:]
        elif rest.startswith("\n"):
            rest = rest[1:]
    else:
        rest = body
    return prefix, heading, rest


def _set_frontmatter(prefix, key, value):
    """把 frontmatter 里的 key 改成 value（没有就补一行）。"""
    if not prefix:
        return f'---\n{key}: {value}\n---\n\n'
    m = FRONTMATTER_RE.match(prefix)
    inner = m.group(1) if m else ""
    lines = inner.splitlines()
    found = False
    for i, line in enumerate(lines):
        if re.match(rf"^{re.escape(key)}\s*:", line):
            lines[i] = f"{key}: {value}"
            found = True
            break
    if not found:
        lines.append(f"{key}: {value}")
    return "---\n" + "\n".join(lines) + "\n---\n\n"


_AI_SECTION_RE = re.compile(
    r"^## (AI 细纲草稿|AI 审稿意见|AI 档案变更候选|AI 续写恢复包|AI 灵感方向|AI 策划案|策划案（AI 生成，待确认）)(?:（第 \d+ 章）)?", re.M
)
_AI_SECTION_ORDER = ("AI 细纲草稿", "AI 审稿意见", "AI 档案变更候选", "AI 续写恢复包", "AI 灵感方向", "AI 策划案")


def _upsert_ai_section(raw, marker, section):
    """把 AI 生成的段落（细纲草稿 / 审稿意见）放到《当前进度》末尾。

    重新生成时只替换同类段落，另一类段落保留；AI 生成的内容里常常自带 "## 小标题"，
    所以按固定标题前缀分块，而不是按下一个二级标题找结尾。
    """
    raw = raw or ""
    m = _AI_SECTION_RE.search(raw)
    base = raw[:m.start()].rstrip() if m else raw.rstrip()
    tail = raw[m.start():] if m else ""
    parts = {}
    if tail:
        matches = list(_AI_SECTION_RE.finditer(tail))
        for i, mm in enumerate(matches):
            start = mm.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(tail)
            key = mm.group(1)
            # 旧版「从灵感开始」写进总纲的是「策划案（AI 生成，待确认）」段落，重新生成策划案时整体替换掉
            if key == "策划案（AI 生成，待确认）":
                key = "AI 策划案"
            parts[key] = tail[start:end].strip()
    parts[marker] = section.strip()
    out = base
    for key in _AI_SECTION_ORDER:
        if key in parts:
            out = out.rstrip() + "\n\n" + parts[key].strip() + "\n"
    return out


_VOLUME_SECTION_RE = re.compile(r"^## 第 (\d+) 卷 卷纲[^\n]*\n", re.M)


def _next_volume_num(bdir):
    """下一个还没规划卷纲的卷号：看「第 N 卷 卷纲」和分卷规划里已填卷名的行。"""
    nums = []
    raw = _read_book_doc(bdir, "07-卷章规划.md")
    _, body = parse_frontmatter(raw)
    nums.extend(int(m.group(1)) for m in re.finditer(r"^## 第\s*(\d+)\s*卷 卷纲", body, re.M))
    tables = parse_markdown_tables(body)
    vol_table = next((t for t in tables if "分卷" in (t["heading"] or "")), None)
    if vol_table:
        for row in vol_table["rows"]:
            cells = (row + [""] * 6)[:6]
            if cells[1].strip():
                n = _first_int(cells[0], 0)
                if n:
                    nums.append(n)
    return (max(nums) + 1) if nums else 1


def _upsert_volume_outline(raw, num, section):
    raw = raw or ""
    matches = list(_VOLUME_SECTION_RE.finditer(raw))
    base = raw[:matches[0].start()].rstrip() if matches else raw.rstrip()
    blocks = {}
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw)
        blocks[int(m.group(1))] = raw[m.start():end].strip()
    blocks[int(num)] = section.strip()
    out = base
    for key in sorted(blocks):
        out = out.rstrip() + "\n\n" + blocks[key].strip() + "\n"
    return out


def join_continuation(prev, new):
    """把分段续写的两段拼起来；如果后一段开头重复了前一段结尾，自动去掉重叠。"""
    a = (prev or "").rstrip()
    b = (new or "").strip()
    if not a:
        return b
    if not b:
        return a
    overlap = 0
    max_k = min(len(a), len(b), 240)
    for k in range(max_k, 7, -1):
        if a.endswith(b[:k]):
            overlap = k
            break
    tail = b[overlap:].lstrip()
    return (a + "\n\n" + tail).strip() if tail else a


_SUMMARY_SECTION_RE = re.compile(r"^## 第 (\d+) 章[^\n]*\n", re.M)


def _upsert_chapter_summary(raw, num, section):
    """把某一章的摘要写进《章节摘要》；同章重写时原地替换，其他章保留并按章号排序。"""
    raw = raw or ""
    matches = list(_SUMMARY_SECTION_RE.finditer(raw))
    base = raw[:matches[0].start()].rstrip() if matches else raw.rstrip()
    blocks = {}
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw)
        blocks[int(m.group(1))] = raw[m.start():end].strip()
    blocks[int(num)] = section.strip()
    out = base
    for key in sorted(blocks):
        out = out.rstrip() + "\n\n" + blocks[key].strip() + "\n"
    return out


def _recent_summaries(text, limit=3):
    body = text or ""
    parts = [p.strip() for p in re.split(r"(?=^## 第 \d+ 章)", body, flags=re.M) if p.strip().startswith("## 第 ")]
    if not parts:
        return ""
    return "\n\n".join(parts[-limit:])


def _upsert_outline_section(raw, section):
    return _upsert_ai_section(raw, "AI 细纲草稿", section)


def complete_chapter(book, rel):
    bdir = _book_dir(book)
    path = _doc_path(book, rel)
    rel_norm = "/".join(_rel_parts(rel))
    if not rel_norm.startswith(CHAPTER_DIR + "/") or not path.is_file():
        raise UserError("只能对正文章节执行「完成本章」")
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    prefix, heading, body = _split_chapter_raw(raw)
    text_body = (heading + "\n\n" + body).strip()
    if count_words(body) < 20:
        raise UserError("这一章还没写什么字呢，写完再点「完成本章」吧")
    fm, _ = parse_frontmatter(raw)
    meta = _chapter_meta(path)
    n = meta["num"] or 1
    title = meta["title"]
    new_prefix = _set_frontmatter(prefix, "status", "定稿")
    _backup_before_write(book, rel_norm, path)
    _atomic_write(path, new_prefix + heading_lines(body, heading))
    # 更新当前进度
    progress_rel = "03-当前进度.md"
    ppath = bdir / progress_rel
    if ppath.is_file():
        praw = ppath.read_text(encoding="utf-8-sig", errors="replace")
        pprefix, pbody = strip_frontmatter(praw)
        pbody = pbody.lstrip("\n")
        pprefix = _set_frontmatter(pprefix, "latest_chapter", str(max(n, _int(parse_frontmatter(praw)[0].get("latest_chapter"), 0))))
        pprefix = _set_frontmatter(pprefix, "next_chapter", str(n + 1))
        pbody = re.sub(r"(?m)^- \*\*最新已完成章节\*\*：.*$", f"- **最新已完成章节**：第 {n} 章 {title}", pbody, count=1)
        pbody = re.sub(r"(?m)^- \*\*下一章编号\*\*：.*$", f"- **下一章编号**：第 {n + 1} 章", pbody, count=1)
        excerpt = _tail_excerpt(body.replace(heading or "", ""), 140)
        anchor = f"## 上一章结尾锚点\n\n- **第 {n} 章 {title} 结尾摘录**：{excerpt}\n"
        if re.search(r"(?m)^## 上一章结尾锚点", pbody):
            pat = re.compile(r"^## 上一章结尾锚点[^\n]*\n[\s\S]*?(?=^## |\Z)", re.M)
            pbody = pat.sub(anchor + "\n", pbody, count=1)
        else:
            pbody = pbody.rstrip() + "\n\n" + anchor
        _backup_before_write(book, progress_rel, ppath)
        _atomic_write(ppath, pprefix + pbody)
    return {"chapter": read_doc(book, rel_norm), "book": get_book(book)}


def heading_lines(body, heading):
    # complete_chapter 里重新拼装章节正文（保持原来的 heading 行与正文）
    h = (heading + "\n\n") if heading else ""
    return h + body


def _tail_excerpt(text, n=140):
    t = re.sub(r"\s+", " ", text or "").strip()
    if len(t) <= n:
        return t
    return "…" + t[-n:]


def _sync_chapter_title_refs(book, num, old_title, new_title):
    """章节改名后，把《章节摘要》标题、《当前进度》里的「第 N 章 旧标题」和《卷章规划》节拍表里的标题一起改掉。"""
    if old_title == new_title:
        return []
    bdir = _book_dir(book)
    changed = []
    new_ref = f"第 {num} 章 {new_title}"
    raw = _read_book_doc(bdir, "06-章节摘要.md")
    if raw.strip():
        new_raw = re.sub(rf"^## 第 {num} 章 [^\n]*$", f"## {new_ref}", raw, flags=re.M)
        if new_raw != raw:
            write_doc(book, "06-章节摘要.md", new_raw, None)
            changed.append("06-章节摘要.md")
    raw = _read_book_doc(bdir, "03-当前进度.md")
    if raw.strip() and old_title:
        new_raw = raw.replace(f"第 {num} 章 {old_title}", new_ref)
        if new_raw != raw:
            write_doc(book, "03-当前进度.md", new_raw, None)
            changed.append("03-当前进度.md")
    raw = _read_book_doc(bdir, "07-卷章规划.md")
    if raw.strip():
        prefix, body = strip_frontmatter(raw)
        beat = next((t for t in parse_markdown_tables(body) if "节拍" in (t.get("heading") or "")), None)
        if beat and beat.get("row_lines"):
            lines = body.splitlines()
            for idx, row in enumerate(beat["rows"]):
                cells = (row + [""] * 6)[:6]
                if _first_int(cells[0], 0) == num:
                    cells[1] = new_title
                    lines[beat["row_lines"][idx]] = "| " + " | ".join(cells) + " |"
                    write_doc(book, "07-卷章规划.md", prefix + "\n".join(lines) + "\n", None)
                    changed.append("07-卷章规划.md")
                    break
    return changed


def rename_chapter(book, rel, new_title):
    bdir = _book_dir(book)
    path = _doc_path(book, rel)
    rel_norm = "/".join(_rel_parts(rel))
    if not rel_norm.startswith(CHAPTER_DIR + "/") or not path.is_file():
        raise UserError("只能给正文章节改名")
    title = _clean_chapter_title(new_title)
    if not title:
        raise UserError("章节标题不能为空")
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    fm, _ = parse_frontmatter(raw)
    meta = _chapter_meta(path)
    num = _int(fm.get("chapter"), 0) or meta["num"] or 1
    old_title = meta["title"]
    new_name = f"第{num:02d}章-{title}.md"
    new_path = path.with_name(new_name)
    if new_path != path and new_path.exists():
        raise UserError("这个名字的章节已经存在了")
    prefix, heading, body = _split_chapter_raw(raw)
    new_heading = f"# 第 {num} 章 {title}"
    new_raw = prefix + new_heading + "\n\n" + body
    _backup_before_write(book, rel_norm, path)
    _atomic_write(new_path, new_raw)
    if new_path != path:
        try:
            path.unlink()
        except OSError:
            pass
    synced = _sync_chapter_title_refs(book, num, old_title, title)
    payload = read_doc(book, f"{CHAPTER_DIR}/{new_name}")
    payload["synced"] = synced
    return payload


# --------------------------------------------------------------------------
# 写作包（按 Loki 写作包协议装配）
# --------------------------------------------------------------------------

def _extract_section(raw, heading_text):
    """取 '## heading_text' 这一节的内容（到下一个二级标题为止）。"""
    lines = raw.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip().startswith("## ") and heading_text in line:
            start = i
            break
    if start is None:
        return ""
    out = []
    for line in lines[start + 1:]:
        if line.strip().startswith("## "):
            break
        out.append(line)
    return "\n".join(out).strip()


def _tail_chars(text, n=1000):
    t = (text or "").strip()
    if len(t) <= n:
        return t
    return "……（前文略）\n" + t[-n:]


def _read_book_doc(bdir, fname):
    p = bdir / fname
    if p.is_file():
        return p.read_text(encoding="utf-8-sig", errors="replace")
    return ""


def _split_pack_sections(pack):
    preamble = []
    sections = []
    cur = None
    for line in (pack or "").split("\n"):
        if line.startswith("===== "):
            if cur is not None:
                sections.append(cur)
            cur = {"title": line.strip("= ").strip(), "lines": [line]}
        elif cur is None:
            preamble.append(line)
        else:
            cur["lines"].append(line)
    if cur is not None:
        sections.append(cur)
    return preamble, sections


def _apply_pack_budget(pack, budget=PACK_BUDGET_CHARS):
    """超过字数预算时，按优先级压缩档案部分；返回 (新写作包, 已精简项列表)。"""
    trimmed = []
    if not budget or len(pack) <= budget:
        return pack, trimmed
    preamble, sections = _split_pack_sections(pack)

    def rebuild():
        lines = list(preamble)
        for sec in sections:
            lines.extend(sec["lines"])
        return "\n".join(lines).strip() + "\n"

    # 1) 近期章节摘要只留最近一章
    for sec in sections:
        if sec["title"].startswith("近期章节摘要"):
            text = "\n".join(sec["lines"][1:]).strip()
            blocks = [b.strip() for b in re.split(r"(?=^## 第 \d+ 章)", text, flags=re.M) if b.strip()]
            if len(blocks) > 1:
                sec["lines"] = [sec["lines"][0], "", blocks[-1], ""]
                trimmed.append("章节摘要仅保留最近一章")
            break

    # 2) 总纲只保留文风与避雷
    if len(rebuild()) > budget:
        for sec in sections:
            if sec["title"].startswith("00 总纲与世界观"):
                text = "\n".join(sec["lines"][1:])
                style = _extract_section(text, "文风与避雷")
                body = ["（总纲正文较长，本次只保留文风与避雷；完整设定见书稿档案。）", "", style] if style else ["（总纲正文较长，本次已省略；完整设定见书稿档案。）"]
                sec["lines"] = [sec["lines"][0], ""] + body + [""]
                trimmed.append("总纲与世界观（仅保留文风）")
                break

    # 3) 依次省略当前进度、人物状态卡
    for prefix_, label in (("03 当前进度", "当前进度"), ("01 人物状态卡", "人物状态卡")):
        if len(rebuild()) <= budget:
            break
        before = len(sections)
        sections = [sec for sec in sections if not sec["title"].startswith(prefix_)]
        if len(sections) < before:
            trimmed.append(label)

    return rebuild(), trimmed


def build_writing_pack(book, kind, path=None, extra="", selection="", action="", volume=0, draft_tail=""):
    if kind not in KINDS:
        raise UserError("不认识的写作任务")
    bdir = _book_dir(book)
    chapters = _list_chapters(bdir)
    meta = _book_summary(bdir)
    target_words = meta.get("target_words") or 3000
    guide = writing_control.build_control_guidance(kind)

    bible_raw = _read_book_doc(bdir, "00-总纲与世界观.md")
    chars_raw = _read_book_doc(bdir, "01-人物状态卡.md")
    ledger_raw = _read_book_doc(bdir, "02-伏笔与时间线.md")
    progress_raw = _read_book_doc(bdir, "03-当前进度.md")
    rules_raw = _read_book_doc(bdir, "05-写作规则.md")
    summary_raw = _read_book_doc(bdir, "06-章节摘要.md")
    plan_raw = _read_book_doc(bdir, "07-卷章规划.md")
    _, bible_body = parse_frontmatter(bible_raw)
    _, chars_body = parse_frontmatter(chars_raw)
    _, ledger_body = parse_frontmatter(ledger_raw)
    _, progress_body = parse_frontmatter(progress_raw)
    _, rules_body = parse_frontmatter(rules_raw)
    _, summary_body = parse_frontmatter(summary_raw)
    _, plan_body = parse_frontmatter(plan_raw)

    current = None
    if path:
        rel_norm = "/".join(_rel_parts(path))
        for c in chapters:
            if c["path"] == rel_norm:
                current = c
                break

    # 局部改写（rewrite）既支持正文章节，也支持大纲 / 设定等档案文档
    rewrite_doc = None
    if kind in ("rewrite", "docedit") and current is None and path:
        try:
            rel_doc = "/".join(_rel_parts(path))
            doc_file = _doc_path(book, rel_doc)
        except UserError:
            doc_file = None
            rel_doc = ""
        if doc_file is not None and doc_file.is_file():
            label = dict(CORE_FILES).get(rel_doc, rel_doc)
            rewrite_doc = {"path": rel_doc, "label": label}

    pending = pending_foreshadows(parse_foreshadows(ledger_raw))
    pending_text = "\n".join(
        f"- {r['id']}（{r['status']}，埋设于{r['planted'] or '?'}，计划{r['window'] or '?'}召回）：{r['content']}"
        for r in pending
    ) or "（暂无待回收伏笔）"

    lines = []
    lines.append(f"你是一位资深中文小说作家兼责编，正在帮助作者创作长篇小说《{meta['title']}》。")
    lines.append("")
    if guide["global"]:
        lines.append("【创作总控 · 全局规则】")
        lines.append(guide["global"])
        lines.append("")
    lines.append(f"【本次任务：{KINDS[kind]}】")

    outline_target, outline_prev = _next_outline_target(chapters, meta)
    if kind == "outline":
        target_num = outline_target
        lines.append(f"请为《{meta['title']}》策划「第 {target_num} 章」的细纲，不要写正文。")
        lines.append("要求：")
        lines.append("- 给出 3~5 个场景节拍，每个节拍写明：时间地点、出场人物、冲突推进、情绪落点。")
        lines.append("- 明确标注本章要回收或推进的伏笔编号（例如 F01）。")
        lines.append("- 最后给出一句本章结尾钩子。")
        lines.append("- 只输出细纲本身，不要解释你的思路，不要复述档案。")
    elif kind == "continue":
        if current is None:
            raise UserError("续写只能用在正文章节上，请先在左侧选中一个章节")
        cur_raw = _read_book_doc(bdir, current["path"])
        _, cur_heading, cur_body = _split_chapter_raw(cur_raw)
        cur_words = count_words(cur_body)
        remaining = target_words - cur_words
        suggest = max(800, min(3000, remaining if remaining >= 500 else 1200))
        lines.append("请接着下面的「当前章节已写内容」继续写下去，不要重复已写过的内容，不要总结，不要输出任何解释。")
        lines.append("要求：")
        lines.append("- 只输出可以直接放进小说正文的纯小说文字；不要加小标题、不要加「续写：」之类的字样、不要写作者的话。")
        lines.append(f"- 严格遵守人物 OOC 红线与文风避雷项；单章目标约 {target_words} 字，本次续写约 {suggest} 字即可。")
        lines.append("- 结尾留下让人想翻下一章的钩子。")
    elif kind == "review":
        if current is None:
            raise UserError("审稿只能用在正文章节上，请先在左侧选中一个章节")
        lines.append("请审阅下面的「当前章节正文」，按审稿模块给出问题清单，不要改写正文。")
        lines.append("要求：")
        lines.append("- 先给 2~3 句整体评价，再列出最值得保留的优点。")
        lines.append("- 每条问题写清等级（P0/P1/P2/P3）、检查维度、原文证据、问题原因、修改建议与建议处理方式。")
        lines.append("- 没有证据的不要列为确定问题；不要输出完整修订稿。")
    elif kind == "rewrite":
        if current is None and rewrite_doc is None:
            raise UserError("改写要先选中一段文字，请在正文或档案里选中要改的片段")
        sel = (selection or "").strip()
        if not sel:
            raise UserError("请先选中要改写的一段")
        if action == "row":
            lines.append("请根据上面的书稿档案上下文和作者要求，重写下面「选中的表格行」。")
            lines.append("要求：")
            lines.append("- 只输出一行 Markdown 表格行，格式与选中的行一致：`| 单元格1 | 单元格2 | ... |`，列数与表头一致。")
            lines.append("- 不要输出表头、分隔线、代码块围栏、标题或任何解释；单元格内不要出现 `|` 或换行。")
            lines.append("- 只改作者要求涉及的内容；事实、人物关系和未要求改动的字段保持原样，不编造没有依据的信息。")
        elif action == "custom":
            lines.append("请按下面「作者本次的补充要求」对「选中的片段」做修改，只输出修改后的片段，不要解释、不要加引号或小标题。")
            lines.append("程序只会把你要的这段写回原文，其它内容不会动：只改给出的「选中的片段」，不要输出小节标题（## …），不要输出其它小节或其它段落。")
        else:
            act_label = REWRITE_ACTIONS.get(action, "改写")
            lines.append(f"请对下面的「选中的片段」做一次{act_label}，只输出改写后的片段，不要解释、不要加引号或小标题。")
        if action != "row":
            lines.append("要求：")
            lines.append("- 保持原片段的人称、时态、事实、人物语气与上下文衔接，不改变剧情走向。")
            lines.append("- 不要重复上下文里已经出现的内容，改写稿要能直接替换原片段。")
    elif kind == "summary":
        if current is None:
            raise UserError("章节摘要只能用在正文章节上，请先在左侧选中一个章节")
        lines.append("请为下面的「当前章节正文」生成一张章节摘要卡，用于长篇续写时回忆前情。")
        lines.append("要求：")
        lines.append("- 依次写清：核心事件、主要人物行动、新增信息、人物/关系/能力/物品变化、时间与地点变化、伏笔变化、章节结尾状态、下一章承接点。")
        lines.append("- 只写已在本章正文中发生的内容，不要推测或补造；信息缺失就写「未提及」。")
        lines.append("- 控制在 300 字以内，条目式，不要解释。")
    elif kind == "archive":
        if current is None:
            raise UserError("档案变更候选只能用在正文章节上，请先在左侧选中一个章节")
        lines.append("请根据下面的「当前章节正文」，提取需要更新到书稿档案里的变更候选。")
        lines.append("要求：")
        lines.append("- 只输出一个精简的 Markdown 列表，最多 12 条，只列本章确实发生变化或有新证据的项；每条一行：`- [类别] 对象·字段：原值 → 建议值（证据：原文一句；状态：待确认）`。")
        lines.append("- 类别限人物状态 / 人物关系 / 地点 / 物品能力 / 时间线 / 伏笔；没有变化的类别不写，不写大段解释，不要输出一级标题或分节大标题。")
        lines.append("- 不要直接改写档案；没有证据的内容标为「假设」。")
    elif kind == "resume":
        lines.append("请根据上面的书稿档案生成一份「续写恢复包」，让新的对话可以直接接着写。")
        lines.append("要求：")
        lines.append("- 依次包含：小说名称与一句话梗概；当前卷、章节与剧情阶段；全书主线和当前主要冲突；已完成剧情摘要；当前人物状态与关系；时间线、地点、关键物品和能力；未解决伏笔；近期与中期计划；文风与禁止项；下一章详细创作指令。")
        lines.append("- 只使用档案与已确认内容，缺失处明确标注，不补造；精简到可以直接放进新对话。")
    elif kind == "inspiration":
        lines.append("请根据上面的作品档案和作者补充的灵感，给出一个最值得展开的故事方向，不要写正文，也不要急着展开完整世界观和分卷大纲。")
        lines.append("要求：")
        lines.append("- 依次写清：一句话梗概；主角身份、核心欲望与当前困境；核心冲突与主要对手；3~5 个最值得读者期待的卖点；与常见套路的区别、最有辨识度的设定；长篇连载的扩展空间与创作风险。")
        lines.append("- 如果这个创意有明显问题，直接指出并给优化方案；不得虚构市场数据或读者反馈。")
        lines.append("- 只输出方向本身，不要解释你的思路，不要复述档案。")
    elif kind == "planning":
        lines.append("请根据上面的作品档案和作者确认的创意方向，写一份可以直接落进新书档案的策划案，不要写正文。")
        lines.append("要求：")
        lines.append("- 依次写清：世界背景与社会规则、势力结构、力量体系 / 金手指（来源、功能、使用条件、代价、成长路径与边界）、主角与重要角色的身份 / 欲望 / 目标 / 性格 / 行为底线 / 语言特点 / 弱点 / 成长方向、核心主线与阶段性矛盾、题材需要重点检查的规则。")
        lines.append("- 设定必须能影响剧情和人物选择；未确认的内容标成「建议/待确认」，不要写成既定事实。")
        lines.append("- 只输出策划案本身，不要解释你的思路。")
        lines.extend(PLAN_TABLE_GUIDE)
    elif kind == "volume":
        vol_num = _int(volume, 0) or _next_volume_num(bdir)
        lines.append(f"请为《{meta['title']}》策划「第 {vol_num} 卷」的卷纲，不要写正文。")
        lines.append("要求：")
        lines.append("- 写清：本卷阶段目标、核心冲突、关键事件、中段转折、卷高潮、阶段结局、人物成长、伏笔埋设与回收、下一卷引子。")
        lines.append("- 只输出卷纲本身，不要解释思路，不要复述档案；未确认的内容标成「建议/待确认」。")
    elif kind == "docedit":
        if current is None and rewrite_doc is None:
            raise UserError("要先打开一份书稿档案（总纲 / 人物 / 伏笔…）再让 AI 改")
        lines.append("请按下面「作者本次的补充要求」，修改《" + meta["title"] + "》的这份书稿档案。")
        lines.append("要求：")
        lines.append("- 只改作者明确要求涉及的那部分；没有被要求改的段落、表格、条目原样保留，不润色、不扩写、不改写措辞、不调整顺序。")
        lines.append("- 输出修改后的完整文档（Markdown），保留原有标题层级（# / ## / ###）与表格结构；不要解释、不要加代码块围栏、不要省略任何部分。")
    else:  # polish
        if current is None:
            raise UserError("润色只能用在正文章节上，请先在左侧选中一个章节")
        lines.append("请润色下面的「当前章节正文」。")
        lines.append("要求：")
        lines.append("- 只改表达、节奏与画面感，不擅自改变剧情走向、事实细节与人物关系。")
        lines.append("- 去掉下面「文风与避雷」里明确禁止的 AI 腔。")
        lines.append("- 输出完整修订稿（可以直接替换原文），不要输出解释、对比或点评。")

    if guide["mode"] or guide["modules"]:
        lines.append("")
        lines.append("【创作总控 · 当前任务模式】")
        if guide["mode"]:
            lines.append(guide["mode"])
        if guide["modules"]:
            lines.append("")
            lines.append(guide["modules"])
    lines.append("")
    lines.append("【作者本次的补充要求】")
    lines.append((extra or "").strip() or "（无）")
    lines.append("")

    # 按需装配档案
    lines.append("以下是作品档案，请把它们当作不可违背的设定：")
    lines.append("")
    lines.append("===== 00 总纲与世界观 =====")
    lines.append(bible_body.strip() or "（暂无）")
    lines.append("")
    if kind in ("polish", "rewrite"):
        style = _extract_section(bible_body, "文风与避雷")
        if style:
            lines.append("===== 文风与避雷（重点） =====")
            lines.append(style)
            lines.append("")
    else:
        lines.append("===== 01 人物状态卡 =====")
        lines.append(chars_body.strip() or "（暂无）")
        lines.append("")
        lines.append("===== 02 待回收伏笔（程序提取） =====")
        lines.append(pending_text)
        lines.append("")
        lines.append("===== 03 当前进度 =====")
        lines.append(progress_body.strip() or "（暂无）")
        lines.append("")
        if summary_body.strip():
            recent_limit = 10 if kind == "resume" else 3
            recent = _recent_summaries(summary_body, recent_limit)
            if recent:
                lines.append("===== 近期章节摘要 =====")
                lines.append(recent)
                lines.append("")
        if plan_body.strip():
            lines.append("===== 07 卷章规划 =====")
            lines.append(plan_body.strip())
            lines.append("")

    if rules_body.strip():
        lines.append("===== 05 作者写作规则 =====")
        lines.append(rules_body.strip())
        lines.append("")

    if kind == "outline":
        if outline_prev:
            p = outline_prev
            praw = _read_book_doc(bdir, p["path"])
            _, _, pbody = _split_chapter_raw(praw)
            lines.append(f"===== 上一章（第 {p['num']} 章 {p['title']}）结尾约 1000 字 =====")
            lines.append(_tail_chars(pbody, 1000) or "（上一章还没有正文）")
            lines.append("")
    elif kind == "continue":
        cur_raw = _read_book_doc(bdir, current["path"])
        _, _, cur_body = _split_chapter_raw(cur_raw)
        if cur_body.strip():
            lines.append(f"===== 当前章节已写内容（第 {current['num']} 章 {current['title']}） =====")
            body_for_pack = cur_body.strip()
            if (draft_tail or "").strip():
                body_for_pack += "\n\n" + draft_tail.strip()
            lines.append(body_for_pack)
            lines.append("")
        elif (draft_tail or "").strip():
            lines.append(f"===== 当前章节已写内容（第 {current['num']} 章 {current['title']}） =====")
            lines.append(draft_tail.strip())
            lines.append("")
        else:
            prev = [c for c in chapters if c["num"] and c["num"] < current["num"]]
            if prev:
                p = prev[-1]
                praw = _read_book_doc(bdir, p["path"])
                _, _, pbody = _split_chapter_raw(praw)
                lines.append(f"===== 上一章（第 {p['num']} 章 {p['title']}）结尾约 1000 字 =====")
                lines.append(_tail_chars(pbody, 1000))
                lines.append("")
                lines.append("（当前章节还没有正文，请从上一章结尾自然接续，写出本章开头。）")
                lines.append("")
            else:
                lines.append(f"===== 当前章节（第 {current['num']} 章 {current['title']}） =====")
                lines.append("（这一章还没有正文，是故事的开篇。请根据上面的总纲、人物、伏笔，以及《当前进度》里的细纲/写作备忘，直接写出本章正文的开头，不要解释。）")
                lines.append("")
    elif kind == "polish":
        cur_raw = _read_book_doc(bdir, current["path"])
        _, _, cur_body = _split_chapter_raw(cur_raw)
        lines.append(f"===== 当前章节正文（第 {current['num']} 章 {current['title']}） =====")
        lines.append(cur_body.strip() or "（这一章还没有正文）")
        lines.append("")
    elif kind == "review":
        cur_raw = _read_book_doc(bdir, current["path"])
        _, _, cur_body = _split_chapter_raw(cur_raw)
        lines.append(f"===== 当前章节正文（第 {current['num']} 章 {current['title']}） =====")
        lines.append(cur_body.strip() or "（这一章还没有正文）")
        lines.append("")
    elif kind == "rewrite":
        if current is not None:
            cur_raw = _read_book_doc(bdir, current["path"])
            _, _, cur_body = _split_chapter_raw(cur_raw)
            lines.append(f"===== 当前章节正文（第 {current['num']} 章 {current['title']}） =====")
        else:
            cur_raw = _read_book_doc(bdir, rewrite_doc["path"])
            _, cur_body = strip_frontmatter(cur_raw)
            lines.append(f"===== 当前文档（{rewrite_doc['label']}） =====")
        lines.append(cur_body.strip() or "（这里还没有正文）")
        lines.append("")
        lines.append("===== 选中的片段（只改写这一段） =====")
        lines.append(selection.strip())
        lines.append("")
    elif kind in ("summary", "archive"):
        cur_raw = _read_book_doc(bdir, current["path"])
        _, _, cur_body = _split_chapter_raw(cur_raw)
        lines.append(f"===== 当前章节正文（第 {current['num']} 章 {current['title']}） =====")
        lines.append(cur_body.strip() or "（这一章还没有正文）")
        lines.append("")
    elif kind == "docedit":
        if rewrite_doc is not None:
            cur_raw = _read_book_doc(bdir, rewrite_doc["path"])
            _, cur_body = strip_frontmatter(cur_raw)
            lines.append(f"===== 要修改的完整档案（{rewrite_doc['label']}） =====")
            lines.append(cur_body.strip() or "（这里还没有正文）")
            lines.append("")
            lines.append("（请按作者的要求做最小修改，然后输出修改后的完整文档。）")
            lines.append("")
    elif kind in ("resume", "volume", "inspiration", "planning"):
        pass

    pack, trimmed = _apply_pack_budget("\n".join(lines).strip() + "\n")
    sources = []
    for fname, label, raw in (
        ("00-总纲与世界观.md", "总纲与世界观", bible_raw),
        ("01-人物状态卡.md", "人物状态卡", chars_raw),
        ("02-伏笔与时间线.md", "伏笔与时间线", ledger_raw),
        ("03-当前进度.md", "当前进度", progress_raw),
        ("05-写作规则.md", "写作规则", rules_raw),
        ("06-章节摘要.md", "章节摘要", summary_raw),
        ("07-卷章规划.md", "卷章规划", plan_raw),
    ):
        if raw.strip():
            sources.append({"path": fname, "label": label, "chars": len(raw)})
    sources.extend(guide["sources"])
    return {
        "kind": kind,
        "kind_label": KINDS[kind],
        "pack": pack,
        "chars": len(pack),
        "sources": sources,
        "current_chapter": current["path"] if current else None,
        "budget": {"limit": PACK_BUDGET_CHARS, "used": len(pack), "trimmed": trimmed},
    }


# --------------------------------------------------------------------------
# 把 AI 回复应用到作品里
# --------------------------------------------------------------------------

def _strip_leading_heading(text):
    t = clean_ai_text(text)
    lines = t.splitlines()
    if lines and lines[0].startswith("# "):
        t = "\n".join(lines[1:]).lstrip("\n")
    return t.strip()


def _replace_anchor(body, needle, replacement, anchor):
    """按前端传来的字符偏移精确替换；偏移失效或对不上原文时返回 None，交给调用方兜底。"""
    if not isinstance(anchor, dict):
        return None
    try:
        start = int(anchor.get("start"))
        end = int(anchor.get("end"))
    except (TypeError, ValueError):
        return None
    if start < 0 or end <= start or end > len(body):
        return None
    seg = body[start:end]
    if seg.strip() != needle:
        return None
    lead = len(seg) - len(seg.lstrip())
    trail = len(seg) - len(seg.rstrip())
    return body[:start + lead] + replacement + body[end - trail:]


def _apply_doc_edit(book, rel_norm, text):
    """按作者的话改整份档案文档（out 完整文档）。"""
    if rel_norm.startswith(CHAPTER_DIR + "/"):
        raise UserError("这个任务只用于书稿档案文档")
    doc_path = _doc_path(book, rel_norm)
    if not doc_path.is_file():
        raise NotFound("找不到这个文档")
    raw = doc_path.read_text(encoding="utf-8-sig", errors="replace")
    prefix, old_body = strip_frontmatter(raw)
    old_body = (old_body or "").strip()
    new_body = (text or "").strip()
    if not new_body:
        raise UserError("AI 没有返回可用内容")
    # 模型偶尔会漏掉文档的一级标题：补回原标题，免得标题层级乱掉
    if old_body.startswith("# "):
        first_h1 = old_body.splitlines()[0].strip()
        if not new_body.startswith("# "):
            new_body = first_h1 + "\n\n" + new_body
    new_raw = prefix + new_body + "\n"
    if new_raw.strip() == raw.strip():
        raise UserError("这一版和原文没有变化，不用保存")
    payload = write_doc(book, rel_norm, new_raw, None)
    payload["prev_text"] = raw
    payload["applied"] = "docedit"
    return payload


def _normalize_table_row_output(text, target):
    """把 AI 返回的表格行内容规整成一行合法 Markdown 表格；列数必须和原行一致。"""
    target_cells = _table_cells(target)
    if target_cells is None:
        return text
    width = len(target_cells)
    candidates = []
    for line in str(text or "").splitlines():
        cells = _table_cells(line)
        if cells is None or _is_table_sep(cells) or len(cells) != width:
            continue
        candidates.append(cells)
    if not candidates:
        raise UserError("AI 返回的内容不是一行表格（列数要和原表一致），请重试。")
    clean = [str(c).replace("|", "／").replace("\n", " ").strip() for c in candidates[-1]]
    return "| " + " | ".join(clean) + " |"


def _apply_doc_rewrite(book, rel_norm, text, target, anchor):
    """改写档案文档（总纲 / 人物卡 / 伏笔…）里的一段：按 anchor 精确替换，只改这一段。"""
    doc_path = _doc_path(book, rel_norm)
    if not doc_path.is_file():
        raise NotFound("找不到这个文档")
    raw = doc_path.read_text(encoding="utf-8-sig", errors="replace")
    prefix, body = strip_frontmatter(raw)
    needle = (target or "").strip()
    if not needle:
        raise UserError("找不到要替换的原文片段，请重新选中后再试")
    if _table_cells(needle) is not None:
        text = _normalize_table_row_output(text, needle)
    new_body = _replace_anchor(body, needle, text.strip(), anchor)
    if new_body is None:
        if needle not in body:
            raise UserError("文档里找不到刚才选中的那段了，可能已经改动过，请重新选中后再试")
        if body.count(needle) > 1:
            raise UserError("这段文字在文档里出现了多次，无法确定要改哪一处，请多选几句再试")
        new_body = body.replace(needle, text.strip(), 1)
    new_raw = prefix + new_body.rstrip() + "\n"
    payload = write_doc(book, rel_norm, new_raw, None)
    payload["prev_text"] = raw
    payload["applied"] = "rewrite"
    return payload


def apply_generation(book, kind, path, text, target=None, anchor=None):
    if kind not in KINDS:
        raise UserError("不认识的写作任务")
    text = clean_ai_text(text)
    if not text.strip():
        raise UserError("还没有粘贴 AI 的回复")
    if kind != "docedit":
        text = _strip_leading_heading(text)   # 模型常自带「# 第 1 章细纲 / 摘要卡」这类一级标题，去掉避免层级乱
    bdir = _book_dir(book)

    if kind == "planning":
        target_title = (target or "").strip()
        if target_title:
            created = create_book_from_plan(target_title, text)
            return {"applied": "planning", "created": created, "prev_text": ""}
        raw = _read_book_doc(bdir, "00-总纲与世界观.md")
        if not raw.strip():
            raw = "# 总纲与世界观\n"
        body_text = _strip_plan_table_sections(text) or text
        section = f"## AI 策划案\n\n{body_text}\n"
        new_raw = _upsert_ai_section(raw, "AI 策划案", section)
        payload = write_doc(book, "00-总纲与世界观.md", new_raw, None) | {
            "prev_text": raw, "applied": "planning", "target": "00-总纲与世界观.md",
        }
        payload["filled"] = _apply_plan_tables(book, text)
        return payload

    if kind == "inspiration":
        raw = _read_book_doc(bdir, "03-当前进度.md")
        if not raw.strip():
            raw = "# 当前进度\n"
        section = f"## AI 灵感方向\n\n{text}\n"
        new_raw = _upsert_ai_section(raw, "AI 灵感方向", section)
        return write_doc(book, "03-当前进度.md", new_raw, None) | {
            "prev_text": raw, "applied": "inspiration", "target": "03-当前进度.md",
        }

    if kind == "outline":
        meta = _book_summary(bdir)
        target_num, _ = _next_outline_target(_list_chapters(bdir), meta)
        raw = _read_book_doc(bdir, "03-当前进度.md")
        if not raw.strip():
            raw = "# 当前进度\n"
        section = f"## AI 细纲草稿（第 {target_num} 章）\n\n{text}\n"
        new_raw = _upsert_outline_section(raw, section)
        prev = _read_book_doc(bdir, "03-当前进度.md")
        return write_doc(book, "03-当前进度.md", new_raw, None) | {"prev_text": prev, "applied": "outline", "target_chapter": target_num}

    if kind == "volume":
        vol_num = _int(target, 0) or _next_volume_num(bdir)
        raw = _read_book_doc(bdir, "07-卷章规划.md")
        if not raw.strip():
            tpl = TEMPLATE_DIR / "07-卷章规划.md"
            raw = _render_template("07-卷章规划.md", {"BOOK_TITLE": book}) if tpl.is_file() else "# 卷章规划\n"
        section = f"## 第 {vol_num} 卷 卷纲\n\n{text}\n"
        new_raw = _upsert_volume_outline(raw, vol_num, section)
        return write_doc(book, "07-卷章规划.md", new_raw, None) | {
            "prev_text": raw, "applied": "volume", "target_volume": vol_num,
        }

    if kind == "resume":
        raw = _read_book_doc(bdir, "03-当前进度.md")
        if not raw.strip():
            raw = "# 当前进度\n"
        section = f"## AI 续写恢复包\n\n{text}\n"
        new_raw = _upsert_ai_section(raw, "AI 续写恢复包", section)
        return write_doc(book, "03-当前进度.md", new_raw, None) | {"prev_text": raw, "applied": "resume"}

    rel_norm = "/".join(_rel_parts(path or ""))
    if kind == "docedit":
        return _apply_doc_edit(book, rel_norm, text)
    if kind == "rewrite" and not rel_norm.startswith(CHAPTER_DIR + "/"):
        # 档案 / 大纲里的小节改写：只换 anchor 指到的那一段，其余内容由程序保证原样不动
        return _apply_doc_rewrite(book, rel_norm, text, target, anchor)
    if not rel_norm.startswith(CHAPTER_DIR + "/"):
        raise UserError("这个动作只能用在正文章节上，请先在左侧选中一个章节")
    chapters = _list_chapters(bdir)
    chapter = next((c for c in chapters if c["path"] == rel_norm), None)
    if chapter is None:
        raise NotFound("找不到这个章节")

    if kind == "review":
        raw = _read_book_doc(bdir, "03-当前进度.md")
        if not raw.strip():
            raw = "# 当前进度\n"
        section = f"## AI 审稿意见（第 {chapter['num']} 章）\n\n{text}\n"
        new_raw = _upsert_ai_section(raw, "AI 审稿意见", section)
        return write_doc(book, "03-当前进度.md", new_raw, None) | {
            "prev_text": raw, "applied": "review", "target_chapter": chapter["num"],
        }

    if kind == "archive":
        raw = _read_book_doc(bdir, "03-当前进度.md")
        if not raw.strip():
            raw = "# 当前进度\n"
        section = f"## AI 档案变更候选（第 {chapter['num']} 章）\n\n{text}\n"
        new_raw = _upsert_ai_section(raw, "AI 档案变更候选", section)
        return write_doc(book, "03-当前进度.md", new_raw, None) | {
            "prev_text": raw, "applied": "archive", "target_chapter": chapter["num"],
        }

    if kind == "summary":
        raw = _read_book_doc(bdir, "06-章节摘要.md")
        if not raw.strip():
            tpl = TEMPLATE_DIR / "06-章节摘要.md"
            raw = _render_template("06-章节摘要.md", {"BOOK_TITLE": book}) if tpl.is_file() else "# 章节摘要\n"
        section = f"## 第 {chapter['num']} 章 {chapter['title']}\n\n{text}\n"
        new_raw = _upsert_chapter_summary(raw, chapter["num"], section)
        return write_doc(book, "06-章节摘要.md", new_raw, None) | {
            "prev_text": raw, "applied": "summary", "target_chapter": chapter["num"],
        }

    doc_path = _doc_path(book, rel_norm)
    if not doc_path.is_file():
        raise NotFound("找不到这个章节")
    raw = doc_path.read_text(encoding="utf-8-sig", errors="replace")
    prefix, heading, body = _split_chapter_raw(raw)
    prev = raw

    if kind == "continue":
        new_body = body.rstrip() + "\n\n" + text.strip() + "\n"
        new_raw = prefix + ((heading + "\n\n") if heading else "") + new_body
    elif kind == "rewrite":
        needle = (target or "").strip()
        if not needle:
            raise UserError("找不到要替换的原文片段，请重新选中后再试")
        new_body = _replace_anchor(body, needle, text.strip(), anchor)
        if new_body is None:
            if needle not in body:
                raise UserError("正文里找不到刚才选中的那段了，可能已经改动过，请重新选中后再试")
            if body.count(needle) > 1:
                raise UserError("这段文字在正文里出现了多次，无法确定要改哪一处，请多选几句再试")
            new_body = body.replace(needle, text.strip(), 1)
        new_raw = prefix + ((heading + "\n\n") if heading else "") + new_body.rstrip() + "\n"
    else:  # polish
        t = text.strip()
        lines = t.splitlines()
        if lines and lines[0].startswith("# "):
            t = "\n".join(lines[1:]).lstrip("\n")
        new_raw = prefix + ((heading + "\n\n") if heading else "") + t.strip() + "\n"

    payload = write_doc(book, rel_norm, new_raw, None)
    payload["prev_text"] = prev
    payload["applied"] = kind
    return payload


# --------------------------------------------------------------------------
# 对比预览：按空行分段，供前端逐段采纳
# --------------------------------------------------------------------------

def _paragraphs(text):
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not t:
        return []
    return [p.strip() for p in re.split(r"\n\s*\n+", t) if p.strip()]


def paragraph_diff(old_text, new_text):
    """把新旧正文按空行分段做对比，返回 equal / change 块列表。"""
    old_paras = _paragraphs(old_text)
    new_paras = _paragraphs(new_text)
    sm = difflib.SequenceMatcher(None, old_paras, new_paras, autojunk=False)
    blocks = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            blocks.append({"op": "equal", "text": "\n\n".join(old_paras[i1:i2])})
        else:
            blocks.append({"op": "change", "old": old_paras[i1:i2], "new": new_paras[j1:j2]})
    return blocks


def build_change_preview(book, kind, path, text):
    """生成「对比并采纳」所需的数据：续写逐段 insert，润色 / 档案整篇改逐段 change。"""
    if kind not in ("continue", "polish", "docedit"):
        raise UserError("只有续写、润色和改档案支持对比预览")
    clean = clean_ai_text(text).strip() if kind == "docedit" else _strip_leading_heading(text)
    if not clean:
        raise UserError("还没有可用的 AI 回复")
    rel_norm = "/".join(_rel_parts(path or ""))
    bdir = _book_dir(book)

    if kind == "docedit":
        if rel_norm.startswith(CHAPTER_DIR + "/"):
            raise UserError("这个任务只用于书稿档案文档")
        doc_path = _doc_path(book, rel_norm)
        if not doc_path.is_file():
            raise NotFound("找不到这个文档")
        raw = _read_book_doc(bdir, rel_norm)
        _, body = strip_frontmatter(raw)
        body = (body or "").strip()
        # 模型漏了一级标题时补回（与真正写回时同一规则），免得对比里把标题算成删除
        if body.startswith("# "):
            first_h1 = body.splitlines()[0].strip()
            if not clean.startswith("# "):
                clean = first_h1 + "\n\n" + clean
        blocks = paragraph_diff(body, clean)
        new_body = clean
        changes = [b for b in blocks if b["op"] == "change"]
        replaced = [b for b in changes if b["old"] and b["new"]]
        removed = [b for b in changes if b["old"] and not b["new"]]
        added = [b for b in changes if not b["old"] and b["new"]]
        return {
            "kind": kind,
            "path": rel_norm,
            "old_body": body,
            "new_body": new_body,
            "blocks": blocks,
            "stats": {
                "changed": len(replaced),
                "inserted": sum(len(b["new"]) for b in added),
                "removed": sum(len(b["old"]) for b in removed),
                "identical": not changes,
            },
        }

    if not rel_norm.startswith(CHAPTER_DIR + "/"):
        raise UserError("只能在正文章节上使用")
    chapter = next((c for c in _list_chapters(bdir) if c["path"] == rel_norm), None)
    if chapter is None:
        raise NotFound("找不到这个章节")
    raw = _read_book_doc(bdir, rel_norm)
    _, _, body = _split_chapter_raw(raw)
    body = (body or "").strip()

    if kind == "polish":
        blocks = paragraph_diff(body, clean)
        new_body = clean
    else:
        paras = _paragraphs(clean)
        blocks = []
        if body:
            blocks.append({"op": "equal", "text": body})
        for para in paras:
            blocks.append({"op": "insert", "text": para})
        new_body = (body + "\n\n" + clean).strip() if body else clean

    changes = [b for b in blocks if b["op"] == "change"]
    inserts = [b for b in blocks if b["op"] == "insert"]
    replaced = [b for b in changes if b["old"] and b["new"]]
    added = [b for b in changes if not b["old"] and b["new"]]
    removed = [b for b in changes if b["old"] and not b["new"]]
    return {
        "kind": kind,
        "path": rel_norm,
        "old_body": body,
        "new_body": new_body,
        "blocks": blocks,
        "stats": {
            "changed": len(replaced),
            "inserted": sum(len(b["new"]) for b in added) + len(inserts),
            "removed": sum(len(b["old"]) for b in removed),
            "identical": not changes and not inserts,
        },
    }


# --------------------------------------------------------------------------
# 版本历史（.历史备份 的浏览与恢复）
# --------------------------------------------------------------------------

def _snapshot_time(name):
    m = re.match(r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})", name or "")
    if not m:
        return ""
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}:{m.group(5)}:{m.group(6)}"


def _history_dir(book, rel):
    rel_norm = "/".join(_rel_parts(rel))
    return BACKUP_DIR / book / rel_norm.replace("/", "__")


def list_history(book, rel):
    _doc_path(book, rel)
    d = _history_dir(book, rel)
    if not d.is_dir():
        return []
    items = []
    for snap in sorted(d.glob("*.md"), key=lambda x: x.name, reverse=True):
        try:
            st = snap.stat()
            raw = snap.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        items.append({
            "name": snap.name,
            "label": _human_time(st.st_mtime_ns),
            "time": _snapshot_time(snap.name),
            "size": st.st_size,
            "words": count_words(raw),
            "updated_at": int(st.st_mtime),
        })
    return items


def _history_path(book, rel, name):
    name = str(name or "").strip()
    if not re.fullmatch(r"[0-9A-Za-z\-]+\.md", name):
        raise UserError("历史版本名称不正确")
    d = _history_dir(book, rel)
    path = d / name
    if not path.is_file():
        raise NotFound("找不到这个历史版本")
    return path


def read_history(book, rel, name):
    path = _history_path(book, rel, name)
    st = path.stat()
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return {
        "name": path.name,
        "label": _human_time(st.st_mtime_ns),
        "time": _snapshot_time(path.name),
        "size": st.st_size,
        "words": count_words(text),
        "updated_at": int(st.st_mtime),
        "text": text,
    }


def restore_history(book, rel, name):
    snap = read_history(book, rel, name)
    rel_norm = "/".join(_rel_parts(rel))
    doc_path = _doc_path(book, rel_norm)
    prev = doc_path.read_text(encoding="utf-8-sig", errors="replace") if doc_path.is_file() else ""
    payload = write_doc(book, rel_norm, snap["text"], None)
    payload["prev_text"] = prev
    payload["restored"] = snap["name"]
    return payload


# --------------------------------------------------------------------------
# 结构化档案：解析/写回 Markdown 表格
# --------------------------------------------------------------------------

def _table_cells(line):
    s = (line or "").strip()
    if not (s.startswith("|") and s.endswith("|")):
        return None
    return [c.strip() for c in s.strip("|").split("|")]


def _is_table_sep(cells):
    if not cells:
        return False
    return all(c and set(c) <= set("-: ") for c in cells)


def _heading_text(line):
    m = re.match(r"^\s{0,3}(#{2,4})\s+(.+?)\s*$", line or "")
    return m.group(2).strip() if m else None


def parse_markdown_tables(text):
    """解析 Markdown 的表格，带上标题与行列位置（row_lines 用于写回）。"""
    lines = (text or "").splitlines()
    tables = []
    heading = ""
    i = 0
    while i < len(lines):
        h = _heading_text(lines[i])
        if h:
            heading = h
            i += 1
            continue
        cells = _table_cells(lines[i])
        if cells is not None and i + 1 < len(lines):
            sep = _table_cells(lines[i + 1])
            if sep is not None and _is_table_sep(sep):
                rows = []
                row_lines = []
                j = i + 2
                while j < len(lines):
                    rc = _table_cells(lines[j])
                    if rc is None:
                        break
                    if not _is_table_sep(rc):
                        rows.append(rc)
                        row_lines.append(j)
                    j += 1
                tables.append({
                    "heading": heading,
                    "headers": cells,
                    "rows": rows,
                    "header_line": i,
                    "row_lines": row_lines,
                    "end_line": j,
                })
                i = j
                continue
        i += 1
    return tables


def archive_overview(book):
    bdir = _book_dir(book)
    out = []
    for fname, label in (
        ("00-总纲与世界观.md", "总纲与世界观"),
        ("01-人物状态卡.md", "人物状态卡"),
        ("02-伏笔与时间线.md", "伏笔与时间线"),
        ("07-卷章规划.md", "卷章规划"),
    ):
        raw = _read_book_doc(bdir, fname)
        _, body = parse_frontmatter(raw)
        tables = parse_markdown_tables(body)
        body_lines = body.splitlines(keepends=True)
        offsets = []
        pos = 0
        for ln in body_lines:
            offsets.append(pos)
            pos += len(ln)
        table_out = []
        for idx, t in enumerate(tables):
            row_texts = []
            row_anchors = []
            for li in t["row_lines"]:
                line = body_lines[li] if li < len(body_lines) else ""
                content = line.rstrip("\r\n")
                stripped = content.strip()
                lead = content.find(stripped) if stripped else 0
                start = offsets[li] + lead
                row_texts.append(stripped)
                row_anchors.append({"start": start, "end": start + len(stripped)})
            table_out.append({
                "index": idx, "heading": t["heading"], "headers": t["headers"], "rows": t["rows"],
                "row_texts": row_texts, "row_anchors": row_anchors,
            })
        out.append({"path": fname, "label": label, "tables": table_out})
    ledger = _read_book_doc(bdir, "02-伏笔与时间线.md")
    fores = parse_foreshadows(ledger)
    return {"sources": out, "foreshadows": fores, "pending": pending_foreshadows(fores)}


def update_table_row(book, rel, heading, row_index, cells):
    """修改某张表的一行；row_index 为 None 表示在表格末尾新增一行。"""
    rel_norm = "/".join(_rel_parts(rel))
    path = _doc_path(book, rel_norm)
    if not path.is_file():
        raise NotFound("找不到这个文档")
    if not isinstance(cells, list):
        raise UserError("表格内容格式不正确")
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    prefix, body = strip_frontmatter(raw)
    lines = body.splitlines()
    tables = [t for t in parse_markdown_tables(body) if t["heading"] == (heading or "").strip()]
    if not tables:
        raise NotFound("找不到这张表格")
    table = tables[0]
    width = len(table["headers"])
    new_cells = [str(c).replace("|", "／").replace("\n", " ").strip() for c in cells][:width]
    while len(new_cells) < width:
        new_cells.append("")
    new_line = "| " + " | ".join(new_cells) + " |"
    if row_index is None:
        insert_at = table["row_lines"][-1] + 1 if table["row_lines"] else table["header_line"] + 2
        lines.insert(insert_at, new_line)
    else:
        try:
            idx = int(row_index)
        except (TypeError, ValueError):
            raise UserError("表格行号不正确")
        if idx < 0 or idx >= len(table["row_lines"]):
            raise NotFound("找不到这一行（可能刚被别处改过）")
        lines[table["row_lines"][idx]] = new_line
    new_text = prefix + "\n".join(lines) + ("\n" if not body.endswith("\n") else "")
    return write_doc(book, rel_norm, new_text, None)


# --------------------------------------------------------------------------
# 一致性检查
# --------------------------------------------------------------------------

def _frontmatter_int(raw, key):
    m = re.search(rf"^{re.escape(key)}\s*:\s*(\d+)", raw or "", re.M)
    return int(m.group(1)) if m else 0


def _chapter_nums_in_summary(text):
    return {int(m.group(1)) for m in re.finditer(r"^## 第 (\d+) 章", text or "", re.M)}


def _first_number(text):
    m = re.search(r"(\d+)", text or "")
    return int(m.group(1)) if m else None


_CHAPTER_NUM_RE = re.compile(r"第\s*(\d+)\s*(?:[~～\-—至到]\s*\d+\s*)?章")


def _chapter_num_in(text):
    """只认「第 N 章 / 第 N~M 章」这种章号；「第 1 卷中段」这类卷号不算回收章号。"""
    m = _CHAPTER_NUM_RE.search(str(text or ""))
    return int(m.group(1)) if m else None


def consistency_report(book):
    bdir = _book_dir(book)
    meta = _book_summary(bdir)
    chapters = _list_chapters(bdir)
    next_num = int(meta.get("next_chapter") or 1)
    latest = int(meta.get("latest_chapter") or 0)
    issues = []

    ledger_raw = _read_book_doc(bdir, "02-伏笔与时间线.md")
    for r in parse_foreshadows(ledger_raw):
        status = r.get("status") or "待回收"
        if status in ("已回收", "已废弃"):
            if status == "已回收" and not (r.get("note") or "").strip():
                issues.append({
                    "level": "info", "kind": "foreshadow_note",
                    "message": f"伏笔 {r['id']} 已标记「已回收」，但没写回收说明或章节。",
                })
            continue
        due = _chapter_num_in(r.get("window"))
        if due is not None and due < next_num:
            issues.append({
                "level": "warn", "kind": "foreshadow_overdue",
                "message": f"伏笔 {r['id']} 计划第 {due} 章前后回收，现在已推进到第 {next_num} 章，状态仍是「{status}」。",
            })

    chars_raw = _read_book_doc(bdir, "01-人物状态卡.md")
    updated = _frontmatter_int(chars_raw, "updated_chapter")
    if latest and updated < latest:
        issues.append({
            "level": "info", "kind": "characters_stale",
            "message": f"人物状态卡更新至第 {updated or 0} 章，落后于最新完成章第 {latest} 章。",
        })

    summary_raw = _read_book_doc(bdir, "06-章节摘要.md")
    have_summary = _chapter_nums_in_summary(summary_raw)
    done_nums = sorted(c["num"] for c in chapters if c.get("status") == "定稿" and c.get("num"))
    missing = [n for n in done_nums if n not in have_summary]
    if missing:
        nums = "、".join(f"第 {n} 章" for n in missing)
        issues.append({
            "level": "info", "kind": "summary_missing",
            "message": f"{nums}已定稿，但还没有章节摘要卡（写后续章节前建议补一张）。",
        })

    if not issues:
        issues.append({"level": "ok", "kind": "ok", "message": "没有发现明显的一致性问题。"})
    return {"issues": issues, "count": len([i for i in issues if i["level"] != "ok"])}


# --------------------------------------------------------------------------
# M4：卷章看板 / 写作统计 / 候选稿夹
# --------------------------------------------------------------------------

def _first_int(text, default=0):
    m = re.search(r"\d+", str(text or ""))
    return int(m.group()) if m else default


def _parse_chapter_range(text):
    nums = re.findall(r"\d+", text or "")
    if len(nums) >= 2:
        a, b = int(nums[0]), int(nums[1])
        return (a, b) if a <= b else (b, a)
    if len(nums) == 1:
        n = int(nums[0])
        return (n, n)
    return None


def planning_overview(book):
    """卷章看板数据：分卷规划 + 章节节拍 + 实际章节进度。"""
    bdir = _book_dir(book)
    chapters = _list_chapters(bdir)
    raw = _read_book_doc(bdir, "07-卷章规划.md")
    _, body = parse_frontmatter(raw)
    tables = parse_markdown_tables(body)
    vol_table = next((t for t in tables if "分卷" in (t["heading"] or "")), None)
    beat_table = next((t for t in tables if "节拍" in (t["heading"] or "")), None)

    volumes = []
    for row in (vol_table["rows"] if vol_table else []):
        cells = (row + [""] * 6)[:6]
        if not any(c.strip() for c in cells):
            continue
        volumes.append({
            "label": cells[0], "title": cells[1], "goal": cells[2],
            "range": cells[3], "conflict": cells[4], "status": cells[5] or "规划中",
            "range_nums": _parse_chapter_range(cells[3]),
        })

    beats = {}
    for row in (beat_table["rows"] if beat_table else []):
        cells = (row + [""] * 6)[:6]
        num = _first_int(cells[0], 0)
        if not num:
            continue
        beats[num] = {
            "title": cells[1], "beats": cells[2],
            "target_words": _first_int(cells[3], 0), "hook": cells[4], "status": cells[5],
        }

    out_chapters = []
    for c in chapters:
        num = c.get("num") or 0
        vol_label = None
        for v in volumes:
            rng = v["range_nums"]
            if rng and rng[0] <= num <= rng[1]:
                vol_label = v["label"]
                break
        b = beats.get(num) or {}
        out_chapters.append({
            "num": num, "title": c["title"], "path": c["path"], "words": c["words"],
            "status": c["status"], "volume": vol_label, "beats": b.get("beats", ""),
            "hook": b.get("hook", ""), "target_words": b.get("target_words") or 0,
        })

    for v in volumes:
        rng = v.pop("range_nums", None)
        v["chapters"] = [c for c in out_chapters if rng and rng[0] <= c["num"] <= rng[1]]
    unassigned = [c for c in out_chapters if not c["volume"]]
    return {
        "volumes": volumes,
        "chapters": out_chapters,
        "unassigned": unassigned,
        "stats": writing_stats(book),
    }


def _stats_path():
    return BACKUP_DIR.parent / ".runtime" / "writing-stats.json"


def _load_stats():
    try:
        data = json.loads(_stats_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_stats(data):
    try:
        path = _stats_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _record_words(book, rel, before_words, after_words):
    if not rel.startswith(CHAPTER_DIR + "/"):
        return
    delta = int(after_words) - int(before_words)
    if delta <= 0:
        return
    date = datetime.date.today().isoformat()
    data = _load_stats()
    book_data = data.setdefault(book, {})
    book_data[date] = int(book_data.get(date, 0)) + delta
    cutoff = (datetime.date.today() - datetime.timedelta(days=90)).isoformat()
    for d in list(book_data):
        if d < cutoff:
            book_data.pop(d, None)
    _save_stats(data)


def writing_stats(book):
    bdir = _book_dir(book)
    chapters = _list_chapters(bdir)
    meta = _book_summary(bdir)
    total_words = sum(c.get("words", 0) for c in chapters)
    done = sum(1 for c in chapters if c.get("status") == "定稿")
    target = (meta.get("target_words") or 3000) * max(len(chapters), 1)
    data = _load_stats().get(book, {})
    today = datetime.date.today().isoformat()
    today_words = int(data.get(today, 0))
    day = datetime.date.today()
    if int(data.get(day.isoformat(), 0)) <= 0:
        day -= datetime.timedelta(days=1)
    streak = 0
    while int(data.get(day.isoformat(), 0)) > 0:
        streak += 1
        day -= datetime.timedelta(days=1)
    daily = [{"date": k, "words": int(v)} for k, v in sorted(data.items())[-14:]]
    return {
        "total_words": total_words,
        "chapter_count": len(chapters),
        "done_chapters": done,
        "target_words": target,
        "completion": min(100, round(total_words * 100 / target)) if target else 0,
        "today_words": today_words,
        "streak_days": streak,
        "daily": daily,
    }


CANDIDATE_LIMIT = 20


def _candidate_file(book, rel):
    rel_norm = "/".join(_rel_parts(rel))
    return BACKUP_DIR.parent / ".runtime" / "candidates" / book / (rel_norm.replace("/", "__") + ".json")


def _load_candidates(book, rel):
    try:
        data = json.loads(_candidate_file(book, rel).read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_candidates(book, rel, items):
    path = _candidate_file(book, rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items[-CANDIDATE_LIMIT:], ensure_ascii=False, indent=1), encoding="utf-8")


def save_candidate(book, rel, text, kind="polish", label="", selection="", action=""):
    _doc_path(book, rel)
    clean = clean_ai_text(text)
    if not clean.strip():
        raise UserError("候选稿内容为空")
    items = _load_candidates(book, rel)
    cid = "c%x" % int(datetime.datetime.now().timestamp() * 1000)
    item = {
        "id": cid, "ts": now_iso(), "kind": kind if kind in KINDS else "polish",
        "label": label or KINDS.get(kind, "候选稿"), "chars": len(clean),
        "text": clean, "selection": selection or "", "action": action or "",
    }
    items.append(item)
    _save_candidates(book, rel, items)
    return item


def list_candidates(book, rel):
    _doc_path(book, rel)
    items = _load_candidates(book, rel)
    return [{k: v for k, v in it.items() if k != "text"} for it in reversed(items)]


def read_candidate(book, rel, cid):
    for it in _load_candidates(book, rel):
        if it.get("id") == cid:
            return it
    raise NotFound("找不到这份候选稿")


def delete_candidate(book, rel, cid):
    items = _load_candidates(book, rel)
    kept = [it for it in items if it.get("id") != cid]
    if len(kept) == len(items):
        raise NotFound("找不到这份候选稿")
    _save_candidates(book, rel, kept)
    return {"ok": True}


# --------------------------------------------------------------------------
# M5：全文搜索与替换
# --------------------------------------------------------------------------

SEARCH_LIMIT = 300


def _search_targets(bdir, scope="all"):
    """返回 [(rel, title, kind, num)]，正文在前、档案在后。"""
    out = []
    for c in _list_chapters(bdir):
        out.append((c["path"], f"第 {c['num']} 章 {c['title']}".strip(), "chapter", c.get("num") or 0))
    if scope != "chapters":
        for fname, label in CORE_FILES:
            if (bdir / fname).is_file():
                out.append((fname, label, "doc", 0))
    return out


def search_book(book, query, scope="all", limit=SEARCH_LIMIT):
    """在本书正文与档案里查找文字，不区分英文大小写；按行返回匹配。"""
    q = (query or "").strip()
    if not q:
        raise UserError("请输入要搜索的内容")
    if len(q) > 100:
        raise UserError("搜索内容太长了")
    bdir = _book_dir(book)
    ql = q.lower()
    matches = []
    total = 0
    truncated = False
    for rel, title, kind, num in _search_targets(bdir, scope):
        try:
            raw = _read_book_doc(bdir, rel)
        except OSError:
            continue
        _, body = strip_frontmatter(raw)
        for idx, line in enumerate(body.splitlines(), 1):
            low = line.lower()
            if ql not in low:
                continue
            count = low.count(ql)
            total += count
            if len(matches) >= limit:
                truncated = True
                continue
            pos = low.find(ql)
            start = max(0, pos - 40)
            end = min(len(line), pos + len(q) + 70)
            snippet = line[start:end].strip()
            if start > 0:
                snippet = "…" + snippet
            if end < len(line):
                snippet = snippet + "…"
            matches.append({
                "path": rel, "title": title, "kind": kind, "num": num,
                "line": idx, "col": pos, "snippet": snippet, "count": count,
            })
    return {"query": q, "total": total, "matches": matches, "truncated": truncated, "scope": scope}


def replace_one_in_book(book, query, replacement, path, line, col=None):
    """只替换指定行、指定列的这一处命中；返回写回前的原文，前端可据此撤销。"""
    q = (query or "").strip()
    if not q:
        raise UserError("请输入要查找的内容")
    if replacement is None:
        replacement = ""
    if len(q) > 100:
        raise UserError("搜索内容太长了")
    rel_norm = "/".join(_rel_parts(path or ""))
    bdir = _book_dir(book)
    target = next((t for t in _search_targets(bdir, "all") if t[0] == rel_norm), None)
    if target is None:
        raise NotFound("找不到这个文档")
    try:
        raw = _read_book_doc(bdir, rel_norm)
    except OSError:
        raise NotFound("找不到这个文档")
    prefix, body = strip_frontmatter(raw)
    lines = body.splitlines(keepends=True)
    try:
        line_no = int(line)
    except (TypeError, ValueError):
        raise UserError("行号不正确")
    if line_no < 1 or line_no > len(lines):
        raise UserError("这一行已经变过了，请重新搜索")
    old_line = lines[line_no - 1]
    content = old_line.rstrip("\r\n")
    ending = old_line[len(content):]
    low = content.lower()
    ql = q.lower()
    try:
        col_no = int(col) if col is not None else low.find(ql)
    except (TypeError, ValueError):
        col_no = low.find(ql)
    if col_no < 0 or content[col_no:col_no + len(q)].lower() != ql:
        col_no = low.find(ql)
    if col_no < 0:
        raise UserError("这一处已经变过了，请重新搜索")
    new_content = content[:col_no] + replacement + content[col_no + len(q):]
    new_body = "".join(lines[:line_no - 1] + [new_content + ending] + lines[line_no:])
    doc = write_doc(book, rel_norm, prefix + new_body, None)
    return {
        "ok": True, "query": q, "replacement": replacement, "replaced": 1,
        "path": rel_norm, "line": line_no, "col": col_no,
        "doc": doc, "prev_text": raw, "version": doc.get("version"),
    }


def replace_in_book(book, query, replacement, scope="all", paths=None):
    """把正文/档案里的 query 全部替换为 replacement（不区分英文大小写）。

    只改 frontmatter 之后的正文，写入前会自动留历史快照。
    """
    q = (query or "").strip()
    if not q:
        raise UserError("请输入要查找的内容")
    if replacement is None:
        replacement = ""
    if len(q) > 100:
        raise UserError("搜索内容太长了")
    bdir = _book_dir(book)
    pat = re.compile(re.escape(q), re.I)
    if paths:
        targets = []
        for rel in paths:
            rel_norm = "/".join(_rel_parts(rel))
            target = next((t for t in _search_targets(bdir, "all") if t[0] == rel_norm), None)
            if target:
                targets.append(target)
    else:
        targets = _search_targets(bdir, scope)
    files = []
    total = 0
    for rel, title, kind, num in targets:
        try:
            raw = _read_book_doc(bdir, rel)
        except OSError:
            continue
        prefix, body = strip_frontmatter(raw)
        found = len(pat.findall(body))
        if not found:
            continue
        new_body = pat.sub(lambda m: replacement, body)
        write_doc(book, rel, prefix + new_body, None)
        total += found
        files.append({"path": rel, "title": title, "count": found})
    return {"ok": True, "query": q, "replacement": replacement, "replaced": total, "files": files}


# --------------------------------------------------------------------------
# M6：灵感模式 / 策划模式（无书也能从一句话灵感开始）
# --------------------------------------------------------------------------

def _idea_instruction_lines(kind, idea, title="", genre="", extra=""):
    lines = []
    if kind == "inspiration":
        lines.append("请围绕下面的一句话灵感 / 碎片想法，给出一个最值得展开的故事方向，不要写正文，也不要急着展开完整世界观和分卷大纲。")
        lines.append("要求：")
        lines.append("- 依次写清：一句话梗概；主角身份、核心欲望与当前困境；核心冲突与主要对手；3~5 个最值得读者期待的卖点；与常见套路的区别、最有辨识度的设定；长篇连载的扩展空间与创作风险。")
        lines.append("- 如果创意有明显问题，直接指出并给优化方案；不得虚构市场数据或读者反馈。")
        lines.append("- 只输出方向本身，不要解释你的思路。")
    else:
        lines.append("请根据下面已经确认的灵感方向，写一份可以直接落进新书档案的策划案，不要写正文。")
        lines.append("要求：")
        lines.append("- 依次写清：世界背景与社会规则、势力结构、力量体系 / 金手指（来源、功能、使用条件、代价、成长路径与边界）、主角与重要角色的身份 / 欲望 / 目标 / 性格 / 行为底线 / 语言特点 / 弱点 / 成长方向、核心主线与阶段性矛盾、题材需要重点检查的规则。")
        lines.append("- 设定必须能影响剧情和人物选择；未确认的内容标成「建议/待确认」，不要写成既定事实。")
        lines.append("- 只输出策划案本身，不要解释你的思路。")
        lines.extend(PLAN_TABLE_GUIDE)
    lines.append("")
    lines.append("【作者的灵感与要求】")
    if (title or "").strip():
        lines.append(f"- 暂定书名：{title.strip()}")
    if (genre or "").strip():
        lines.append(f"- 题材偏好：{genre.strip()}")
    lines.append(f"- 一句话灵感 / 方向：{idea.strip()}")
    if (extra or "").strip():
        lines.append(f"- 补充要求：{extra.strip()}")
    return lines


def build_idea_pack(kind, idea="", genre="", title="", extra=""):
    """不依赖已有作品，为「从一句话灵感开始」组装灵感 / 策划写作包。"""
    if kind not in ("inspiration", "planning"):
        raise UserError("这个任务只支持灵感模式和策划模式")
    idea = (idea or "").strip()
    if not idea:
        raise UserError("请先写下一句话灵感或故事方向")
    if len(idea) > 4000:
        raise UserError("灵感内容太长了，控制在 4000 字以内")
    guide = writing_control.build_control_guidance(kind)
    lines = ["你是一位资深中文小说策划编辑，正在帮助作者把一个灵感变成可以开写的故事。", ""]
    if guide["global"]:
        lines.append("【创作总控 · 全局规则】")
        lines.append(guide["global"])
        lines.append("")
    lines.append(f"【本次任务：{KINDS[kind]}】")
    lines.extend(_idea_instruction_lines(kind, idea, title=title, genre=genre, extra=extra))
    if guide["mode"] or guide["modules"]:
        lines.append("")
        lines.append("【创作总控 · 当前任务模式】")
        if guide["mode"]:
            lines.append(guide["mode"])
        if guide["modules"]:
            lines.append("")
            lines.append(guide["modules"])
    pack = "\n".join(lines).strip() + "\n"
    return {
        "kind": kind,
        "pack": pack,
        "sources": guide["sources"],
        "budget": {"limit": PACK_BUDGET_CHARS, "used": len(pack), "trimmed": []},
    }


_PLAN_TABLE_SECTIONS = ("人物档案", "人物关系", "伏笔账本", "故事时间线", "分卷规划")


def _strip_plan_table_sections(text):
    """去掉策划案里已经拆出去落库的表格小节，避免《总纲》里再重复一份。"""
    out, skip = [], False
    for line in (text or "").splitlines():
        st = line.strip()
        if st.startswith("## "):
            name = st[3:].strip()
            skip = any(k in name for k in _PLAN_TABLE_SECTIONS)
            if skip:
                continue
        if not skip:
            out.append(line)
    return "\n".join(out).strip()


def _fill_character_card(book, rows):
    """把策划案的《人物档案》表写进 01 人物状态卡的「主角」「重要角色」小节。"""
    bdir = _book_dir(book)
    rel = "01-人物状态卡.md"
    raw = _read_book_doc(bdir, rel)
    if not raw.strip():
        tpl = TEMPLATE_DIR / rel
        raw = _render_template(rel, {"BOOK_TITLE": book}) if tpl.is_file() else "# 人物状态卡\n"
    prefix, body = strip_frontmatter(raw)
    lines = body.splitlines()

    def find_h(name):
        for i, ln in enumerate(lines):
            if ln.strip() == f"## {name}":
                return i
        return -1

    chars = []
    for r in rows:
        cells = [(r + [""] * 7)[i].strip() for i in range(7)]
        name, role, identity, desire, personality, weakness, ooc = cells
        if not name:
            continue
        chars.append({
            "name": name, "role": role, "identity": identity, "desire": desire,
            "personality": personality, "weakness": weakness, "ooc": ooc,
        })
    if not chars:
        return None
    leads = [c for c in chars if "主角" in c["role"]]
    others = [c for c in chars if "主角" not in c["role"]]

    def lead_block(c):
        return [
            "## 主角", "",
            f"- **姓名与身份**：{c['name']}，{c['identity'] or '（待补充）'}",
            f"- **核心性格底色**：{c['personality'] or '（待补充）'}",
            "- **说话习惯与动作细节**：（待补充）",
            f"- **核心欲望 / 执念**：{c['desire'] or '（待补充）'}",
            "- **核心优势**：（待补充）",
            f"- **致命弱点**：{c['weakness'] or '（待补充）'}",
            f"- **OOC 红线（绝对不会做的事）**：{c['ooc'] or '（待补充）'}",
            "- **当前动态**（更新至第 0 章）：", "  - 所在位置：", "  - 身心状态 / 持有物品：",
            "  - 当前最紧迫的目标：", "  - 已知信息 / 尚未知道：", "  - 关键关系变化：", "",
        ]

    def other_body(c):
        return [
            f"- **姓名与身份**：{c['name']}，{c['identity'] or '（待补充）'}",
            f"- **独立目标 / 利益**：{c['desire'] or '（待补充）'}",
            f"- **核心性格底色**：{c['personality'] or '（待补充）'}",
            f"- **OOC 红线**：{c['ooc'] or '（待补充）'}",
            "- **与主角关系**：见「人物关系」表",
            "- **当前动态**（更新至第 0 章）：", "  - 所在位置：", "  - 当前立场与意图：",
            "  - 掌握的信息 / 持有物品：", "",
        ]

    idx_main = find_h("主角")
    idx_major = find_h("重要角色")
    idx_rel = find_h("人物关系")
    tail_start = idx_rel if idx_rel >= 0 else len(lines)
    if idx_main >= 0:
        head_end = idx_main
    elif idx_major >= 0:
        head_end = idx_major
    else:
        head_end = tail_start
    head = lines[:head_end]
    tail = lines[tail_start:]

    out = list(head)
    if out and out[-1].strip():
        out.append("")
    if leads:
        out.extend(lead_block(leads[0]))
    elif idx_main >= 0:
        end = idx_major if idx_major > idx_main else tail_start
        out.extend(lines[idx_main:end])
    if others:
        out.append("## 重要角色")
        out.append("")
        for c in others:
            out.extend(other_body(c))
            out.append("")
    elif idx_major >= 0:
        end = idx_rel if idx_rel > idx_major else len(lines)
        out.extend(lines[idx_major:end])
    if tail:
        out.extend(tail)
    new_body = "\n".join(out).rstrip() + "\n"
    write_doc(book, rel, prefix + new_body, None)
    return {"path": rel, "rows": len(chars), "prev_text": raw}


PLAN_TABLE_SPECS = (
    ("relations", "01-人物状态卡.md", "人物关系",
     "| 人物 A | 人物 B | 关系类型 | 信任 / 利益 | 当前状态 | 最近变化章节 |\n"
     "| :--- | :--- | :--- | :--- | :--- | :--- |", 6),
    ("foreshadow", "02-伏笔与时间线.md", "伏笔账本",
     "| 编号 | 伏笔内容 | 埋设章节 | 计划回收窗口 | 状态 | 关联 / 回收说明 |\n"
     "| :--- | :--- | :--- | :--- | :--- | :--- |", 6),
    ("timeline", "02-伏笔与时间线.md", "故事时间线",
     "| 故事时间 | 对应章节 | 地点 | 关键事件 | 影响的人物 |\n"
     "| :--- | :--- | :--- | :--- | :--- |", 5),
    ("volumes", "07-卷章规划.md", "分卷规划",
     "| 卷 | 卷名 | 核心目标 | 章节范围 | 阶段冲突 | 状态 |\n"
     "| :--- | :--- | :--- | :--- | :--- | :--- |", 6),
)


def _plan_tables_from_text(text):
    """从 AI 策划案里抽出四类表格：人物关系 / 伏笔账本 / 故事时间线 / 分卷规划。"""
    found = {}
    for t in parse_markdown_tables(text):
        heading = t.get("heading") or ""
        headers = [(h or "").strip() for h in (t.get("headers") or [])]
        joined = " ".join(headers)
        rows = [r for r in (t.get("rows") or []) if any((c or "").strip() for c in r)]
        if not rows:
            continue
        if "人物档案" in heading or ("姓名" in joined and ("定位" in joined or "性格" in joined)):
            key = "characters"
        elif "人物关系" in heading or ("关系" in joined and "人物" in joined):
            key = "relations"
        elif "伏笔" in heading or "伏笔" in joined:
            key = "foreshadow"
        elif "时间线" in heading or ("故事时间" in joined and "事件" in joined):
            key = "timeline"
        elif "分卷" in heading or "卷名" in joined:
            key = "volumes"
        else:
            continue
        found.setdefault(key, rows)
    return found


def _format_table_row(row, width):
    cells = [str(c or "").replace("|", "／").replace("\n", " ").strip() for c in row][:width]
    cells += [""] * (width - len(cells))
    return "| " + " | ".join(cells) + " |"


def _match_table_kind(kind, heading, headers):
    joined = " ".join(headers or [])
    if kind == "relations":
        return "关系" in (heading or "") or ("人物" in joined and "关系" in joined)
    if kind == "foreshadow":
        return "伏笔" in (heading or "") or "伏笔" in joined
    if kind == "timeline":
        return "时间线" in (heading or "") or ("故事时间" in joined and "事件" in joined)
    if kind == "volumes":
        return "分卷" in (heading or "") or "卷名" in joined
    return False


def _fill_doc_table(book, rel, kind, rows, fallback_heading, header_md, width):
    """把 rows 写进目标档案对应的表格；文档里没有这张表时在末尾补一张。返回 {path, rows, prev_text}。"""
    bdir = _book_dir(book)
    raw = _read_book_doc(bdir, rel)
    if not raw.strip():
        tpl = TEMPLATE_DIR / rel
        raw = _render_template(rel, {"BOOK_TITLE": book}) if tpl.is_file() else f"# {rel[:-3]}\n"
        raw = raw.replace("{{BOOK_TITLE}}", book)
    prefix, body = strip_frontmatter(raw)
    lines = body.splitlines()
    target = None
    for t in parse_markdown_tables(body):
        if _match_table_kind(kind, t.get("heading"), t.get("headers")):
            target = t
            break
    if target:
        w = len(target["headers"]) or width
        new_lines = [_format_table_row(r, w) for r in rows]
        if target["row_lines"]:
            lines[target["row_lines"][0]: target["row_lines"][-1] + 1] = new_lines
        else:
            at = target["header_line"] + 2
            lines[at:at] = new_lines
        new_body = "\n".join(lines) + "\n"
    else:
        new_lines = [_format_table_row(r, width) for r in rows]
        new_body = body.rstrip() + f"\n\n## {fallback_heading}\n\n{header_md}\n" + "\n".join(new_lines) + "\n"
    write_doc(book, rel, prefix + new_body, None)
    return {"path": rel, "rows": len(rows), "prev_text": raw}


def _apply_plan_tables(book, text):
    """把策划案里的表格分别填进 01 / 02 / 07 档案。返回已填写的文档清单。"""
    found = _plan_tables_from_text(text)
    filled = []
    if found.get("characters"):
        got = _fill_character_card(book, found["characters"])
        if got:
            filled.append(got)
    for kind, rel, fallback_heading, header_md, width in PLAN_TABLE_SPECS:
        rows = found.get(kind)
        if kind == "volumes":
            rows = [r for r in (rows or []) if not any(("待确认" in (c or "") or "建议" in (c or "")) for c in r[:2])]
        if not rows:
            continue
        filled.append(_fill_doc_table(book, rel, kind, rows, fallback_heading, header_md, width))
    return filled


def create_book_from_plan(title, plan_text, genre="", idea="", target_words=3000, name=None):
    """把一份策划案写进新书模板：新建作品，并用策划案填充《总纲与世界观》。"""
    plan = clean_ai_text(plan_text or "")
    if not plan.strip():
        raise UserError("策划案是空的，先生成或粘贴一份策划案")
    title = (title or "").strip()
    if not title:
        raise UserError("请先给新书起个名字")
    book = create_book(title=title, genre=genre, idea=idea or "（待确认）", target_words=target_words, name=name)
    bname = book["name"]
    bdir = _book_dir(bname)
    raw = _read_book_doc(bdir, "00-总纲与世界观.md")
    body_text = _strip_plan_table_sections(_strip_leading_heading(plan)) or plan.strip()
    section = "## AI 策划案\n\n" + body_text + "\n"
    new_raw = _upsert_ai_section(raw or "# 总纲与世界观\n", "AI 策划案", section)
    write_doc(bname, "00-总纲与世界观.md", new_raw)
    prog = _read_book_doc(bdir, "03-当前进度.md")
    pprefix, pbody = strip_frontmatter(prog)
    pbody = pbody.rstrip() + "\n\n## 起步备忘\n\n- 本书由策划案创建：先确认世界观、人物与主线，再出第 1 章细纲。\n"
    write_doc(bname, "03-当前进度.md", pprefix + pbody)
    # 策划案里如果带了人物关系 / 伏笔账本 / 故事时间线 / 分卷规划表格，也一并填进对应档案
    _apply_plan_tables(bname, plan)
    return get_book(bname)


# --------------------------------------------------------------------------
# M6：人物关系图 / 故事时间线数据
# --------------------------------------------------------------------------

def _digits(text, default=0):
    m = re.search(r"\d+", str(text or ""))
    return int(m.group()) if m else default


def _extract_characters(body):
    """从《人物状态卡》的「主角」「重要角色」小节里提取姓名与身份。"""
    out = []
    section = ""
    for line in (body or "").splitlines():
        s = line.strip()
        if s.startswith("## "):
            section = s[3:].strip()
            continue
        if section not in ("主角", "重要角色"):
            continue
        m = re.match(r"^[-*]\s*\*\*姓名[^*]*\*\*\s*[：:]\s*(.*)$", s)
        if not m:
            continue
        value = m.group(1).strip()
        if not value:
            continue
        name = re.split(r"[，,、；;（(]", value)[0].strip()
        if not name:
            continue
        out.append({
            "name": name[:24],
            "role": section,
            "identity": value[:160],
        })
    return out


def story_map(book):
    """整理人物关系图与故事时间线所需的数据（全部来自书稿 Markdown 表格）。"""
    bdir = _book_dir(book)
    _, chars_body = parse_frontmatter(_read_book_doc(bdir, "01-人物状态卡.md"))
    _, ledger_body = parse_frontmatter(_read_book_doc(bdir, "02-伏笔与时间线.md"))

    characters = _extract_characters(chars_body)
    relations = []
    timeline = []
    for table in parse_markdown_tables(chars_body):
        heads = " ".join(table.get("headers") or [])
        heading = table.get("heading") or ""
        if "关系" not in heading and "人物" not in heads and "关系" not in heads:
            continue
        for row in table.get("rows") or []:
            cells = (row + [""] * 6)[:6]
            a, b, rel_type, trust, state, chapter = [c.strip() for c in cells]
            if not a or not b:
                continue
            relations.append({
                "a": a[:24], "b": b[:24], "type": rel_type, "trust": trust,
                "state": state, "chapter": chapter,
                "chapter_num": _digits(chapter, 0),
            })
    for table in parse_markdown_tables(ledger_body):
        heads = table.get("headers") or []
        heading = table.get("heading") or ""
        joined = " ".join(heads)
        if "时间线" not in heading and "事件" not in joined and "故事时间" not in joined:
            continue
        for row in table.get("rows") or []:
            cells = (row + [""] * 5)[:5]
            t, chapter, place, event, people = [c.strip() for c in cells]
            if not (t or chapter or event):
                continue
            timeline.append({
                "time": t or "时间待定", "chapter": chapter, "place": place,
                "event": event, "people": people, "chapter_num": _digits(chapter, 0),
            })
    timeline.sort(key=lambda x: (x["chapter_num"] or 10 ** 6))
    return {
        "book": book,
        "characters": characters,
        "relations": relations,
        "timeline": timeline,
        "counts": {
            "characters": len(characters),
            "relations": len(relations),
            "timeline": len(timeline),
        },
    }


# --------------------------------------------------------------------------
# M7（产品化）：回收站
# --------------------------------------------------------------------------

_TRASH_NAME_RE = re.compile(r"^(.*?)-\d{8}-\d{6}(?:-\d+)?$")


def _trash_title(dirname):
    m = _TRASH_NAME_RE.match(dirname or "")
    return m.group(1) if m else (dirname or "")


def list_trash():
    """列出回收站里的作品：删除时间新的在前。"""
    ensure_dirs()
    items = []
    if not TRASH_DIR.is_dir():
        return items
    for d in TRASH_DIR.iterdir():
        if not d.is_dir() or d.is_symlink() or d.name.startswith("."):
            continue
        try:
            ts = d.stat().st_mtime
        except OSError:
            ts = 0
        chapter_count = 0
        words = 0
        cdir = d / CHAPTER_DIR
        if cdir.is_dir():
            for f in cdir.iterdir():
                if f.is_file() and f.suffix.lower() == ".md" and not f.name.startswith("."):
                    chapter_count += 1
                    try:
                        words += _chapter_meta(f)["words"]
                    except OSError:
                        pass
        items.append({
            "name": d.name,
            "title": _trash_title(d.name),
            "deleted_at": int(ts),
            "deleted_text": _human_time(ts),
            "chapter_count": chapter_count,
            "words": words,
        })
    items.sort(key=lambda x: x["deleted_at"], reverse=True)
    return items


def restore_trash(name):
    """把回收站里的一项移回书架；书架上已有同名作品时报错。"""
    ensure_dirs()
    name = (name or "").strip()
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise UserError("回收站条目不正确")
    src = TRASH_DIR / name
    if not src.is_dir() or src.is_symlink():
        raise NotFound("回收站里找不到这一项")
    title = _trash_title(name)
    target = LIB_DIR / title
    if target.exists():
        raise UserError("书架上已经有同名作品了，请先给它改个名或移走再恢复")
    shutil.move(str(src), str(target))
    return {"ok": True, "book": title}


def empty_trash():
    """清空回收站（不可恢复）。"""
    ensure_dirs()
    removed = 0
    if TRASH_DIR.is_dir():
        for item in list(TRASH_DIR.iterdir()):
            try:
                if item.is_dir() and not item.is_symlink():
                    shutil.rmtree(str(item), ignore_errors=True)
                    removed += 1
                elif item.is_file():
                    item.unlink()
                    removed += 1
            except OSError:
                continue
    return {"ok": True, "removed": removed}
