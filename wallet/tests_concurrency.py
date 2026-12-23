"""PostgreSQL barrier concurrency tests for Phase 8 wallet payouts (T-21, T-22).

Two threads start the real service functions at a barrier:
* two simultaneous ``request_payout`` calls for the same seller must create
  exactly one payout, one ``payout_requested`` ledger transaction, and never
  let available become negative or below zero;
* two simultaneous ``mark_payout_paid`` clicks must record one paid payout,
  one ``payout_paid`` ledger set and one Audit Log row.

The test database is PostgreSQL. Committed rows are cleaned in setUp and
tearDown by deleting only the domain tables this project uses (never
``TRUNCATE ... CASCADE`` because the ledger and audit tables are append-only);
their append-only triggers are disabled only during cleanup.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from cryptography.fernet import Fernet
from django.db import connection, connections
from django.test import TransactionTestCase, override_settings

from catalog.models import Category
from core.models import AuditLog
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import ledger_is_balanced, wallet_matches_ledger
from wallet.crypto import KEY_ENV
from wallet.models import PayoutRequest
from wallet.services import (
    STATUS_PAID,
    STATUS_REQUESTED,
    admin_approve_payout_details,
    get_wallet,
    mark_payout_paid,
    request_payout,
    submit_payout_details,
)
from wallet.support import (
    add_approved_seller,
    add_product,
    complete_order,
    create_paid_order,
    make_user,
    valid_iban,
)

CLEANUP_TABLES = (
    'payout_request',
    'dispute',
    'refund',
    'reconciliation_mismatch',
    'reconciliation_run',
    'notification',
    'payment_event',
    'payment',
    'ledger_entry',
    'ledger_transaction',
    'audit_log',
    'notification',
    'system_setting_history',
    'order_status_history',
    'stock_reservation',
    'stock_movement',
    'order_item',
    'shop_order',
    'product_image',
    'product',
    'store',
    'seller_profile',
    'user_role',
    'app_user',
    'category',
    'cart_item',
    'cart',
)


def clear_tables():
    with connection.cursor() as cur:
        cur.execute('DELETE FROM mock_gateway.mock_transaction')
        cur.execute('ALTER TABLE ledger_entry DISABLE TRIGGER USER')
        cur.execute('ALTER TABLE ledger_transaction DISABLE TRIGGER USER')
        cur.execute('ALTER TABLE audit_log DISABLE TRIGGER USER')
        try:
            for table in CLEANUP_TABLES:
                cur.execute(f'DELETE FROM "{table}"')
        finally:
            cur.execute('ALTER TABLE ledger_entry ENABLE TRIGGER USER')
            cur.execute('ALTER TABLE ledger_transaction ENABLE TRIGGER USER')
            cur.execute('ALTER TABLE audit_log ENABLE TRIGGER USER')


def run_together(first, second):
    barrier = Barrier(2)

    def wrapped(func):
        def run():
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                return ('ok', func())
            except Exception as exc:  # noqa: BLE001 - surfaced to the assertion
                return ('error', type(exc).__name__, str(exc))
            finally:
                connections.close_all()
        return run

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(wrapped(first)), pool.submit(wrapped(second))]
        return [future.result(timeout=60) for future in futures]


@override_settings(PAYMENT_MODE='mock')
class WalletPayoutConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.assertEqual(
            connection.vendor,
            'postgresql',
            'Wallet payout concurrency must run on PostgreSQL, not SQLite.',
        )
        clear_tables()
        self._old_key = os.environ.get(KEY_ENV)
        os.environ[KEY_ENV] = Fernet.generate_key().decode('ascii')
        self.category = Category.objects.create(
            name='Wallet Race Cat', is_active=True, sort_order=0
        )
        self.seller, self.store = add_approved_seller(
            self.category,
            '09194000001',
            store_name='Wallet Race Store',
        )
        self.buyer = make_user('09194000002', roles=('buyer',))
        self.admin = make_user('09194000003', roles=('admin',))
        self.product = add_product(
            self.store,
            self.category,
            name='Wallet Race Product',
            price=1_200_000,
        )
        order = create_paid_order(self.buyer, self.product, quantity=1)
        complete_order(
            order,
            seller_id=self.seller.id,
            buyer_id=self.buyer.id,
        )
        submit_payout_details(
            self.seller,
            legal_name='Race Test Seller',
            national_id='0012345678',
            iban=valid_iban('0123456789012345671111'),
        )
        admin_approve_payout_details(
            self.admin,
            self.seller.id,
            reason='wallet race setup approval',
        )
        self.initial_available = get_wallet(self.seller.id)['available']
        self.assertEqual(self.initial_available, 1_140_000)

    def tearDown(self):
        try:
            clear_tables()
        finally:
            if self._old_key is None:
                os.environ.pop(KEY_ENV, None)
            else:
                os.environ[KEY_ENV] = self._old_key

    def assert_ledger_consistent(self):
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        for tx in LedgerTransaction.objects.all():
            self.assertEqual(
                sum(
                    LedgerEntry.objects.filter(tx_id=tx.id).values_list(
                        'amount', flat=True
                    )
                ),
                0,
                f'transaction {tx.id} ({tx.event_type}) unbalanced',
            )

    def test_t21_two_simultaneous_payout_requests_create_exactly_one(self):
        def click():
            return request_payout(self.seller, amount=600_000)

        results = run_together(click, click)
        kinds = sorted(result[0] for result in results)
        self.assertEqual(kinds, ['error', 'ok'], results)
        error = next(result for result in results if result[0] == 'error')
        self.assertEqual(error[1], 'WalletError')

        self.assertEqual(PayoutRequest.objects.count(), 1)
        payout = PayoutRequest.objects.get()
        self.assertEqual(payout.seller_id, self.seller.id)
        self.assertEqual(payout.amount, 600_000)
        self.assertEqual(payout.status, STATUS_REQUESTED)
        self.assertTrue(payout.payout_ref.startswith('PO-'))
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payout_requested', ref_type='payout', ref_id=payout.id
            ).count(),
            1,
        )
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], self.initial_available - 600_000)
        self.assertEqual(wallet['payout_hold'], 600_000)
        self.assertEqual(wallet['pending'], 0)
        self.assertGreaterEqual(wallet['available'], 0)
        self.assert_ledger_consistent()

    def test_t22_two_simultaneous_mark_paid_clicks_record_paid_once(self):
        payout = request_payout(self.seller, amount=600_000)

        def click():
            return mark_payout_paid(self.admin, payout.id).status

        results = run_together(click, click)
        self.assertEqual(
            [result[0] for result in results], ['ok', 'ok'], results
        )
        self.assertEqual(
            [result[1] for result in results], [STATUS_PAID, STATUS_PAID]
        )

        payout.refresh_from_db()
        self.assertEqual(payout.status, STATUS_PAID)
        self.assertEqual(payout.bank_reference, f'DEMO-{payout.id}')
        self.assertIsNotNone(payout.paid_at)
        self.assertEqual(payout.reviewed_by_id, self.admin.id)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payout_paid', ref_type='payout', ref_id=payout.id
            ).count(),
            1,
        )
        self.assertEqual(AuditLog.objects.filter(action='payout.paid').count(), 1)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], self.initial_available - 600_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 600_000)
        self.assert_ledger_consistent()
