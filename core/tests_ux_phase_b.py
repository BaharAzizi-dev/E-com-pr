"""Phase B tests: simplified header, role panels and the B4 visibility audit."""
import re

from django.test import override_settings

from catalog.models import ProductImage
from catalog.tests import (
    CatalogBase,
    login_client,
    make_approved_seller,
    make_category,
    make_product,
    make_store,
    make_user,
)

INTERNAL_HREF = re.compile(r'href="(/[^"#]*)(?:#[^"]*)?"')


def _hrefs(fragment):
    return {m.group(1) for m in INTERNAL_HREF.finditer(fragment)}


@override_settings(PAYMENT_MODE='mock')
class HeaderMenuTests(CatalogBase):
    def test_header_is_simplified_with_one_account_dropdown(self):
        buyer = make_user('09123000001', roles=('buyer',))
        html = login_client(buyer).get('/').content.decode()
        navbar = re.search(r'<nav class="navbar".*?</nav>\s*<main', html, re.DOTALL).group(0)
        self.assertIn('<details class="account-menu">', navbar)
        self.assertIn('<summary', navbar)
        self.assertEqual(navbar.count('action="/accounts/logout/"'), 1)
        self.assertIn('href="/notifications/"', navbar)
        self.assertIn('href="/cart/"', navbar)
        menu = re.search(
            r'<nav class="account-menu-panel".*?</nav>', navbar, re.DOTALL
        ).group(0)
        self.assertIn('href="/account/"', menu)
        self.assertIn('href="/orders/"', menu)
        self.assertIn('شروع فروشندگی', menu)
        self.assertIn('href="/sell/apply/"', menu)
        self.assertNotIn('href="/sell/"', menu)
        self.assertNotIn('href="/manage/"', menu)
        # Seller/admin links are not shown to a plain buyer at all.
        self.assertNotIn('/sell/orders/', navbar)
        self.assertNotIn('/manage/payouts/', navbar)

    def test_seller_with_pending_application_sees_status_instead_of_start(self):
        buyer = make_user('09123000002', roles=('buyer',))
        from catalog.models import SellerProfile

        SellerProfile.objects.create(
            user_id=buyer.id,
            store_name='Pending',
            description='',
            activity_category='سایر',
            dorm_building='D1',
            review_status='pending_review',
            terms_accepted_at='2026-01-01T00:00:00Z',
        )
        html = login_client(buyer).get('/').content.decode()
        self.assertIn('href="/sell/status/"', html)
        self.assertIn('وضعیت درخواست من', html)
        self.assertNotIn('شروع فروشندگی', html)

    def test_approved_seller_has_panel_links_and_no_start_link(self):
        cat = make_category('خوراکی و شیرینی')
        seller, _ = make_approved_seller('09123000003', cat=cat)
        html = login_client(seller).get('/').content.decode()
        self.assertIn('href="/sell/"', html)
        self.assertIn('پنل فروشنده', html)
        self.assertIn('href="/sell/products/"', html)
        self.assertNotIn('شروع فروشندگی', html)
        self.assertNotIn('وضعیت درخواست من', html)


@override_settings(PAYMENT_MODE='mock')
class RolePanelTests(CatalogBase):
    def test_seller_panel_tiles_counts_and_products_list(self):
        cat = make_category('خوراکی و شیرینی')
        seller, _ = make_approved_seller('09123000011', cat=cat)
        store = make_store(seller, cat, 'PanelStore')
        product = make_product(store, cat, name='Demo Cookie', active=False)
        ProductImage.objects.create(product_id=product.id, file_path='x.png', sort_order=1)
        client = login_client(seller)
        panel = client.get('/sell/')
        self.assertEqual(panel.status_code, 200)
        for text in ('پنل فروشنده', 'سفارش‌های جدید', 'محصولات من', 'فروشگاه من',
                     'کیف پول', 'تاریخچه فروش'):
            self.assertContains(panel, text)
        self.assertContains(panel, '>1<')
        products = client.get('/sell/products/')
        self.assertEqual(products.status_code, 200)
        self.assertContains(products, 'افزودن محصول')
        self.assertContains(products, 'href="/sell/products/new/"')
        self.assertContains(products, 'Demo Cookie')
        self.assertContains(products, f'/images/{ProductImage.objects.get().id}/')
        self.assertContains(products, 'غیرفعال')

    def test_admin_panel_tiles_and_today_tasks(self):
        admin = make_user('09123000012', roles=('admin',))
        client = login_client(admin)
        page = client.get('/manage/')
        self.assertEqual(page.status_code, 200)
        for text in ('پنل مدیریت', 'کارهای امروز', 'درخواست‌های فروشندگی',
                     'صف پرداخت‌ها', 'سفارش‌ها و پرداخت‌ها', 'بازپرداخت‌ها',
                     'کاربران', 'دسته‌بندی‌ها', 'داشبورد مالی', 'تاریخچهٔ حسابرسی'):
            self.assertContains(page, text)


@override_settings(PAYMENT_MODE='mock')
class B4VisibilityAuditTests(CatalogBase):
    """Every named user URL is reachable from the header/account menu or the
    role panel, and every link there resolves for that role.

    Deliberate exclusions (not "user pages" in the header map): logout is a
    POST form; admin-only mutation endpoints (`/manage/.../approve/` etc.) are
    actions inside pages, not navigation; `/sell/rooms` none exist; product and
    category detail URLs are data links, not named user pages.
    """

    def _audit(self, user, expected_header, panel_url=None, expected_panel=()):
        client = login_client(user)
        home = client.get('/')
        self.assertEqual(home.status_code, 200)
        html = home.content.decode()
        navbar = re.search(r'<nav class="navbar".*?</nav>\s*<main', html, re.DOTALL).group(0)
        header_links = _hrefs(navbar)
        for url in expected_header:
            self.assertIn(url, header_links, msg=f'header/account menu missing {url}')
        for url in header_links:
            response = client.get(url)
            self.assertEqual(response.status_code, 200, msg=f'header link {url}')

        if panel_url:
            panel = client.get(panel_url)
            self.assertEqual(panel.status_code, 200, msg=panel_url)
            main = re.search(r'<main.*?</main>', panel.content.decode(), re.DOTALL).group(0)
            panel_links = _hrefs(main)
            for url in expected_panel:
                self.assertIn(url, panel_links, msg=f'panel {panel_url} missing {url}')
            for url in panel_links:
                response = client.get(url)
                self.assertEqual(
                    response.status_code, 200, msg=f'panel {panel_url} link {url}'
                )

    def test_b4_buyer_visibility(self):
        buyer = make_user('09123000021', roles=('buyer',))
        self._audit(
            buyer,
            expected_header={
                '/', '/account/', '/notifications/', '/cart/', '/orders/',
                '/sell/apply/',
            },
        )

    def test_b4_seller_visibility(self):
        cat = make_category('خوراکی و شیرینی')
        seller, _ = make_approved_seller('09123000022', cat=cat)
        make_store(seller, cat, 'AuditStore')
        self._audit(
            seller,
            expected_header={
                '/', '/account/', '/notifications/', '/cart/', '/orders/',
                '/sell/', '/sell/orders/', '/sell/products/', '/sell/store/',
                '/sell/wallet/',
            },
            panel_url='/sell/',
            expected_panel={
                '/sell/orders/', '/sell/products/', '/sell/store/',
                '/sell/wallet/', '/sell/products/new/',
            },
        )

    def test_b4_admin_visibility(self):
        admin = make_user('09123000023', roles=('admin',))
        self._audit(
            admin,
            expected_header={
                '/', '/account/', '/notifications/', '/manage/',
                '/manage/seller-applications/', '/manage/payouts/',
                '/manage/orders/', '/manage/reports/', '/manage/audit/',
                '/sell/apply/',
            },
            panel_url='/manage/',
            expected_panel={
                '/manage/seller-applications/', '/manage/payouts/', '/manage/orders/',
                '/manage/refunds/', '/manage/users/', '/manage/categories/',
                '/manage/reports/', '/manage/audit/',
            },
        )

    def test_b4_anonymous_visibility(self):
        # Anonymous header = logo, search, category chips, login, signup.
        from django.test import Client

        html = Client().get('/').content.decode()
        navbar = re.search(r'<nav class="navbar".*?</nav>\s*<main', html, re.DOTALL).group(0)
        links = _hrefs(navbar)
        for url in ('/', '/accounts/login/', '/accounts/signup/'):
            self.assertIn(url, links)
        self.assertIn('role="search"', navbar)
