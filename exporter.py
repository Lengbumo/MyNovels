#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""成品导出：TXT / Markdown / DOCX / EPUB / 打印 HTML。

只依赖 Python 标准库（zipfile 自建 DOCX/EPUB 包），不引入第三方依赖。
导出只读取书稿，不修改任何文件。
"""
from __future__ import annotations

import datetime
import html
import io
import re
import uuid
import zipfile
from xml.sax.saxutils import escape as xml_escape

import core

FORMATS = {
    "txt": ("text/plain; charset=utf-8", ".txt", "TXT 纯文本"),
    "md": ("text/markdown; charset=utf-8", ".md", "Markdown"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx", "Word 文档"),
    "epub": ("application/epub+zip", ".epub", "EPUB 电子书"),
    "html": ("text/html; charset=utf-8", ".html", "打印 / PDF"),
}

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_SEP_ROW_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


# --------------------------------------------------------------------------
# 选章
# --------------------------------------------------------------------------

def _chapter_body(bdir, chapter):
    raw = core._read_book_doc(bdir, chapter["path"])
    _, heading, body = core._split_chapter_raw(raw)
    title = re.sub(r"^#\s*", "", heading or "").strip()
    if not title:
        num = chapter.get("num") or 0
        title = f"第 {num} 章 {chapter.get('title', '')}".strip()
    return title, body.strip()


def collect_export(book, scope="whole", volume=None, chapters=None):
    """按整书 / 分卷 / 选章收集要导出的章节。"""
    bdir = core._book_dir(book)
    meta = core._book_summary(bdir)
    all_chapters = core._list_chapters(bdir)
    label = "整书"
    if scope == "volume":
        overview = core.planning_overview(book)
        volumes = overview.get("volumes") or []
        try:
            idx = int(volume or 1) - 1
        except (TypeError, ValueError):
            idx = 0
        if idx < 0 or idx >= len(volumes):
            raise core.UserError("找不到要导出的分卷，请先在《卷章规划》里填好分卷规划")
        vol = volumes[idx]
        nums = {c.get("num") for c in vol.get("chapters", [])}
        selected = [c for c in all_chapters if c.get("num") in nums]
        label = (vol.get("label") or f"第 {idx + 1} 卷") + ((" " + vol["title"]) if vol.get("title") else "")
        if not selected:
            raise core.UserError("这一卷还没有可以导出的正文章节")
    elif scope == "chapters":
        wanted = []
        if isinstance(chapters, str):
            wanted = [x.strip() for x in re.split(r"[,，\s]+", chapters) if x.strip()]
        elif isinstance(chapters, (list, tuple)):
            wanted = [str(x).strip() for x in chapters if str(x).strip()]
        if not wanted:
            raise core.UserError("请至少选择一个要导出的章节")
        by_num = {str(c.get("num")): c for c in all_chapters}
        by_path = {c["path"]: c for c in all_chapters}
        selected = []
        seen = set()
        for w in wanted:
            ch = by_path.get(w) or by_num.get(w)
            if not ch:
                m = re.search(r"\d+", w)
                ch = by_num.get(m.group()) if m else None
            if not ch:
                raise core.UserError("找不到要导出的章节：" + w)
            if ch["path"] not in seen:
                seen.add(ch["path"])
                selected.append(ch)
        selected.sort(key=lambda x: (x.get("num") or 0, x.get("filename", "")))
        label = f"选章 {len(selected)} 章"
    else:
        selected = all_chapters
        if not selected:
            raise core.UserError("这本书还没有正文章节，先写一章再导出吧")

    items = []
    for ch in selected:
        title, body = _chapter_body(bdir, ch)
        items.append({
            "num": ch.get("num") or 0,
            "title": ch.get("title") or "未命名",
            "status": ch.get("status") or "",
            "heading": title,
            "body": body,
        })
    return {
        "title": meta.get("title") or book,
        "genre": meta.get("genre") or "",
        "book": book,
        "scope": scope,
        "scope_label": label,
        "items": items,
        "word_count": sum(core.count_words(it["body"]) for it in items),
        "exported_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


# --------------------------------------------------------------------------
# 纯文本 / Markdown / HTML
# --------------------------------------------------------------------------

def md_to_plain(text):
    """把正文里的简单 Markdown 标记去掉，得到适合 TXT / DOCX / EPUB 的纯文字行。"""
    out = []
    in_code = False
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        s = line.rstrip()
        if s.strip().startswith("```"):
            in_code = not in_code
            continue
        if _SEP_ROW_RE.match(s):
            continue
        if not in_code:
            m = _HEADING_RE.match(s.strip())
            if m:
                s = m.group(2).strip()
            s = re.sub(r"^>\s?", "", s.strip())
            s = re.sub(r"^#{1,6}\s*", "", s)
            s = _LIST_RE.sub("", s)
            if s.startswith("|") and s.endswith("|"):
                s = "　".join(c.strip() for c in s.strip("|").split("|") if c.strip())
            s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
            s = re.sub(r"__(.+?)__", r"\1", s)
            s = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"\1", s)
            s = re.sub(r"`([^`]+)`", r"\1", s)
            s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", s)
        out.append(s)
    return "\n".join(out).strip()


def _plain_paragraphs(body):
    """返回 [(kind, text)]，kind 为 'h'（小标题）或 'p'（段落）。"""
    paras = []
    for block in re.split(r"\n\s*\n", body or ""):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        for ln in lines:
            if _SEP_ROW_RE.match(ln):
                continue
            plain = md_to_plain(ln).strip()
            if not plain:
                continue
            kind = "h" if _HEADING_RE.match(ln.strip()) else "p"
            paras.append((kind, plain))
    return paras


def render_txt(data):
    parts = [f"《{data['title']}》"]
    if data["genre"]:
        parts.append(f"题材：{data['genre']}")
    parts.append(f"导出时间：{data['exported_at']}")
    parts.append("")
    for it in data["items"]:
        parts.append(it["heading"])
        parts.append("")
        parts.append(md_to_plain(it["body"]))
        parts.append("")
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def render_markdown(data):
    lines = [f"# 《{data['title']}》", ""]
    info = [x for x in (data["genre"], f"{len(data['items'])} 章", f"约 {data['word_count']} 字", data["exported_at"]) if x]
    lines.append("> " + " · ".join(info))
    lines.append("")
    for it in data["items"]:
        lines.append("## " + it["heading"])
        lines.append("")
        lines.append(it["body"].strip())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_html(data, auto_print=False):
    title = html.escape(data["title"])
    toc = "".join(
        f'<li><a href="#ch{i}">{html.escape(it["heading"])}</a></li>'
        for i, it in enumerate(data["items"], 1)
    )
    chapters = []
    for i, it in enumerate(data["items"], 1):
        body_html = []
        for kind, text in _plain_paragraphs(it["body"]):
            tag = "h2" if kind == "h" else "p"
            body_html.append(f"<{tag}>{html.escape(text)}</{tag}>")
        chapters.append(
            f'<section class="chapter" id="ch{i}"><h1>{html.escape(it["heading"])}</h1>{"".join(body_html)}</section>'
        )
    script = "<script>window.addEventListener('load',function(){setTimeout(function(){window.print();},300);});</script>" if auto_print else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>《{title}》</title>
<style>
  @page {{ size: A4; margin: 22mm 20mm; }}
  body {{ font-family: "Songti SC", "SimSun", "Noto Serif CJK SC", serif; color: #1f1b16; line-height: 1.9; font-size: 12pt; max-width: 760px; margin: 0 auto; padding: 24px; }}
  h1 {{ font-size: 22pt; text-align: center; margin: 0 0 6pt; }}
  .meta {{ text-align: center; color: #7a6f62; font-size: 10.5pt; margin-bottom: 28pt; }}
  .toc {{ border: 1px solid #d8ccba; padding: 14px 22px; margin-bottom: 28pt; page-break-after: always; }}
  .toc h2 {{ font-size: 13pt; margin: 0 0 8pt; }}
  .toc li {{ margin: 3pt 0; }}
  .chapter {{ page-break-before: always; }}
  .chapter h1 {{ font-size: 16pt; margin: 0 0 14pt; }}
  .chapter p {{ margin: 0 0 10pt; text-indent: 2em; }}
  .chapter h2 {{ font-size: 13pt; margin: 14pt 0 8pt; }}
  @media print {{ .toc a {{ color: inherit; text-decoration: none; }} }}
</style>
</head>
<body>
<h1>《{title}》</h1>
<div class="meta">{html.escape(" · ".join(x for x in (data["genre"], f"{len(data['items'])} 章", f"约 {data['word_count']} 字") if x))}</div>
<nav class="toc"><h2>目录</h2><ol>{toc}</ol></nav>
{"".join(chapters)}
{script}
</body>
</html>
"""


# --------------------------------------------------------------------------
# DOCX（最小可用 OOXML）
# --------------------------------------------------------------------------

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
</Types>"""

_ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>"""

_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{_W_NS}">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体"/><w:sz w:val="24"/><w:szCs w:val="24"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:line="360" w:lineRule="auto" w:after="120"/><w:ind w:firstLineChars="200" w:firstLine="480"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:jc w:val="center"/><w:ind w:firstLineChars="0" w:firstLine="0"/><w:spacing w:before="240" w:after="240"/></w:pPr><w:rPr><w:b/><w:sz w:val="44"/><w:szCs w:val="44"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="360" w:after="180"/><w:ind w:firstLineChars="0" w:firstLine="0"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="32"/><w:szCs w:val="32"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/><w:ind w:firstLineChars="0" w:firstLine="0"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:sz w:val="26"/><w:szCs w:val="26"/></w:rPr></w:style>
</w:styles>"""

_APP_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>MyNovels</Application></Properties>"""


def _docx_core_xml(title, when):
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{xml_escape(title)}</dc:title><dc:creator>MyNovels</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{when}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{when}</dcterms:modified>'
        "</cp:coreProperties>"
    )


def _docx_p(text, style=None, center=False, bold=False):
    ppr = ""
    if style or center:
        inner = (f'<w:pStyle w:val="{style}"/>' if style else "")
        if center:
            inner += '<w:jc w:val="center"/>'
        ppr = f"<w:pPr>{inner}</w:pPr>"
    rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
    text = text or ""
    runs = ""
    for i, seg in enumerate(text.split("\n")):
        if i:
            runs += "<w:br/>"
        runs += f'<w:t xml:space="preserve">{xml_escape(seg)}</w:t>'
    return f"<w:p>{ppr}<w:r>{rpr}{runs}</w:r></w:p>"


def _docx_paragraph_el(text, kind):
    ppr = '<w:pPr><w:ind w:firstLineChars="200" w:firstLine="480"/></w:pPr>'
    if kind == "h":
        ppr = '<w:pPr><w:pStyle w:val="Heading2"/></w:pPr>'
    return f"<w:p>{ppr}<w:r><w:t xml:space=\"preserve\">{xml_escape(text)}</w:t></w:r></w:p>"


def render_docx(data):
    body = []
    body.append(_docx_p(f"《{data['title']}》", style="Title"))
    meta_bits = [x for x in (data["genre"], f"{len(data['items'])} 章", f"约 {data['word_count']} 字") if x]
    if meta_bits:
        body.append(_docx_p(" · ".join(meta_bits), center=True))
    for it in data["items"]:
        body.append(_docx_p(it["heading"], style="Heading1"))
        for kind, text in _plain_paragraphs(it["body"]):
            body.append(_docx_paragraph_el(text, kind))
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W_NS}"><w:body>{"".join(body)}'
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708" w:footer="708" w:gutter="0"/>'
        "</w:sectPr></w:body></w:document>"
    )
    when = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES)
        zf.writestr("_rels/.rels", _ROOT_RELS)
        zf.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        zf.writestr("word/document.xml", document)
        zf.writestr("word/styles.xml", _STYLES)
        zf.writestr("docProps/core.xml", _docx_core_xml(f"《{data['title']}》", when))
        zf.writestr("docProps/app.xml", _APP_XML)
    return buf.getvalue()


# --------------------------------------------------------------------------
# EPUB 3（含 nav.xhtml 与 toc.ncx，兼容旧阅读器）
# --------------------------------------------------------------------------

_EPUB_CSS = """body { font-family: "Songti SC", "SimSun", serif; line-height: 1.9; margin: 0 5%; }
h1 { font-size: 1.4em; margin: 1em 0 0.8em; }
h2 { font-size: 1.15em; margin: 1.2em 0 0.5em; }
p { text-indent: 2em; margin: 0 0 0.7em; }
.titlepage { text-align: center; margin-top: 30%; }
.titlepage h1 { font-size: 2em; }
.meta { color: #77695a; margin-top: 1em; }
"""


def _xhtml_page(title, inner, css_href="style.css"):
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN" lang="zh-CN">\n'
        f"<head><meta charset=\"utf-8\"/><title>{html.escape(title)}</title>"
        f'<link rel="stylesheet" type="text/css" href="{css_href}"/></head>\n'
        f"<body>{inner}</body>\n</html>\n"
    )


def render_epub(data):
    book_id = "urn:uuid:" + str(uuid.uuid4())
    modified = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    files = []
    for i, it in enumerate(data["items"], 1):
        inner = [f"<h1>{html.escape(it['heading'])}</h1>"]
        for kind, text in _plain_paragraphs(it["body"]):
            tag = "h2" if kind == "h" else "p"
            inner.append(f"<{tag}>{html.escape(text)}</{tag}>")
        files.append((f"ch{i:03d}.xhtml", _xhtml_page(it["heading"], "".join(inner))))

    meta_bits = [x for x in (data["genre"], f"{len(data['items'])} 章", f"约 {data['word_count']} 字") if x]
    title_inner = (
        f"<div class=\"titlepage\"><h1>《{html.escape(data['title'])}》</h1>"
        f"<p class=\"meta\">{html.escape(' · '.join(meta_bits))}</p></div>"
    )

    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
        '<item id="titlepage" href="titlepage.xhtml" media-type="application/xhtml+xml"/>',
    ]
    spine = ['<itemref idref="titlepage"/>']
    nav_items = []
    ncx_points = []
    play = 2
    for i, (fname, _) in enumerate(files, 1):
        cid = f"ch{i:03d}"
        manifest.append(f'<item id="{cid}" href="{fname}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="{cid}"/>')
        label = html.escape(data["items"][i - 1]["heading"])
        nav_items.append(f'<li><a href="{fname}">{label}</a></li>')
        ncx_points.append(
            f'<navPoint id="np{cid}" playOrder="{play}"><navLabel><text>{label}</text></navLabel>'
            f'<content src="{fname}"/></navPoint>'
        )
        play += 1

    content_opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="zh-CN">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'<dc:identifier id="bookid">{book_id}</dc:identifier>\n'
        f'<dc:title>《{html.escape(data["title"])}》</dc:title>\n'
        '<dc:language>zh-CN</dc:language>\n'
        '<dc:creator>MyNovels</dc:creator>\n'
        f'<meta property="dcterms:modified">{modified}</meta>\n'
        '</metadata>\n'
        "<manifest>\n" + "\n".join(manifest) + "\n</manifest>\n"
        '<spine toc="ncx">\n' + "\n".join(spine) + "\n</spine>\n"
        "</package>\n"
    )
    nav_xhtml = _xhtml_page(
        "目录",
        '<nav epub:type="toc" id="toc"><h1>目录</h1><ol>'
        + '<li><a href="titlepage.xhtml">书名页</a></li>' + "".join(nav_items)
        + "</ol></nav>",
    )
    toc_ncx = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        f'<head><meta name="dtb:uid" content="{book_id}"/></head>\n'
        f'<docTitle><text>《{html.escape(data["title"])}》</text></docTitle>\n'
        '<navMap><navPoint id="np-title" playOrder="1"><navLabel><text>书名页</text></navLabel>'
        '<content src="titlepage.xhtml"/></navPoint>\n'
        + "\n".join(ncx_points)
        + "\n</navMap>\n</ncx>\n"
    )
    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>\n'
        "</container>\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        # mimetype 必须是第一个文件且不压缩
        zf.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", content_opf, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", toc_ncx, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", _EPUB_CSS, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/titlepage.xhtml", _xhtml_page(data["title"], title_inner), compress_type=zipfile.ZIP_DEFLATED)
        for fname, content in files:
            zf.writestr("OEBPS/" + fname, content, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


# --------------------------------------------------------------------------
# 统一入口
# --------------------------------------------------------------------------

def build_export(book, fmt="txt", scope="whole", volume=None, chapters=None, auto_print=True):
    """返回 {filename, content_type, data, meta}。"""
    fmt = (fmt or "txt").lower().strip()
    if fmt not in FORMATS:
        raise core.UserError("不支持的导出格式")
    data = collect_export(book, scope=scope, volume=volume, chapters=chapters)
    if fmt == "txt":
        payload = render_txt(data).encode("utf-8")
    elif fmt == "md":
        payload = render_markdown(data).encode("utf-8")
    elif fmt == "html":
        payload = render_html(data, auto_print=auto_print).encode("utf-8")
    elif fmt == "docx":
        payload = render_docx(data)
    else:
        payload = render_epub(data)
    suffix = FORMATS[fmt][1]
    safe_title = re.sub(r'[\\/:*?"<>|\s]+', "_", data["title"]).strip("_") or "book"
    scope_suffix = "" if scope == "whole" else "-" + re.sub(r'[\\/:*?"<>|\s]+', "_", data["scope_label"])
    filename = f"{safe_title}{scope_suffix}{suffix}"
    return {
        "filename": filename,
        "content_type": FORMATS[fmt][0],
        "data": payload,
        "meta": {
            "format": fmt, "scope": scope, "scope_label": data["scope_label"],
            "chapters": len(data["items"]), "words": data["word_count"], "bytes": len(payload),
        },
    }
