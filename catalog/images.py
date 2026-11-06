import io
import os
import secrets
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from PIL import Image, ImageOps, UnidentifiedImageError

ALLOWED_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp"}


class ImageValidationError(Exception):
    pass


def _max_bytes():
    return int(getattr(settings, "MAX_UPLOAD_BYTES", 5 * 1024 * 1024))


def _max_pixels():
    return int(getattr(settings, "MAX_IMAGE_PIXELS", 25_000_000))


def _max_side():
    return int(getattr(settings, "IMAGE_MAX_SIDE", 1600))


def validate_and_reencode(upload: UploadedFile):
    if upload is None:
        raise ImageValidationError("فایل تصویر الزامی است.")
    if getattr(upload, "size", 0) and upload.size > _max_bytes():
        raise ImageValidationError("حجم تصویر بیش از حد مجاز است.")
    ctype = (getattr(upload, "content_type", "") or "").lower()
    name_hint = (getattr(upload, "name", "") or "").lower()
    if "svg" in ctype or name_hint.endswith(".svg"):
        raise ImageValidationError("نوع تصویر مجاز نیست.")

    data = upload.read()
    if len(data) > _max_bytes():
        raise ImageValidationError("حجم تصویر بیش از حد مجاز است.")
    if not data:
        raise ImageValidationError("فایل تصویر خالی است.")

    Image.MAX_IMAGE_PIXELS = _max_pixels()
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        raise ImageValidationError("فایل تصویر معتبر نیست.")

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        raise ImageValidationError("فایل تصویر معتبر نیست.")

    fmt = (img.format or "").upper()
    if fmt not in ALLOWED_FORMATS:
        raise ImageValidationError("فقط تصویر JPEG، PNG یا WebP مجاز است.")
    w, h = img.size
    if w <= 0 or h <= 0 or (w * h) > _max_pixels():
        raise ImageValidationError("ابعاد تصویر بیش از حد مجاز است.")

    img = ImageOps.exif_transpose(img)
    max_side = _max_side()
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)

    ext = ALLOWED_FORMATS[fmt]
    out = io.BytesIO()
    save_fmt = fmt
    save_kwargs = {}
    if fmt == "JPEG":
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        save_kwargs = {"quality": 85, "optimize": True}
    elif fmt == "PNG":
        save_kwargs = {"optimize": True}
    elif fmt == "WEBP":
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        save_kwargs = {"quality": 85}
    img.save(out, format=save_fmt, **save_kwargs)
    name = f"{secrets.token_hex(16)}.{ext}"
    return out.getvalue(), name


def save_private_image(payload: bytes, filename: str):
    root = Path(getattr(settings, "PRIVATE_UPLOADS_ROOT"))
    root.mkdir(parents=True, exist_ok=True)
    safe = os.path.basename(filename)
    dest = root / safe
    with open(dest, "wb") as f:
        f.write(payload)
    return safe
