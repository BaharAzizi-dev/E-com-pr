"""Deterministic static card images for demo-seeded products.

``seed_demo`` stores the deterministic filename on each demo ``ProductImage``.
The PNG files are built once into ``static/img/demo-products`` by the
``build_demo_images`` management command and committed, so a staging deploy
with a read-only/ephemeral filesystem can still show demo product cards.
"""
import re
import zlib
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

DEMO_IMAGE_DIR = 'img/demo-products'
_DEMO_IMAGE_NAME = re.compile(r'^demo-[0-9a-f]{8}\.png$')
PALETTE = (
    (255, 122, 26), (255, 214, 102), (215, 245, 232),
    (255, 179, 198), (219, 234, 254), (249, 232, 207),
)


def demo_image_filename(name):
    """Stable basename derived from the product name."""
    digest = zlib.crc32(str(name).encode('utf-8')) & 0xFFFFFFFF
    return f'demo-{digest:08x}.png'


def is_demo_image_filename(filename):
    """True only for names this module can produce (no paths)."""
    return bool(_DEMO_IMAGE_NAME.match(filename or ''))


def render_demo_card(name):
    """Render one obviously fake demo card PNG and return its bytes."""
    color = PALETTE[zlib.crc32(str(name).encode('utf-8')) % len(PALETTE)]
    image = Image.new('RGB', (480, 360), color)
    draw = ImageDraw.Draw(image)
    ink = (35, 31, 32)
    draw.rectangle((14, 14, 466, 346), outline=ink, width=6)
    draw.ellipse((360, 30, 440, 110), fill=(255, 255, 255), outline=ink, width=4)
    draw.rectangle((36, 250, 200, 322), fill=(255, 255, 255), outline=ink, width=4)
    try:
        font = ImageFont.load_default(size=34)
        small = ImageFont.load_default(size=18)
    except TypeError:  # old Pillow without sized default font
        font = ImageFont.load_default()
        small = font
    title = str(name)
    try:
        draw.text((34, 50), title, fill=ink, font=font)
        draw.text((52, 272), 'Demo mock product', fill=ink, font=small)
    except (UnicodeEncodeError, OSError):
        draw.text((34, 50), 'Demo product', fill=ink, font=font)
        draw.text((52, 272), 'Demo mock product', fill=ink, font=small)
    buf = BytesIO()
    image.save(buf, format='PNG')
    return buf.getvalue()
