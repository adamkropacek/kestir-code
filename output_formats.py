"""Editable local outputs. Only the standard library is needed in the app.

User input goes into text nodes only. All part names, relationships and styles
are internal constants, independent of the output's eventual location.
"""

import csv
import io
import posixpath
import re
import unicodedata
import zipfile
from html import escape
from itertools import chain

EXTENSIONS = {"page": ".md", "document": ".docx", "presentation": ".pptx",
              "spreadsheet": ".xlsx", "site": ".html"}

_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_NS = "http://schemas.openxmlformats.org"
_REL = _NS + "/officeDocument/2006/relationships"
_PKG = _NS + "/package/2006"
_MIME = "application/vnd.openxmlformats-officedocument."


def render(kind: str, title: str, content: str) -> bytes:
    """Return a whole file or a fixed, safe error. Filename checks live in the caller."""
    if not isinstance(kind, str) or kind not in EXTENSIONS:
        raise ValueError("Choose a supported file type.")
    if not isinstance(title, str) or not title.strip() or re.search(r"[\r\n\t]", title):
        raise ValueError("Enter a title on one line.")
    if not isinstance(content, str):
        raise ValueError("Enter the content as text.")
    if _INVALID_XML.search(title) or _INVALID_XML.search(content):
        raise ValueError("Remove unsupported control characters from the title or content.")
    writers = {"page": _page, "document": _document, "presentation": _presentation,
               "spreadsheet": _spreadsheet, "site": _site}
    return writers[kind](title, content.replace("\r\n", "\n").replace("\r", "\n"))


def _page(title, content):
    # Keep headings, lists and emphasis usable, without embedding HTML, images,
    # Markdown links, reference definitions or automatic web/email links.
    def safe(text):
        text = re.sub(r"&(?=#?\w+;)|<|\[", lambda m: f"&#{ord(m[0])};", text)
        return re.sub(r"(?i)(?<=https):|(?<=http):|(?<=ftp):|(?<=www)\.|(?<=\w)@",
                      lambda m: f"&#{ord(m[0])};", text)

    return (f"# {safe(title)}\n\n" + safe(content) + ("\n" if content and not content.endswith("\n") else "")).encode()


def _site(title, content):
    title = escape(title, quote=False)
    return f"""<!doctype html>
<html lang="und">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{title}</title>
<style>
* {{box-sizing:border-box}}
body {{margin:0;background:#fff;color:#1c2938;font:1.125rem/1.65 system-ui,sans-serif}}
main {{max-width:43rem;margin:auto;padding:clamp(2rem,10vh,6rem) 1.4rem;overflow-wrap:anywhere}}
h1 {{font-size:clamp(2rem,5vw,3rem);line-height:1.14;letter-spacing:-.03em;margin:0 0 .85em;text-wrap:balance}}
article {{white-space:pre-wrap;tab-size:4}}
</style>
</head>
<body><main><h1 dir="auto">{title}</h1><article dir="auto">{escape(content, quote=False)}</article></main></body>
</html>
""".encode()


def _office(title, main, parts, links):
    """Package XML parts and assign rIds in the order used by each source."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        types = [f'<Types xmlns="{_PKG}/content-types">',
                 '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
                 '<Default Extension="xml" ContentType="application/xml"/>',
                 '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>']
        archive.writestr("docProps/core.xml",
                         f'<cp:coreProperties xmlns:cp="{_PKG}/metadata/core-properties" '
                         f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{escape(title)}</dc:title></cp:coreProperties>')
        for path, (kind, xml) in parts.items():
            types.append(f'<Override PartName="/{path}" ContentType="{_MIME}{kind}+xml"/>')
            archive.writestr(path, xml)
        archive.writestr("[Content_Types].xml", "".join(types) + "</Types>")
        links[""] = [("officeDocument", main), ("metadata/core-properties", "docProps/core.xml")]
        for source, targets in links.items():
            folder, name = posixpath.split(source)
            rels = [f'<Relationships xmlns="{_PKG}/relationships">']
            for i, (kind, target) in enumerate(targets, 1):
                prefix = _PKG + "/relationships" if kind == "metadata/core-properties" else _REL
                relative = posixpath.relpath("/" + target, "/" + folder)
                rels.append(f'<Relationship Id="rId{i}" Type="{prefix}/{kind}" Target="{relative}"/>')
            path = posixpath.join(folder, "_rels", name + ".rels")
            archive.writestr(path, "".join(rels) + "</Relationships>")
    return output.getvalue()


def _document(title, content):
    w = _NS + "/wordprocessingml/2006/main"
    main, styles = "word/document.xml", "word/styles.xml"
    style_xml = f"""<w:styles xmlns:w="{w}">
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/>
<w:pPr><w:spacing w:after="120" w:line="300" w:lineRule="auto"/></w:pPr>
<w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:color w:val="24364A"/><w:sz w:val="24"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/>
<w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:after="320"/></w:pPr>
<w:rPr><w:b/><w:color w:val="142D46"/><w:sz w:val="52"/></w:rPr></w:style></w:styles>"""
    body = [f'<w:document xmlns:w="{w}"><w:body>',
            f'<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:t>{escape(title)}</w:t></w:r></w:p>']
    for line in content.split("\n"):
        text = escape(line).replace("\t", '</w:t><w:tab/><w:t xml:space="preserve">')
        body.append(f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>')
    body.append('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
                'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr></w:body></w:document>')
    return _office(title, main, {main: ("wordprocessingml.document.main", "".join(body)),
                                 styles: ("wordprocessingml.styles", style_xml)},
                   {main: [("styles", styles)]})


def _column(number):
    name = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _cell_text(value):
    # Excel interprets _xHHHH_ as a character escape. Split such literals
    # across text runs so both Excel and readers without Xstring decoding
    # see the original text. Excel needs xml:space only for edge whitespace.
    def text(part):
        space = ' xml:space="preserve"' if part.strip() != part else ""
        return f"<t{space}>{escape(part)}</t>"

    pieces = re.split(r"(?<=_)(?=x[\da-fA-F]{4}_)", value)
    if len(pieces) == 1:
        return text(value)
    return "".join(f"<r>{text(part)}</r>" for part in pieces)


def _spreadsheet(title, content):
    x = _NS + "/spreadsheetml/2006/main"
    main, sheet, styles = "xl/workbook.xml", "xl/worksheets/sheet1.xml", "xl/styles.xml"
    workbook = (f'<workbook xmlns="{x}" xmlns:r="{_REL}"><sheets>'
                '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
    # Explicit string cells preserve IDs with leading zeros and never evaluate pasted formulas.
    rows, widths = [], {}
    try:
        reader = csv.reader(io.StringIO(content), dialect="excel-tab", strict=True)
        for row, values in enumerate(reader, 1):
            if row > 1_048_576 or len(values) > 16_384:
                raise ValueError("A sheet can contain up to 1,048,576 rows and 16,384 columns.")
            rows.append(f'<row r="{row}">')
            for col, value in enumerate(values, 1):
                if len(value.encode("utf-16-le")) > 2 * 32_767:
                    raise ValueError("Shorten each spreadsheet cell to 32,767 characters or fewer.")
                if value.count("\n") > 253:
                    raise ValueError("Use no more than 253 line breaks per spreadsheet cell.")
                widths[col] = max(widths.get(col, 14), min(56, len(value) + 3))
                ref = _column(col) + str(row)
                rows.append(f'<c r="{ref}" t="inlineStr" s="1"><is>{_cell_text(value)}</is></c>')
            rows.append("</row>")
    except csv.Error as error:
        if "field larger" in str(error):
            raise ValueError("Shorten each spreadsheet cell to 32,767 characters or fewer.") from None
        raise ValueError("Check the quotation marks in the pasted tab-separated data.") from None
    cols = "".join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>' for i, width in widths.items())
    worksheet = (f'<worksheet xmlns="{x}">' + (f"<cols>{cols}</cols>" if cols else "")
                 + "<sheetData>" + "".join(rows) + "</sheetData></worksheet>")
    style_xml = f"""<styleSheet xmlns="{x}">
<fonts count="1"><font><name val="Calibri"/><sz val="11"/></font></fonts>
<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>
<borders count="1"><border/></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1">
<alignment vertical="top" wrapText="1"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>"""
    return _office(title, main, {main: ("spreadsheetml.sheet.main", workbook),
                                 sheet: ("spreadsheetml.worksheet", worksheet),
                                 styles: ("spreadsheetml.styles", style_xml)},
                   {main: [("worksheet", sheet), ("styles", styles)]})


_PPT_NS = (f'xmlns:p="{_NS}/presentationml/2006/main" xmlns:a="{_NS}/drawingml/2006/main" '
           f'xmlns:r="{_REL}"')
_GROUP = ('<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
          '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
          '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>')


def _theme():
    # A reusable theme, including the three fill, line and effect styles used by Office.
    colors = {"dk1": "172B42", "lt1": "FFFFFF", "dk2": "314B61", "lt2": "F0F5F8",
              "accent1": "10665C", "accent2": "31599A", "accent3": "8F522D", "accent4": "93445B",
              "accent5": "645589", "accent6": "607525", "hlink": "195BA1", "folHlink": "664783"}
    palette = "".join(f'<a:{k}><a:srgbClr val="{v}"/></a:{k}>' for k, v in colors.items())
    font = '<a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/>'
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    lines = "".join(f'<a:ln w="{w}">{fill}<a:prstDash val="solid"/></a:ln>' for w in (9525, 19050, 28575))
    effect = "<a:effectStyle><a:effectLst/></a:effectStyle>"
    return f"""<a:theme xmlns:a="{_NS}/drawingml/2006/main" name="Paper"><a:themeElements>
<a:clrScheme name="Paper">{palette}</a:clrScheme>
<a:fontScheme name="Calibri"><a:majorFont>{font}</a:majorFont><a:minorFont>{font}</a:minorFont></a:fontScheme>
<a:fmtScheme name="Paper"><a:fillStyleLst>{fill*3}</a:fillStyleLst><a:lnStyleLst>{lines}</a:lnStyleLst>
<a:effectStyleLst>{effect*3}</a:effectStyleLst><a:bgFillStyleLst>{fill*3}</a:bgFillStyleLst></a:fmtScheme>
</a:themeElements></a:theme>"""


def _wrapped(line):
    """Estimate wrapping conservatively, keeping every original character."""
    start = 0
    while start < len(line):
        end, width = start, 0
        while end < len(line):
            char = line[end]
            size = 8 if char == "\t" else 2 if unicodedata.east_asian_width(char) in "WF" else 1
            if width + size > 52:
                break
            width += size
            end += 1
        if end < len(line):
            boundary = line.rfind(" ", (start + end) // 2, end)
            if boundary >= 0:
                end = boundary + 1
        yield line[start:end]
        start = end


def _slides(content):
    # A blank line starts a new slide. Keep automatic wraps within editable
    # paragraphs and start a continuation slide before the text box fills up.
    paragraphs, rows = [], 0
    for line in content.split("\n"):
        if not line.strip():
            if paragraphs:
                yield paragraphs
                paragraphs, rows = [], 0
            continue
        for index, chunk in enumerate(_wrapped(line)):
            if rows == 8:
                yield paragraphs
                paragraphs, rows = [], 0
            if not paragraphs or index == 0:
                paragraphs.append(chunk)
            else:
                paragraphs[-1] += chunk
            rows += 1
    if paragraphs:
        yield paragraphs


def _slide(paragraphs, cover=False):
    bg, ink = ("172B42", "FFFFFF") if cover else ("FFFFFF", "172B42")
    runs = []
    for i, line in enumerate(paragraphs):
        heading = i == 0 and len(line) <= 52
        size = (4200 if len(line) <= 36 else 3200) if cover else (3000 if heading else 2200)
        if cover and len(line) > 80:
            size = 2600
        color = "10665C" if heading and len(paragraphs) > 1 else ink
        after = 1200 if heading else 400
        runs.append(f'<a:p><a:pPr><a:spcAft><a:spcPts val="{after}"/></a:spcAft></a:pPr>'
                    f'<a:r><a:rPr sz="{size}" b="{int(cover or heading)}">'
                    f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill><a:latin typeface="Calibri"/>'
                    f'</a:rPr><a:t>{escape(line)}</a:t></a:r></a:p>')
    return f"""<p:sld {_PPT_NS}><p:cSld>
<p:bg><p:bgPr><a:solidFill><a:srgbClr val="{bg}"/></a:solidFill></p:bgPr></p:bg>
<p:spTree>{_GROUP}<p:sp><p:nvSpPr><p:cNvPr id="2" name="Text"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>
<p:spPr><a:xfrm><a:off x="914400" y="609600"/><a:ext cx="10363200" cy="5638800"/></a:xfrm>
<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>
<p:txBody><a:bodyPr wrap="square" anchor="ctr" lIns="0" rIns="0" tIns="0" bIns="0"><a:normAutofit/></a:bodyPr>
<a:lstStyle/>{''.join(runs)}</p:txBody></p:sp></p:spTree></p:cSld>
<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"""


def _presentation(title, content):
    main, theme = "ppt/presentation.xml", "ppt/theme/theme1.xml"
    master, layout = "ppt/slideMasters/slideMaster1.xml", "ppt/slideLayouts/slideLayout1.xml"
    master_xml = f"""<p:sldMaster {_PPT_NS}><p:cSld><p:spTree>{_GROUP}</p:spTree></p:cSld>
<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2"
accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>"""
    layout_xml = f"""<p:sldLayout {_PPT_NS} type="blank" preserve="1">
<p:cSld name="Blank"><p:spTree>{_GROUP}</p:spTree></p:cSld>
<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"""
    parts = {theme: ("theme", _theme()), master: ("presentationml.slideMaster", master_xml),
             layout: ("presentationml.slideLayout", layout_xml)}
    links = {main: [("slideMaster", master)], master: [("slideLayout", layout), ("theme", theme)],
             layout: [("slideMaster", master)]}
    ids = []
    for i, paragraphs in enumerate(chain([[title]], _slides(content)), 1):
        if i > 1000:
            raise ValueError("Shorten the presentation to 1,000 slides or fewer, including the title.")
        path = f"ppt/slides/slide{i}.xml"
        parts[path] = ("presentationml.slide", _slide(paragraphs, cover=(i == 1)))
        links[main].append(("slide", path))
        links[path] = [("slideLayout", layout)]
        ids.append(f'<p:sldId id="{255+i}" r:id="rId{i+1}"/>')
    parts[main] = ("presentationml.presentation.main", f"""<p:presentation {_PPT_NS}>
<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>
<p:sldIdLst>{''.join(ids)}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000" type="screen16x9"/>
<p:notesSz cx="6858000" cy="9144000"/></p:presentation>""")
    return _office(title, main, parts, links)
