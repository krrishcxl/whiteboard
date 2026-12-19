"""Render board elements to PNG or SVG, matching the browser's drawing code.

Elements posted through the API are not validated, so anything malformed is skipped.
"""
from __future__ import annotations

import base64
import io
import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Optional
from xml.sax.saxutils import escape, quoteattr

from PIL import Image, ImageColor, ImageDraw, ImageFont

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
_WIDE_COVERAGE = [_ARIAL + " Unicode.ttf", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]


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
        content = re.sub(r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]", "", content)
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


def _missing_glyphs(font: ImageFont.FreeTypeFont, text: str) -> int:
    blank = bytes(font.getmask("\uffff"))
    return sum(bytes(font.getmask(ch)) == blank for ch in set(text) if not ch.isspace())


def _font(item: _Item, scale: float = 1) -> ImageFont.FreeTypeFont:
    size = max(1.0, round(item.size * scale, 2))
    variant = item.bold + 2 * item.italic
    found = (_load_font(*files[variant], size) for files in _FONTS[item.family])
    font = next((f for f in found if f), None) or ImageFont.load_default(size)
    text = "".join(item.lines)
    if not text.isascii() and (missing := _missing_glyphs(font, text)):
        for path in _WIDE_COVERAGE:
            wide = _load_font(path, 0, size)
            if wide and _missing_glyphs(wide, text) < missing:
                return wide
    return font


def _arrow_head(item: _Item) -> list[tuple[float, float]]:
    (x1, y1), (x2, y2) = item.points
    length, angle = max(10, item.width * 4), math.atan2(y2 - y1, x2 - x1)
    return [(x2, y2)] + [
        (x2 - length * math.cos(angle + turn), y2 - length * math.sin(angle + turn))
        for turn in (-math.pi / 6, math.pi / 6)
    ]


def _bounds(item: _Item) -> Box:
    if item.kind == "text":
        (x, y), font = item.points[0], _font(item)
        width = max(font.getlength(line) for line in item.lines)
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

def _paint(draw: ImageDraw.ImageDraw, item: _Item, left: float, top: float, k: float) -> None:
    def at(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [((x - left) * k, (y - top) * k) for x, y in points]

    pts, width = at(item.points), max(1, round(item.width * k))
    r = width / 2
    if item.kind == "text":
        font, (x, y) = _font(item, k), pts[0]
        for i, line in enumerate(item.lines):
            draw.text((x, y + (i + 1) * item.size * 1.35 * k), line, fill=item.stroke, font=font, anchor="ls")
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
    draw = ImageDraw.Draw(img)
    for item in items:
        if item.kind == "image":
            _paste(img, item, left, top, k)
            continue
        if item.opacity == 1 and item.stroke[3] == 255 and (not item.fill or item.fill[3] == 255):
            _paint(draw, item, left, top, k)
            continue
        # See-through items are painted on their own layer, then blended in
        b = _bounds(item)
        x1, y1 = max(0, math.floor((b[0] - left) * k) - 2), max(0, math.floor((b[1] - top) * k) - 2)
        x2, y2 = min(img.width, math.ceil((b[2] - left) * k) + 2), min(img.height, math.ceil((b[3] - top) * k) + 2)
        if x1 >= x2 or y1 >= y2:
            continue
        layer = Image.new("RGBA", (x2 - x1, y2 - y1), (*item.stroke[:3], 0))
        _paint(ImageDraw.Draw(layer), item, left + x1 / k, top + y1 / k, k)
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
