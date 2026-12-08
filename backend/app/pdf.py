"""A small PDF writer with no dependencies (Batch 11), for the monthly leadership report.

It draws text in the two standard fonts every PDF reader has (Helvetica and Helvetica-Bold, so
nothing is embedded), filled rectangles and lines, on US Letter pages. Coordinates are in points
from the TOP-left corner. Text is encoded as WinAnsi (Windows-1252); characters outside it are
replaced with close ASCII equivalents.
"""
from __future__ import annotations

import zlib
from typing import Optional

PAGE_W, PAGE_H = 612.0, 792.0  # US Letter

# Helvetica advance widths (per 1000 units of font size) for WinAnsi 32..126, from the standard AFM.
_HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
         556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
         1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
         667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
         333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
         556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]
_HELV_BOLD = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
              556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
              975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
              667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
              333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
              611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584]
_EXTRA = {0x96: 556, 0x97: 1000, 0xB7: 278, 0x95: 350, 0x92: 222, 0x93: 333, 0x94: 333, 0xD7: 584, 0xB1: 584}
_SUBST = {"→": "->", "←": "<-", "≥": ">=", "≤": "<=", "≈": "~", "−": "-",
          "…": "...", " ": " ", " ": " ", " ": " "}


def winansi(s: str) -> bytes:
    for a, b in _SUBST.items():
        s = s.replace(a, b)
    return s.encode("cp1252", errors="replace")


def text_width(s: str, size: float, bold: bool = False) -> float:
    table = _HELV_BOLD if bold else _HELV
    w = 0
    for b in winansi(s):
        w += table[b - 32] if 32 <= b <= 126 else _EXTRA.get(b, 556)
    return w * size / 1000


def wrap(s: str, width: float, size: float, bold: bool = False) -> list[str]:
    lines: list[str] = []
    for para in str(s).split("\n"):
        cur = ""
        for word in para.split(" "):
            trial = f"{cur} {word}" if cur else word
            if text_width(trial, size, bold) <= width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def fit(s: str, width: float, size: float, bold: bool = False) -> str:
    """Cut a string to the width, ending with '...' when it was cut."""
    s = str(s)
    if text_width(s, size, bold) <= width:
        return s
    while s and text_width(s + "...", size, bold) > width:
        s = s[:-1]
    return s.rstrip() + "..."


def _esc(b: bytes) -> bytes:
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _rgb(color: str) -> str:
    c = color.lstrip("#")
    return " ".join(f"{int(c[i:i + 2], 16) / 255:.3f}" for i in (0, 2, 4))


class Doc:
    def __init__(self, title: str = "", author: str = ""):
        self.title, self.author = title, author
        self.pages: list[list[bytes]] = []
        self.new_page()

    def new_page(self) -> None:
        self.pages.append([])

    @property
    def _ops(self) -> list[bytes]:
        return self.pages[-1]

    def text(self, x: float, y: float, s: str, size: float = 10, bold: bool = False, color: str = "#1f2933",
             align: str = "left") -> None:
        """y is the top of the text line."""
        if align != "left":
            w = text_width(s, size, bold)
            x = x - w if align == "right" else x - w / 2
        base = PAGE_H - y - size * 0.8
        self._ops.append(b"BT /%s %.2f Tf %s rg %.2f %.2f Td (%s) Tj ET" % (
            b"F2" if bold else b"F1", size, _rgb(color).encode(), x, base, _esc(winansi(str(s)))))

    def rect(self, x: float, y: float, w: float, h: float, fill: Optional[str] = None, stroke: Optional[str] = None,
             line_width: float = 0.5) -> None:
        ops = []
        if fill:
            ops.append(f"{_rgb(fill)} rg")
        if stroke:
            ops.append(f"{_rgb(stroke)} RG {line_width:.2f} w")
        op = "B" if fill and stroke else "f" if fill else "S"
        ops.append(f"{x:.2f} {PAGE_H - y - h:.2f} {w:.2f} {h:.2f} re {op}")
        self._ops.append(" ".join(ops).encode())

    def line(self, x1: float, y1: float, x2: float, y2: float, color: str = "#c9d2dc", width: float = 0.5) -> None:
        self._ops.append(f"{_rgb(color)} RG {width:.2f} w {x1:.2f} {PAGE_H - y1:.2f} m {x2:.2f} {PAGE_H - y2:.2f} l S".encode())

    def paragraph(self, x: float, y: float, s: str, width: float, size: float = 10, bold: bool = False,
                  color: str = "#1f2933", leading: float = 1.35) -> float:
        """Wrapped text; returns the y below it."""
        for ln in wrap(s, width, size, bold):
            self.text(x, y, ln, size, bold, color)
            y += size * leading
        return y

    def render(self) -> bytes:
        objs: list[bytes] = []

        def add(b: bytes) -> int:
            objs.append(b)
            return len(objs)

        catalog = add(b"")  # filled in below
        pages_id = add(b"")
        f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        f2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        kids = []
        for ops in self.pages:
            data = zlib.compress(b"\n".join(ops))
            content = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n%s\nendstream" % (len(data), data))
            kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
                            b"/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> >>"
                            % (pages_id, PAGE_W, PAGE_H, content, f1, f2)))
        objs[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
        objs[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
            b" ".join(b"%d 0 R" % k for k in kids), len(kids))
        info = add(b"<< /Title (%s) /Author (%s) /Producer (Supplier Risk App) >>" % (
            _esc(winansi(self.title)), _esc(winansi(self.author))))

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, b in enumerate(objs, start=1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % i + b + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
        out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
            len(objs) + 1, catalog, info, xref)
        return bytes(out)
