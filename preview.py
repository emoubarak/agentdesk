"""Readable previews of binary documents and archives, standard library only.

Used by /api/file-preview for files that the page cannot render directly (Word, Excel,
PowerPoint, OpenDocument, zip/tar). Returns JSON-friendly structures, or None when the
file cannot be read."""
import os, re, tarfile, zipfile
import xml.etree.ElementTree as ET

MAX_TEXT = 400000
MAX_ROWS = 300
MAX_COLS = 60
MAX_SHEETS = 20
MAX_ENTRIES = 1000
MAX_FILE = 80 * 1024 * 1024


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(el, name):
    return [c for c in list(el) if _local(c.tag) == name]


def _attr(el, name):
    for k, v in el.attrib.items():
        if _local(k) == name:
            return v
    return ""


def _trim(text):
    text = str(text or "")
    if len(text) > MAX_TEXT:
        return text[:MAX_TEXT] + "\n\nPreview truncated."
    return text


def _md_table(rows):
    rows = [[" ".join(str(c).split()).replace("|", "\\|") for c in row] for row in rows if row]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    for r in rows[1:]:
        out.append("| " + " | ".join(r) + " |")
    return "\n".join(out)


# ---------- Word / OpenDocument text ----------
def _word_text(el):
    out = []
    for n in el.iter():
        t = _local(n.tag)
        if t == "t":
            out.append(n.text or "")
        elif t == "tab":
            out.append("\t")
        elif t in ("br", "cr"):
            out.append("\n")
    return "".join(out).strip()


def _docx(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = next((e for e in root.iter() if _local(e.tag) == "body"), root)
    out = []
    for el in list(body):
        kind = _local(el.tag)
        if kind == "p":
            text = _word_text(el)
            style = next((_attr(e, "val") for e in el.iter() if _local(e.tag) == "pStyle"), "")
            m = re.match(r"heading\s*(\d+)", style, re.I)
            if m:
                text = "#" * max(1, min(6, int(m.group(1)))) + " " + text
            elif style.lower() == "title":
                text = "# " + text
            if text.strip():
                out.append(text)
        elif kind == "tbl":
            rows = []
            for tr in _children(el, "tr"):
                cells = [" ".join(_word_text(p) for p in _children(tc, "p")).strip() for tc in _children(tr, "tc")]
                if any(cells):
                    rows.append(cells)
            if rows:
                out.append(_md_table(rows))
    return _trim("\n\n".join(out))


def _odf_blocks(el, out):
    for child in list(el):
        tag = _local(child.tag)
        if tag == "p":
            t = "".join(child.itertext()).strip()
            if t:
                out.append(t)
        elif tag == "h":
            t = "".join(child.itertext()).strip()
            lvl = _attr(child, "outline-level")
            n = int(lvl) if lvl.isdigit() else 1
            if t:
                out.append("#" * max(1, min(6, n)) + " " + t)
        elif tag == "table":
            rows = []
            for tr in _children(child, "table-row"):
                cells = []
                for tc in _children(tr, "table-cell") + _children(tr, "covered-table-cell"):
                    txt = " ".join("".join(p.itertext()).strip() for p in _children(tc, "p")).strip()
                    rep = _attr(tc, "number-columns-repeated")
                    n = min(int(rep), MAX_COLS) if rep.isdigit() else 1
                    cells.extend([txt] * max(1, n))
                    if len(cells) >= MAX_COLS:
                        break
                cells = cells[:MAX_COLS]
                while cells and not cells[-1]:
                    cells.pop()
                if cells and len(rows) < MAX_ROWS:
                    rows.append(cells)
            if rows:
                out.append(_md_table(rows))
        elif tag in ("section", "list", "list-item", "list-header", "body", "text", "page",
                     "frame", "text-box", "table-of-content", "notes"):
            _odf_blocks(child, out)


def _odt(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("content.xml"))
    out = []
    _odf_blocks(root, out)
    return _trim("\n\n".join(out))


def _odp(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("content.xml"))
    pages = [e for e in root.iter() if _local(e.tag) == "page"]
    sections = []
    for i, page in enumerate(pages, 1):
        out = []
        _odf_blocks(page, out)
        if out:
            sections.append(f"## Slide {i}\n\n" + "\n\n".join(out))
    return _trim("\n\n".join(sections))


def _pptx(path):
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        names.sort(key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[-1]).group(1)))
        sections = []
        for i, name in enumerate(names, 1):
            root = ET.fromstring(z.read(name))
            lines = []
            for p in root.iter():
                if _local(p.tag) == "p":
                    t = "".join(x.text or "" for x in p.iter() if _local(x.tag) == "t").strip()
                    if t:
                        lines.append(t)
            if lines:
                sections.append(f"## Slide {i}\n\n" + "\n\n".join(lines))
    return _trim("\n\n".join(sections))


# ---------- Spreadsheets ----------
def _ods_sheets(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("content.xml"))
    sheets = []
    for table in (_e for _e in root.iter() if _local(_e.tag) == "table"):
        if len(sheets) >= MAX_SHEETS:
            break
        name = _attr(table, "name") or f"Sheet {len(sheets) + 1}"
        rows = []
        for tr in _children(table, "table-row"):
            if len(rows) >= MAX_ROWS:
                break
            cells = []
            for tc in _children(tr, "table-cell") + _children(tr, "covered-table-cell"):
                txt = " ".join("".join(p.itertext()).strip() for p in _children(tc, "p")).strip()
                rep = _attr(tc, "number-columns-repeated")
                n = min(int(rep), MAX_COLS - len(cells)) if rep.isdigit() else 1
                cells.extend([txt] * max(0, n))
                if len(cells) >= MAX_COLS:
                    break
            cells = cells[:MAX_COLS]
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                rows.append(cells)
        sheets.append({"name": name, "rows": rows})
    return sheets


def _xlsx_sheets(path):
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in _children(root, "si"):
                shared.append("".join(t.text or "" for t in si.iter() if _local(t.tag) == "t"))
        entries = []
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rr = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            for rel in rr:
                rid, target = _attr(rel, "Id"), _attr(rel, "Target")
                if rid and target:
                    if target.startswith("/"):
                        target = target.lstrip("/")
                    elif not target.startswith("xl/"):
                        target = os.path.normpath("xl/" + target).replace("\\", "/")
                    rels[rid] = target
        if "xl/workbook.xml" in names:
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            for sh in (e for e in wb.iter() if _local(e.tag) == "sheet"):
                entries.append((_attr(sh, "name") or f"Sheet {len(entries) + 1}", rels.get(_attr(sh, "id"), "")))
        fallback = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                          key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[-1]).group(1)))
        for i in range(len(entries)):
            if not entries[i][1] and i < len(fallback):
                entries[i] = (entries[i][0], fallback[i])
        if not entries:
            entries = [(f"Sheet {i + 1}", n) for i, n in enumerate(fallback)]
        sheets = []
        for name, target in entries[:MAX_SHEETS]:
            if not target or target not in names:
                sheets.append({"name": name, "rows": []})
                continue
            root = ET.fromstring(z.read(target))
            rows = []
            for row in (e for e in root.iter() if _local(e.tag) == "row"):
                if len(rows) >= MAX_ROWS:
                    break
                vals = {}
                for c in _children(row, "c"):
                    ref = _attr(c, "r")
                    m = re.match(r"([A-Z]+)", ref)
                    if m:
                        idx = 0
                        for ch in m.group(1):
                            idx = idx * 26 + ord(ch) - 64
                        idx -= 1
                    else:
                        idx = max(vals, default=-1) + 1
                    if idx < 0 or idx >= MAX_COLS:
                        continue
                    t = _attr(c, "t")
                    v = next((x.text or "" for x in list(c) if _local(x.tag) == "v"), "")
                    if t == "s":
                        val = shared[int(v)] if v.isdigit() and int(v) < len(shared) else ""
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter() if _local(x.tag) == "t")
                    elif t == "b":
                        val = "TRUE" if v == "1" else "FALSE" if v == "0" else v
                    else:
                        val = v
                    vals[idx] = val
                if vals:
                    width = max(vals) + 1
                    r = [vals.get(i, "") for i in range(width)]
                    while r and not r[-1]:
                        r.pop()
                    if r:
                        rows.append(r)
            sheets.append({"name": name, "rows": rows})
    return sheets


# ---------- Archives ----------
def _archive(path):
    entries = []
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                for i in z.infolist()[:MAX_ENTRIES]:
                    entries.append({"name": i.filename, "size": i.file_size, "dir": i.is_dir()})
            return {"kind": "archive", "entries": entries}
        if tarfile.is_tarfile(path):
            with tarfile.open(path, "r:*") as t:
                for m in t.getmembers()[:MAX_ENTRIES]:
                    entries.append({"name": m.name, "size": m.size, "dir": m.isdir()})
            return {"kind": "archive", "entries": entries}
    except Exception:
        return None
    return None


def extract(path):
    """Preview data for a binary document or archive, or None when it cannot be read."""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_FILE:
            return None
        low = str(path).lower()
        if low.endswith(".docx"):
            return {"kind": "markdown", "text": _docx(path)}
        if low.endswith(".odt"):
            return {"kind": "markdown", "text": _odt(path)}
        if low.endswith(".pptx"):
            return {"kind": "markdown", "text": _pptx(path)}
        if low.endswith(".odp"):
            return {"kind": "markdown", "text": _odp(path)}
        if low.endswith(".xlsx"):
            return {"kind": "sheets", "sheets": _xlsx_sheets(path)}
        if low.endswith(".ods"):
            return {"kind": "sheets", "sheets": _ods_sheets(path)}
        if low.endswith((".zip", ".tar", ".tgz", ".tbz2", ".txz", ".tar.gz", ".tar.bz2", ".tar.xz")):
            return _archive(path)
    except Exception:
        return None
    return None
