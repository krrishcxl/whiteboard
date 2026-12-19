"""Pictures placed on boards.

Uploads are decoded and written out again, so what is stored is always a plain image:
upright, a sensible size, and without hidden data such as where a photo was taken.
"""
import io

from PIL import Image, ImageOps

MAX_UPLOAD = 20 * 1024 * 1024
MAX_BOARD_BYTES = 200 * 1024 * 1024
_MAX_SIDE = 2560
_MAX_PIXELS = 50_000_000
_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")


class BadImage(Exception):
    """The upload cannot be used; the message is safe to show to the user."""


def clean(data: bytes) -> tuple[bytes, str, int, int]:
    """Return (bytes, media type, width, height) of a safe copy of an uploaded image."""
    try:
        img = Image.open(io.BytesIO(data), formats=_FORMATS)
        too_big = img.width * img.height > _MAX_PIXELS
    except Exception:
        raise BadImage("This is not a PNG, JPEG, WebP or GIF image.")
    if too_big:
        raise BadImage("This image has too many pixels. The limit is 50 megapixels.")
    try:
        photo, profile = img.format == "JPEG", img.info.get("icc_profile") if img.mode in ("RGB", "RGBA") else None
        img.draft("RGB", (_MAX_SIDE, _MAX_SIDE))  # decodes a large JPEG at a lower size
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGBA" if img.has_transparency_data else "RGB")
        img.thumbnail((_MAX_SIDE, _MAX_SIDE), Image.Resampling.LANCZOS)
        img.info.clear()
        if photo:
            return _encode(img, "JPEG", profile)
        # PNG keeps screenshots crisp, but is wasteful for photos
        out = _encode(img, "PNG", profile)
        return out if len(out[0]) <= 2_000_000 else _encode(img, "WEBP", profile)
    except Exception:  # damaged files fail in many ways
        raise BadImage("This image is damaged and cannot be read.")


def _encode(img: Image.Image, fmt: str, profile: bytes | None) -> tuple[bytes, str, int, int]:
    buf = io.BytesIO()
    img.save(buf, fmt, icc_profile=profile, **({} if fmt == "PNG" else {"quality": 88}))
    return buf.getvalue(), f"image/{fmt.lower()}", img.width, img.height
