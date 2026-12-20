"""Render board elements to PNG or SVG, matching the browser's drawing code.

Elements posted through the API are not validated, so anything malformed is skipped.
"""
from __future__ import annotations

import base64
import io
import math
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, NamedTuple, Optional
from xml.sax.saxutils import escape, quoteattr

from PIL import Image, ImageColor, ImageDraw, ImageFont, features

PAD = 40
EMPTY_SIZE = (900, 600)
MAX_SIDE = 8192
MAX_AREA = 8e6
_MAX_SUPERSAMPLED_AREA = 40e6
_DEFAULT_COLOR = "#1e1e1e"

RGBA = tuple[int, int, int, int]
Box = tuple[float, float, float, float]  # left, top, right, bottom
Images = dict[str, tuple[bytes, str]]  # id -> (file, media type)

# family -> font files as (path, index) for regular, bold, italic, bold italic
_MAC = "/System/Library/Fonts/"
_ARIAL = _MAC + "Supplemental/Arial"
_DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVu"
_FONTS: dict[str, list[list[tuple[str, int]]]] = {
    "sans-serif": [
        [(_MAC + "Helvetica.ttc", i) for i in range(4)],
        [(f"{_ARIAL}{s}.ttf", 0) for s in ("", " Bold", " Italic", " Bold Italic")],
        [(f"{_DEJAVU}Sans{s}.ttf", 0) for s in ("", "-Bold", "-Oblique", "-BoldOblique")],
    ],
    "serif": [
        [(f"{_MAC}Supplemental/Times New Roman{s}.ttf", 0) for s in ("", " Bold", " Italic", " Bold Italic")],
        [(f"{_DEJAVU}Serif{s}.ttf", 0) for s in ("", "-Bold", "-Italic", "-BoldItalic")],
    ],
    "monospace": [
        [(f"{_MAC}Supplemental/Courier New{s}.ttf", 0) for s in ("", " Bold", " Italic", " Bold Italic")],
        [(f"{_DEJAVU}SansMono{s}.ttf", 0) for s in ("", "-Bold", "-Oblique", "-BoldOblique")],
    ],
}
# Tried in this order for characters the fonts above lack, as (regular, bold)
_NOTO = "/usr/share/fonts/truetype/noto/NotoSans"
_NOTO_CJK = "/usr/share/fonts/opentype/noto/NotoSansCJK-"
_FALLBACKS = [
    (_ARIAL + " Unicode.ttf", _ARIAL + " Unicode.ttf"),
    (_NOTO_CJK + "Regular.ttc", _NOTO_CJK + "Bold.ttc"),
    *((f"{_NOTO}{script}-Regular.ttf", f"{_NOTO}{script}-Bold.ttf") for script in (
        "Devanagari", "Arabic", "Bengali", "Tamil", "Telugu", "Gujarati", "Gurmukhi", "Kannada", "Malayalam",
        "Oriya", "Sinhala", "Thai", "Lao", "Khmer", "Myanmar", "Hebrew", "Ethiopic", "Armenian", "Georgian", "Symbols",
    )),
    *((f"{_NOTO}{name}-Regular.ttf",) * 2 for name in ("Symbols2", "Math")),
]
# Emoji are bitmaps of one size, which is the only size these fonts open at
_EMOJI_FONTS = {"/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf": 109, _MAC + "Apple Color Emoji.ttc": 160}
_EMOJI = re.compile(
    "[\u231a\u231b\u23e9-\u23ec\u23f0\u23f3\u25fd\u25fe\u2614\u2615\u2648-\u2653\u267f\u2693\u26a1\u26aa\u26ab"
    "\u26bd\u26be\u26c4\u26c5\u26ce\u26d4\u26ea\u26f2\u26f3\u26f5\u26fa\u26fd\u2705\u270a\u270b\u2728\u274c\u274e"
    "\u2753-\u2755\u2757\u2795-\u2797\u27b0\u27bf\u2b1b\u2b1c\u2b50\u2b55\U0001f004\U0001f0cf\U0001f18e"
    "\U0001f191-\U0001f19a\U0001f1e6-\U0001f1ff\U0001f300-\U0001f64f\U0001f680-\U0001f6ff\U0001f7e0-\U0001f7eb"
    "\U0001f900-\U0001f9ff\U0001fa70-\U0001faff]"
)
# Joins letters and orders right-to-left text. Part of Pillow, but needs the system's fribidi library
_SHAPING = features.check("raqm")
_MIN_SIZE = 8.0  # some fonts fail below this, so smaller text is painted larger and shrunk
_MAX_RUN = 500  # characters; the width of much longer text overflows in the font library


# ---------- Reading element data ----------

@dataclass
class _Item:
    """An element reduced to what is needed to paint it."""
    kind: str  # path | rect | ellipse | arrow | text | image
    points: list[tuple[float, float]]  # rect/ellipse: two corners; text: its origin
    stroke: RGBA
    fill: Optional[RGBA] = None
    width: float = 2
    opacity: float = 1
    eraser: bool = False
    lines: list[str] = field(default_factory=list)
    size: float = 18
    family: str = "sans-serif"
    bold: bool = False
    italic: bool = False
    image: tuple[bytes, str] = (b"", "")  # file, media type


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) <= 1e6


def _positive(v: Any, default: float, limit: float = 2000) -> float:
    return min(v, limit) if _num(v) and v > 0 else default


def _color(v: Any) -> Optional[RGBA]:
    if not isinstance(v, str):
        return None
    try:
        return ImageColor.getcolor(v.strip(), "RGBA")
    except ValueError:
        return None  # includes "transparent"


def _read(el: dict[str, Any], images: Images) -> Optional[_Item]:
    d = el.get("data")
    if not isinstance(d, dict):
        return None
    opacity = d.get("opacity")
    opacity = opacity if _num(opacity) and 0 <= opacity <= 1 else 1
    color = _color(d.get("color")) or _color(_DEFAULT_COLOR)

    if el.get("type") == "stroke":
        pts = d.get("points")
        if not isinstance(pts, list) or not pts:
            return None
        if not all(isinstance(p, (list, tuple)) and len(p) >= 2 and _num(p[0]) and _num(p[1]) for p in pts):
            return None
        return _Item(
            "path", [(p[0], p[1]) for p in pts], color, _color(d.get("fill")) if len(pts) > 1 else None,
            _positive(d.get("width"), 2), opacity, d.get("tool") == "eraser",
        )

    x, y = d.get("x"), d.get("y")
    if not (_num(x) and _num(y)):
        return None

    if el.get("type") == "image":
        w, h, image = d.get("w"), d.get("h"), d.get("image")
        if not (_num(w) and _num(h) and w > 0 and h > 0 and isinstance(image, str) and image in images):
            return None
        return _Item("image", [(x, y), (x + w, y + h)], color, width=0, opacity=opacity, image=images[image])

    if el.get("type") == "shape":
        w, h, kind = d.get("w"), d.get("h"), d.get("kind")
        if not (_num(w) and _num(h)) or kind not in ("rect", "ellipse", "line", "arrow"):
            return None
        style = d.get("style") if isinstance(d.get("style"), dict) else {}
        item = _Item(
            "path" if kind == "line" else kind, [(x, y), (x + w, y + h)], _color(style.get("stroke")) or color,
            width=_positive(style.get("width", d.get("width")), 2), opacity=opacity,
        )
        if kind in ("rect", "ellipse"):
            item.points = [(min(x, x + w), min(y, y + h)), (max(x, x + w), max(y, y + h))]
            item.fill = _color(style.get("fill"))
        return item

    if el.get("type") == "text":
        content = d.get("content")
        if not isinstance(content, str) or not content.strip():
            return None
        # Control characters are invisible, and not allowed in SVG
        content = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]", "", content)
        content = re.sub("[\u2028\u2029]", " ", content)  # separators that text layout refuses
        font = str(d.get("font") or "").lower()
        family = "monospace" if re.search("mono|courier", font) else (
            "serif" if re.search(r"(?<!sans-)(?<!sans )serif|times|georgia", font) else "sans-serif")
        return _Item(
            "text", [(x, y)], color, opacity=opacity, lines=content.replace("\t", "    ").split("\n"),
            size=_positive(d.get("size"), 18), family=family,
            bold=bool(d.get("bold")), italic=bool(d.get("italic")),
        )
    return None


# ---------- Fonts and geometry ----------

@lru_cache(maxsize=64)
def _load_font(path: str, index: int, size: float) -> Optional[ImageFont.FreeTypeFont]:
    try:
        return ImageFont.truetype(path, size, index=index)
    except OSError:
        return None


class _Run(NamedTuple):
    """A piece of a line in one font and direction. Each emoji is a run of its own."""
    text: str
    font: tuple[str, int]  # path, index
    rtl: bool


@lru_cache(maxsize=256)
def _blank(path: str, index: int) -> bytes:
    return _glyph(path, index, "\uffff")


def _glyph(path: str, index: int, ch: str) -> bytes:
    size = _EMOJI_FONTS.get(path, 20)
    font = _load_font(path, index, size)
    if path not in _EMOJI_FONTS:
        return bytes(font.getmask(ch)) if font else b""
    img = Image.new("RGBA", (size, size))
    ImageDraw.Draw(img).text((0, size), ch, font=font, anchor="ls", embedded_color=True)
    return img.tobytes()


@lru_cache(maxsize=65536)
def _has(font: tuple[str, int], ch: str) -> bool:
    if not _load_font(*font, _EMOJI_FONTS.get(font[0], 20)):
        return False
    return ch.isspace() or _glyph(*font, ch) != _blank(*font)


@lru_cache(maxsize=65536)
def _font_for(ch: str, base: tuple[str, int], bold: bool, emoji: bool) -> tuple[str, int]:
    if emoji and (found := next((f for path in _EMOJI_FONTS if _has(f := (path, 0), ch)), None)):
        return found
    if ch.isascii() or _has(base, ch) or unicodedata.category(ch) in ("Cn", "Co"):
        return base
    return next((f for files in _FALLBACKS if _has(f := (files[bold], 0), ch)), base)


def _right_to_left(text: str) -> list[bool]:
    """Which characters belong to right-to-left stretches of a left-to-right line."""
    flags: list[bool] = []
    waiting, rtl = 0, False  # spaces and punctuation count only between two right-to-left characters
    for ch in text:
        kind = unicodedata.bidirectional(ch)
        if kind not in ("L", "R", "AL", "EN", "AN"):
            waiting += 1
            continue
        now = kind in ("R", "AL", "AN") or (kind == "EN" and rtl)  # numbers go with the text before them
        flags += [rtl and now] * waiting + [now]
        waiting, rtl = 0, now
    return flags + [False] * waiting


@lru_cache(maxsize=1024)
def _runs(line: str, family: str, bold: bool, italic: bool) -> tuple[_Run, ...]:
    """Split a line into runs, in the order they are painted from left to right."""
    variant = bold + 2 * italic
    choices = [files[v] for v in (variant, int(bold), 0) for files in _FONTS[family]]
    base = next((f for f in choices if _load_font(*f, 20)), ("", 0))
    if line.isascii():
        return tuple(_Run(line[i:i + _MAX_RUN], base, False) for i in range(0, len(line), _MAX_RUN))
    if not _SHAPING:
        line = re.sub("[\u200b-\u200f\ufe0e\ufe0f]", "", line)  # would be painted as boxes
    flags = _right_to_left(line) if _SHAPING else [False] * len(line)
    pieces: list[tuple[list[str], tuple[str, int], bool]] = []
    for i, ch in enumerate(line):
        before, after = line[i - 1:i], line[i + 1:i + 2]
        text, font, rtl = pieces[-1] if pieces else ([], None, False)
        in_emoji = bool(font) and font[0] in _EMOJI_FONTS
        if pieces and len(text) < 2 * _MAX_RUN and (
            unicodedata.category(ch) in ("Mn", "Mc", "Me", "Cf") or before == "\u200d" and in_emoji
            or "\U0001f3fb" <= ch <= "\U0001f3ff" and in_emoji  # skin tones
            or "\U0001f1e6" <= ch <= "\U0001f1ff" and in_emoji and len(text) == 1 and "\U0001f1e6" <= before <= "\U0001f1ff"  # flags
        ):
            text.append(ch)  # part of the character before it
            continue
        emoji = after == "\ufe0f" or (after != "\ufe0e" and bool(_EMOJI.match(ch)))
        new = font if ch == " " and font and not in_emoji else _font_for(ch, base, bold, emoji)
        if pieces and (new, flags[i]) == (font, rtl) and new[0] not in _EMOJI_FONTS and len(text) < _MAX_RUN:
            text.append(ch)
        else:
            pieces.append(([ch], new, flags[i]))
    ordered: list[_Run] = []
    stretch: list[_Run] = []
    for text, font, rtl in pieces:
        run = _Run("".join(text), font, rtl)
        if rtl:
            stretch.insert(0, run)
        else:
            ordered += [*stretch, run]
            stretch = []
    return tuple(ordered + stretch)


def _line_runs(item: _Item, line: str) -> tuple[_Run, ...]:
    return _runs(line, item.family, item.bold, item.italic)


def _direction(run: _Run) -> Optional[str]:
    return ("rtl" if run.rtl else "ltr") if _SHAPING and run.font[0] else None


def _sized(run: _Run, size: float) -> ImageFont.FreeTypeFont:
    size = max(_MIN_SIZE, round(size, 2))
    return _load_font(*run.font, size) or ImageFont.load_default(size)


@lru_cache(maxsize=4096)
def _emoji_advance(run: _Run) -> float:
    native = _EMOJI_FONTS[run.font[0]]
    return _load_font(*run.font, native).getlength(run.text, direction=_direction(run)) / native


def _advance(run: _Run, size: float) -> float:
    if run.font[0] in _EMOJI_FONTS:
        return _emoji_advance(run) * size
    font = _sized(run, size)
    return font.getlength(run.text, direction=_direction(run)) * size / font.size


@lru_cache(maxsize=256)
def _emoji(text: str, path: str) -> tuple[Image.Image, int, int]:
    """An emoji at its font's own size, and where it goes relative to the start of its baseline."""
    font = _load_font(path, 0, _EMOJI_FONTS[path])
    x1, y1, x2, y2 = (int(v) for v in font.getbbox(text, mode="RGBA", anchor="ls"))
    img = Image.new("RGBA", (max(1, x2 - x1), max(1, y2 - y1)))
    ImageDraw.Draw(img).text((-x1, -y1), text, font=font, anchor="ls", embedded_color=True)
    return img, x1, y1


def _paint_text(img: Image.Image, item: _Item, x: float, y: float, k: float) -> None:
    size = item.size * k
    if size < 1.5:
        return  # less than a pixel high once shrunk
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(item.lines):
        left, base = x, y + (i + 1) * item.size * 1.35 * k
        for run in _line_runs(item, line):
            if native := _EMOJI_FONTS.get(run.font[0]):
                zoom = size / native
                picture, dx, dy = _emoji(run.text, run.font[0])
                picture = picture.resize((max(1, round(picture.width * zoom)), max(1, round(picture.height * zoom))))
                at = round(left + dx * zoom), round(base + dy * zoom)
                if img.mode == "RGBA":
                    spot = img.crop((*at, at[0] + picture.width, at[1] + picture.height))
                    spot.alpha_composite(picture)
                    img.paste(spot, at)
                else:
                    img.paste(picture.convert("RGB"), at, picture.getchannel("A"))
            elif size < _MIN_SIZE:
                font, zoom = _sized(run, 2 * _MIN_SIZE), size / (2 * _MIN_SIZE)
                mask = Image.new("L", (math.ceil(font.getlength(run.text, direction=_direction(run))) + 8, 36))
                ImageDraw.Draw(mask).text((4, 24), run.text, fill=255, font=font, anchor="ls", direction=_direction(run))
                mask = mask.resize((max(1, round(mask.width * zoom)), max(1, round(mask.height * zoom))))
                at = round(left - 4 * zoom), round(base - 24 * zoom)
                img.paste(item.stroke[:len(img.getbands())], at, mask)
            else:
                draw.text((left, base), run.text, fill=item.stroke, font=_sized(run, size), anchor="ls",
                          direction=_direction(run))
            left += _advance(run, size)


def _arrow_head(item: _Item) -> list[tuple[float, float]]:
    (x1, y1), (x2, y2) = item.points
    length, angle = max(10, item.width * 4), math.atan2(y2 - y1, x2 - x1)
    return [(x2, y2)] + [
        (x2 - length * math.cos(angle + turn), y2 - length * math.sin(angle + turn))
        for turn in (-math.pi / 6, math.pi / 6)
    ]


def _bounds(item: _Item) -> Box:
    if item.kind == "text":
        x, y = item.points[0]
        width = max(sum(_advance(run, item.size) for run in _line_runs(item, line)) for line in item.lines)
        return x, y, x + width, y + item.size * (len(item.lines) * 1.35 + 0.3)
    pts = item.points + (_arrow_head(item) if item.kind == "arrow" else [])
    xs, ys, half = [p[0] for p in pts], [p[1] for p in pts], item.width / 2
    return min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half


def _prepare(elements: list[dict[str, Any]], images: Images) -> tuple[list[_Item], Box]:
    live = sorted((el for el in elements if not el.get("deleted")), key=lambda el: el.get("z_index") or 0)
    items = [item for el in live if (item := _read(el, images))]
    # Eraser marks are white paint, so they do not extend the picture
    boxes = [_bounds(i) for i in items if not i.eraser] or [_bounds(i) for i in items]
    if not boxes:
        return [], (0, 0, *EMPTY_SIZE)
    lefts, tops, rights, bottoms = zip(*boxes)
    return items, (min(lefts) - PAD, min(tops) - PAD, max(rights) + PAD, max(bottoms) + PAD)


# ---------- PNG ----------

def _paint(img: Image.Image, item: _Item, left: float, top: float, k: float) -> None:
    def at(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [((x - left) * k, (y - top) * k) for x, y in points]

    draw = ImageDraw.Draw(img)
    pts, width = at(item.points), max(1, round(item.width * k))
    r = width / 2
    if item.kind == "text":
        _paint_text(img, item, *pts[0], k)
    elif item.kind in ("rect", "ellipse"):
        # Pillow draws outlines inside the box; a canvas centres them on the edge
        (x1, y1), (x2, y2) = pts
        shape = draw.rectangle if item.kind == "rect" else draw.ellipse
        if item.fill:
            shape((x1, y1, x2, y2), fill=item.fill)
        shape((x1 - r, y1 - r, x2 + r, y2 + r), outline=item.stroke, width=width)
    else:
        if item.fill and len(pts) > 2:
            draw.polygon(pts, fill=item.fill)
        if len(pts) > 1:
            draw.line(pts, fill=item.stroke, width=width)
        for x, y in pts:  # round joins and caps
            draw.ellipse((x - r, y - r, x + r, y + r), fill=item.stroke)
        if item.kind == "arrow":
            draw.polygon(at(_arrow_head(item)), fill=item.stroke)


def _paste(img: Image.Image, item: _Item, left: float, top: float, k: float) -> None:
    (x1, y1), (x2, y2) = item.points
    box = round((x1 - left) * k), round((y1 - top) * k), round((x2 - left) * k), round((y2 - top) * k)
    size = max(1, box[2] - box[0]), max(1, box[3] - box[1])
    picture = Image.open(io.BytesIO(item.image[0]))
    picture.draft("RGB", size)
    picture = picture.convert("RGBA").resize(size, reducing_gap=2)
    mask = picture.getchannel("A").point(lambda a: round(a * item.opacity))
    img.paste(picture.convert("RGB"), box[:2], mask)


def render_png(
    elements: list[dict[str, Any]], scale: float = 1, max_side: int = MAX_SIDE, images: Optional[Images] = None
) -> tuple[bytes, dict[str, float]]:
    """Return (png, {"x", "y", "scale"}); board x = image x / scale + x, and likewise for y."""
    items, (left, top, right, bottom) = _prepare(elements, images or {})
    w, h = right - left, bottom - top
    scale = min(scale, max_side / w, max_side / h, math.sqrt(MAX_AREA / (w * h)))
    out_w, out_h = max(1, int(w * scale)), max(1, int(h * scale))

    # Pillow does not smooth edges, so paint larger and shrink
    ss = next((n for n in (4, 3) if out_w * out_h * n * n <= _MAX_SUPERSAMPLED_AREA), 2)
    k = scale * ss
    img = Image.new("RGB", (out_w * ss, out_h * ss), "white")
    for item in items:
        if item.kind == "image":
            _paste(img, item, left, top, k)
            continue
        if item.opacity == 1 and item.stroke[3] == 255 and (not item.fill or item.fill[3] == 255):
            _paint(img, item, left, top, k)
            continue
        # See-through items are painted on their own layer, then blended in
        b = _bounds(item)
        x1, y1 = max(0, math.floor((b[0] - left) * k) - 2), max(0, math.floor((b[1] - top) * k) - 2)
        x2, y2 = min(img.width, math.ceil((b[2] - left) * k) + 2), min(img.height, math.ceil((b[3] - top) * k) + 2)
        if x1 >= x2 or y1 >= y2:
            continue
        layer = Image.new("RGBA", (x2 - x1, y2 - y1), (*item.stroke[:3], 0))
        _paint(layer, item, left + x1 / k, top + y1 / k, k)
        mask = layer.getchannel("A").point(lambda a, o=item.opacity: round(a * o))
        img.paste(layer.convert("RGB"), (x1, y1), mask)

    buf = io.BytesIO()
    img.reduce(ss).save(buf, "PNG")
    return buf.getvalue(), {"x": left, "y": top, "scale": scale}


# ---------- SVG ----------

def _n(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _css(name: str, color: Optional[RGBA], opacity: float) -> str:
    if color is None:
        return f' {name}="none"'
    alpha = color[3] / 255 * opacity
    return f' {name}="#%02x%02x%02x"' % color[:3] + (f' {name}-opacity="{alpha:.3g}"' if alpha < 1 else "")


def render_svg(elements: list[dict[str, Any]], images: Optional[Images] = None) -> tuple[bytes, dict[str, float]]:
    items, (left, top, right, bottom) = _prepare(elements, images or {})
    w, h = _n(right - left), _n(bottom - top)
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}"'
        f' viewBox="{_n(left)} {_n(top)} {w} {h}">',
        f'<rect x="{_n(left)}" y="{_n(top)}" width="{w}" height="{h}" fill="#ffffff"/>',
    ]
    for item in items:
        if item.kind == "image":
            (x1, y1), (x2, y2) = item.points
            file, media_type = item.image
            out.append(f'<image x="{_n(x1)}" y="{_n(y1)}" width="{_n(x2 - x1)}" height="{_n(y2 - y1)}"'
                       f' opacity="{item.opacity:.3g}" preserveAspectRatio="none"'
                       f' href="data:{media_type};base64,{base64.b64encode(file).decode()}"/>')
            continue
        paint = _css("fill", item.fill, item.opacity) + _css("stroke", item.stroke, item.opacity)
        paint += f' stroke-width="{_n(item.width)}"'
        if item.kind == "text":
            x, y = item.points[0]
            attrs = f" font-family={quoteattr(item.family)} font-size=\"{_n(item.size)}\""
            attrs += ' font-weight="bold"' * item.bold + ' font-style="italic"' * item.italic
            attrs += _css("fill", item.stroke, item.opacity)
            for i, line in enumerate(item.lines):
                out.append(f'<text x="{_n(x)}" y="{_n(y + (i + 1) * item.size * 1.35)}"{attrs}'
                           f' xml:space="preserve">{escape(line)}</text>')
        elif item.kind in ("rect", "ellipse"):
            (x1, y1), (x2, y2) = item.points
            if item.kind == "rect":
                box = f'x="{_n(x1)}" y="{_n(y1)}" width="{_n(x2 - x1)}" height="{_n(y2 - y1)}"'
            else:
                box = (f'cx="{_n((x1 + x2) / 2)}" cy="{_n((y1 + y2) / 2)}"'
                       f' rx="{_n((x2 - x1) / 2)}" ry="{_n((y2 - y1) / 2)}"')
            out.append(f"<{item.kind} {box}{paint}/>")
        else:
            pts = item.points * 2 if len(item.points) == 1 else item.points  # a lone point is a dot
            path = "M" + "L".join(f"{_n(x)} {_n(y)}" for x, y in pts)
            out.append(f'<path d="{path}"{paint} stroke-linecap="round" stroke-linejoin="round"/>')
            if item.kind == "arrow":
                head = " ".join(f"{_n(x)},{_n(y)}" for x, y in _arrow_head(item))
                out.append(f'<polygon points="{head}"{_css("fill", item.stroke, item.opacity)}/>')
    out.append("</svg>")
    return "\n".join(out).encode(), {"x": left, "y": top, "scale": 1}
