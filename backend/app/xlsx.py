"""A small Excel (.xlsx) writer with no dependencies (Batch 11).

An .xlsx file is a zip of XML parts. This writes only what a report table needs: one or more
sheets, a bold frozen header row with a filter, column widths, and typed cells (text, number,
money, percent, date). Every text cell is an inline string, so a value such as "=HYPERLINK(...)"
is shown as text and never evaluated as a formula.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime
from typing import Any, Iterable, Optional
from xml.sax.saxutils import escape

TYPES = ("text", "number", "money", "percent", "date")
_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_BAD_SHEET = re.compile(r"[\[\]:*?/\\]")
EPOCH = date(1899, 12, 30)


def _x(s: Any) -> str:
    return escape(_ILLEGAL.sub("", str(s)), {'"': "&quot;"})


def col_letter(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def sheet_name(name: str, used: set[str]) -> str:
    base = _BAD_SHEET.sub(" ", _ILLEGAL.sub("", name or "Sheet")).strip().strip("'")[:31] or "Sheet"
    n, out = 2, base
    while out.lower() in used:
        suffix = f" ({n})"
        out = base[:31 - len(suffix)] + suffix
        n += 1
    used.add(out.lower())
    return out


# style ids in styles.xml cellXfs
_STYLE = {"text": 0, "header": 1, "number": 2, "money": 3, "percent": 4, "date": 5, "title": 6, "note": 7}

_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="2"><numFmt numFmtId="164" formatCode="&quot;$&quot;#,##0.00"/><numFmt numFmtId="165" formatCode="0.0&quot;%&quot;"/></numFmts>
<fonts count="4"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font>
<font><b/><sz val="14"/><name val="Calibri"/></font><font><i/><sz val="10"/><color rgb="FF666666"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFE8EEF5"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>
<border><left/><right/><top/><bottom style="thin"><color rgb="FF9AA8B8"/></bottom><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="8">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>
<xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _cell(ref: str, v: Any, kind: str) -> str:
    if v is None or v == "":
        return ""
    if kind == "date":
        d = v
        if isinstance(v, str):
            try:
                d = date.fromisoformat(v[:10])
            except ValueError:
                d = None
        if isinstance(d, datetime):
            d = d.date()
        if isinstance(d, date):
            return f'<c r="{ref}" s="{_STYLE["date"]}"><v>{(d - EPOCH).days}</v></c>'
        kind = "text"
    n = _num(v)
    if kind in ("number", "money", "percent") and n is not None:
        return f'<c r="{ref}" s="{_STYLE[kind]}"><v>{n:.10g}</v></c>'
    if kind == "text" and n is not None:
        return f'<c r="{ref}"><v>{n:.15g}</v></c>'
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{_x(v)}</t></is></c>'


def _width(col: dict, rows: list[list[Any]], i: int) -> float:
    longest = len(str(col["name"]))
    for r in rows[:500]:
        v = r[i] if i < len(r) else None
        if v is not None:
            longest = max(longest, len(f"{v:,.2f}") + 2 if isinstance(v, float) and col["type"] == "money" else len(str(v)))
    return min(max(longest + 2, 8), 60)


def _sheet_xml(columns: list[dict], rows: list[list[Any]], title: Optional[str], note: Optional[str]) -> str:
    out, r = [], 1
    if title:
        out.append(f'<row r="{r}"><c r="A{r}" t="inlineStr" s="{_STYLE["title"]}"><is><t>{_x(title)}</t></is></c></row>')
        r += 1
    if note:
        out.append(f'<row r="{r}"><c r="A{r}" t="inlineStr" s="{_STYLE["note"]}"><is><t>{_x(note)}</t></is></c></row>')
        r += 1
    if title or note:
        r += 1  # a blank line before the table
    head = r
    cells = "".join(f'<c r="{col_letter(i)}{r}" t="inlineStr" s="{_STYLE["header"]}"><is><t>{_x(c["name"])}</t></is></c>'
                    for i, c in enumerate(columns))
    out.append(f'<row r="{r}">{cells}</row>')
    for row in rows:
        r += 1
        cells = "".join(_cell(f"{col_letter(i)}{r}", row[i] if i < len(row) else None, c["type"])
                        for i, c in enumerate(columns))
        out.append(f'<row r="{r}">{cells}</row>')
    last = col_letter(max(len(columns) - 1, 0))
    cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{_width(c, rows, i)}" customWidth="1"/>'
                   for i, c in enumerate(columns))
    pane = (f'<sheetViews><sheetView workbookViewId="0"><pane ySplit="{head}" topLeftCell="A{head + 1}" '
            f'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>')
    filt = f'<autoFilter ref="A{head}:{last}{max(r, head)}"/>' if columns else ""
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'{pane if columns else ""}{f"<cols>{cols}</cols>" if columns else ""}'
            f'<sheetData>{"".join(out)}</sheetData>{filt}</worksheet>')


def normalise_columns(columns: Iterable[Any]) -> list[dict]:
    out = []
    for c in columns:
        if isinstance(c, str):
            out.append({"name": c, "type": "text"})
        else:
            t = c.get("type", "text")
            out.append({"name": str(c.get("name", "")), "type": t if t in TYPES else "text"})
    return out


def workbook(sheets: list[dict]) -> bytes:
    """sheets: [{"name", "columns": [str | {"name", "type"}], "rows": [[...]], "title"?, "note"?}]"""
    used: set[str] = set()
    names = [sheet_name(s.get("name", f"Sheet{i + 1}"), used) for i, s in enumerate(sheets)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
                             'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(len(sheets)))
                   + '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   '</Relationships>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{_x(n)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(names))
                   + '</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                             f'Target="worksheets/sheet{i + 1}.xml"/>' for i in range(len(sheets)))
                   + f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                   '</Relationships>')
        z.writestr("xl/styles.xml", _STYLES)
        for i, s in enumerate(sheets):
            cols = normalise_columns(s.get("columns", []))
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml",
                       _sheet_xml(cols, [list(r) for r in s.get("rows", [])], s.get("title"), s.get("note")))
    return buf.getvalue()
