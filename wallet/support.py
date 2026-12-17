"""Shared test support for Phase 8 wallet and payout tests.

Nothing here is production logic; it only builds obviously fake sellers,
products and orders through the same real service functions the app uses.
Encryption keys are generated at runtime and never printed or committed.
"""
import os
import uuid
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from cart.models import Cart
from cart.services import add_to_cart, cart_summary
from catalog.models import Category, SellerProfile
from core.models import Product, Store, User
from orders.checkout import CALLBACK_PATH, checkout
from orders.services import transition_order
from payments import mock_service
from payments.verify import handle_callback
from refunds.services import request_refund
from wallet.crypto import KEY_ENV
from wallet.services import (
    admin_approve_payout_details,
    submit_payout_details,
)

FAKE_NATIONAL_ID = '0012345678'
FAKE_LEGAL_NAME = 'Demo Test Seller'
FAKE_ADMIN_REASON = 'identity and IBAN checked by test admin'


def make_user(phone, roles=()):
    now = timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO app_user(phone,display_name,status,created_at) "
            "VALUES(%s,%s,'active',%s) RETURNING id",
            [phone, phone, now],
        )
        uid = cur.fetchone()[0]
        for role in roles:
            cur.execute(
                "INSERT INTO user_role(user_id,role,status,created_at) "
                "VALUES(%s,%s,'active',%s) ON CONFLICT DO NOTHING",
                [uid, role, now],
            )
    return User.objects.get(id=uid)


def valid_iban(seed='0123456789012345678901'):
    """Build a structurally valid IR IBAN (IR + 24 digits, ISO 13616 mod-97)."""
    seed = ''.join(ch for ch in str(seed) if ch.isdigit())[:22].ljust(22, '0')
    check = 98 - (int(seed + '182700') % 97)
    return f'IR{check:02d}{seed}'


def new_phone(prefix='0938'):
    return prefix + str(uuid.uuid4().int)[:7]


def add_approved_seller(category, phone, *, store_name='Wallet Test Store'):
    now = timezone.now()
    user = make_user(phone, roles=('buyer', 'seller'))
    SellerProfile.objects.create(
        user_id=user.id,
        store_name=store_name,
        description='',
        activity_category=category.name,
        dorm_building='D1',
        review_status='approved',
        terms_accepted_at=now,
    )
    store = Store.objects.create(
        seller_id=user.id,
        category_id=category.id,
        name=store_name,
        description='',
        status='active',
        delivery_instructions='Handover at dorm lobby.',
        delivery_contact=phone,
    )
    return user, store


def add_product(store, category, *, name='Wallet Test Product', price=1200000, stock=10):
    return Product.objects.create(
        store_id=store.id,
        category_id=category.id,
        name=name,
        description='',
        price=price,
        stock_on_hand=stock,
        stock_reserved=0,
        is_active=True,
    )


def create_paid_order(buyer, product, *, quantity=1, key=None):
    """Run a real cart + checkout + mock S1 payment + callback verification."""
    key = key or f'wallet-test-{uuid.uuid4().hex}'
    if quantity:
        cart = Cart.objects.filter(user_id=buyer.id).first()
        if cart is not None:
            cart.delete()
        add_to_cart(buyer.id, product.id, quantity=quantity)
    summary = cart_summary(buyer.id)
    result = checkout(
        buyer.id,
        idempotency_key=key,
        callback_url=CALLBACK_PATH,
        displayed_subtotal=summary['subtotal_p'],
        displayed_amount=summary['amount_a'],
    )
    mock_service.pay(result.payment.authority, 'S1')
    payment = handle_callback(authority=result.payment.authority)
    return payment.order


def complete_order(order, *, seller_id, buyer_id):
    order.refresh_from_db()
    order = transition_order(
        order, 'accepted', actor_type='seller', actor_user_id=seller_id
    )
    order = transition_order(
        order, 'ready_for_handover', actor_type='seller', actor_user_id=seller_id
    )
    return transition_order(
        order, 'completed', actor_type='buyer', actor_user_id=buyer_id
    )


def reject_and_refund_order(order, *, seller_id):
    order.refresh_from_db()
    order = transition_order(
        order,
        'rejected',
        actor_type='seller',
        actor_user_id=seller_id,
        reason='out_of_stock_test',
    )
    return request_refund(order, reason='out_of_stock_test')


def approve_payout_details(seller, admin, *, iban=None, national_id=FAKE_NATIONAL_ID):
    submit_payout_details(
        seller,
        legal_name=FAKE_LEGAL_NAME,
        national_id=national_id,
        iban=iban or valid_iban(),
    )
    return admin_approve_payout_details(
        admin, seller.id, reason=FAKE_ADMIN_REASON
    )


@override_settings(PAYMENT_MODE='mock')
class WalletTestCaseBase(TestCase):
    """Isolated real-database world with a runtime Fernet key."""

    def setUp(self):
        self._old_key = os.environ.get(KEY_ENV)
        os.environ[KEY_ENV] = Fernet.generate_key().decode('ascii')
        self.now = timezone.now()
        self.category = Category.objects.create(
            name=f'Wallet Cat {uuid.uuid4().hex[:8]}', is_active=True, sort_order=0
        )
        self.seller, self.store = add_approved_seller(
            self.category, new_phone('0938'), store_name='Seller A Store'
        )
        self.other_seller, self.other_store = add_approved_seller(
            self.category, new_phone('0937'), store_name='Seller B Store'
        )
        self.buyer = make_user(new_phone('0936'), roles=('buyer',))
        self.admin = make_user(new_phone('0900'), roles=('admin',))
        self.product = add_product(
            self.store, self.category, name='Seller A Product', price=1200000
        )
        self.other_product = add_product(
            self.other_store, self.category, name='Seller B Product', price=1200000
        )
        self.iban = valid_iban()

    def tearDown(self):
        if self._old_key is None:
            os.environ.pop(KEY_ENV, None)
        else:
            os.environ[KEY_ENV] = self._old_key

    def login(self, user):
        client = Client()
        client.force_login(user)
        return client

    def login_with_otp(self, phone, code='135790', ip='127.0.0.1'):
        """Log a real user in through the actual OTP request/verify views."""
        client = Client()
        with patch('accounts.otp.generate_code', return_value=code):
            response = client.post(
                '/accounts/otp/request/', {'phone': phone}, REMOTE_ADDR=ip
            )
            self.assertEqual(response.status_code, 200)
            response = client.post(
                '/accounts/otp/verify/',
                {'phone': phone, 'code': code},
                REMOTE_ADDR=ip,
            )
        self.assertEqual(response.status_code, 302)
        return client

    def connection_cursor(self):
        from django.db import connection
        return connection.cursor()

    def fund_seller(self, seller=None, buyer=None, product=None, *, quantity=1):
        seller = seller or self.seller
        buyer = buyer or self.buyer
        product = product or self.product
        order = create_paid_order(buyer, product, quantity=quantity)
        complete_order(order, seller_id=seller.id, buyer_id=buyer.id)
        return order
