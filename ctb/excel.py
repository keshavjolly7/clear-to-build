"""Reads and writes .xlsx files with nothing but the standard library, so it also runs inside a web page.

An .xlsx file is a zip of XML files. Only cell values are read: no formulas are run and no macros are opened.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

MAX_FILE = 10_000_000            # bytes, as uploaded
MAX_UNPACKED = 80_000_000
MAX_ROWS, MAX_COLS = 50_000, 60


class ExcelError(ValueError):
    """The file cannot be read. The message is written for the person who chose it."""


def _tag(e):
    return e.tag.rsplit("}", 1)[-1]


def _text(e):
    """Text of a shared or inline string, leaving out phonetic guides."""
    out = []
    for c in e:
        if _tag(c) == "t":
            out.append(c.text or "")
        elif _tag(c) == "r":
            out += [t.text or "" for t in c if _tag(t) == "t"]
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m[1], 16)), "".join(out))


def _column(ref):
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + ord(ch.upper()) - 64
    return n - 1


def read(data: bytes):
    """Returns ({sheet name: [(row number, [cells])]}, dates start in 1904?). Cells are str, int, float, bool or None."""
    if len(data) > MAX_FILE:
        raise ExcelError(f"The file is {len(data) / 1e6:.0f} MB. The limit is {MAX_FILE // 1_000_000} MB.")
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ExcelError("This is an older .xls file or it has a password. In Excel, remove the password and save it as an Excel Workbook (.xlsx).")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = {n.lower().lstrip("/"): n for n in z.namelist()}
        if "xl/workbook.xml" not in names:
            raise ExcelError("This isn’t an Excel workbook. Save it from Excel as an Excel Workbook (.xlsx).")
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise ExcelError("The workbook is too large to open here. Remove sheets that aren’t needed.")

        def part(name):
            return ET.fromstring(z.read(names[name.lower()]))

        book, rels = part("xl/workbook.xml"), {r.get("Id"): r.get("Target") for r in part("xl/_rels/workbook.xml.rels")}
        strings = [_text(si) for si in part("xl/sharedStrings.xml")] if "xl/sharedstrings.xml" in names else []
        props = next((e for e in book if _tag(e) == "workbookPr"), None)
        old_dates = props is not None and props.get("date1904") in ("1", "true")
        out = {}
        for sheet in next(e for e in book if _tag(e) == "sheets"):
            rid = next((v for k, v in sheet.attrib.items() if k.rsplit("}", 1)[-1] == "id"), None)
            target = (rels.get(rid) or "").lstrip("/")
            target = target if target.lower().startswith("xl/") else "xl/" + target
            if "/worksheets/" in target.lower() and target.lower() in names:       # skips chart sheets
                out[sheet.get("name", "")] = _rows(z.open(names[target.lower()]), strings, sheet.get("name", ""))
        return out, old_dates
    except ExcelError:
        raise
    except (zipfile.BadZipFile, ET.ParseError, KeyError, StopIteration, IndexError, ValueError, EOFError, OSError, RuntimeError, NotImplementedError) as e:
        raise ExcelError("This file couldn’t be opened. Save it from Excel as an Excel Workbook (.xlsx).") from e


def _rows(stream, strings, sheet):
    rows, last = [], 0
    for _, e in ET.iterparse(stream):
        if _tag(e) != "row":
            continue
        last = int(e.get("r") or last + 1)
        cells, at = [], -1
        for c in e:
            at = _column(c.get("r")) if c.get("r") else at + 1
            if at >= MAX_COLS:
                break
            kind, value = c.get("t", "n"), None
            for x in c:
                if _tag(x) == "is":
                    value = _text(x)
                elif _tag(x) == "v" and x.text is not None:
                    value = x.text
            if value is not None:
                if kind == "s":
                    value = strings[int(value)]
                elif kind == "b":
                    value = value == "1"
                elif kind == "n":
                    n = float(value)
                    value = int(n) if n.is_integer() and abs(n) < 1e15 else n
            cells += [None] * (at + 1 - len(cells))
            cells[at] = value
        if any(v is not None and str(v).strip() for v in cells):
            rows.append((last, cells))
            if len(rows) > MAX_ROWS:
                raise ExcelError(f"The sheet {sheet} has more than {MAX_ROWS:,} rows.")
        e.clear()
    return rows


def serial(day: dt.date):
    return (day - dt.date(1899, 12, 30)).days


# ---------------------------------------------------------------- writing
FORMATS = {None: 0, "head": 1, "date": 2, "money": 3, "bold": 4, "wrap": 5, "percent": 6, "title": 7, "input": 8, "input_date": 9, "input_percent": 10}
STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="2"><numFmt numFmtId="164" formatCode="ddd\\,\\ mmm\\ d\\,\\ yyyy"/><numFmt numFmtId="165" formatCode="&quot;$&quot;#,##0"/></numFmts>
<fonts count="4"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="16"/><name val="Calibri"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF2B3A44"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFFDF0C4"/></patternFill></fill></fills>
<borders count="1"><border/></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="11">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top"/></xf>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1"><alignment horizontal="left" vertical="top"/></xf>
<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1"><alignment vertical="top"/></xf>
<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment vertical="top"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="9" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1"><alignment vertical="top"/></xf>
<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="0" fontId="0" fillId="3" borderId="0" xfId="0" applyFill="1" applyAlignment="1"><alignment horizontal="right" vertical="top"/></xf>
<xf numFmtId="164" fontId="0" fillId="3" borderId="0" xfId="0" applyNumberFormat="1" applyFill="1" applyAlignment="1"><alignment horizontal="right" vertical="top"/></xf>
<xf numFmtId="9" fontId="0" fillId="3" borderId="0" xfId="0" applyNumberFormat="1" applyFill="1" applyAlignment="1"><alignment horizontal="right" vertical="top"/></xf>
</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>"""


def _name(i):
    return (chr(64 + i // 26) if i >= 26 else "") + chr(65 + i % 26)


def _cell(ref, v, style):
    if v is None or v == "":
        return f'<c r="{ref}" s="{style}"/>' if style else ""
    if isinstance(v, dt.date):
        v = serial(v)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f'<c r="{ref}" s="{style}"><v>{v!r}</v></c>'
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]", "", str(v))[:32000]
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(clean)}</t></is></c>'       # text, never a formula


def write(sheets) -> bytes:
    """sheets: [(name, [column widths], rows)]. A row is a list of cells. A cell is a value or (value, format)."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        def put(name, text):
            z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), text.encode("utf-8"), zipfile.ZIP_DEFLATED)      # same input, same bytes

        xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        kind = "application/vnd.openxmlformats-officedocument.spreadsheetml."
        put("[Content_Types].xml", xml + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{kind}sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="{kind}styles+xml"/>'
            + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{kind}worksheet+xml"/>' for i in range(1, len(sheets) + 1)) + "</Types>")
        put("_rels/.rels", xml + f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        put("xl/workbook.xml", xml + f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>' + "".join(f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>' for i, (n, *_) in enumerate(sheets, 1)) + "</sheets></workbook>")
        put("xl/_rels/workbook.xml.rels", xml + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(f'<Relationship Id="rId{i}" Type="{rel}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1))
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="{rel}/styles" Target="styles.xml"/></Relationships>')
        put("xl/styles.xml", STYLES)
        for i, (_, widths, rows) in enumerate(sheets, 1):
            heads = [n for n, r in enumerate(rows, 1) if any(isinstance(c, tuple) and c[1] == "head" for c in r)]
            freeze = f'<pane ySplit="{heads[0]}" topLeftCell="A{heads[0] + 1}" activePane="bottomLeft" state="frozen"/>' if len(heads) == 1 and heads[0] < 8 else ""
            body = []
            for n, row in enumerate(rows, 1):
                cells = [c if isinstance(c, tuple) else (c, None) for c in row]
                body.append(f'<row r="{n}">' + "".join(_cell(f"{_name(k)}{n}", v, FORMATS[f]) for k, (v, f) in enumerate(cells)) + "</row>")
            put(f"xl/worksheets/sheet{i}.xml", xml + f'<worksheet xmlns="{main}"><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr><sheetViews><sheetView workbookViewId="0"{" tabSelected=" + chr(34) + "1" + chr(34) if i == 1 else ""}>{freeze}</sheetView></sheetViews><cols>'
                + "".join(f'<col min="{k}" max="{k}" width="{w}" customWidth="1"/>' for k, w in enumerate(widths, 1)) + f'</cols><sheetData>{"".join(body)}</sheetData><pageSetup orientation="landscape" fitToHeight="0"/></worksheet>')
    return out.getvalue()
