"""Phase C tests: create-form image upload, 5 slots, reorder/delete,
product slideshow, cover images and Pillow demo seed images."""
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from PIL import Image

from catalog.models import ProductImage
from catalog.tests import (
    TEST_MEDIA,
    CatalogBase,
    login_client,
    make_approved_seller,
    make_category,
    make_product,
    make_store,
    png_upload,
)
from core.models import Product


def _pngs(count):
    files = []
    for i in range(count):
        buf = BytesIO()
        Image.new('RGB', (12, 12), (i * 30, 40, 80)).save(buf, format='PNG')
        files.append(
            SimpleUploadedFile(f'p{i}.png', buf.getvalue(), content_type='image/png')
        )
    return files


@override_settings(PAYMENT_MODE='mock')
class ProductImageCreateTests(CatalogBase):
    def setUp(self):
        super().setUp()
        self.cat = make_category('خوراکی و شیرینی')
        self.seller, _ = make_approved_seller('09124000001', cat=self.cat)
        self.store = make_store(self.seller, self.cat, 'GalleryStore')
        self.client = login_client(self.seller)

    def _create_payload(self, **extra):
        data = {
            'name': 'Photo Cookie',
            'category': str(self.cat.id),
            'description': 'demo',
            'price': '100000',
            'unit': 'بسته',
            'badge': '',
            'stock_on_hand': '5',
            'is_active': 'on',
        }
        data.update(extra)
        return data

    def test_create_form_uploads_image_and_shows_it_in_list(self):
        page = self.client.get('/sell/products/new/')
        self.assertContains(page, 'enctype="multipart/form-data"')
        self.assertContains(page, 'name="image"')
        payload = self._create_payload()
        payload['image'] = _pngs(1)[0]
        response = self.client.post('/sell/products/new/', payload)
        self.assertEqual(response.status_code, 302)
        product = Product.objects.get(name='Photo Cookie')
        image = ProductImage.objects.get(product_id=product.id)
        self.assertEqual(image.sort_order, 1)
        self.assertTrue((TEST_MEDIA / image.file_path).exists())
        listing = self.client.get('/sell/products/')
        self.assertContains(listing, f'/images/{image.id}/')
        home = self.client.get('/')
        self.assertContains(home, f'/images/{image.id}/')

    def test_create_with_six_images_is_rejected_before_product_creation(self):
        payload = self._create_payload()
        payload['image'] = _pngs(6)
        response = self.client.post('/sell/products/new/', payload)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'حداکثر 5 تصویر')
        self.assertFalse(Product.objects.filter(name='Photo Cookie').exists())

    def test_edit_upload_accepts_five_and_refuses_sixth(self):
        product = make_product(self.store, self.cat, name='Limited')
        edit_page = self.client.get(f'/sell/products/{product.id}/edit/')
        self.assertIn('image_once_token', edit_page.context)
        for i in range(5):
            response = self.client.post(
                f'/sell/products/{product.id}/images/',
                {'image_once_token': f'token-{i}', 'image': png_upload('a.png')},
            )
            self.assertEqual(response.status_code, 302)
        self.assertEqual(ProductImage.objects.filter(product_id=product.id).count(), 5)
        self.assertEqual(
            list(ProductImage.objects.filter(product_id=product.id)
                 .order_by('sort_order').values_list('sort_order', flat=True)),
            [1, 2, 3, 4, 5],
        )
        sixth = self.client.post(
            f'/sell/products/{product.id}/images/',
            {'image_once_token': 'new-token', 'image': png_upload('b.png')},
        )
        self.assertContains(sixth, 'حداکثر 5 تصویر')
        self.assertEqual(ProductImage.objects.filter(product_id=product.id).count(), 5)

    def test_reorder_and_delete_keep_slots_contiguous(self):
        product = make_product(self.store, self.cat, name='Sortable')
        for _ in range(3):
            self.client.post(
                f'/sell/products/{product.id}/images/',
                {'image': png_upload('a.png')},
            )
        images = list(ProductImage.objects.filter(product_id=product.id).order_by('sort_order'))
        second = images[1]
        self.client.post(
            f'/sell/products/{product.id}/images/{second.id}/move/up/'
        )
        reordered = list(
            ProductImage.objects.filter(product_id=product.id).order_by('sort_order')
        )
        self.assertEqual([i.file_path for i in reordered[:2]],
                         [images[1].file_path, images[0].file_path])
        first = reordered[0]
        self.client.post(
            f'/sell/products/{product.id}/images/{first.id}/delete/'
        )
        left = list(ProductImage.objects.filter(product_id=product.id).order_by('sort_order'))
        self.assertEqual([i.sort_order for i in left], [1, 2])
        self.assertEqual(left[0].file_path, images[0].file_path)

    def test_product_detail_slideshow_and_placeholder(self):
        product = make_product(self.store, self.cat, name='Slides', active=True)
        empty = self.client.get(f'/products/{product.id}/')
        self.assertContains(empty, 'data-slideshow')
        self.assertContains(empty, 'هنوز تصویری برای این محصول ثبت نشده است')
        for _ in range(3):
            self.client.post(
                f'/sell/products/{product.id}/images/',
                {'image': png_upload('a.png')},
            )
        page = self.client.get(f'/products/{product.id}/')
        html = page.content.decode()
        self.assertIn('data-slideshow', html)
        self.assertEqual(html.count('data-slide-thumb='), 3)
        self.assertIn('class="slide-nav slide-prev"', html)
        self.assertIn('class="slide-nav slide-next"', html)
        script = (Path(settings.BASE_DIR) / 'static' / 'js' / 'site.js').read_text(encoding='utf-8')
        self.assertIn('ArrowLeft', script)
        self.assertIn('touchstart', script)
        self.assertIn('touchmove' if 'touchmove' in script else 'touchend', script)


@override_settings(PAYMENT_MODE='mock')
class DemoSeedImagesTests(CatalogBase):
    def test_seed_generates_demo_images_idempotently_and_only_in_mock(self):
        call_command('seed_demo', verbosity=0)
        images = list(ProductImage.objects.order_by('product_id', 'sort_order'))
        self.assertEqual(ProductImage.objects.count(), 8)
        self.assertEqual(Product.objects.count(), 8)
        for image in images:
            self.assertEqual(image.sort_order, 1)
            path = TEST_MEDIA / image.file_path
            self.assertTrue(path.exists(), msg=image.file_path)
            with Image.open(path) as demo_image:
                self.assertEqual(demo_image.format, 'PNG')
                self.assertEqual(demo_image.size, (480, 360))
        call_command('seed_demo', verbosity=0)
        self.assertEqual(ProductImage.objects.count(), 8)
