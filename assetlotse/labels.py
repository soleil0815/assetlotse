"""Barcode labels as PDF and as a print page (SVG) – without extra libraries.

Format: 62 × 29 mm (Brother QL standard label DK-11209 or 62 mm continuous tape), one page per label.
Content: name, category/model, barcode (Code 128) and the number in plain text below it.

The barcode contains the inventory number. If it is missing, contains non-ASCII characters (e.g. "Ü-12") or
is too long for a reliably readable barcode, "#<internal number>" is encoded instead – the issue desk finds
both; the inventory number is still printed in plain text on the label.
The PDF uses only the standard fonts Helvetica/Helvetica-Bold (available in every PDF viewer).
"""
from __future__ import annotations

from dataclasses import dataclass

MM = 72 / 25.4                   # PDF points per millimeter
LABEL_W_MM, LABEL_H_MM = 62.0, 29.0
MARGIN_MM = 2.5
BARCODE_H_MM = 10.5
QUIET_MODULES = 10               # quiet zone left and right (required for reliable scanning)
MAX_MODULE_MM = 0.5
MAX_LABELS = 500
MAX_COPIES = 10          # copies per item when printing a selection
MAX_COPIES_ONE = 50      # copies when printing a single item (e.g. for accessories)
MAX_FOOTER = 80

# Code 128 patterns (bar, space, bar, … in module widths) for the values 0–106
_PATTERNS = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 "
    "221312 231212 112232 122132 122231 113222 123122 123221 223211 221132 "
    "221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 "
    "212123 212321 232121 111323 131123 131321 112313 132113 132311 211313 "
    "231113 231311 112133 112331 132131 113123 113321 133121 313121 211331 "
    "231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 "
    "314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 "
    "112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 "
    "111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 "
    "214121 412121 111143 111341 131141 114113 114311 411113 411311 113141 "
    "114131 311141 411131 211412 211214 211232 2331112"
).split()
START_B, START_C, STOP = 104, 105, 106


MAX_CODE_B = 16    # longer codes get too fine on 62 mm for 203/300 dpi label printers
MAX_CODE_C = 32    # digits only (even count) need only half the space


def barcode_value(asset) -> str:
    """What goes into the barcode: inventory number (printable ASCII, not too long) or "#<ID>"."""
    inv = (asset.inventory_no or "").strip()
    if inv and all(32 <= ord(c) <= 126 for c in inv):
        numeric = inv.isdigit() and len(inv) % 2 == 0 and len(inv) >= 4
        if len(inv) <= (MAX_CODE_C if numeric else MAX_CODE_B):
            return inv
    return f"#{asset.id}"


def code128_values(text: str) -> list[int]:
    """Symbol values including start, check character and stop. Digit-only strings of even length (≥ 4)
    as Code C (twice as compact), otherwise Code B."""
    if len(text) >= 4 and len(text) % 2 == 0 and text.isascii() and text.isdigit():
        values = [START_C] + [int(text[i:i + 2]) for i in range(0, len(text), 2)]
    else:
        if not text or any(not 32 <= ord(c) <= 126 for c in text):
            raise ValueError("Code 128 B only allows printable ASCII characters")
        values = [START_B] + [ord(c) - 32 for c in text]
    check = (values[0] + sum(i * v for i, v in enumerate(values[1:], start=1))) % 103
    return values + [check, STOP]


def code128_modules(text: str) -> list[tuple[int, int]]:
    """Bars as (start module, width in modules), without the quiet zone."""
    bars, pos = [], 0
    for v in code128_values(text):
        for i, w in enumerate(_PATTERNS[v]):
            w = int(w)
            if i % 2 == 0:
                bars.append((pos, w))
            pos += w
    return bars


def module_count(text: str) -> int:
    return sum(sum(int(w) for w in _PATTERNS[v]) for v in code128_values(text))


# ---------------------------------------------------------------- Text (Helvetica, WinAnsi)

# Widths in 1/1000 em for Helvetica-Bold and Helvetica (ASCII 32–126), from the Adobe AFM metrics
_W_BOLD = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556,
           556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778,
           722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333,
           278, 333, 584, 556, 333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
           611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584]
_W_REG = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556,
          556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778,
          722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278,
          278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
          556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]


_W_WIDE = {"…": 1000, "—": 1000, "‰": 1000, "™": 1000, "Æ": 1000, "æ": 889, "Œ": 1000, "œ": 944, "–": 556,
           "ß": 611, "·": 278, "€": 556, "°": 400, "„": 500, "“": 500, "”": 500, "‚": 278, "‘": 278, "’": 278}


def printable(text: str) -> str:
    """Prepare text as it will be printed: NFC, characters outside cp1252 without accents where possible
    (Ł → L, ő → o), otherwise "?"."""
    import unicodedata
    out = []
    for c in unicodedata.normalize("NFC", text or ""):
        try:
            c.encode("cp1252")
            out.append(c)
        except UnicodeEncodeError:
            base = "".join(x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x))
            base = {"Ł": "L", "ł": "l", "Đ": "D", "đ": "d", "Ø": "O", "ø": "o"}.get(c, base)
            try:
                base.encode("cp1252")
                out.append(base or "?")
            except UnicodeEncodeError:
                out.append("?")
    return "".join(out)


def _char_width(c: str, table) -> int:
    import unicodedata
    o = ord(c)
    if 32 <= o <= 126:
        return table[o - 32]
    if c in _W_WIDE:
        return _W_WIDE[c]
    base = unicodedata.normalize("NFKD", c)[:1]           # Ä → A, ö → o: width of the base letter
    if base and 32 <= ord(base) <= 126 and base != c:
        return table[ord(base) - 32]
    return 1000                                            # unknown: better estimate too wide


def text_width(text: str, size: float, bold: bool = False) -> float:
    table = _W_BOLD if bold else _W_REG
    return sum(_char_width(c, table) for c in text) * size / 1000


def fit(text: str, size: float, max_w: float, bold: bool = False) -> str:
    """Shorten text to the width (with "…")."""
    text = printable(" ".join((text or "").split()))
    if text_width(text, size, bold) <= max_w:
        return text
    while text and text_width(text + "…", size, bold) > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def _pdf_string(text: str) -> str:
    raw = text.encode("cp1252", errors="replace")
    out = []
    for b in raw:
        ch = chr(b)
        if ch in "\\()":
            out.append("\\" + ch)
        elif 32 <= b <= 126:
            out.append(ch)
        else:
            out.append(f"\\{b:03o}")
    return "(" + "".join(out) + ")"


# ---------------------------------------------------------------- Page and PDF

def clean_footer(v) -> str:
    """One line, no control characters, at most 80 characters (fits on the label in small print)."""
    return " ".join("".join(ch if ch >= " " else " " for ch in str(v or "")).split())[:MAX_FOOTER]


def default_footer() -> str:
    """2.8.0: footer for everyone (Settings → Inventory & issuing → Labels). Not set yet: the name of the
    organization, as on every label before 2.8.0. Saved empty: no footer."""
    from .models import Setting, db
    row = db.session.get(Setting, "label_footer")
    if row is None:
        from .branding import org_name
        return clean_footer(org_name())
    return clean_footer(row.value)


@dataclass
class Label:
    title: str
    subtitle: str
    code: str      # barcode content
    footer: str    # e.g. company and IT phone (default_footer)
    text: str = "" # plain text below the barcode (default: the code itself)


def label_for(asset, footer: str = "") -> Label:
    sub = " · ".join(p for p in (asset.category, asset.maker_model) if p)
    if asset.serial_number:
        sub = (sub + " · " if sub else "") + "S/N " + asset.serial_number
    code = barcode_value(asset)
    inv = (asset.inventory_no or "").strip()
    # always print the inventory number legibly – even if the barcode contains "#ID" instead
    text = code if not inv or inv == code else f"{inv} ({code})"
    return Label(title=asset.name or "", subtitle=sub, code=code, footer=clean_footer(footer), text=text)


def _f(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


@dataclass
class Text:
    x: float          # PDF points from the left, baseline from the bottom
    y: float
    size: float
    bold: bool
    text: str


@dataclass
class Bar:
    x: float          # PDF points, lower left corner
    y: float
    w: float
    h: float


def layout(label: Label) -> list:
    """Everything on the label as positioned text and bars (PDF points, origin bottom left) – the same layout
    for the PDF and for the print page (svg)."""
    W, H, M = LABEL_W_MM * MM, LABEL_H_MM * MM, MARGIN_MM * MM
    items: list = []
    inner = W - 2 * M

    # name (bold) and additional line
    y = H - M - 8.5
    items.append(Text(M, y, 9, True, fit(label.title, 9, inner, True)))
    if label.subtitle:
        y -= 8
        items.append(Text(M, y, 6.5, False, fit(label.subtitle, 6.5, inner)))

    # barcode, horizontally centered, with quiet zone
    modules = module_count(label.code) + 2 * QUIET_MODULES
    module = min(MAX_MODULE_MM * MM, inner / modules)
    bar_h = BARCODE_H_MM * MM
    bar_y = M + 10
    x0 = (W - modules * module) / 2 + QUIET_MODULES * module
    for start, width in code128_modules(label.code):
        items.append(Bar(x0 + start * module, bar_y, width * module, bar_h))

    # plain-text number (centered) and organization (right, small)
    code_text = fit(label.text or label.code, 8, inner * 0.6, True)
    cw = text_width(code_text, 8, True)
    items.append(Text((W - cw) / 2, M + 1.5, 8, True, code_text))
    if label.footer:
        room = (W - M) - ((W + cw) / 2 + 6)          # space to the right of the number
        foot = fit(label.footer, 5.5, room) if room > 20 else ""
        fw = text_width(foot, 5.5)
        if foot and foot != "…":
            items.append(Text(W - M - fw, M + 1.5, 5.5, False, foot))
    return items


def page_content(label: Label) -> bytes:
    ops: list[str] = []
    bars = []
    for it in layout(label):
        if isinstance(it, Bar):
            bars.append(f"{_f(it.x)} {_f(it.y)} {_f(it.w)} {_f(it.h)} re")
        else:
            ops.append(f"BT /{'F2' if it.bold else 'F1'} {_f(it.size)} Tf {_f(it.x)} {_f(it.y)} Td "
                       f"{_pdf_string(it.text)} Tj ET")
    if bars:
        ops.insert(0, "\n".join(bars) + "\nf")
    return ("0 g\n" + "\n".join(ops) + "\n").encode("latin-1")


def svg(label: Label) -> str:
    """The label as SVG for the print page – 62 × 29 mm, same layout as the PDF. Helvetica metrics (Arial and
    Liberation Sans have the same widths), so the shortening with "…" fits as in the PDF."""
    from markupsafe import escape
    W, H = LABEL_W_MM * MM, LABEL_H_MM * MM
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_f(W)} {_f(H)}" width="{_f(LABEL_W_MM)}mm" '
             f'height="{_f(LABEL_H_MM)}mm" class="label-svg" role="img" aria-label="{escape(label.title)}">']
    bars = []
    for it in layout(label):
        if isinstance(it, Bar):
            bars.append(f"M{_f(it.x)} {_f(H - it.y - it.h)}h{_f(it.w)}v{_f(it.h)}h{_f(-it.w)}z")
        else:
            weight = ' font-weight="bold"' if it.bold else ""
            parts.append(f'<text x="{_f(it.x)}" y="{_f(H - it.y)}" font-size="{_f(it.size)}"{weight}>'
                         f"{escape(it.text)}</text>")
    parts.insert(1, f'<path d="{"".join(bars)}" shape-rendering="crispEdges"/>')
    parts.append("</svg>")
    return "".join(parts)


def build_pdf(labels: list[Label], title: str = "Labels") -> bytes:
    """Multi-page PDF, one page (= one label) per entry."""
    if not labels:
        raise ValueError("no labels")
    W, H = LABEL_W_MM * MM, LABEL_H_MM * MM
    objects: list[bytes] = []   # object n is at index n-1

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")          # filled in below
    pages = add(b"")
    font_reg = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    font_bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    kids = []
    for label in labels:
        stream = page_content(label)
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream")
        kids.append(add(
            (f"<< /Type /Page /Parent {pages} 0 R /MediaBox [0 0 {_f(W)} {_f(H)}] "
             f"/Resources << /Font << /F1 {font_reg} 0 R /F2 {font_bold} 0 R >> >> "
             f"/Contents {content} 0 R >>").encode()))
    objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages} 0 R /ViewerPreferences << /PrintScaling /None >> >>".encode()
    objects[pages - 1] = (f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(f'{k} 0 R' for k in kids)}] >>").encode()
    info = add(f"<< /Title {_pdf_string(title)} /Producer (AssetLotse) >>".encode("latin-1"))

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R /Info {info} 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return bytes(out)
