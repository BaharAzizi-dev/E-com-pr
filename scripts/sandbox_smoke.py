#!/usr/bin/env python
"""Sandbox smoke journey against a throw-away PostgreSQL database.

Runs a complete buyer + new seller + admin journey with Django's test client:

  1.  Admin logs in through the real phone + password login (seeded mock demo
      password, mock mode only).
  2.  New buyer signs up with phone + password, browses and searches.
  3.  New seller applies, admin approves, seller creates store + product
      and uploads a generated PNG image.
  4.  Buyer views the product/image, adds to cart, checks out, pays on the
      mock gateway pay page with scenario S1 (real callback verification).
  5.  Seller accepts order, marks it ready; buyer confirms Received.
  6.  Seller submits fake payout details; admin approves them; seller
      requests 500,000 rials; admin marks paid (simulated, DEMO-<id>).
  7.  A second S1 order is paid and rejected by the seller; with mock refund
      mode ``fail`` it lands in ``/manage/refunds/`` as failed; after switching
      to ``success`` the admin retry refunds it and balances the ledger.

No row, payment, balance or ledger entry is written by hand; all money moves
through the real views/services. After every step the script prints the order
statuses, seller wallet buckets and ledger sums.

The scratch database is created before migrate, seeded with ``seed_demo`` and
dropped afterwards (even on failure). Nothing in the normal demo database is
changed. Fake values only; no secrets are printed.

Usage (from the repository root, PowerShell):

    .venv\\Scripts\\python.exe scripts\\sandbox_smoke.py

Exits 0 and prints ``SANDBOX SMOKE: PASS`` on success; exits 1 and prints the
failing step plus the exact exception/traceback on failure.
"""
import contextlib
import io
import os
import re
import shutil
import sys
import tempfile
import traceback
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SCRATCH_DB = f'sandbox_smoke_{uuid.uuid4().hex[:10]}'
UPLOADS_DIR = tempfile.mkdtemp(prefix='sandbox_smoke_uploads_')

# Configure before django.setup(). Values set here win over .env because
# config.settings calls load_dotenv(..., override=False).
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
os.environ['DB_NAME'] = SCRATCH_DB
os.environ['PAYMENT_MODE'] = 'mock'
os.environ['DEV_INBOX_ENABLED'] = 'true'
# Empty values shadow any same-named line in .env (load_dotenv uses
# override=False) so Demo Controls can change the refund mode in this run.
os.environ['MOCK_REFUND_MODE'] = ''
os.environ['PRIVATE_UPLOADS_ROOT'] = UPLOADS_DIR
for _name in (
    'DEMO_RESERVATION_TTL_MIN',
    'DEMO_SELLER_SLA_MIN',
    'DEMO_AUTO_COMPLETE_MIN',
    'MOCK_PAYMENT_GATEWAY_ENABLED',
):
    os.environ[_name] = ''

from cryptography.fernet import Fernet

# Generated per run, never printed or committed.
os.environ['PAYOUT_ENCRYPTION_KEY'] = Fernet.generate_key().decode('ascii')

import django

django.setup()

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection, connections
from django.test import Client
from PIL import Image

ADMIN_PHONE = '09000000000'
BUYER_PHONE = '09120000001'
SELLER_PHONE = '09120000002'
# Obviously fake passwords used only for this throw-away scratch database.
BUYER_PASSWORD = 'Smoke-Buyer-Fake-2026!'
SELLER_PASSWORD = 'Smoke-Seller-Fake-2026!'
STORE_NAME = 'Sandbox Smoke Shop'
PRODUCT_NAME = 'Sandbox Smoke Product'
PRODUCT_PRICE_RIALS = 600_000
PAYOUT_AMOUNT_RIALS = 500_000
FAKE_LEGAL_NAME = 'Demo Test Seller'
FAKE_NATIONAL_ID = '0012345678'
FAKE_IBAN = 'IR850123456789012345678901'
FAKE_REASON = 'Sandbox smoke fake-data approval'

CURRENT_STEP = 'initialisation'


class SmokeFailure(AssertionError):
    pass


def set_step(name):
    global CURRENT_STEP
    CURRENT_STEP = name
    print(f'\n--- STEP: {name} ---')


def expect(condition, message):
    if not condition:
        raise SmokeFailure(message)


def csrf_post(client, path, data=None, **extra):
    """POST with the client's current CSRF cookie as the form token."""
    payload = dict(data or {})
    cookie = client.cookies.get('csrftoken')
    if cookie is not None:
        payload.setdefault('csrfmiddlewaretoken', cookie.value)
    return client.post(path, payload, **extra)


def login_with_password(phone, password):
    """Sign in through the real phone + password login page (with CSRF)."""
    client = Client(enforce_csrf_checks=True, SERVER_NAME='127.0.0.1')
    page = client.get('/accounts/login/', REMOTE_ADDR='127.0.0.1')
    expect(page.status_code == 200, f'login page returned {page.status_code}')
    response = csrf_post(
        client,
        '/accounts/login/',
        {'phone': phone, 'password': password},
        REMOTE_ADDR='127.0.0.1',
    )
    expect(
        response.status_code == 302 and response.get('Location') == '/',
        f'login POST expected 302 -> /, got {response.status_code} -> {response.get("Location")!r}',
    )
    client.get('/')
    return client


def signup_buyer(phone, password):
    """Create a buyer account with phone + password, then log in."""
    client = Client(enforce_csrf_checks=True, SERVER_NAME='127.0.0.1')
    page = client.get('/accounts/signup/', REMOTE_ADDR='127.0.0.1')
    expect(page.status_code == 200, f'signup page returned {page.status_code}')
    response = csrf_post(
        client,
        '/accounts/signup/',
        {'phone': phone, 'password': password, 'password2': password},
        REMOTE_ADDR='127.0.0.1',
    )
    expect(
        response.status_code == 302 and response.get('Location') == '/accounts/login/',
        f'signup POST expected 302 -> /accounts/login/, got {response.status_code} -> {response.get("Location")!r}',
    )
    return login_with_password(phone, password)


def parse_hidden(html, name):
    match = re.search(rf'name="{re.escape(name)}" value="([^"]+)"', html)
    expect(match is not None, f'hidden input {name!r} not found in page')
    return match.group(1)


def expect_redirect(response, status=302):
    expect(
        response.status_code == status,
        f'expected HTTP {status}, got {response.status_code}',
    )


def snapshot(label, seller_id=None, order_id=None):
    from core.models import User
    from ledger.services import (
        ledger_is_balanced,
        seller_entries_total,
        wallet_matches_ledger,
    )
    from orders.models import Order
    from wallet.services import get_wallet

    order_part = 'order=none'
    if order_id is not None:
        order = Order.objects.get(id=order_id)
        payment = order.payments.order_by('-id').first()
        order_part = (
            f'order_status={order.order_status} payment_status={order.payment_status} '
            f'settlement={order.settlement_status} '
            f'payment_row={getattr(payment, "status", None)}'
        )

    has_seller = seller_id is not None and User.objects.filter(id=seller_id).exists()
    if has_seller:
        wallet = get_wallet(seller_id)
        wallet_part = (
            f'wallet pending={wallet["pending"]} available={wallet["available"]} '
            f'payout_hold={wallet["payout_hold"]} '
            f'lifetime_paid_out={wallet["lifetime_paid_out"]}'
        )
        seller_sum = seller_entries_total(seller_id)
        seller_match = wallet_matches_ledger(seller_id)
    else:
        wallet_part = 'wallet=n/a'
        seller_sum = 0
        seller_match = True

    with connection.cursor() as cur:
        cur.execute('SELECT COALESCE(SUM(amount), 0), COUNT(*) FROM ledger_entry')
        entries_sum, entry_count = cur.fetchone()
        cur.execute('SELECT COUNT(*) FROM ledger_transaction')
        tx_count = cur.fetchone()[0]

    print(
        f'STATE [{label}]: {order_part} | {wallet_part} | '
        f'ledger balanced={ledger_is_balanced()} entries_sum={entries_sum} '
        f'entries={entry_count} txs={tx_count} '
        f'seller_entries_sum={seller_sum} wallet_matches_ledger={seller_match}'
    )


def post_snapshot(label, response, expected_status=302):
    expect_redirect(response, expected_status)
    print(f'POST [{label}] -> {response.status_code} {response.get("Location") or "(rendered)"}')


def journey():
    from cart.models import Cart
    from catalog.models import Category, ProductImage, SellerProfile
    from config import urls as _urls  # noqa: F401  (URLconf sanity import)
    from core.models import Product, Store, User
    from ledger.services import ledger_is_balanced, wallet_matches_ledger
    from orders.models import Order
    from wallet.models import PayoutRequest
    from wallet.services import get_wallet

    # 0. Setup: seeded admin logs in with the documented fake demo password.
    set_step('setup: admin login + seed accounts')
    from core.management.commands.seed_demo import DEMO_PASSWORD

    admin = login_with_password(ADMIN_PHONE, DEMO_PASSWORD)
    expect(User.objects.filter(phone=ADMIN_PHONE).exists(), 'seeded admin missing')
    expect(Category.objects.filter(name='صنایع دستی', is_active=True).exists(), 'صنایع دستی category missing')
    snapshot('setup')
    print('SETUP OK: admin logged in with phone + password; seeded categories/products present')

    # 1. New buyer signs up with phone + password, browses home/search.
    set_step('A1: new buyer signup with phone + password')
    buyer = signup_buyer(BUYER_PHONE, BUYER_PASSWORD)
    buyer_user = User.objects.get(phone=BUYER_PHONE)
    expect(buyer_user.status == 'active', 'new buyer is not active')
    home = buyer.get('/')
    expect(home.status_code == 200, f'home page returned {home.status_code}')
    home_html = home.content.decode('utf-8')
    expect('id="show-more"' in home_html, 'home show-more button missing on seeded home')
    expect('href="?page=2"' in home_html, 'home no-JS next page link missing')
    more_page = buyer.get('/products/more/?page=1')
    expect(more_page.status_code == 200, f'home fragment returned {more_page.status_code}')
    expect('X-Has-More' in more_page and 'X-Next-Page' in more_page, 'home fragment pagination headers missing')
    search = buyer.get('/search/?q=Last+Item+Demo')
    expect(search.status_code == 200, f'search returned {search.status_code}')
    expect('Last Item Demo' in search.content.decode('utf-8'), 'search did not find seeded Last Item Demo')
    snapshot('A1 buyer signup/browse')

    # 2. New seller signs up with phone + password and applies.
    set_step('B1: new seller signup + seller application')
    seller = signup_buyer(SELLER_PHONE, SELLER_PASSWORD)
    seller_user = User.objects.get(phone=SELLER_PHONE)
    expect(seller_user.status == 'active', 'new seller account is not active')
    apply_page = seller.get('/sell/apply/')
    expect(apply_page.status_code == 200, f'/sell/apply/ returned {apply_page.status_code}')
    hand = Category.objects.get(name='صنایع دستی', is_active=True)
    applied = csrf_post(
        seller,
        '/sell/apply/',
        {
            'store_name': STORE_NAME,
            'description': 'Sandbox smoke demo store (fake data).',
            'activity_category': hand.name,
            'dorm_building': 'Sandbox fake dorm building 9',
            'terms_accepted': 'on',
        },
    )
    post_snapshot('seller application', applied)
    expect(
        applied.get('Location') == '/sell/status/',
        f'seller application expected redirect /sell/status/, got {applied.get("Location")!r}',
    )
    status_page = seller.get('/sell/status/')
    expect(status_page.status_code == 200, f'/sell/status/ returned {status_page.status_code}')
    profile = SellerProfile.objects.get(user_id=seller_user.id)
    expect(profile.review_status == 'pending_review', f'expected pending_review, got {profile.review_status}')
    snapshot('B1 seller application', seller_id=seller_user.id)

    # 3. Admin approves the new seller.
    set_step('B2: admin approves new seller application')
    apps_page = admin.get('/manage/seller-applications/')
    expect(apps_page.status_code == 200, f'/manage/seller-applications/ returned {apps_page.status_code}')
    expect(STORE_NAME in apps_page.content.decode('utf-8'), 'new seller application not shown to admin')
    approved = csrf_post(
        admin,
        f'/manage/seller-applications/{seller_user.id}/review/',
        {'action': 'approve', 'reason': FAKE_REASON},
    )
    post_snapshot('admin approve seller', approved)
    expect(
        approved.get('Location') == '/manage/seller-applications/',
        f'approve expected redirect to applications list, got {approved.get("Location")!r}',
    )
    profile.refresh_from_db()
    expect(profile.review_status == 'approved', f'expected approved, got {profile.review_status}')
    snapshot('B2 seller approved', seller_id=seller_user.id)

    # 4. Seller creates store.
    set_step('B3: seller creates store')
    store_page = seller.get('/sell/store/')
    expect(store_page.status_code == 200, f'/sell/store/ returned {store_page.status_code}')
    created_store = csrf_post(
        seller,
        '/sell/store/',
        {
            'name': STORE_NAME,
            'description': 'Sandbox smoke store (fake data).',
            'category': str(hand.id),
            'delivery_instructions': 'Sandbox fake handover at dorm entrance 9.',
            'delivery_contact': '09120000002',
        },
    )
    post_snapshot('seller create store', created_store)
    expect(
        created_store.get('Location') == '/sell/store/',
        f'store create expected redirect /sell/store/, got {created_store.get("Location")!r}',
    )
    store = Store.objects.get(seller_id=seller_user.id)
    expect(store.name == STORE_NAME and store.status == 'active', 'store not created active')
    expect(store.show_public_room is False, 'new store public room consent must default OFF')
    seller_area = seller.get('/sell/products/')
    expect(
        'id="room-consent-modal"' in seller_area.content.decode('utf-8'),
        'first seller-area visit did not show the room consent pop-up',
    )
    consent = csrf_post(
        seller,
        '/sell/store/room-consent/',
        {'action': 'show', 'public_room_label': 'اتاق 909', 'next': '/sell/store/'},
    )
    post_snapshot('seller room consent', consent)
    store.refresh_from_db()
    expect(
        store.show_public_room and store.public_room_label == 'اتاق 909',
        'seller public room consent was not saved',
    )
    account_page = seller.get('/account/')
    expect(
        account_page.status_code == 200 and 'account-public-room-consent' in account_page.content.decode('utf-8'),
        'My account page did not show the public room consent status',
    )
    snapshot('B3 store created', seller_id=seller_user.id)

    # 5. Seller creates product (600,000 rials).
    set_step('B4: seller creates product')
    new_product_page = seller.get('/sell/products/new/')
    expect(new_product_page.status_code == 200, f'/sell/products/new/ returned {new_product_page.status_code}')
    product_once = parse_hidden(new_product_page.content.decode('utf-8'), 'once_token')
    created_product = csrf_post(
        seller,
        '/sell/products/new/',
        {
            'once_token': product_once,
            'name': PRODUCT_NAME,
            'category': str(hand.id),
            'description': 'Sandbox smoke product (fake data).',
            'price': str(PRODUCT_PRICE_RIALS),
            'unit': 'بسته',
            'badge': 'تازه',
            'stock_on_hand': '5',
            'is_active': 'on',
        },
    )
    post_snapshot('seller create product', created_product)
    expect(
        created_product.get('Location') == '/sell/products/',
        f'product create expected redirect /sell/products/, got {created_product.get("Location")!r}',
    )
    product = Product.objects.get(store_id=store.id, name=PRODUCT_NAME)
    expect(product.price == PRODUCT_PRICE_RIALS, f'product price expected {PRODUCT_PRICE_RIALS}, got {product.price}')
    expect(product.stock_on_hand == 5 and product.is_active, 'product stock/active mismatch')
    expect(product.unit == 'بسته' and product.badge == 'تازه', 'product unit/badge were not saved')
    snapshot('B4 product created', seller_id=seller_user.id)
    print(f'PRODUCT: id={product.id} price_rials={product.price} stock_on_hand={product.stock_on_hand} active={product.is_active}')

    # 6. Seller uploads a generated PNG product image.
    set_step('B5: seller uploads product image')
    edit_page = seller.get(f'/sell/products/{product.id}/edit/')
    expect(edit_page.status_code == 200, f'product edit page returned {edit_page.status_code}')
    image_once = parse_hidden(edit_page.content.decode('utf-8'), 'image_once_token')
    image_buffer = io.BytesIO()
    Image.new('RGB', (96, 96), (196, 132, 88)).save(image_buffer, format='PNG')
    upload = SimpleUploadedFile('sandbox_smoke.png', image_buffer.getvalue(), content_type='image/png')
    uploaded = csrf_post(
        seller,
        f'/sell/products/{product.id}/images/',
        {'image_once_token': image_once, 'image': upload},
    )
    post_snapshot('seller image upload', uploaded)
    expect(
        uploaded.get('Location') == f'/sell/products/{product.id}/edit/',
        f'image upload expected redirect to edit page, got {uploaded.get("Location")!r}',
    )
    image = ProductImage.objects.filter(product_id=product.id).order_by('id').first()
    expect(image is not None, 'product image row not created')
    image_served = buyer.get(f'/images/{image.id}/')
    expect(image_served.status_code == 200, f'serve product image returned {image_served.status_code}')
    snapshot('B5 image uploaded', seller_id=seller_user.id)
    print(f'IMAGE: id={image.id} uploaded and served publicly with HTTP 200')

    # 7. Buyer views product, adds to cart, sees cart.
    set_step('A2: buyer views product, adds to cart')
    product_page = buyer.get(f'/products/{product.id}/')
    expect(product_page.status_code == 200, f'product page returned {product_page.status_code}')
    product_html = product_page.content.decode('utf-8')
    expect(PRODUCT_NAME in product_html, 'product name not shown on product page')
    expect(f'/images/{image.id}/' in product_html, 'uploaded image not shown on product page')
    expect('data-slideshow' in product_html, 'product gallery slideshow hook missing')
    expect('بسته' in product_html and 'تازه' in product_html, 'product unit/badge not shown on product page')
    expect('اتاق 909' in product_html, 'consented public room label not shown on product page')
    cart_once = parse_hidden(product_html, 'once_token')
    cart_added = csrf_post(
        buyer,
        '/cart/items/add/',
        {'once_token': cart_once, 'product_id': str(product.id), 'qty': '1'},
    )
    post_snapshot('buyer add to cart', cart_added)
    expect(
        cart_added.get('Location') == '/cart/',
        f'cart add expected redirect /cart/, got {cart_added.get("Location")!r}',
    )
    cart_page = buyer.get('/cart/')
    expect(cart_page.status_code == 200, f'/cart/ returned {cart_page.status_code}')
    expect(PRODUCT_NAME in cart_page.content.decode('utf-8'), 'product not shown in cart page')
    expect(Cart.objects.filter(user_id=buyer_user.id).exists(), 'cart row missing')
    snapshot('A2 cart updated', seller_id=seller_user.id)

    # 8. Buyer opens checkout and starts payment -> mock gateway pay page.
    set_step('A3: buyer checkout -> mock gateway pay page')
    checkout_page = buyer.get('/checkout/')
    expect(checkout_page.status_code == 200, f'/checkout/ returned {checkout_page.status_code}')
    checkout_html = checkout_page.content.decode('utf-8')
    idempotency_key = parse_hidden(checkout_html, 'idempotency_key')
    displayed_subtotal = parse_hidden(checkout_html, 'displayed_subtotal')
    displayed_amount = parse_hidden(checkout_html, 'displayed_amount')
    checkout_started = csrf_post(
        buyer,
        '/checkout/start/',
        {
            'idempotency_key': idempotency_key,
            'displayed_subtotal': displayed_subtotal,
            'displayed_amount': displayed_amount,
            'delivery_note': 'Sandbox fake delivery note: dorm entrance 9.',
        },
    )
    post_snapshot('checkout start', checkout_started)
    order = Order.objects.filter(buyer_id=buyer_user.id).order_by('-id').first()
    expect(order is not None, 'order was not created')
    payment = order.payments.order_by('-id').first()
    expect(payment is not None, 'payment row was not created')
    pay_path = checkout_started.get('Location')
    expected_pay_path = f'/mock-gateway/pay/{payment.authority}'
    expect(pay_path == expected_pay_path, f'checkout redirect expected {expected_pay_path}, got {pay_path!r}')
    expect(order.order_status == 'pending_payment', f'new order status expected pending_payment, got {order.order_status}')
    expect(payment.status == 'initiated', f'new payment status expected initiated, got {payment.status}')
    snapshot('A3 order created (unpaid)', seller_id=seller_user.id, order_id=order.id)

    # 9. Mock gateway pay page: no card fields; S1 redirects to real callback.
    set_step('A4: mock gateway S1 payment + real callback verification')
    pay_page = buyer.get(pay_path)
    expect(pay_page.status_code == 200, f'mock pay page returned {pay_page.status_code}')
    pay_html = pay_page.content.decode('utf-8')
    expect('شماره کارت' not in pay_html, 'mock pay page unexpectedly mentions card number field')
    expect('name="card' not in pay_html.lower(), 'mock pay page unexpectedly has a card input')
    paid = csrf_post(buyer, pay_path, {'scenario': 'S1'})
    post_snapshot('mock pay S1', paid)
    callback_location = paid.get('Location')
    callback_parts = urlsplit(callback_location or '')
    expect(
        callback_parts.path == '/payment/callback/',
        f'S1 expected redirect to /payment/callback/, got {callback_location!r}',
    )
    callback_path = callback_parts.path + ('?' + callback_parts.query if callback_parts.query else '')
    result = buyer.get(callback_path, follow=True)
    expect(result.status_code == 200, f'callback/result followed returned {result.status_code}')
    expect(
        'پرداخت با موفقیت انجام شد.' in result.content.decode('utf-8'),
        'payment result page did not confirm successful payment',
    )
    order.refresh_from_db()
    payment.refresh_from_db()
    expect(order.order_status == 'awaiting_seller', f'order after S1 expected awaiting_seller, got {order.order_status}')
    expect(payment.status == 'paid', f'payment after S1 expected paid, got {payment.status}')
    expect(order.payment_status == 'paid', f'order payment_status expected paid, got {order.payment_status}')
    expect(order.settlement_status == 'held', f'settlement after S1 expected held, got {order.settlement_status}')
    wallet_paid = get_wallet(seller_user.id)
    expect(
        wallet_paid['pending'] == order.seller_net_s,
        f'wallet pending expected seller_net_s={order.seller_net_s}, got {wallet_paid["pending"]}',
    )
    buyer_notes = buyer.get('/notifications/')
    expect(buyer_notes.status_code == 200, f'buyer notifications returned {buyer_notes.status_code}')
    expect('پرداختت تایید شد' in buyer_notes.content.decode('utf-8'), 'buyer payment notification missing')
    seller_notes = seller.get('/notifications/')
    expect(seller_notes.status_code == 200, f'seller notifications returned {seller_notes.status_code}')
    expect('سفارش پرداخت‌شدهٔ جدید' in seller_notes.content.decode('utf-8'), 'seller new-order notification missing')
    snapshot('A4 paid/awaiting_seller', seller_id=seller_user.id, order_id=order.id)
    print(
        f'ORDER MONEY: subtotal_p={order.subtotal_p} commission_c={order.commission_c} '
        f'seller_net_s={order.seller_net_s} amount_a={order.amount_a} '
        f'buyer_fee_b={order.buyer_fee_b} gateway_fee={payment.gateway_fee}'
    )

    # 10. Seller accepts and marks ready.
    set_step('C1: seller accepts order')
    seller_orders_page = seller.get('/sell/orders/')
    expect(seller_orders_page.status_code == 200, f'/sell/orders/ returned {seller_orders_page.status_code}')
    seller_orders_html = seller_orders_page.content.decode('utf-8')
    expect(order.order_number in seller_orders_html, 'paid order not listed for seller')
    expect('data-countdown' in seller_orders_html, 'seller SLA countdown missing before acceptance')
    expect('class="order-progress"' in seller_orders_html, 'seller order progress missing before acceptance')
    accepted = csrf_post(seller, f'/sell/orders/{order.id}/accept/')
    post_snapshot('seller accept', accepted)
    order.refresh_from_db()
    expect(order.order_status == 'accepted', f'order expected accepted, got {order.order_status}')
    snapshot('C1 accepted', seller_id=seller_user.id, order_id=order.id)

    set_step('C2: seller marks ready for handover')
    ready = csrf_post(seller, f'/sell/orders/{order.id}/ready/')
    post_snapshot('seller ready', ready)
    order.refresh_from_db()
    expect(order.order_status == 'ready_for_handover', f'order expected ready_for_handover, got {order.order_status}')
    snapshot('C2 ready_for_handover', seller_id=seller_user.id, order_id=order.id)

    # 11. Buyer sees delivery info and confirms Received.
    set_step('C3: buyer confirms Received')
    detail_page = buyer.get(f'/orders/{order.id}/')
    expect(detail_page.status_code == 200, f'buyer order detail returned {detail_page.status_code}')
    expect(
        'Sandbox fake handover at dorm entrance 9.' in detail_page.content.decode('utf-8'),
        'delivery instructions not shown to buyer after acceptance',
    )
    received = csrf_post(buyer, f'/orders/{order.id}/received/')
    post_snapshot('buyer received', received)
    order.refresh_from_db()
    expect(order.order_status == 'completed', f'order expected completed, got {order.order_status}')
    expect(order.settlement_status == 'credited', f'settlement expected credited, got {order.settlement_status}')
    wallet_completed = get_wallet(seller_user.id)
    expect(wallet_completed['pending'] == 0, f'wallet pending expected 0 after completion, got {wallet_completed["pending"]}')
    expect(
        wallet_completed['available'] == order.seller_net_s,
        f'wallet available expected {order.seller_net_s}, got {wallet_completed["available"]}',
    )
    buyer_notes_done = buyer.get('/notifications/').content.decode('utf-8')
    expect('خرید محصول مورد نظرت تکمیل شد. مبارک!' in buyer_notes_done, 'buyer order-completed notification missing')
    seller_notes_done = seller.get('/notifications/').content.decode('utf-8')
    expect('پولش رفت کیف پولت' in seller_notes_done, 'seller order-completed notification missing')
    home_done = buyer.get('/').content.decode('utf-8')
    expect('اتاق 909' in home_done, 'consented room label missing from the live orders feed')
    expect(
        PRODUCT_NAME + ' تحویل داد' in home_done,
        'completed order missing from the live feed',
    )
    expect(BUYER_PHONE not in home_done, 'buyer phone must never appear on the public home page')
    snapshot('C3 completed', seller_id=seller_user.id, order_id=order.id)

    # 12. Seller submits fake payout details.
    set_step('D1: seller submits fake payout details')
    wallet_page = seller.get('/sell/wallet/')
    expect(wallet_page.status_code == 200, f'/sell/wallet/ returned {wallet_page.status_code}')
    details_submitted = csrf_post(
        seller,
        '/sell/wallet/payout-details/',
        {
            'legal_name': FAKE_LEGAL_NAME,
            'national_id': FAKE_NATIONAL_ID,
            'iban': FAKE_IBAN,
        },
    )
    post_snapshot('submit payout details', details_submitted)
    profile.refresh_from_db()
    expect(
        profile.payout_details_status == 'pending',
        f'payout details expected status pending, got {profile.payout_details_status}',
    )
    wallet_html = seller.get('/sell/wallet/').content.decode('utf-8')
    expect(FAKE_IBAN not in wallet_html, 'raw IBAN must not be rendered on wallet page')
    expect(FAKE_NATIONAL_ID not in wallet_html, 'raw national ID must not be rendered on wallet page')
    snapshot('D1 payout details pending', seller_id=seller_user.id, order_id=order.id)

    # 13. Admin approves payout details.
    set_step('D2: admin approves payout details')
    admin_payouts = admin.get('/manage/payouts/')
    expect(admin_payouts.status_code == 200, f'/manage/payouts/ returned {admin_payouts.status_code}')
    admin_html = admin_payouts.content.decode('utf-8')
    expect(FAKE_IBAN not in admin_html, 'raw IBAN must not be rendered on admin payouts page')
    expect(FAKE_NATIONAL_ID not in admin_html, 'raw national ID must not be rendered on admin payouts page')
    details_approved = csrf_post(
        admin,
        f'/manage/payouts/details/{seller_user.id}/approve/',
        {'reason': FAKE_REASON},
    )
    post_snapshot('approve payout details', details_approved)
    profile.refresh_from_db()
    expect(
        profile.payout_details_status == 'approved',
        f'payout details expected status approved, got {profile.payout_details_status}',
    )
    snapshot('D2 payout details approved', seller_id=seller_user.id, order_id=order.id)

    # 14. Seller requests payout 500,000 rials.
    set_step('D3: seller requests payout (500,000 rials)')
    requested = csrf_post(
        seller,
        '/sell/wallet/payouts/request/',
        {'amount': str(PAYOUT_AMOUNT_RIALS)},
    )
    post_snapshot('request payout', requested)
    payout = PayoutRequest.objects.filter(seller_id=seller_user.id).order_by('-id').first()
    expect(payout is not None, 'payout request row was not created')
    expect(payout.status == 'requested', f'payout expected requested, got {payout.status}')
    expect(payout.amount == PAYOUT_AMOUNT_RIALS, f'payout amount expected {PAYOUT_AMOUNT_RIALS}, got {payout.amount}')
    wallet_hold = get_wallet(seller_user.id)
    expect(
        wallet_hold['payout_hold'] == PAYOUT_AMOUNT_RIALS,
        f'payout_hold expected {PAYOUT_AMOUNT_RIALS}, got {wallet_hold["payout_hold"]}',
    )
    expect(
        wallet_hold['available'] == order.seller_net_s - PAYOUT_AMOUNT_RIALS,
        f'available expected {order.seller_net_s - PAYOUT_AMOUNT_RIALS}, got {wallet_hold["available"]}',
    )
    snapshot('D3 payout requested/hold', seller_id=seller_user.id, order_id=order.id)
    print(f'PAYOUT: id={payout.id} ref={payout.payout_ref} status={payout.status} amount={payout.amount}')

    # 15. Admin marks paid (simulated) with blank reference -> DEMO-<id>.
    set_step('D4: admin marks payout paid (simulated)')
    queue_page = admin.get('/manage/payouts/')
    expect(queue_page.status_code == 200, f'/manage/payouts/ queue returned {queue_page.status_code}')
    expect(payout.payout_ref in queue_page.content.decode('utf-8'), 'payout request not listed in admin queue')
    marked = csrf_post(admin, f'/manage/payouts/{payout.id}/mark-paid/', {})
    post_snapshot('mark payout paid', marked)
    payout.refresh_from_db()
    expected_ref = f'DEMO-{payout.id}'
    expect(payout.status == 'paid', f'payout expected paid, got {payout.status}')
    expect(
        payout.bank_reference == expected_ref,
        f'payout bank reference expected {expected_ref}, got {payout.bank_reference!r}',
    )
    wallet_final = get_wallet(seller_user.id)
    expect(wallet_final['payout_hold'] == 0, f'payout_hold expected 0, got {wallet_final["payout_hold"]}')
    expect(
        wallet_final['lifetime_paid_out'] == PAYOUT_AMOUNT_RIALS,
        f'lifetime_paid_out expected {PAYOUT_AMOUNT_RIALS}, got {wallet_final["lifetime_paid_out"]}',
    )
    expect(
        wallet_final['available'] == order.seller_net_s - PAYOUT_AMOUNT_RIALS,
        f'final available expected {order.seller_net_s - PAYOUT_AMOUNT_RIALS}, got {wallet_final["available"]}',
    )
    wallet_after = seller.get('/sell/wallet/').content.decode('utf-8')
    expect(expected_ref in wallet_after, 'paid payout reference not shown on seller wallet page')
    expect(order.order_number in wallet_after, 'completed order not shown in seller wallet report')
    reports_page = admin.get('/manage/reports/')
    expect(reports_page.status_code == 200, f'/manage/reports/ returned {reports_page.status_code}')
    snapshot('D4 payout paid (simulated)', seller_id=seller_user.id, order_id=order.id)
    print(f'PAYOUT PAID: bank_reference={payout.bank_reference} (generated by mock mode)')

    # 16. Walkthrough E: second S1 order is rejected; MOCK_REFUND_MODE=fail
    # leaves it in the admin refund queue; admin retry in success mode refunds.
    set_step('E1: second order paid S1 + seller rejection')
    from refunds.models import Refund

    product_page2 = buyer.get(f'/products/{product.id}/')
    expect(product_page2.status_code == 200, f'product page returned {product_page2.status_code}')
    cart_once2 = parse_hidden(product_page2.content.decode('utf-8'), 'once_token')
    added2 = csrf_post(
        buyer,
        '/cart/items/add/',
        {'once_token': cart_once2, 'product_id': str(product.id), 'qty': '1'},
    )
    post_snapshot('buyer add second order to cart', added2)
    checkout_page2 = buyer.get('/checkout/')
    expect(checkout_page2.status_code == 200, f'/checkout/ returned {checkout_page2.status_code}')
    checkout_html2 = checkout_page2.content.decode('utf-8')
    started2 = csrf_post(
        buyer,
        '/checkout/start/',
        {
            'idempotency_key': parse_hidden(checkout_html2, 'idempotency_key'),
            'displayed_subtotal': parse_hidden(checkout_html2, 'displayed_subtotal'),
            'displayed_amount': parse_hidden(checkout_html2, 'displayed_amount'),
            'delivery_note': 'Sandbox fake delivery note for refund test.',
        },
    )
    post_snapshot('second checkout start', started2)
    order2 = Order.objects.filter(buyer_id=buyer_user.id).order_by('-id').first()
    expect(order2 is not None and order2.id != order.id, 'second order was not created')
    payment2 = order2.payments.order_by('-id').first()
    pay_path2 = started2.get('Location')
    expect(
        pay_path2 == f'/mock-gateway/pay/{payment2.authority}',
        f'second checkout redirect unexpected: {pay_path2!r}',
    )
    pay_page2 = buyer.get(pay_path2)
    expect(pay_page2.status_code == 200, f'second mock pay page returned {pay_page2.status_code}')
    paid2 = csrf_post(buyer, pay_path2, {'scenario': 'S1'})
    post_snapshot('second mock pay S1', paid2)
    cb2 = urlsplit(paid2.get('Location') or '')
    expect(cb2.path == '/payment/callback/', f'second S1 callback redirect unexpected: {paid2.get("Location")!r}')
    result2 = buyer.get(cb2.path + ('?' + cb2.query if cb2.query else ''), follow=True)
    expect(result2.status_code == 200, f'second payment result returned {result2.status_code}')
    expect('پرداخت با موفقیت انجام شد.' in result2.content.decode('utf-8'), 'second S1 payment not confirmed')
    order2.refresh_from_db()
    expect(order2.order_status == 'awaiting_seller' and order2.payment_status == 'paid', 'second order not awaiting_seller/paid after S1')

    rejected = csrf_post(
        seller,
        f'/sell/orders/{order2.id}/reject/',
        {'reason': 'Sandbox smoke fake rejection for refund test'},
    )
    post_snapshot('seller reject order', rejected)
    order2.refresh_from_db()
    expect(order2.order_status == 'rejected', f'order2 expected rejected, got {order2.order_status}')
    expect(order2.payment_status == 'refund_pending', f'order2 payment expected refund_pending, got {order2.payment_status}')
    snapshot('E1 rejected/refund_pending', seller_id=seller_user.id, order_id=order2.id)

    set_step('E2: refund mode fail -> failed refund appears in admin queue')
    mode_fail = csrf_post(admin, '/demo/controls/refund-mode/', {'mode': 'fail'})
    post_snapshot('demo controls refund mode fail', mode_fail)
    run_jobs_fail = csrf_post(admin, '/demo/controls/run-jobs/', {})
    post_snapshot('run jobs now (refund mode fail)', run_jobs_fail)
    order2.refresh_from_db()
    refund = Refund.objects.filter(order_id=order2.id).order_by('-id').first()
    expect(refund is not None, 'refund row was not created after rejection')
    expect(order2.payment_status == 'refund_failed', f'order2 payment expected refund_failed, got {order2.payment_status}')
    expect(refund.status == 'failed', f'refund expected failed, got {refund.status}')
    queue = admin.get('/manage/refunds/')
    expect(queue.status_code == 200, f'/manage/refunds/ returned {queue.status_code}')
    expect(order2.order_number in queue.content.decode('utf-8'), 'failed refund not shown in admin refund queue')
    snapshot('E2 refund_failed in admin queue', seller_id=seller_user.id, order_id=order2.id)

    set_step('E3: refund mode success -> admin retry refunds the order')
    mode_success = csrf_post(admin, '/demo/controls/refund-mode/', {'mode': 'success'})
    post_snapshot('demo controls refund mode success', mode_success)
    retried = csrf_post(
        admin,
        f'/manage/refunds/{refund.id}/retry/',
        {'reason': FAKE_REASON},
    )
    post_snapshot('admin retry failed refund', retried)
    order2.refresh_from_db()
    refund.refresh_from_db()
    expect(order2.payment_status == 'refunded', f'order2 payment expected refunded, got {order2.payment_status}')
    expect(refund.status == 'success' and refund.provider_ref, 'refund expected success with a provider reference')
    snapshot('E3 refunded after admin retry', seller_id=seller_user.id, order_id=order2.id)
    print(f'REFUND: id={refund.id} status={refund.status} provider_ref={refund.provider_ref} order_payment_status={order2.payment_status}')

    # 17. UX fixes across panels, order progress, sales history and honest wording.
    set_step('UX: panels, order progress, sales history, honest wording')
    seller_panel = seller.get('/sell/')
    expect(seller_panel.status_code == 200, f'/sell/ returned {seller_panel.status_code}')
    expect('پنل فروشنده' in seller_panel.content.decode('utf-8'), 'seller panel heading missing')
    admin_panel = admin.get('/manage/')
    expect(admin_panel.status_code == 200, f'/manage/ returned {admin_panel.status_code}')
    expect('پنل مدیریت' in admin_panel.content.decode('utf-8'), 'admin panel heading missing')
    completed_detail = buyer.get(f'/orders/{order.id}/').content.decode('utf-8')
    expect('class="order-progress"' in completed_detail, 'buyer order progress bar missing')
    expect('progress-step is-current' in completed_detail, 'buyer order current progress step missing')
    expect('حالا چه کار کنم؟' in completed_detail, 'buyer order guidance missing')
    rejected_detail = buyer.get(f'/orders/{order2.id}/').content.decode('utf-8')
    expect('order-status-alert status-rejected' in rejected_detail, 'buyer rejected/refund status alert missing')
    seller_cards = seller.get('/sell/orders/').content.decode('utf-8')
    expect('class="order-progress"' in seller_cards, 'seller order card progress missing')
    sales_html = seller.get('/sell/sales/').content.decode('utf-8')
    expect(order.order_number in sales_html, 'completed order missing from seller sales history')
    expect(PRODUCT_NAME in sales_html, 'product missing from seller sales history')
    expect('status-badge status-completed' in sales_html, 'colored status badge missing from sales history')
    expect(order2.order_number in sales_html, 'rejected/refunded order missing from seller sales history')
    expect(BUYER_PHONE not in sales_html, 'buyer phone leaked into seller sales history')
    expect(buyer.get('/sell/sales/').status_code == 404, 'buyer must not reach seller sales history')
    expect(admin.get('/sell/sales/').status_code == 404, 'admin must not reach seller sales history')
    home_ux = buyer.get('/').content.decode('utf-8')
    expect('پرداخت آزمایشی' in home_ux and 'بدون پول واقعی' in home_ux, 'honest mock payment wording missing on home')
    expect('پرداخت امن آنلاین' not in home_ux, 'stale secure-payment claim still on home')
    rules_html = buyer.get('/rules/').content.decode('utf-8')
    expect('درگاه آزمایشی (Mock)' in rules_html, 'mock payment note missing from rules')
    expect('هیچ پول واقعی جابه‌جا نمی‌شود' in rules_html, 'no-real-money note missing from rules')
    expect('هنوز فعال نیستند' not in rules_html, 'stale not-active wording still on rules')
    print('UX: panels, progress, countdown, sales history and honest mock wording verified')

    # 18. Final ledger/wallet invariants.
    set_step('final: ledger + wallet invariants')
    expect(ledger_is_balanced(), 'final ledger is not balanced')
    expect(wallet_matches_ledger(seller_user.id), 'final seller wallet does not match ledger entries')
    with connection.cursor() as cur:
        cur.execute('SELECT COALESCE(SUM(amount), 0) FROM ledger_entry')
        total_sum = cur.fetchone()[0]
    expect(total_sum == 0, f'final ledger entries sum expected 0, got {total_sum}')
    snapshot('final', seller_id=seller_user.id, order_id=order.id)
    print('JOURNEY COMPLETE: new buyer + new seller + admin, no manual DB edits')


def main():
    admin_conn = None
    scratch_created = False
    exit_code = 0
    try:
        import psycopg

        db = settings.DATABASES['default']
        admin_conn = psycopg.connect(
            dbname='postgres',
            user=db['USER'],
            password=db['PASSWORD'],
            host=db['HOST'],
            port=db['PORT'],
            autocommit=True,
        )
        admin_conn.execute(f'CREATE DATABASE "{SCRATCH_DB}"')
        scratch_created = True
        print(f'SCRATCH DB created: {SCRATCH_DB} (normal demo DB is untouched)')

        set_step('migrate scratch database')
        call_command('migrate', verbosity=0, interactive=False, stdout=io.StringIO())

        set_step('seed_demo scratch database')
        seed_out = io.StringIO()
        call_command('seed_demo', stdout=seed_out)
        print('SEED OUTPUT:')
        for line in seed_out.getvalue().strip().splitlines():
            print(f'  {line}')
        expect('users=8' in seed_out.getvalue(), 'seed_demo summary did not report users=8')
        expect('products=8' in seed_out.getvalue(), 'seed_demo summary did not report products=8')

        journey()
        print('\nSANDBOX SMOKE: PASS')
    except Exception as exc:  # noqa: BLE001 - report the exact failure
        exit_code = 1
        print(f'\nSANDBOX SMOKE: FAIL at step [{CURRENT_STEP}]')
        print(f'EXCEPTION: {type(exc).__name__}: {exc}')
        traceback.print_exc()
    finally:
        with contextlib.suppress(Exception):
            connections.close_all()
        if admin_conn is not None:
            if scratch_created:
                try:
                    admin_conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
                    print(f'SCRATCH DB dropped: {SCRATCH_DB}')
                except Exception as exc:  # noqa: BLE001
                    print(f'WARNING: could not drop scratch DB {SCRATCH_DB}: {exc}', file=sys.stderr)
            with contextlib.suppress(Exception):
                admin_conn.close()
        shutil.rmtree(UPLOADS_DIR, ignore_errors=True)
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
