"""Read an Excel (.xlsx) upload into CSV text for the importer (Batch 12). No dependencies.

Only what an import needs: one sheet (the one named like the import, e.g. "po_lines", else the
first), cell values as text. Dates and times stored as Excel serial numbers are written as
2026-12-05 and 14:30 when the cell has a date or time format; formulas give their saved result.

Untrusted files: the zip's uncompressed size is capped (no zip bombs), and XML with a DOCTYPE
or entity declarations is refused (no entity-expansion attacks).
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
import zlib
from datetime import date, timedelta
from xml.etree import ElementTree as ET

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_UNCOMPRESSED = 64 * 1024 * 1024
EPOCH = date(1899, 12, 30)
DATE_IDS = set(range(14, 18)) | {22, 27, 30, 36, 50, 57}
TIME_IDS = {18, 19, 20, 21, 45, 46, 47}


class XlsxError(ValueError):
    pass


def _xml(z: zipfile.ZipFile, name: str):
    try:
        data = z.read(name)
    except KeyError:
        return None
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, NotImplementedError) as e:
        raise XlsxError(f"The Excel file is damaged ({name}: {e}).")
    head = data[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in data.upper():
        raise XlsxError("The file contains XML features that are not allowed (DOCTYPE or ENTITY).")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise XlsxError(f"The Excel file is damaged ({name}: {e}).")


def _col(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def _fmt_kind(code: str) -> str:
    """'date', 'time' or '' for a custom number format code."""
    c = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code).lower()
    if any(x in c for x in ("y", "d")) or ("m" in c and "h" not in c and "s" not in c):
        return "date"
    if "h" in c or "s" in c:
        return "time"
    return ""


def _styles(z: zipfile.ZipFile) -> list[str]:
    root = _xml(z, "xl/styles.xml")
    if root is None:
        return []
    custom = {}
    fmts = root.find(f"{NS}numFmts")
    if fmts is not None:
        for f in fmts.findall(f"{NS}numFmt"):
            custom[int(f.get("numFmtId", "0"))] = _fmt_kind(f.get("formatCode", ""))
    out = []
    xfs = root.find(f"{NS}cellXfs")
    for xf in (xfs.findall(f"{NS}xf") if xfs is not None else []):
        i = int(xf.get("numFmtId", "0"))
        out.append("date" if i in DATE_IDS else "time" if i in TIME_IDS else custom.get(i, ""))
    return out


def _shared(z: zipfile.ZipFile) -> list[str]:
    root = _xml(z, "xl/sharedStrings.xml")
    if root is None:
        return []
    return ["".join(t.text or "" for t in si.iter(f"{NS}t")) for si in root.findall(f"{NS}si")]


def _number(v: str) -> str:
    try:
        f = float(v)
    except ValueError:
        return v
    return str(int(f)) if f.is_integer() and abs(f) < 1e15 else repr(f)


def _value(c, shared: list[str], kinds: list[str]) -> str:
    t = c.get("t", "n")
    if t == "inlineStr":
        return "".join(x.text or "" for x in c.iter(f"{NS}t"))
    v = c.find(f"{NS}v")
    raw = v.text if v is not None and v.text is not None else ""
    if t == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            raise XlsxError("The Excel file refers to a text value that is missing.")
    if t == "b":
        return "true" if raw == "1" else "false"
    if t in ("str", "e"):
        return raw
    if raw == "":
        return ""
    s = int(c.get("s", "0"))
    kind = kinds[s] if s < len(kinds) else ""
    try:
        f = float(raw)
    except ValueError:
        return raw
    if kind == "date":
        d = EPOCH + timedelta(days=int(f))
        frac = f - int(f)
        if frac > 1e-9:
            mins = round(frac * 24 * 60)
            return f"{d.isoformat()} {mins // 60:02d}:{mins % 60:02d}"
        return d.isoformat()
    if kind == "time":
        mins = round((f - int(f)) * 24 * 60)
        return f"{(mins // 60) % 24:02d}:{mins % 60:02d}"
    return _number(raw)


def sheet_names(data: bytes) -> list[str]:
    with _open(data) as z:
        return [n for n, _ in _sheets(z)]


def _open(data: bytes) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise XlsxError("This is not an Excel .xlsx file (older .xls files are not supported: save as .xlsx or CSV).")
    if sum(i.file_size for i in z.infolist()) > MAX_UNCOMPRESSED:
        raise XlsxError("The Excel file is too large once unpacked.")
    return z


def _sheets(z: zipfile.ZipFile) -> list[tuple[str, str]]:
    wb = _xml(z, "xl/workbook.xml")
    rels = _xml(z, "xl/_rels/workbook.xml.rels")
    if wb is None or rels is None:
        raise XlsxError("This is not an Excel workbook.")
    targets = {r.get("Id"): r.get("Target", "") for r in rels.findall(f"{PKG}Relationship")}
    out = []
    for s in wb.iter(f"{NS}sheet"):
        t = targets.get(s.get(f"{RNS}id"), "")
        t = t.lstrip("/") if t.startswith("/") else "xl/" + t
        out.append((s.get("name", ""), t))
    return out


def to_csv(data: bytes, prefer: str = "") -> tuple[str, str]:
    """(csv text, sheet name used)."""
    with _open(data) as z:
        sheets = _sheets(z)
        if not sheets:
            raise XlsxError("The workbook has no sheets.")
        name, path = next(((n, p) for n, p in sheets if n.strip().lower() == prefer.lower()), sheets[0])
        root = _xml(z, path)
        if root is None:
            raise XlsxError(f"Sheet {name} is missing from the file.")
        shared, kinds = _shared(z), _styles(z)
        rows: list[list[str]] = []
        for r in root.iter(f"{NS}row"):
            cells: dict[int, str] = {}
            for i, c in enumerate(r.findall(f"{NS}c")):
                ref = c.get("r")
                cells[_col(ref) if ref else i] = _value(c, shared, kinds)
            if not cells:
                rows.append([])
                continue
            width = max(cells) + 1
            rows.append([cells.get(i, "") for i in range(width)])
    while rows and not any(x.strip() for x in rows[-1]):
        rows.pop()
    while rows and not any(x.strip() for x in rows[0]):
        rows.pop(0)
    if not rows:
        raise XlsxError(f"Sheet {name} is empty.")
    width = len(rows[0])
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for row in rows:
        w.writerow((row + [""] * width)[:max(width, len(row))])
    return buf.getvalue(), name
