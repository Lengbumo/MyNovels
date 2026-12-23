#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MyNovels 业务核心：书架、章节、保存、写作包与 AI 结果应用。

只依赖 Python 标准库，兼容 Python 3.9+。
数据全部是本地 Markdown 文件，放在 ./我的书架/ 下。
"""
from __future__ import annotations

import datetime
import difflib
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
]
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
}
REWRITE_ACTIONS = {
    "expand": "扩写",
    "compress": "压缩",
    "rewrite": "改写",
    "deai": "去 AI 腔",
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
        if not FORESHADOW_ID_RE.match(cells[0]):
            continue
        rows.append({
            "id": cells[0],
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

def _book_summary(book_dir: Path):
    bible_path = book_dir / "00-总纲与世界观.md"
    fm, _ = parse_frontmatter(bible_path.read_text(encoding="utf-8-sig", errors="replace")) if bible_path.is_file() else ({}, "")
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
    summary = _book_summary(bdir)
    core = []
    for fname, label in CORE_FILES:
        p = bdir / fname
        if p.is_file():
            raw = p.read_text(encoding="utf-8-sig", errors="replace")
            _, body = parse_frontmatter(raw)
            core.append({"path": fname, "label": label, "words": count_words(body), "version": str(_version(p))})
    chapters = _list_chapters(bdir)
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
    _backup_before_write(book, rel_norm, path)
    _atomic_write(path, text)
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
    title = _clean_chapter_title(title) or "未命名"
    n = _int(num, 0) or _next_chapter_num(bdir)
    filename = f"第{n:02d}章-{title}.md" if title!="未命名" else f"第{n:02d}章.md"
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


_AI_SECTION_RE = re.compile(r"^## (AI 细纲草稿|AI 审稿意见)（第 \d+ 章）", re.M)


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
            parts[mm.group(1)] = tail[start:end].strip()
    parts[marker] = section.strip()
    out = base
    for key in ("AI 细纲草稿", "AI 审稿意见"):
        if key in parts:
            out = out.rstrip() + "\n\n" + parts[key].strip() + "\n"
    return out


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
    num = _int(fm.get("chapter"), 0) or _chapter_meta(path)["num"] or 1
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
    return read_doc(book, f"{CHAPTER_DIR}/{new_name}")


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


def build_writing_pack(book, kind, path=None, extra="", selection="", action=""):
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
    _, bible_body = parse_frontmatter(bible_raw)
    _, chars_body = parse_frontmatter(chars_raw)
    _, ledger_body = parse_frontmatter(ledger_raw)
    _, progress_body = parse_frontmatter(progress_raw)
    _, rules_body = parse_frontmatter(rules_raw)

    current = None
    if path:
        rel_norm = "/".join(_rel_parts(path))
        for c in chapters:
            if c["path"] == rel_norm:
                current = c
                break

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
        if current is None:
            raise UserError("改写只能用在正文章节上，请先在左侧选中一个章节")
        sel = (selection or "").strip()
        if not sel:
            raise UserError("请先在正文里选中要改写的一段")
        act_label = REWRITE_ACTIONS.get(action, "改写")
        lines.append(f"请对下面的「选中的片段」做一次{act_label}，只输出改写后的片段，不要解释、不要加引号或小标题。")
        lines.append("要求：")
        lines.append("- 保持原片段的人称、时态、事实、人物语气与上下文衔接，不改变剧情走向。")
        lines.append("- 不要重复上下文里已经出现的内容，改写稿要能直接替换原片段。")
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
            lines.append(cur_body.strip())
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
        cur_raw = _read_book_doc(bdir, current["path"])
        _, _, cur_body = _split_chapter_raw(cur_raw)
        lines.append(f"===== 当前章节正文（第 {current['num']} 章 {current['title']}） =====")
        lines.append(cur_body.strip() or "（这一章还没有正文）")
        lines.append("")
        lines.append("===== 选中的片段（只改写这一段） =====")
        lines.append(selection.strip())
        lines.append("")

    pack = "\n".join(lines).strip() + "\n"
    sources = []
    for fname, label, raw in (
        ("00-总纲与世界观.md", "总纲与世界观", bible_raw),
        ("01-人物状态卡.md", "人物状态卡", chars_raw),
        ("02-伏笔与时间线.md", "伏笔与时间线", ledger_raw),
        ("03-当前进度.md", "当前进度", progress_raw),
        ("05-写作规则.md", "写作规则", rules_raw),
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


def apply_generation(book, kind, path, text, target=None):
    if kind not in KINDS:
        raise UserError("不认识的写作任务")
    text = clean_ai_text(text)
    if not text.strip():
        raise UserError("还没有粘贴 AI 的回复")
    bdir = _book_dir(book)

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

    rel_norm = "/".join(_rel_parts(path or ""))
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
        if needle not in body:
            raise UserError("正文里找不到刚才选中的那段了，可能已经改动过，请重新选中后再试")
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
    """生成「对比并采纳」所需的数据：续写给逐段 insert，润色给段落级 change。"""
    if kind not in ("continue", "polish"):
        raise UserError("只有续写和润色支持对比预览")
    clean = _strip_leading_heading(text)
    if not clean:
        raise UserError("还没有可用的 AI 回复")
    rel_norm = "/".join(_rel_parts(path or ""))
    if not rel_norm.startswith(CHAPTER_DIR + "/"):
        raise UserError("只能在正文章节上使用")
    bdir = _book_dir(book)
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
