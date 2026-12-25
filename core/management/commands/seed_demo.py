"""Seed the demo accounts, categories and products described in PRD 12.4.

The command is intentionally mock-mode only.  It is idempotent: running it a
second time leaves the row counts unchanged and creates no duplicate audit
rows.  Where a service function exists it is used (seller applications,
approvals, stores, products); user/role/category rows are written directly
because the project has no service layer for them yet.
"""
import zlib
from collections import Counter
from io import BytesIO

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from cart.services import add_to_cart, cart_summary
from catalog.images import save_private_image
from catalog.models import Category, ProductImage, SellerProfile
from catalog.services import (
    admin_review_seller,
    apply_for_seller,
    create_product,
    create_store,
    update_store_room_consent,
)
from core.audit import write_audit
from core.models import Product, Store, User, UserRole
from core.settings_reader import DEMO_DEFAULTS, get_system_setting
from orders.checkout import CALLBACK_PATH, checkout
from orders.services import transition_order
from payments import mock_service
from payments.verify import handle_callback
from wallet.services import get_wallet

# One obviously fake, documented demo password for every seeded user (mock
# mode only). It is never stored in plaintext: only the salted hash is stored.
# It is not used for any real account and the seeder refuses to run in live mode.
DEMO_PASSWORD = 'DemoPass-2026!'

ADMINS = (
    {'phone': '09000000000', 'display_name': 'مدیر نمایشی ۱'},
    {'phone': '09000000009', 'display_name': 'مدیر نمایشی ۲'},
)

BUYERS = (
    {'phone': '09000000001', 'display_name': 'خریدار نمایشی ۱'},
    {'phone': '09000000002', 'display_name': 'خریدار نمایشی ۲'},
    {'phone': '09000000003', 'display_name': 'خریدار نمایشی ۳'},
)

SELLERS = (
    {
        'phone': '09000000011',
        'display_name': 'فروشنده نمایشی ۱',
        'store_name': 'Glow Room',
        'category': 'آرایشی و بهداشتی',
        'dorm_building': 'خوابگاه نمایشی ۱ (داده ساختگی)',
        'description': 'فروشگاه نمایشی محصولات آرایشی و بهداشتی.',
        'delivery_instructions': 'تحویل در ورودی خوابگاه نمایشی ۱.',
        'delivery_contact': '09000000011',
        # Demo of an opted-in public room label (digits normalized).
        'public_room_label': 'اتاق ۳۰۲',
        'show_public_room': True,
        'room_consent_prompted': True,
    },
    {
        'phone': '09000000012',
        'display_name': 'فروشنده نمایشی ۲',
        'store_name': 'Midnight Bites',
        'category': 'خوراکی و شیرینی',
        'dorm_building': 'خوابگاه نمایشی ۲ (داده ساختگی)',
        'description': 'فروشگاه نمایشی خوراکی و شیرینی خانگی.',
        'delivery_instructions': 'تحویل در لابی خوابگاه نمایشی ۲.',
        'delivery_contact': '09000000012',
        # Deliberately anonymous; opening the seller area shows the pop-up.
        'public_room_label': '',
        'show_public_room': False,
        'room_consent_prompted': False,
    },
)

PENDING_SELLER = {
    'phone': '09000000013',
    'display_name': 'فروشنده نمایشی ۳ (در انتظار تأیید)',
    'store_name': 'Pending Demo Store',
    'category': 'صنایع دستی',
    'dorm_building': 'خوابگاه نمایشی ۳ (داده ساختگی)',
    'description': 'درخواست نمایشی برای صفحهٔ تأیید مدیر.',
}

CATEGORIES = (
    ('آرایشی و بهداشتی', 10),
    ('خوراکی و شیرینی', 20),
    ('پوشاک', 30),
    ('صنایع دستی', 40),
    ('سایر', 50),
)

PRODUCTS = (
    {
        'seller': '09000000011',
        'name': 'کرم مرطوب‌کننده گلاب',
        'category': 'آرایشی و بهداشتی',
        'price': 450_000,
        'stock': 12,
        'active': True,
        'unit': 'تایی',
        'badge': 'پرطرفدار',
        'description': 'محصول نمایشی؛ موجودی زیاد.',
    },
    {
        'seller': '09000000011',
        'name': 'روغن آرگان مو',
        'category': 'آرایشی و بهداشتی',
        'price': 320_000,
        'stock': 7,
        'active': True,
        'unit': 'بطری',
        'badge': 'خوش‌عطر',
        'description': 'محصول نمایشی.',
    },
    {
        'seller': '09000000011',
        'name': 'رژ لب مات',
        'category': 'آرایشی و بهداشتی',
        'price': 180_000,
        'stock': 20,
        'active': True,
        'unit': 'دانه',
        'badge': 'رنگ جدید',
        'description': 'محصول نمایشی.',
    },
    {
        'seller': '09000000011',
        'name': 'Last Item Demo',
        'category': 'آرایشی و بهداشتی',
        'price': 990_000,
        'stock': 1,
        'active': True,
        'unit': 'دانه',
        'badge': '',
        'description': 'برای سناریوی خرید هم‌زمان آخرین موجودی (PRD 12.4).',
    },
    {
        'seller': '09000000012',
        'name': 'کیک شکلاتی خانگی',
        'category': 'خوراکی و شیرینی',
        'price': 150_000,
        'stock': 8,
        'active': True,
        'unit': 'برش',
        'badge': 'تازه پخته',
        'description': 'محصول نمایشی.',
    },
    {
        'seller': '09000000012',
        'name': 'کوکی جو دوسر',
        'category': 'خوراکی و شیرینی',
        'price': 90_000,
        'stock': 15,
        'active': True,
        'unit': 'بسته',
        'badge': 'پرفروش',
        'description': 'محصول نمایشی.',
    },
    {
        'seller': '09000000012',
        'name': 'نوشیدنی لیمو (ناموجود)',
        'category': 'خوراکی و شیرینی',
        'price': 60_000,
        'stock': 0,
        'active': True,
        'unit': 'بطری',
        'badge': '',
        'description': 'محصول نمایشی بدون موجودی (PRD 12.4).',
    },
    {
        'seller': '09000000012',
        'name': 'بستهٔ تست غیرفعال',
        'category': 'خوراکی و شیرینی',
        'price': 120_000,
        'stock': 5,
        'active': False,
        'unit': 'بسته',
        'badge': '',
        'description': 'محصول نمایشی غیرفعال (PRD 12.4).',
    },
)


class Command(BaseCommand):
    help = 'Seed demo accounts, categories and products (PRD 12.4). Mock mode only.'

    def handle(self, *args, **options):
        if str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() != 'mock':
            raise CommandError(
                'seed_demo refuses to run: PAYMENT_MODE must be "mock". '
                'Demo accounts must never be created in live mode.'
            )

        self.created = Counter()
        self.existing = Counter()
        # One salt/hash per seed run; all seeded demo users share this fake
        # demo password hash. Hashing the full-strength PBKDF2 value 8 times
        # made reset exceed the cold-start test's fixed 20s HTTP timeout.
        self.demo_password_hash = make_password(DEMO_PASSWORD)

        with transaction.atomic():
            categories = self._ensure_categories()
            admins = [
                self._ensure_user(spec['phone'], spec['display_name'], ('buyer', 'admin'))
                for spec in ADMINS
            ]
            for spec in BUYERS:
                self._ensure_user(spec['phone'], spec['display_name'], ('buyer',))
            for spec in SELLERS:
                self._ensure_approved_seller(spec, admins[0], categories)
            self._ensure_pending_seller(PENDING_SELLER, categories)
            self._ensure_demo_settings()
            self._ensure_demo_wallet_balance()

        self._print_summary()
        self._print_login_help()

    def _ensure_demo_settings(self):
        """Seed the mock-only Demo Controls defaults if no row exists yet.

        Existing rows are left untouched so a second run is idempotent and
        does not overwrite choices made on the Demo Controls page.
        """
        with connection.cursor() as cur:
            for key, value in DEMO_DEFAULTS.items():
                cur.execute(
                    'INSERT INTO demo.setting (key, value, updated_at) '
                    'VALUES (%s, %s, now()) ON CONFLICT (key) DO NOTHING RETURNING key',
                    [key, value],
                )
                if cur.fetchone() is not None:
                    self.created['demo_setting'] += 1
                else:
                    self.existing['demo_setting'] += 1

    def _ensure_categories(self):
        result = {}
        for name, sort_order in CATEGORIES:
            category, created = Category.objects.get_or_create(
                name=name,
                defaults={'is_active': True, 'sort_order': sort_order},
            )
            if created:
                self.created['category'] += 1
            else:
                self.existing['category'] += 1
                changed = False
                if not category.is_active:
                    category.is_active = True
                    changed = True
                if category.sort_order != sort_order:
                    category.sort_order = sort_order
                    changed = True
                if changed:
                    category.save(update_fields=['is_active', 'sort_order'])
            result[name] = category
        return result

    def _ensure_user(self, phone, display_name, roles):
        user = User.objects.filter(phone=phone).first()
        if user is None:
            now = timezone.now()
            with connection.cursor() as cur:
                cur.execute(
                    "INSERT INTO app_user (phone, display_name, status, created_at, password) "
                    "VALUES (%s, %s, 'active', %s, %s) RETURNING id",
                    [phone, display_name, now, self.demo_password_hash],
                )
                user_id = cur.fetchone()[0]
            write_audit(
                None,
                'demo_seed.user_created',
                target_type='user',
                target_id=user_id,
                after_state={'phone': phone, 'roles': list(roles)},
            )
            self.created['user'] += 1
            user = User.objects.get(id=user_id)
        else:
            self.existing['user'] += 1
            if not user.password:
                user.password = self.demo_password_hash
                user.save(update_fields=['password'])

        active_roles = set(
            UserRole.objects.filter(user_id=user.id, status='active').values_list('role', flat=True)
        )
        for role in roles:
            if role in active_roles:
                continue
            now = timezone.now()
            with connection.cursor() as cur:
                cur.execute(
                    "INSERT INTO user_role (user_id, role, status, created_at) "
                    "VALUES (%s, %s, 'active', %s) "
                    "ON CONFLICT (user_id, role) DO UPDATE SET status = 'active'",
                    [user.id, role, now],
                )
            write_audit(
                None,
                'demo_seed.role_granted',
                target_type='user',
                target_id=user.id,
                after_state={'role': role},
                reason='demo seed',
                requires_reason=True,
            )
            self.created['role'] += 1
        return user

    def _ensure_approved_seller(self, spec, admin, categories):
        category = categories[spec['category']]
        user = self._ensure_user(spec['phone'], spec['display_name'], ('buyer', 'seller'))
        profile = SellerProfile.objects.filter(user_id=user.id).first()
        if profile is None:
            apply_for_seller(
                user,
                store_name=spec['store_name'],
                description=spec['description'],
                activity_category=category.name,
                dorm_building=spec['dorm_building'],
                terms_accepted=True,
            )
            self.created['seller_profile'] += 1
            profile = SellerProfile.objects.get(user_id=user.id)
        else:
            self.existing['seller_profile'] += 1

        if profile.review_status == 'rejected':
            apply_for_seller(
                user,
                store_name=spec['store_name'],
                description=spec['description'],
                activity_category=category.name,
                dorm_building=spec['dorm_building'],
                terms_accepted=True,
            )
            profile = SellerProfile.objects.get(user_id=user.id)

        if profile.review_status == 'pending_review':
            admin_review_seller(
                admin,
                user.id,
                'approve',
                reason='Demo seed: approve the two demo sellers',
            )
            self.created['seller_approval'] += 1

        store = Store.objects.filter(seller_id=user.id).first()
        if store is None:
            store = create_store(
                user,
                name=spec['store_name'],
                description=spec['description'],
                category_id=category.id,
                delivery_instructions=spec['delivery_instructions'],
                delivery_contact=spec['delivery_contact'],
                public_room_label=spec.get('public_room_label', ''),
                show_public_room=spec.get('show_public_room', False),
                room_consent_prompted=spec.get('room_consent_prompted', False),
            )
            self.created['store'] += 1
        else:
            self.existing['store'] += 1
            # A permanently deleted store is never reactivated by seeding.
            if store.status == 'inactive':
                store.status = 'active'
                store.save(update_fields=['status'])
            update_store_room_consent(
                user,
                store,
                show_public_room=spec.get('show_public_room', False),
                public_room_label=spec.get('public_room_label', ''),
                prompted=spec.get('room_consent_prompted', False),
            )

        for item in PRODUCTS:
            if item['seller'] != spec['phone']:
                continue
            existing_product = Product.objects.filter(
                store_id=store.id, name=item['name']
            ).first()
            if existing_product is not None:
                self.existing['product'] += 1
                changed = []
                if existing_product.unit != item.get('unit', ''):
                    existing_product.unit = item.get('unit', '')
                    changed.append('unit')
                if existing_product.badge != item.get('badge', ''):
                    existing_product.badge = item.get('badge', '')
                    changed.append('badge')
                if changed:
                    existing_product.save(update_fields=changed)
                product = existing_product
            else:
                product = create_product(
                    user,
                    store,
                    name=item['name'],
                    category_id=categories[item['category']].id,
                    description=item['description'],
                    price=item['price'],
                    unit=item.get('unit', ''),
                    badge=item.get('badge', ''),
                    stock_on_hand=item['stock'],
                    is_active=item['active'],
                )
                self.created['product'] += 1
            self._ensure_demo_image(product, item)

    def _ensure_demo_image(self, product, item):
        """Create one obviously fake Pillow card image for a demo product.

        Idempotent: a product that already has any image is left untouched.
        Only runs inside this mock-mode-only command; real seller uploads are
        never touched.
        """
        if ProductImage.objects.filter(product_id=product.id).exists():
            self.existing['product_image'] += 1
            return
        palette = (
            (255, 122, 26), (255, 214, 102), (215, 245, 232),
            (255, 179, 198), (219, 234, 254), (249, 232, 207),
        )
        color = palette[zlib.crc32(item['name'].encode()) % len(palette)]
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
        title = item['name']
        try:
            draw.text((34, 50), title, fill=ink, font=font)
            draw.text((52, 272), 'Demo mock product', fill=ink, font=small)
        except (UnicodeEncodeError, OSError):
            draw.text((34, 50), f'Demo product #{product.id}', fill=ink, font=font)
        buf = BytesIO()
        image.save(buf, format='PNG')
        saved = save_private_image(buf.getvalue(), 'demo-card.png')
        ProductImage.objects.create(
            product_id=product.id, file_path=saved, sort_order=1
        )
        write_audit(
            None, 'demo_seed.product_image_created',
            target_type='product', target_id=product.id,
            after_state={'mock_card': True},
        )
        self.created['product_image'] += 1

    def _ensure_demo_wallet_balance(self):
        """Give seller 0011 an available balance above the minimum payout.

        Real money is never hand-inserted. On a fresh seed the flow below runs
        one genuine order through the real cart, checkout, mock gateway,
        callback verification, seller fulfilment and buyer completion
        services, so the seller's available balance is posted by the ledger.
        A later run sees the balance and changes nothing (idempotent).
        """
        seller = User.objects.get(phone='09000000011')
        buyer = User.objects.get(phone='09000000001')
        minimum = int(get_system_setting('min_payout_amount', 500000) or 0)
        if get_wallet(seller.id)['available'] > minimum:
            self.existing['demo_wallet'] += 1
            return
        product = (
            Product.objects.filter(
                store__seller_id=seller.id,
                is_active=True,
                stock_on_hand__gte=2,
            )
            .order_by('id')
            .first()
        )
        if product is None:
            raise CommandError('seed_demo: no active demo product has stock for the payout demo.')
        add_to_cart(buyer.id, product.id, quantity=2)
        summary = cart_summary(buyer.id)
        result = checkout(
            buyer.id,
            idempotency_key='seed-demo-payout-order-1',
            callback_url=CALLBACK_PATH,
            displayed_subtotal=summary['subtotal_p'],
            displayed_amount=summary['amount_a'],
        )
        # The buyer pays on the mock gateway's own page (scenario S1) and the
        # shop verifies server-to-server through the real callback handler.
        mock_service.pay(result.payment.authority, 'S1')
        payment = handle_callback(authority=result.payment.authority)
        order = payment.order
        order = transition_order(
            order, 'accepted', actor_type='seller', actor_user_id=seller.id
        )
        order = transition_order(
            order, 'ready_for_handover', actor_type='seller', actor_user_id=seller.id
        )
        transition_order(
            order, 'completed', actor_type='buyer', actor_user_id=buyer.id
        )
        self.created['demo_wallet_order'] += 1

    def _ensure_pending_seller(self, spec, categories):
        category = categories[spec['category']]
        user = self._ensure_user(spec['phone'], spec['display_name'], ('buyer',))
        profile = SellerProfile.objects.filter(user_id=user.id).first()
        if profile is None:
            apply_for_seller(
                user,
                store_name=spec['store_name'],
                description=spec['description'],
                activity_category=category.name,
                dorm_building=spec['dorm_building'],
                terms_accepted=True,
            )
            self.created['seller_profile'] += 1
        else:
            self.existing['seller_profile'] += 1
            if profile.review_status == 'rejected':
                apply_for_seller(
                    user,
                    store_name=spec['store_name'],
                    description=spec['description'],
                    activity_category=category.name,
                    dorm_building=spec['dorm_building'],
                    terms_accepted=True,
                )

    def _print_summary(self):
        self.stdout.write(self.style.SUCCESS('Demo seed complete (PAYMENT_MODE=mock).'))
        self.stdout.write(
            f'  users={User.objects.count()} categories={Category.objects.count()} '
            f'seller_profiles={SellerProfile.objects.count()} stores={Store.objects.count()} '
            f'products={Product.objects.count()}'
        )
        created = ', '.join(f'{key}={value}' for key, value in sorted(self.created.items())) or 'none'
        existing = ', '.join(f'{key}={value}' for key, value in sorted(self.existing.items())) or 'none'
        self.stdout.write(f'  created this run: {created}')
        self.stdout.write(f'  already present:  {existing}')

    def _print_login_help(self):
        self.stdout.write('')
        self.stdout.write('Log in at http://127.0.0.1:8000/accounts/login/ with phone + password:')
        self.stdout.write(f'  Demo password for every seeded user (mock mode only): {DEMO_PASSWORD}')
        self.stdout.write('  (Stored only as a salted hash; fake demo value, never for real accounts.)')
        self.stdout.write('')
        self.stdout.write('  ADMIN  : 09000000000 (second admin: 09000000009)')
        self.stdout.write('           after login: /manage/seller-applications/')
        self.stdout.write('  SELLER : 09000000011 (Glow Room) or 09000000012 (Midnight Bites)')
        self.stdout.write('           after login: /sell/products/')
        self.stdout.write('  BUYER  : 09000000001, 09000000002 or 09000000003')
        self.stdout.write('           after login: /')
        self.stdout.write('  PENDING: 09000000013 is left pending for the admin approval demo.')
