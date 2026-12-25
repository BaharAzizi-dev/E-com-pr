from pathlib import Path

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from catalog.demo_images import DEMO_IMAGE_DIR, demo_image_filename
from catalog.models import ProductImage
from catalog.tests import (
    TEST_MEDIA,
    login_client,
    make_approved_seller,
    make_product,
    make_store,
)
from core.management.commands.seed_demo import PRODUCTS

DEMO_PRODUCT_NAME = PRODUCTS[0]['name']


@override_settings(PRIVATE_UPLOADS_ROOT=TEST_MEDIA)
class DemoProductImageTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        TEST_MEDIA.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        if TEST_MEDIA.exists():
            for path in TEST_MEDIA.iterdir():
                if path.is_file():
                    path.unlink()

    def setUp(self):
        self.seller, self.cat = make_approved_seller('09123330001')
        self.store = make_store(self.seller, self.cat)
        self.static_card = (
            Path(settings.BASE_DIR) / 'static' / DEMO_IMAGE_DIR
            / demo_image_filename(DEMO_PRODUCT_NAME)
        )

    def _fetch(self, client, image):
        response = client.get(reverse('serve_product_image', args=[image.id]))
        body = b''.join(response.streaming_content)
        return response, body

    def test_committed_static_card_exists(self):
        self.assertTrue(self.static_card.is_file())

    def test_demo_image_falls_back_to_static_card(self):
        product = make_product(self.store, self.cat, name=DEMO_PRODUCT_NAME)
        image = ProductImage.objects.create(
            product_id=product.id,
            file_path=demo_image_filename(DEMO_PRODUCT_NAME),
            sort_order=1,
        )
        response, body = self._fetch(self.client, image)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body, self.static_card.read_bytes())

    def test_private_upload_takes_precedence_over_static_card(self):
        product = make_product(self.store, self.cat, name=DEMO_PRODUCT_NAME)
        filename = demo_image_filename(DEMO_PRODUCT_NAME)
        (TEST_MEDIA / filename).write_bytes(b'private-upload-bytes')
        image = ProductImage.objects.create(
            product_id=product.id, file_path=filename, sort_order=1
        )
        response, body = self._fetch(self.client, image)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body, b'private-upload-bytes')

    def test_missing_private_non_demo_file_is_404(self):
        product = make_product(self.store, self.cat, name='Uploaded only')
        image = ProductImage.objects.create(
            product_id=product.id, file_path='0123456789abcdef.png', sort_order=1
        )
        response = self.client.get(reverse('serve_product_image', args=[image.id]))
        self.assertEqual(response.status_code, 404)

    def test_inactive_product_demo_image_still_requires_owner_or_admin(self):
        product = make_product(
            self.store, self.cat, name=DEMO_PRODUCT_NAME, active=False
        )
        image = ProductImage.objects.create(
            product_id=product.id,
            file_path=demo_image_filename(DEMO_PRODUCT_NAME),
            sort_order=1,
        )
        url = reverse('serve_product_image', args=[image.id])
        self.assertEqual(self.client.get(url).status_code, 404)
        response, _ = self._fetch(login_client(self.seller), image)
        self.assertEqual(response.status_code, 200)
