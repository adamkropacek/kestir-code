"""Read-only previews for generated files and bounded text extraction from DOCX."""
from html import escape
from io import BytesIO
import os
from pathlib import Path
import re
import struct
import zlib
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

import outputs
import workspace


_STYLE = """<style>
* {box-sizing:border-box}
body {font:15px/1.6 system-ui,sans-serif; margin:0; color:#203247; background:white;
      overflow-wrap:anywhere; padding:clamp(14px,5vw,36px)}
h1 {font-size:1.55em; line-height:1.25; margin:0 0 1em; letter-spacing:-.02em}
p {margin:0 0 .65em; white-space:pre-wrap; min-height:1em}
section {min-height:42vw; border:1px solid #dfe5eb; padding:8%; margin:0 0 16px;
         display:flex; flex-direction:column; justify-content:center; border-radius:4px}
section:first-child {background:#172b42; color:white; border:0}
section p:first-child {font-weight:600; font-size:1.25em; line-height:1.3}
section p:last-child {margin:0}
table {border-collapse:collapse; font-size:13px; font-variant-numeric:tabular-nums}
td,th {min-width:100px; border:1px solid #dfe5eb; text-align:left; padding:5px 9px;
       vertical-align:top; white-space:pre-wrap}
th {min-width:34px; background:#f0f5f8; font-weight:500; text-align:right; color:#50647a}
small {display:block; margin-top:1em; color:#526478}
</style>"""
_LIMIT = "<small>Preview shortened. Open the file to see all its contents.</small>"


def _text(node):
    # Parse only the text and tab runs emitted by output_formats, never external relationships.
    return escape("".join("\t" if part.tag.endswith("}tab") else part.text or ""
                          for part in node.iter() if part.tag.endswith(("}t", "}tab"))))


def _paragraphs(data):
    for _, node in ET.iterparse(BytesIO(data), events=("end",)):
        if node.tag.endswith("}p"):
            yield _text(node)
            node.clear()


def _body(archive, suffix):
    if suffix == ".docx":
        for i, line in enumerate(_paragraphs(archive.read("word/document.xml"))):
            if i == 500:
                yield _LIMIT
                break
            yield f"<p>{line}</p>" if i else f"<h1>{line}</h1>"
    elif suffix == ".pptx":
        slides = [p for p in archive.namelist() if re.fullmatch(r"ppt/slides/slide[0-9]+\.xml", p)]
        for slide in slides[:60]:
            yield "<section>"
            for line in _paragraphs(archive.read(slide)):
                yield f"<p>{line}</p>"
            yield "</section>"
        if len(slides) > 60:
            yield _LIMIT
    else:
        truncated, count = False, 0
        yield "<table>"
        with archive.open("xl/worksheets/sheet1.xml") as source:
            for _, row in ET.iterparse(source, events=("end",)):
                if not row.tag.endswith("}row"):
                    continue
                if count >= 200:
                    truncated = True
                    break
                count += 1
                truncated |= len(row) > 24
                yield f"<tr><th>{count}</th>"
                for cell in row[:24]:
                    yield f"<td>{_text(cell)}</td>"
                yield "</tr>"
                row.clear()
        yield "</table>"
        if truncated:
            yield _LIMIT
        if not count:
            yield "<p>Empty spreadsheet</p>"


def generated_preview(chat, record, path):
    if not isinstance(path, str) or not path.startswith("Outputs/") or len(path) > workspace.MAX_PATH:
        return None
    parts = path.split("/")
    suffix = Path(path).suffix.lower()
    if (len(parts) != 2 or suffix not in (".pptx", ".docx", ".xlsx", ".md") or not workspace._allowed(parts[1])
            or "\\" in path or ":" in path):
        return None
    try:
        root = Path(record["path"])
        with workspace._walk(root, parts, False) as fd, open(fd, "rb", closefd=False) as source:
            if os.fstat(fd).st_nlink != 1:
                return None
            data = source.read(workspace.MAX_BINARY + 1)
        if not outputs.matches(chat, record["id"], path, data):
            return None
        if suffix == ".md":
            # The desktop Markdown renderer uses text nodes and does not decode entities.
            # Restore just the escapes written by _page, in a single pass, for this view.
            text = re.sub(r"&#(38|60|91|58|46|64);", lambda m: chr(int(m[1])), data.decode("utf-8"))
            return {"path": path, "kind": "text", "mime": "text/plain", "content": text}
        # The hash binds these exact bytes to a generated output. Never unpack arbitrary files.
        with ZipFile(BytesIO(data)) as archive:
            preview = "".join(_body(archive, suffix))
        return {"path": path, "kind": "html", "mime": "text/html",
                "content": "<!doctype html><meta charset=utf-8>" + _STYLE + "<main>" + preview + "</main>"}
    except (OSError, KeyError, BadZipFile, ET.ParseError):
        raise ValueError(workspace.UNAVAILABLE) from None


# External Word files have no trusted checksum. Never follow package relationships,
# interpret fields, read media or extract any archive member to disk.
_WORD_NS = ("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
            "{http://purl.oclc.org/ooxml/wordprocessingml/main}")
_WORD_STYLE = """<style>
* {box-sizing:border-box}
body {margin:0; color:#23272e; background:#fff; font:16px/1.58 Georgia,serif}
main {max-width:48rem; margin:auto; padding:clamp(16px,5vw,44px); overflow-wrap:anywhere}
h1,h2,h3,h4,h5,h6,aside {font-family:system-ui,sans-serif}
h1,h2,h3,h4,h5,h6 {line-height:1.28; margin:1.4em 0 .65em; color:#192638}
h1 {font-size:1.55em} h2 {font-size:1.25em} h3,h4,h5,h6 {font-size:1.08em}
main > :first-child {margin-top:0}
p {margin:0 0 .65em; white-space:pre-wrap; min-height:1.25em; tab-size:4}
table {border-collapse:collapse; width:100%; table-layout:fixed; margin:1em 0; font-size:.92em}
td {border:1px solid #bac5cf; padding:6px 9px; vertical-align:top}
td p:last-child {margin-bottom:0}
ins {color:#075938; background:#def6e8; text-decoration:underline}
del {color:#922031; background:#fde4e6; text-decoration:line-through}
aside {font-size:13px; padding:0 0 12px; margin-bottom:18px; border-bottom:1px solid #dce1e6}
aside ins,aside del {padding:2px 6px; margin-left:6px}
:where(p,td,h1,h2,h3) :is(ins+del,del+ins) {margin-inline-start:.22em}
</style>"""


class _WordTree(ET.TreeBuilder):
    """Stop oversized trees while parsing, before allocating the remaining nodes."""
    def __init__(self):
        super().__init__()
        self.depth = self.nodes = self.attributes = self.blocks = 0

    def doctype(self, *args):
        raise ValueError

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        self.attributes += len(attrs)
        if tag.endswith(("}p", "}tc", "}tbl")):
            self.blocks += 1
        if (self.depth > 64 or self.nodes > 100_000 or self.attributes > 200_000
                or self.blocks > 15_000 or len(tag) > 512 or len(attrs) > 64):
            raise ValueError
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _word_xml(archive, name, maximum):
    info = archive.getinfo(name)
    if (info.flag_bits & 1 or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
            or not 0 < info.file_size <= maximum):
        raise ValueError
    with archive.open(info) as source:
        raw = source.read(maximum + 1)
    if len(raw) != info.file_size or b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError
    return ET.fromstring(raw, parser=ET.XMLParser(target=_WordTree()))


def _word_parts(data):
    # Bound the central directory before ZipFile builds its in-memory index.
    if not isinstance(data, bytes) or len(data) > workspace.MAX_BINARY or not data.startswith(b"PK\x03\x04"):
        raise ValueError
    pos = data.rfind(b"PK\x05\x06", -65557)
    if pos < 4 or data[pos-20:pos-16] == b"PK\x06\x07":
        raise ValueError
    disk, first, here, count, size, offset, comment = struct.unpack_from("<4H2LH", data, pos+4)
    if (disk or first or here != count or count > 1024 or size > 512*1024
            or offset+size != pos or pos+22+comment != len(data)):
        raise ValueError
    with ZipFile(BytesIO(data)) as archive:
        names = archive.namelist()
        if (len(names) != count or len(set(names)) != count
                or any(name.lower().endswith(("/vbaproject.bin", "/vbadata.xml")) for name in names)
                or sum(item.file_size for item in archive.infolist()) > 64*1024*1024):
            raise ValueError
        document = _word_xml(archive, "word/document.xml", 6*1024*1024)
        styles = _word_xml(archive, "word/styles.xml", 1024*1024) if "word/styles.xml" in names else ()
    return document, styles


def _word_body(document, styles):
    w = next((ns for ns in _WORD_NS if document.tag == ns+"document"), None)
    if not w or (body := document.find(w+"body")) is None:
        raise ValueError
    def value(node, name):
        child = node.find(w+name)
        return child.get(w+"val", "") if child is not None else ""

    def heading(name):
        match = re.fullmatch(r"(?:heading|nadpis)[ _-]*([1-6])", name.strip(), re.I)
        if match:
            return "h" + match[1]
        if name.casefold() in ("title", "název"):
            return "h1"

    headings = {}
    for style in styles:
        if style.tag == w+"style" and (key := style.get(w+"styleId")):
            level = heading(key) or heading(value(style, "name"))
            if level:
                headings[key] = level

    def enabled(props, key):
        node = props.find(w+key) if props is not None else None
        return node is not None and node.get(w+"val", "1").lower() not in ("0", "false", "off", "none")

    revisions = {"ins": "ins", "moveTo": "ins", "del": "del", "moveFrom": "del"}
    containers = {"body", "sdt", "sdtContent", "customXml", "hyperlink", "smartTag", "fldSimple"}
    pieces = []
    changed = False

    def emit(node, revision=None):
        nonlocal changed
        if not node.tag.startswith(w):
            return
        kind = node.tag[len(w):]
        if kind in ("t", "delText"):
            text = escape(node.text or "", quote=False)
            if kind == "delText":
                revision = "del"
            if revision and text:
                changed = True
                text = f"<{revision}>{text}</{revision}>"
            pieces.append(text)
            return
        if kind in ("tab", "br", "cr", "noBreakHyphen", "softHyphen"):
            pieces.append({"tab": "\t", "br": "<br>", "cr": "<br>", "noBreakHyphen": "&#8209;",
                           "softHyphen": "&shy;"}[kind])
            return
        tags = []
        if kind == "p":
            props = node.find(w+"pPr")
            key = value(props, "pStyle") if props is not None else ""
            tags = [headings.get(key) or heading(key) or "p"]
        elif kind == "r":
            props = node.find(w+"rPr")
            if enabled(props, "vanish"):
                return
            tags = [tag for key, tag in (("b", "strong"), ("i", "em"), ("u", "u"), ("strike", "s"))
                    if enabled(props, key)]
        elif kind in ("tbl", "tr", "tc"):
            tags = [{"tbl": "table", "tr": "tr", "tc": "td"}[kind]]
            if kind == "tr":
                props = node.find(w+"trPr")
                if props is not None:
                    for key in ("ins", "del"):
                        if props.find(w+key) is not None:
                            revision = key
        elif kind in revisions:
            revision = revisions[kind]
        elif kind not in containers:
            return
        pieces.extend(f"<{tag}>" for tag in tags)
        start = len(pieces)
        for child in node:
            emit(child, revision)
        if kind == "p" and len(pieces) == start:
            pieces.append("<br>")
        pieces.extend(f"</{tag}>" for tag in reversed(tags))

    emit(body)
    if changed:
        pieces.insert(0, "<aside>Tracked changes <ins>Inserted</ins> <del>Deleted</del></aside>")
    result = "".join(pieces)
    if not result or len(result.encode()) > 2*1024*1024:
        raise ValueError
    return result


def docx_preview(data: bytes) -> str:
    """Render only known Word text and layout elements, using fixed markup and styles."""
    try:
        body = _word_body(*_word_parts(data))
        return ('<!doctype html><html><head><meta charset="utf-8">'
                '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
                'style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
                + _WORD_STYLE + "</head><body><main>" + body + "</main></body></html>")
    except (ValueError, OSError, EOFError, RuntimeError, OverflowError, LookupError,
            BadZipFile, struct.error, zlib.error, ET.ParseError):
        raise ValueError(workspace.UNSUPPORTED) from None
