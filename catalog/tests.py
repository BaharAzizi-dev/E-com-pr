import io
import json
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from PIL import Image

from catalog.models import Category, ProductImage, SellerProfile, StockMovement
from core.models import Product, Store, User

TEST_MEDIA = Path(settings.BASE_DIR) / '_test_private_uploads'


def make_user(phone, roles=()):
    now = timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO app_user(phone,display_name,status,created_at) VALUES(%s,%s,'active',%s) RETURNING id",
            [phone, phone, now],
        )
        uid = cur.fetchone()[0]
        for r in roles:
            cur.execute(
                "INSERT INTO user_role(user_id,role,status,created_at) VALUES(%s,%s,'active',%s) ON CONFLICT DO NOTHING",
                [uid, r, now],
            )
    return User.objects.get(id=uid)


def login_client(user):
    c = Client()
    c.force_login(user)
    return c


def make_category(name='Cat', active=True, sort=0):
    return Category.objects.create(name=name, is_active=active, sort_order=sort)


def make_approved_seller(phone='09120000001', cat=None):
    cat = cat or make_category(f'cat-{phone}')
    user = make_user(phone, roles=('buyer', 'seller'))
    SellerProfile.objects.create(
        user_id=user.id, store_name=f'Store {phone}', description='', activity_category=cat.name,
        dorm_building='D1', review_status='approved', terms_accepted_at=timezone.now(),
    )
    return user, cat


def make_store(seller, cat, name='MyStore', status='active'):
    return Store.objects.create(seller_id=seller.id, category_id=cat.id, name=name, description='', status=status)


def make_product(store, cat, name='Prod', price=10000, on_hand=10, reserved=0, active=True):
    return Product.objects.create(
        store_id=store.id, category_id=cat.id, name=name, description='', price=price,
        stock_on_hand=on_hand, stock_reserved=reserved, is_active=active,
    )


def png_upload(name='x.png', size=(10, 10), color=(255, 0, 0)):
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, format='PNG')
    buf.seek(0)
    return SimpleUploadedFile(name, buf.read(), content_type='image/png')


@override_settings(PRIVATE_UPLOADS_ROOT=TEST_MEDIA)
class CatalogBase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        TEST_MEDIA.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        if TEST_MEDIA.exists():
            for p in TEST_MEDIA.iterdir():
                if p.is_file():
                    try:
                        p.unlink()
                    except PermissionError:
                        pass


class SellerApplicationTests(CatalogBase):
    def setUp(self):
        super().setUp()
        self.cat = make_category('Food')
        self.buyer = make_user('09120000101', roles=('buyer',))
        self.admin = make_user('09120000100', roles=('buyer', 'admin'))

    def apply(self, client, dorm='خوابگاه ۱'):
        return client.post('/sell/apply/', {
            'store_name': 'S1', 'description': 'd', 'activity_category': self.cat.name,
            'dorm_building': dorm, 'terms_accepted': 'on',
        })

    def test_ac02_unapproved_cannot_create_store(self):
        c = login_client(self.buyer)
        # no profile at all
        r = c.post('/sell/store/', {'name': 'X', 'description': '', 'category': str(self.cat.id), 'delivery_instructions': '', 'delivery_contact': ''})
        self.assertIn(r.status_code, (403, 404))
        self.assertFalse(Store.objects.filter(seller_id=self.buyer.id).exists())
        # pending
        self.apply(c)
        profile = SellerProfile.objects.get(user_id=self.buyer.id)
        self.assertEqual(profile.review_status, 'pending_review')
        r = c.post('/sell/store/', {'name': 'X', 'description': '', 'category': str(self.cat.id), 'delivery_instructions': '', 'delivery_contact': ''})
        self.assertIn(r.status_code, (403, 404))
        self.assertFalse(Store.objects.filter(seller_id=self.buyer.id).exists())
        # rejected
        ac = login_client(self.admin)
        r = ac.post(f'/manage/seller-applications/{self.buyer.id}/review/', {'action': 'reject', 'reason': 'bad'})
        self.assertEqual(r.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.review_status, 'rejected')
        r = c.post('/sell/store/', {'name': 'X', 'description': '', 'category': str(self.cat.id), 'delivery_instructions': '', 'delivery_contact': ''})
        self.assertIn(r.status_code, (403, 404))
        self.assertFalse(Store.objects.filter(seller_id=self.buyer.id).exists())
        # approved can
        # reapply then approve
        self.apply(c)
        r = ac.post(f'/manage/seller-applications/{self.buyer.id}/review/', {'action': 'approve', 'reason': 'ok'})
        self.assertEqual(r.status_code, 302)
        r = c.post('/sell/store/', {'name': 'OKStore', 'description': '', 'category': str(self.cat.id), 'delivery_instructions': '', 'delivery_contact': ''})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Store.objects.filter(seller_id=self.buyer.id, name='OKStore').exists())

    def test_reject_requires_reason_and_audit(self):
        c = login_client(self.buyer)
        self.apply(c)
        ac = login_client(self.admin)
        for reason in ['', '   ', None]:
            data = {'action': 'reject'}
            if reason is not None:
                data['reason'] = reason
            r = ac.post(f'/manage/seller-applications/{self.buyer.id}/review/', data)
            self.assertEqual(SellerProfile.objects.get(user_id=self.buyer.id).review_status, 'pending_review')
        r = ac.post(f'/manage/seller-applications/{self.buyer.id}/review/', {'action': 'reject', 'reason': 'مدارک ناقص'})
        self.assertEqual(r.status_code, 302)
        with connection.cursor() as cur:
            cur.execute("SELECT action, reason FROM audit_log WHERE target_type='seller_profile' AND target_id=%s AND action='seller_application.rejected'", [self.buyer.id])
            row = cur.fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row[1], 'مدارک ناقص')
        # approve audit
        self.apply(c)
        r = ac.post(f'/manage/seller-applications/{self.buyer.id}/review/', {'action': 'approve', 'reason': 'تأیید شد'})
        self.assertEqual(r.status_code, 302)
        with connection.cursor() as cur:
            cur.execute("SELECT reason FROM audit_log WHERE target_id=%s AND action='seller_application.approved'", [self.buyer.id])
            self.assertEqual(cur.fetchone()[0], 'تأیید شد')
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM user_role WHERE user_id=%s AND role='seller' AND status='active'", [self.buyer.id])
            self.assertIsNotNone(cur.fetchone())

    def test_reapply_updates_same_row_and_keeps_prior_reason(self):
        c = login_client(self.buyer)
        self.apply(c, dorm='D-A')
        ac = login_client(self.admin)
        ac.post(f'/manage/seller-applications/{self.buyer.id}/review/', {'action': 'reject', 'reason': 'first'})
        self.apply(c, dorm='D-B')
        self.assertEqual(SellerProfile.objects.filter(user_id=self.buyer.id).count(), 1)
        p = SellerProfile.objects.get(user_id=self.buyer.id)
        self.assertEqual(p.review_status, 'pending_review')
        self.assertIsNone(p.review_reason)
        with connection.cursor() as cur:
            cur.execute("SELECT before_state FROM audit_log WHERE target_id=%s AND action='seller_application.reapplied' ORDER BY id DESC LIMIT 1", [self.buyer.id])
            before = cur.fetchone()[0]
        if isinstance(before, str):
            before = json.loads(before)
        self.assertEqual(before.get('review_reason'), 'first')

    def test_prv01_dorm_hidden(self):
        c = login_client(self.buyer)
        self.apply(c, dorm='SECRET-DORM-77')
        ac = login_client(self.admin)
        # admin sees it
        r = ac.get('/manage/seller-applications/')
        self.assertContains(r, 'SECRET-DORM-77')
        # seller status page does not
        r = c.get('/sell/status/')
        self.assertNotContains(r, 'SECRET-DORM-77')
        # seller apply reapply page does not prefill/show
        ac.post(f'/manage/seller-applications/{self.buyer.id}/review/', {'action': 'reject', 'reason': 'x'})
        r = c.get('/sell/apply/')
        self.assertNotContains(r, 'SECRET-DORM-77')
        # anonymous public pages: search/home/category/product contain no dorm field; scan key public endpoints
        seller, cat = make_approved_seller('09120000109', cat=self.cat)
        store = make_store(seller, cat, 'PubStore')
        prod = make_product(store, cat, 'PubProd')
        for url in ['/', f'/products/{prod.id}/', '/search/?q=Pub', f'/categories/{cat.id}/']:
            resp = Client().get(url)
            self.assertNotContains(resp, 'SECRET-DORM-77')


class BrowsingTests(CatalogBase):
    def setUp(self):
        super().setUp()
        self.cat = make_category('Food')
        self.cat2 = make_category('Empty', active=True)
        self.inactive_cat = make_category('Hidden', active=False)
        self.seller, _ = make_approved_seller('09120000201', cat=self.cat)
        self.store = make_store(self.seller, self.cat)
        self.prod = make_product(self.store, self.cat, name='Apple Pie', on_hand=10)

    def test_inactive_and_empty_categories_hidden(self):
        r = Client().get('/')
        self.assertContains(r, 'Food')
        self.assertNotContains(r, 'Empty')
        self.assertNotContains(r, 'Hidden')

    def test_category_lists_only_stores_with_active_instock(self):
        # out of stock product store excluded
        s2user, _ = make_approved_seller('09120000202', cat=self.cat)
        s2 = make_store(s2user, self.cat, name='NoStockStore')
        make_product(s2, self.cat, name='Gone', on_hand=0)
        # inactive product excluded
        s3user, _ = make_approved_seller('09120000203', cat=self.cat)
        s3 = make_store(s3user, self.cat, name='InactiveProdStore')
        make_product(s3, self.cat, name='Off', on_hand=5, active=False)
        r = Client().get(f'/categories/{self.cat.id}/')
        self.assertContains(r, 'MyStore')
        self.assertNotContains(r, 'NoStockStore')
        self.assertNotContains(r, 'InactiveProdStore')

    def test_search_rules(self):
        c = Client()
        # active only
        make_product(self.store, self.cat, name='HiddenX', active=False)
        r = c.get('/search/', {'q': 'HiddenX'})
        self.assertContains(r, 'نتیجه‌ای یافت نشد')
        # no results message
        r = c.get('/search/', {'q': 'zzznomatch'})
        self.assertContains(r, 'نتیجه‌ای یافت نشد')
        # wildcard literal
        make_product(self.store, self.cat, name='100% Real')
        r = c.get('/search/', {'q': '100%'})
        self.assertContains(r, '100% Real')
        make_product(self.store, self.cat, name='under_score')
        r = c.get('/search/', {'q': 'under_score'})
        self.assertContains(r, 'under_score')
        # normalization Arabic/Persian letters and digits
        make_product(self.store, self.cat, name='کیک یزد ۱۲۳')
        r = c.get('/search/', {'q': 'كيك يزد 123'})
        self.assertContains(r, 'کیک یزد')

    def test_stock_label_boundaries(self):
        c = Client()
        def check(avail, label):
            p = make_product(self.store, self.cat, name=f'A{avail}-{label}', on_hand=avail, reserved=0)
            r = c.get(f'/products/{p.id}/')
            self.assertContains(r, label)
        check(0, 'ناموجود')
        check(1, 'محدود')
        check(4, 'محدود')
        check(5, 'موجود')
        check(20, 'موجود')

    def test_product_detail_cart_enabled(self):
        # Phase 3 replaced the temporary disabled placeholder with the real
        # F-07 add-to-cart control. The old assertion encoded that placeholder,
        # which the PRD marked as "left for F-06/F-07", so it is now obsolete.
        r = Client().get(f'/products/{self.prod.id}/')
        self.assertContains(r, 'action="/cart/items/add/"')
        self.assertContains(r, 'name="product_id"')
        self.assertNotContains(r, 'سبد خرید در بخش بعدی')

    def test_phone_layout_markers(self):
        home = Client().get('/')
        self.assertContains(home, 'name="viewport"')
        self.assertContains(home, 'class="card-list"')
        self.assertContains(home, '@media (max-width: 600px)')
        detail = Client().get(f'/products/{self.prod.id}/')
        # Phase C product gallery keeps the product-images hook and adds the
        # slideshow class product-gallery (documented in PROGRESS.md).
        self.assertContains(detail, 'class="product-images product-gallery"')
        self.assertContains(detail, 'max-width: 100%')


class StoreProductTests(CatalogBase):
    def setUp(self):
        super().setUp()
        self.cat = make_category('Food')
        self.seller, _ = make_approved_seller('09120000301', cat=self.cat)
        self.seller_c = login_client(self.seller)
        self.seller_c.post('/sell/store/', {'name': 'S1', 'description': '', 'category': str(self.cat.id), 'delivery_instructions': '', 'delivery_contact': ''})
        self.store = Store.objects.get(seller_id=self.seller.id)

    def test_one_store_per_seller(self):
        self.seller_c.post('/sell/store/', {'name': 'S2', 'description': '', 'category': str(self.cat.id), 'delivery_instructions': '', 'delivery_contact': ''})
        self.assertEqual(Store.objects.filter(seller_id=self.seller.id).count(), 1)
        # direct DB
        with self.assertRaises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
            cur.execute("INSERT INTO store(seller_id,category_id,name,description,status,delivery_instructions,created_at,updated_at) VALUES(%s,%s,'X','','active','',now(),now())", [self.seller.id, self.cat.id])

    def test_price_validation(self):
        url = '/sell/products/new/'
        bads = ['0', '-1', '1.5', 'abc', '', ' ']
        for val in bads:
            r = self.seller_c.post(url, {'name': 'P', 'category': str(self.cat.id), 'description': '', 'price': val, 'stock_on_hand': '1', 'is_active': 'on'})
            self.assertEqual(Product.objects.filter(store_id=self.store.id).count(), 0, msg=f'accepted price {val!r}')
        r = self.seller_c.post(url, {'name': 'P', 'category': str(self.cat.id), 'description': '', 'price': '1000', 'stock_on_hand': '1', 'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Product.objects.filter(store_id=self.store.id).count(), 1)

    def test_ac03_stock_floor(self):
        p = make_product(self.store, self.cat, on_hand=10, reserved=4)
        # seller form
        r = self.seller_c.post(f'/sell/products/{p.id}/edit/', {'name': p.name, 'category': str(self.cat.id), 'description': '', 'price': str(p.price), 'stock_on_hand': '3', 'is_active': 'on'})
        p.refresh_from_db()
        self.assertEqual(p.stock_on_hand, 10)
        # DB constraint direct
        with self.assertRaises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
            cur.execute("UPDATE product SET stock_on_hand=3 WHERE id=%s", [p.id])
        # valid
        r = self.seller_c.post(f'/sell/products/{p.id}/edit/', {'name': p.name, 'category': str(self.cat.id), 'description': '', 'price': str(p.price), 'stock_on_hand': '4', 'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        p.refresh_from_db()
        self.assertEqual(p.stock_on_hand, 4)

    def test_stock_movement_atomic(self):
        # create with stock -> movement
        self.seller_c.post('/sell/products/new/', {'name': 'P', 'category': str(self.cat.id), 'description': '', 'price': '1000', 'stock_on_hand': '5', 'is_active': 'on'})
        p = Product.objects.get(store_id=self.store.id)
        moves = list(StockMovement.objects.filter(product_id=p.id))
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0].delta_on_hand, 5)
        # edit stock -> another movement
        self.seller_c.post(f'/sell/products/{p.id}/edit/', {'name': 'P', 'category': str(self.cat.id), 'description': '', 'price': '1000', 'stock_on_hand': '8', 'is_active': 'on'})
        moves = list(StockMovement.objects.filter(product_id=p.id).order_by('id'))
        self.assertEqual(len(moves), 2)
        self.assertEqual(moves[-1].delta_on_hand, 3)
        # failed edit (floor) -> no new movement
        with connection.cursor() as cur:
            cur.execute("UPDATE product SET stock_reserved=7 WHERE id=%s", [p.id])
        self.seller_c.post(f'/sell/products/{p.id}/edit/', {'name': 'P', 'category': str(self.cat.id), 'description': '', 'price': '1000', 'stock_on_hand': '1', 'is_active': 'on'})
        self.assertEqual(StockMovement.objects.filter(product_id=p.id).count(), 2)


class IsolationTests(CatalogBase):
    def test_t23_seller_cannot_access_other_seller_resources(self):
        cat = make_category('Food')
        a, _ = make_approved_seller('09120000401', cat=cat)
        b, _ = make_approved_seller('09120000402', cat=cat)
        make_store(a, cat, 'AStore')
        store_b = make_store(b, cat, 'BStore')
        prod_b = make_product(store_b, cat, 'BProd')
        ac = login_client(a)
        # cannot edit B product
        r = ac.get(f'/sell/products/{prod_b.id}/edit/')
        self.assertIn(r.status_code, (403, 404))
        r = ac.post(f'/sell/products/{prod_b.id}/edit/', {'name': 'X', 'category': str(cat.id), 'description': '', 'price': '1000', 'stock_on_hand': '1', 'is_active': 'on'})
        self.assertIn(r.status_code, (403, 404))
        prod_b.refresh_from_db()
        self.assertEqual(prod_b.name, 'BProd')
        # cannot upload image to B product
        r = ac.post(f'/sell/products/{prod_b.id}/images/', {'image': png_upload()})

        self.assertIn(r.status_code, (403, 404))
        self.assertFalse(ProductImage.objects.filter(product_id=prod_b.id).exists())
        # buyer and anonymous refused on seller pages
        buyer = make_user('09120000409', roles=('buyer',))
        bc = login_client(buyer)
        for url in ['/sell/store/', '/sell/products/', '/sell/products/new/']:
            self.assertIn(bc.get(url).status_code, (302, 403, 404))  # login/deny; role_required 404
        for url in ['/sell/store/', '/sell/products/']:
            self.assertIn(Client().get(url).status_code, (302, 403, 404))


@override_settings(PRIVATE_UPLOADS_ROOT=TEST_MEDIA)
class ImageTests(CatalogBase):
    def setUp(self):
        super().setUp()
        self.cat = make_category('Food')
        self.seller, _ = make_approved_seller('09120000501', cat=self.cat)
        self.sc = login_client(self.seller)
        self.sc.post('/sell/store/', {'name': 'S', 'description': '', 'category': str(self.cat.id), 'delivery_instructions': '', 'delivery_contact': ''})
        self.store = Store.objects.get(seller_id=self.seller.id)
        self.sc.post('/sell/products/new/', {'name': 'P', 'category': str(self.cat.id), 'description': '', 'price': '1000', 'stock_on_hand': '1', 'is_active': 'on'})
        self.prod = Product.objects.get(store_id=self.store.id)
        self.url = f'/sell/products/{self.prod.id}/images/'

    def _upload(self, f):
        return self.sc.post(self.url, {'image': f})

    def test_reject_bad_images(self):
        # text renamed .jpg
        f = SimpleUploadedFile('x.jpg', b'not an image', content_type='image/jpeg')
        self._upload(f); self.assertEqual(ProductImage.objects.filter(product_id=self.prod.id).count(), 0)
        # SVG
        f = SimpleUploadedFile('x.svg', b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', content_type='image/svg+xml')
        self._upload(f); self.assertEqual(ProductImage.objects.filter(product_id=self.prod.id).count(), 0)
        # oversized
        big = SimpleUploadedFile('x.png', b'\x89PNG\r\n\x1a\n' + b'a' * (6 * 1024 * 1024), content_type='image/png')
        self._upload(big); self.assertEqual(ProductImage.objects.filter(product_id=self.prod.id).count(), 0)
        # huge dimension (decompression bomb guard by pixels)
        buf = io.BytesIO(); Image.new('RGB', (6000, 6000)).save(buf, format='PNG'); buf.seek(0)
        self._upload(SimpleUploadedFile('big.png', buf.read(), content_type='image/png'))
        self.assertEqual(ProductImage.objects.filter(product_id=self.prod.id).count(), 0)
        # double ext / traversal name - neutralized by random name and should still accept if valid image
        buf = io.BytesIO(); Image.new('RGB', (5, 5)).save(buf, format='PNG'); buf.seek(0)
        self._upload(SimpleUploadedFile('../../x.php.png', buf.read(), content_type='image/png'))
        self.assertEqual(ProductImage.objects.filter(product_id=self.prod.id).count(), 1)
        img = ProductImage.objects.get(product_id=self.prod.id)
        self.assertNotIn('..', img.file_path); self.assertNotIn('/', img.file_path); self.assertNotIn('\\', img.file_path)
        self.assertRegex(img.file_path, r'^[0-9a-f]+\.(png|jpg|webp)$')
        # stored outside static
        static = Path(settings.BASE_DIR) / 'static'
        if static.exists():
            self.assertFalse(any(static.rglob(img.file_path)))
        self.assertTrue((TEST_MEDIA / img.file_path).exists())

    def test_sixth_image_refused(self):
        for i in range(5):
            buf = io.BytesIO(); Image.new('RGB', (5, 5), (i, 0, 0)).save(buf, format='PNG'); buf.seek(0)
            self._upload(SimpleUploadedFile(f'{i}.png', buf.read(), content_type='image/png'))
        self.assertEqual(ProductImage.objects.filter(product_id=self.prod.id).count(), 5)
        buf = io.BytesIO(); Image.new('RGB', (5, 5)).save(buf, format='PNG'); buf.seek(0)
        self._upload(SimpleUploadedFile('5.png', buf.read(), content_type='image/png'))
        self.assertEqual(ProductImage.objects.filter(product_id=self.prod.id).count(), 5)

    def test_inactive_image_access(self):
        buf = io.BytesIO(); Image.new('RGB', (5, 5)).save(buf, format='PNG'); buf.seek(0)
        self._upload(SimpleUploadedFile('a.png', buf.read(), content_type='image/png'))
        img = ProductImage.objects.get(product_id=self.prod.id)
        # public ok while active
        self.assertEqual(Client().get(f'/images/{img.id}/').status_code, 200)
        # make inactive
        self.prod.is_active = False; self.prod.save(update_fields=['is_active'])
        self.assertEqual(Client().get(f'/images/{img.id}/').status_code, 404)
        buyer = make_user('09120000509', roles=('buyer',))
        self.assertEqual(login_client(buyer).get(f'/images/{img.id}/').status_code, 404)
        self.assertEqual(self.sc.get(f'/images/{img.id}/').status_code, 200)
        admin = make_user('09120000500', roles=('buyer', 'admin'))
        self.assertEqual(login_client(admin).get(f'/images/{img.id}/').status_code, 200)
        # active product in inactive store => owner/admin only
        self.prod.is_active = True; self.prod.save(update_fields=['is_active'])
        self.store.status = 'inactive'; self.store.save(update_fields=['status'])
        self.assertEqual(Client().get(f'/images/{img.id}/').status_code, 404)
        self.assertEqual(self.sc.get(f'/images/{img.id}/').status_code, 200)


class SecurityTests(CatalogBase):
    def test_xss_escaped(self):
        cat = make_category('Food')
        seller, _ = make_approved_seller('09120000601', cat=cat)
        store = make_store(seller, cat)
        p = make_product(store, cat, name='<script>alert(1)</script>')
        r = Client().get(f'/products/{p.id}/')
        self.assertNotContains(r, '<script>alert(1)</script>', html=False)
        self.assertContains(r, '&lt;script&gt;')

    def test_csrf_required(self):
        c = Client(enforce_csrf_checks=True)
        buyer = make_user('09120000609', roles=('buyer',))
        c.force_login(buyer)
        self.assertEqual(c.post('/sell/apply/', {'store_name': 'x'}).status_code, 403)
        admin = make_user('09120000600', roles=('buyer', 'admin'))
        ac = Client(enforce_csrf_checks=True); ac.force_login(admin)
        self.assertEqual(ac.post('/manage/categories/new/', {'name': 'x'}).status_code, 403)
