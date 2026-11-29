"""Minimal PDF writer (no third-party packages, works offline).

A4 pages, the built-in Helvetica fonts (WinAnsi), text, lines, rectangles, polylines and simple tables. Used by Ask DrillBit Twin
to write reports. Output is plain PDF 1.4 that opens in any PDF viewer and prints normally.
"""
import zlib
from typing import Any, Dict, List, Optional, Sequence, Tuple

A4 = (595.28, 841.89)

_HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556,
         278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667,
         611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833,
         556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]
_HELVB = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556,
          333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667,
          611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889,
          611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584]
_SUBST = {"–": "-", "—": "-", "›": ">", "‹": "<", "→": "->", "←": "<-", "≥": ">=", "≤": "<=", "÷": "/", "×": "x", "…": "...", "≈": "~",
          "‘": "'", "’": "'", "“": '"', "”": '"', "•": "-", "Δ": "d", " ": " ", " ": " ", " ": " "}

Color = Tuple[float, float, float]


def hexc(h: str) -> Color:
    h = h.lstrip("#")
    return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255)


def clean(s: Any) -> str:
    s = "" if s is None else str(s)
    return "".join(_SUBST.get(ch, ch) for ch in s)


def text_width(s: str, size: float, bold: bool = False) -> float:
    w = _HELVB if bold else _HELV
    return sum((w[ord(c) - 32] if 32 <= ord(c) <= 126 else 556) for c in clean(s)) * size / 1000.0


def fit(s: Any, size: float, width: float, bold: bool = False) -> str:
    s = clean(s)
    if text_width(s, size, bold) <= width:
        return s
    while s and text_width(s + "...", size, bold) > width:
        s = s[:-1]
    return s + "..." if s else ""


def wrap(s: Any, size: float, width: float, bold: bool = False) -> List[str]:
    out: List[str] = []
    for para in clean(s).split("\n"):
        line = ""
        for word in para.split(" "):
            cand = (line + " " + word).strip()
            if text_width(cand, size, bold) <= width or not line:
                line = cand
            else:
                out.append(line)
                line = word
        out.append(line)
    return out


def _esc(s: str) -> bytes:
    b = clean(s).encode("cp1252", "replace")
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class Page:
    def __init__(self, size=A4):
        self.w, self.h = size
        self.ops: List[bytes] = []

    def _c(self, c: Color, stroke=False) -> bytes:
        return ("%.3f %.3f %.3f %s" % (c[0], c[1], c[2], "RG" if stroke else "rg")).encode()

    # y is measured from the TOP of the page (easier layout); converted here
    def text(self, x: float, y: float, s: Any, size: float = 9, bold: bool = False, color: Color = (0.1, 0.12, 0.16), align: str = "left"):
        s = clean(s)
        if align != "left":
            tw = text_width(s, size, bold)
            x = x - tw if align == "right" else x - tw / 2
        self.ops.append(b"BT " + self._c(color) + (" /F%d %.2f Tf %.2f %.2f Td (" % (2 if bold else 1, size, x, self.h - y)).encode() + _esc(s) + b") Tj ET")

    def rect(self, x: float, y: float, w: float, h: float, fill: Optional[Color] = None, stroke: Optional[Color] = None, lw: float = 0.6):
        parts = [b"q"]
        if fill:
            parts.append(self._c(fill))
        if stroke:
            parts.append(self._c(stroke, True) + (" %.2f w" % lw).encode())
        op = b"B" if (fill and stroke) else (b"f" if fill else b"S")
        parts.append(("%.2f %.2f %.2f %.2f re " % (x, self.h - y - h, w, h)).encode() + op)
        parts.append(b"Q")
        self.ops.append(b" ".join(parts))

    def line(self, x1, y1, x2, y2, color: Color = (0.7, 0.72, 0.76), lw: float = 0.6, dash: Optional[Sequence[float]] = None):
        d = ("[%s] 0 d " % " ".join("%.1f" % v for v in dash)).encode() if dash else b""
        self.ops.append(b"q " + self._c(color, True) + (" %.2f w " % lw).encode() + d +
                        ("%.2f %.2f m %.2f %.2f l S Q" % (x1, self.h - y1, x2, self.h - y2)).encode())

    def polyline(self, pts: List[Tuple[float, float]], color: Color, lw: float = 1.0):
        if len(pts) < 2:
            return
        p = " ".join(("%.2f %.2f %s" % (x, self.h - y, "m" if i == 0 else "l")) for i, (x, y) in enumerate(pts))
        self.ops.append(b"q " + self._c(color, True) + (" %.2f w 1 J 1 j " % lw).encode() + p.encode() + b" S Q")

    def content(self) -> bytes:
        return b"\n".join(self.ops)


class Doc:
    def __init__(self, title: str = "Report", author: str = "DrillBit Twin"):
        self.pages: List[Page] = []
        self.title, self.author = title, author

    def new_page(self) -> Page:
        p = Page()
        self.pages.append(p)
        return p

    def render(self) -> bytes:
        objs: List[bytes] = []

        def add(b: bytes) -> int:
            objs.append(b)
            return len(objs)

        f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        f2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        page_ids: List[Optional[int]] = []
        content_ids = []
        for p in self.pages:
            data = zlib.compress(p.content())
            content_ids.append(add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream"))
            page_ids.append(None)
        pages_id = len(objs) + 1
        objs.append(b"")  # Pages, filled later
        for i, p in enumerate(self.pages):
            page_ids[i] = add(("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.2f %.2f] /Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> /Contents %d 0 R >>"
                               % (pages_id, p.w, p.h, f1, f2, content_ids[i])).encode())
        objs[pages_id - 1] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join("%d 0 R" % i for i in page_ids), len(page_ids))).encode()
        info = add(b"<< /Title (" + _esc(self.title) + b") /Producer (DrillBit Twin) /Creator (" + _esc(self.author) + b") >>")
        cat = add(("<< /Type /Catalog /Pages %d 0 R >>" % pages_id).encode())
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offs = []
        for i, o in enumerate(objs, 1):
            offs.append(len(out))
            out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        for o in offs:
            out += b"%010d 00000 n \n" % o
        out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, cat, info, xref)
        return bytes(out)


# ------------------------------------------------------------------ flowing layout helper
class Flow:
    """Top-to-bottom layout with automatic page breaks, a running header and page numbers."""

    def __init__(self, doc: Doc, header: str, footer: str, banner: Optional[str] = None, margin: float = 36):
        self.doc, self.header, self.footer, self.banner, self.m = doc, header, footer, banner, margin
        self.page: Page = None  # type: ignore
        self.y = 0.0
        self.new_page()

    @property
    def width(self) -> float:
        return self.page.w - 2 * self.m

    def new_page(self):
        self.page = self.doc.new_page()
        p = self.page
        p.rect(0, 0, p.w, 6, fill=hexc("#0891b2"))
        p.text(self.m, 22, fit(self.header, 8, p.w - 2 * self.m - 60), 8, color=hexc("#64748b"))
        self.y = 34
        if self.banner:
            p.rect(self.m, self.y, p.w - 2 * self.m, 16, fill=hexc("#fef3c7"), stroke=hexc("#f59e0b"))
            p.text(p.w / 2, self.y + 11.5, self.banner, 8.5, True, hexc("#92400e"), "center")
            self.y += 24

    def need(self, h: float):
        if self.y + h > self.page.h - 40:
            self.new_page()

    def finish(self):
        n = len(self.doc.pages)
        for i, p in enumerate(self.doc.pages, 1):
            p.line(self.m, p.h - 30, p.w - self.m, p.h - 30, hexc("#cbd5e1"), 0.5)
            p.text(self.m, p.h - 18, fit(self.footer, 7.5, p.w - 2 * self.m - 70), 7.5, color=hexc("#64748b"))
            p.text(p.w - self.m, p.h - 18, f"Page {i} of {n}", 7.5, color=hexc("#64748b"), align="right")
            p.text(p.w - self.m, 22, f"{i}/{n}", 8, color=hexc("#94a3b8"), align="right")

    def heading(self, s: str, size: float = 12.5):
        self.need(size + 30)
        self.y += 8
        self.page.rect(self.m, self.y, 3.5, size + 2, fill=hexc("#0891b2"))
        self.page.text(self.m + 9, self.y + size, s, size, True, hexc("#0f172a"))
        self.y += size + 9

    def para(self, s: str, size: float = 9, color: Color = (0.2, 0.24, 0.3), bold: bool = False, gap: float = 4):
        for ln in wrap(s, size, self.width, bold):
            self.need(size + 4)
            self.page.text(self.m, self.y + size, ln, size, bold, color)
            self.y += size + 3.2
        self.y += gap

    def kpis(self, items: List[Tuple[str, str, str]], cols: int = 4):
        """items: (label, value, sub)"""
        gap = 8
        w = (self.width - gap * (cols - 1)) / cols
        h = 46
        for i, (lab, val, sub) in enumerate(items):
            if i % cols == 0:
                self.need(h + gap)
                if i:
                    self.y += h + gap
            x = self.m + (i % cols) * (w + gap)
            self.page.rect(x, self.y, w, h, fill=hexc("#f1f5f9"), stroke=hexc("#cbd5e1"), lw=0.5)
            self.page.rect(x, self.y, 3, h, fill=hexc("#0891b2"))
            self.page.text(x + 9, self.y + 12, fit(lab.upper(), 6.8, w - 14, True), 6.8, True, hexc("#64748b"))
            self.page.text(x + 9, self.y + 29, fit(val, 13, w - 14, True), 13, True, hexc("#0f172a"))
            if sub:
                self.page.text(x + 9, self.y + 40, fit(sub, 6.8, w - 14), 6.8, color=hexc("#64748b"))
        if items:
            self.y += h + gap + 2

    def table(self, columns: List[str], rows: List[List[Any]], widths: Optional[List[float]] = None, size: float = 7.8,
              align: Optional[List[str]] = None, max_rows: int = 400):
        n = len(columns)
        if not n:
            return
        if not widths:
            est = []
            for j in range(n):
                cells = [columns[j]] + [rows[i][j] for i in range(min(len(rows), 60)) if j < len(rows[i])]
                est.append(min(160.0, max(text_width(c, size, True) for c in cells) + 10))
            sc = self.width / sum(est)
            widths = [e * sc for e in est]
        else:
            sc = self.width / sum(widths)
            widths = [x * sc for x in widths]
        align = align or ["left"] + ["right" if all(isinstance(r[j], (int, float)) or r[j] in (None, "", "-") for r in rows if j < len(r)) else "left" for j in range(1, n)]
        rh = size + 7

        def head():
            self.page.rect(self.m, self.y, self.width, rh + 1, fill=hexc("#0f172a"))
            x = self.m
            for j, c in enumerate(columns):
                tx = x + widths[j] - 4 if align[j] == "right" else x + 4
                self.page.text(tx, self.y + rh - 4.5, fit(c, size, widths[j] - 8, True), size, True, (1, 1, 1), align[j] if align[j] == "right" else "left")
                x += widths[j]
            self.y += rh + 1

        self.need(rh * 3)
        head()
        for i, row in enumerate(rows[:max_rows]):
            if self.y + rh > self.page.h - 40:
                self.new_page()
                head()
            if i % 2:
                self.page.rect(self.m, self.y, self.width, rh, fill=hexc("#f1f5f9"))
            x = self.m
            for j in range(n):
                v = row[j] if j < len(row) else ""
                s = "-" if v is None or v == "" else (f"{v:,.2f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v))
                tx = x + widths[j] - 4 if align[j] == "right" else x + 4
                self.page.text(tx, self.y + rh - 4.5, fit(s, size, widths[j] - 8), size, False, hexc("#1e293b"), align[j] if align[j] == "right" else "left")
                x += widths[j]
            self.y += rh
        self.page.line(self.m, self.y, self.m + self.width, self.y, hexc("#94a3b8"), 0.5)
        if len(rows) > max_rows:
            self.y += 4
            self.para(f"{len(rows) - max_rows} more row(s) not shown.", 7.5, hexc("#64748b"))
        self.y += 8

    def bars(self, items: List[Tuple[str, float, str]], unit: str = "h", colors: Optional[List[str]] = None):
        """Horizontal bars: (label, value, value_text)."""
        if not items:
            return
        vmax = max(v for _l, v, _t in items) or 1
        lw = 120
        bw = self.width - lw - 70
        pal = colors or ["#0891b2", "#22c55e", "#f59e0b", "#6366f1", "#ef4444", "#14b8a6", "#a855f7", "#64748b", "#ec4899"]
        for i, (lab, v, vt) in enumerate(items):
            self.need(16)
            self.page.text(self.m, self.y + 9.5, fit(lab, 8, lw - 6), 8, color=hexc("#334155"))
            self.page.rect(self.m + lw, self.y + 2, bw, 9, fill=hexc("#e2e8f0"))
            self.page.rect(self.m + lw, self.y + 2, max(0.8, bw * v / vmax), 9, fill=hexc(pal[i % len(pal)]))
            self.page.text(self.m + lw + bw + 6, self.y + 9.5, vt, 8, True, hexc("#0f172a"))
            self.y += 15
        self.y += 6

    def chart(self, title: str, series: List[Tuple[float, float]], unit: str = "", color: str = "#0891b2", height: float = 92,
              fmt_t=None, half: Optional[str] = None):
        """Line chart. half='left'/'right' draws two charts side by side (call left then right)."""
        if half == "right":
            self.y = self._row_y
        else:
            self.need(height + 26)
        x0 = self.m + (self.width / 2 + 6 if half == "right" else 0)
        w = (self.width / 2 - 6) if half else self.width
        p = self.page
        top = self.y
        if half == "left":
            self._row_y = top
        p.text(x0, top + 9, fit(f"{title}" + (f" ({unit})" if unit else ""), 8.5, w, True), 8.5, True, hexc("#0f172a"))
        gx, gy, gw, gh = x0 + 34, top + 16, w - 40, height - 22
        p.rect(gx, gy, gw, gh, fill=hexc("#f8fafc"), stroke=hexc("#cbd5e1"), lw=0.4)
        pts = [(t, v) for t, v in series if isinstance(v, (int, float))]
        if len(pts) >= 2:
            t0, t1 = pts[0][0], pts[-1][0]
            vs = [v for _t, v in pts]
            lo, hi = min(vs), max(vs)
            if hi - lo < 1e-9:
                lo, hi = lo - 1, hi + 1
            pad = (hi - lo) * 0.08
            lo, hi = lo - pad, hi + pad
            for k in range(1, 4):
                yy = gy + gh * k / 4
                p.line(gx, yy, gx + gw, yy, hexc("#e2e8f0"), 0.4)
            step = max(1, len(pts) // 600)
            xy = [(gx + gw * (t - t0) / ((t1 - t0) or 1), gy + gh - gh * (v - lo) / (hi - lo)) for t, v in pts[::step]]
            p.polyline(xy, hexc(color), 1.0)
            num = lambda v: f"{v:,.0f}" if abs(v) >= 100 else f"{v:,.1f}"  # noqa: E731
            p.text(gx - 3, gy + 6, num(hi), 6.5, color=hexc("#64748b"), align="right")
            p.text(gx - 3, gy + gh, num(lo), 6.5, color=hexc("#64748b"), align="right")
            if fmt_t:
                p.text(gx, gy + gh + 9, fmt_t(t0), 6.5, color=hexc("#64748b"))
                p.text(gx + gw, gy + gh + 9, fmt_t(t1), 6.5, color=hexc("#64748b"), align="right")
        else:
            p.text(gx + gw / 2, gy + gh / 2 + 3, "No data in this period", 8, color=hexc("#94a3b8"), align="center")
        if half != "left":
            self.y = top + height + 6
