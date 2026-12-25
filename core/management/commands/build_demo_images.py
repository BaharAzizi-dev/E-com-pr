"""Build the committed static card images used by ``seed_demo`` products.

Writes deterministic PNG files into ``static/img/demo-products``. It does not
touch the database or private uploads. Re-run it whenever the demo product
list in ``seed_demo.PRODUCTS`` changes, then commit the resulting files.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from catalog.demo_images import DEMO_IMAGE_DIR, demo_image_filename, render_demo_card
from core.management.commands.seed_demo import PRODUCTS


class Command(BaseCommand):
    help = 'Build the static demo product card images used by seed_demo.'

    def handle(self, *args, **options):
        out_dir = Path(settings.BASE_DIR) / 'static' / DEMO_IMAGE_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        written = 0
        for item in PRODUCTS:
            filename = demo_image_filename(item['name'])
            (out_dir / filename).write_bytes(render_demo_card(item['name']))
            written += 1
        self.stdout.write(f'Built {written} demo product image(s) in {out_dir}')
