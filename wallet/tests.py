"""Phase 8 wallet, payout details and payout processing tests (F-15).

Covers IBAN/national-ID validation, encryption at rest and masking (PRV-03),
mandatory ``seller_id`` data access (SEC-12, BR-34), T-28 approval rules,
T-21 request preconditions, T-22 admin processing, the admin-adjustment
service and AC-09 ledger equivalence including a seller with several
transactions where one order was refunded.
"""
import io
import logging
import os
from unittest.mock import patch

from django.core.exceptions import PermissionDenied

from catalog.models import SellerProfile
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import (
    LedgerError,
    ledger_is_balanced,
    post_admin_adjustment,
    seller_entries_total,
)
from ledger.services import seller_wallet as ledger_seller_wallet
from orders.models import Order
from wallet.crypto import KEY_ENV
from wallet.models import PayoutRequest
from wallet.services import (
    DETAILS_APPROVED,
    DETAILS_NONE,
    DETAILS_PENDING,
    STATUS_FAILED,
    STATUS_PAID,
    STATUS_REJECTED,
    STATUS_REQUESTED,
    WalletError,
    admin_approve_payout_details,
    get_payout_details_masked,
    get_wallet,
    list_payouts_for_admin,
    mark_payout_failed,
    mark_payout_paid,
    mask_iban,
    mask_national_id,
    normalize_iban,
    open_payout_request,
    payout_details_for_actor,
    pending_details_for_admin,
    reject_payout,
    request_payout,
    seller_orders,
    seller_payout_requests,
    seller_wallet_transactions,
    submit_payout_details,
)
from wallet.support import (
    FAKE_ADMIN_REASON,
    FAKE_LEGAL_NAME,
    FAKE_NATIONAL_ID,
    WalletTestCaseBase,
    approve_payout_details,
    complete_order,
    create_paid_order,
    make_user,
    new_phone,
    reject_and_refund_order,
    valid_iban,
)


class ValidationAndCryptoTests(WalletTestCaseBase):
    def test_iban_requires_ir_24_digits_and_iso13616_check_digits(self):
        iban = valid_iban()
        self.assertEqual(normalize_iban(iban), iban)
        self.assertEqual(normalize_iban(f' {iban[:4]} {iban[4:]} '), iban)
        self.assertEqual(normalize_iban(iban.lower()), iban)

        wrong_check = iban[:-1] + str((int(iban[-1]) + 1) % 10)
        with self.assertRaises(WalletError):
            normalize_iban(wrong_check)
        with self.assertRaises(WalletError):
            normalize_iban('DE' + iban[2:])
        with self.assertRaises(WalletError):
            normalize_iban(iban[:-1])
        with self.assertRaises(WalletError):
            normalize_iban(iban + '1')
        with self.assertRaises(WalletError):
            normalize_iban('IR' + '1' * 24)

    def test_details_validation_rejects_bad_input_and_saves_nothing(self):
        profile = SellerProfile.objects.get(user_id=self.seller.id)
        cases = [
            {'legal_name': '', 'national_id': FAKE_NATIONAL_ID, 'iban': self.iban},
            {'legal_name': FAKE_LEGAL_NAME, 'national_id': '12345', 'iban': self.iban},
            {'legal_name': FAKE_LEGAL_NAME, 'national_id': '001234567a', 'iban': self.iban},
            {'legal_name': FAKE_LEGAL_NAME, 'national_id': FAKE_NATIONAL_ID, 'iban': self.iban[:-1]},
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(WalletError):
                    submit_payout_details(self.seller, **kwargs)
                profile.refresh_from_db()
                self.assertEqual(profile.payout_details_status, DETAILS_NONE)
                self.assertIsNone(profile.national_id_enc)
                self.assertIsNone(profile.iban_enc)

    def test_details_encrypted_at_rest_masked_and_never_in_audit_or_logs(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        root = logging.getLogger()
        old_level = root.level
        root.setLevel(logging.DEBUG)
        root.addHandler(handler)
        try:
            submit_payout_details(
                self.seller,
                legal_name=FAKE_LEGAL_NAME,
                national_id=FAKE_NATIONAL_ID,
                iban=self.iban,
                ip='127.0.0.1',
            )
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)

        profile = SellerProfile.objects.get(user_id=self.seller.id)
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        self.assertEqual(profile.payout_legal_name, FAKE_LEGAL_NAME)
        self.assertEqual(profile.iban_masked, mask_iban(self.iban))
        self.assertNotIn(self.iban, profile.iban_masked)
        self.assertNotIn(FAKE_NATIONAL_ID, profile.iban_masked)

        with self.connection_cursor() as cur:
            cur.execute(
                'SELECT national_id_enc, iban_enc, iban_masked, payout_legal_name '
                'FROM seller_profile WHERE user_id = %s',
                [self.seller.id],
            )
            enc_national, enc_iban, masked, legal_name = cur.fetchone()
        enc_national = bytes(enc_national)
        enc_iban = bytes(enc_iban)
        self.assertNotEqual(enc_national, FAKE_NATIONAL_ID.encode())
        self.assertNotEqual(enc_iban, self.iban.encode())
        self.assertNotIn(FAKE_NATIONAL_ID.encode(), enc_national)
        self.assertNotIn(self.iban.encode(), enc_iban)
        self.assertEqual(legal_name, FAKE_LEGAL_NAME)
        self.assertEqual(masked, mask_iban(self.iban))

        owner_view = payout_details_for_actor(self.seller, self.seller.id)
        self.assertEqual(owner_view['national_id'], FAKE_NATIONAL_ID)
        self.assertEqual(owner_view['iban'], self.iban)
        admin_view = payout_details_for_actor(self.admin, self.seller.id)
        self.assertEqual(admin_view['iban'], self.iban)

        with self.connection_cursor() as cur:
            cur.execute(
                'SELECT action, COALESCE(reason, \'\') || \' \' || '
                'COALESCE(before_state::text, \'\') || \' \' || '
                'COALESCE(after_state::text, \'\') FROM audit_log'
            )
            audit_rows = cur.fetchall()
        audit_text = '\n'.join(f'{a} {rest}' for a, rest in audit_rows)
        self.assertNotIn(FAKE_NATIONAL_ID, audit_text)
        self.assertNotIn(self.iban, audit_text)
        self.assertNotIn(FAKE_NATIONAL_ID, stream.getvalue())
        self.assertNotIn(self.iban, stream.getvalue())
        self.assertNotIn(os.environ[KEY_ENV], stream.getvalue())

        masked_details = get_payout_details_masked(self.seller.id)
        self.assertEqual(masked_details['status'], DETAILS_PENDING)
        self.assertNotIn(self.iban, str(masked_details))
        self.assertNotIn(FAKE_NATIONAL_ID, str(masked_details))

    def test_missing_encryption_key_refuses_to_store_details(self):
        with patch.dict(os.environ, {KEY_ENV: ''}), self.assertRaises(WalletError) as caught:
            submit_payout_details(
                self.seller,
                legal_name=FAKE_LEGAL_NAME,
                national_id=FAKE_NATIONAL_ID,
                iban=self.iban,
            )
        self.assertIn(KEY_ENV, str(caught.exception))
        profile = SellerProfile.objects.get(user_id=self.seller.id)
        self.assertEqual(profile.payout_details_status, DETAILS_NONE)
        self.assertIsNone(profile.national_id_enc)
        self.assertIsNone(profile.iban_enc)

    def test_owner_and_admin_only_can_read_decrypted_details(self):
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        self.assertEqual(
            payout_details_for_actor(self.seller, self.seller.id)['iban'],
            self.iban,
        )
        self.assertEqual(
            payout_details_for_actor(self.admin, self.seller.id)['iban'],
            self.iban,
        )
        for actor in (self.other_seller, self.buyer):
            with self.assertRaises(PermissionDenied):
                payout_details_for_actor(actor, self.seller.id)
        with self.assertRaises(WalletError):
            payout_details_for_actor(self.other_seller, self.other_seller.id)

        masked = get_payout_details_masked(self.seller.id)
        self.assertEqual(masked['status'], DETAILS_APPROVED)
        self.assertEqual(masked['iban_masked'], mask_iban(self.iban))
        self.assertEqual(masked['national_id_masked'], mask_national_id(FAKE_NATIONAL_ID))
        self.assertNotIn(self.iban, str(masked))
        self.assertNotIn(FAKE_NATIONAL_ID, str(masked))

    def test_masking_helpers_hide_most_digits(self):
        masked = mask_iban(self.iban)
        self.assertEqual(masked, self.iban[:4] + '*' * 18 + self.iban[-4:])
        self.assertEqual(len(masked), len(self.iban))
        national_masked = mask_national_id(FAKE_NATIONAL_ID)
        self.assertEqual(national_masked, '001*****78')
        self.assertEqual(mask_iban('short'), '*****')

    def test_mandatory_seller_id_filter_in_data_access_layer(self):
        calls = [
            lambda: get_wallet(None),
            lambda: get_wallet(''),
            lambda: seller_payout_requests(None),
            lambda: seller_payout_requests(' '),
            lambda: seller_wallet_transactions(None),
            lambda: seller_orders(None),
            lambda: open_payout_request(None),
            lambda: get_payout_details_masked(None),
        ]
        for call in calls:
            with self.assertRaises(ValueError):
                call()

    def test_national_id_iban_and_key_never_logged_during_wallet_flow(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        root = logging.getLogger()
        old_level = root.level
        root.setLevel(logging.DEBUG)
        root.addHandler(handler)
        try:
            submit_payout_details(
                self.seller,
                legal_name=FAKE_LEGAL_NAME,
                national_id=FAKE_NATIONAL_ID,
                iban=self.iban,
            )
            admin_approve_payout_details(
                self.admin, self.seller.id, reason=FAKE_ADMIN_REASON
            )
            self.fund_seller()
            payout = request_payout(self.seller, amount=600_000)
            mark_payout_paid(self.admin, payout.id)
            second = request_payout(self.seller, amount=500_000)
            reject_payout(self.admin, second.id, reason='log test rejection')
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
        logs = stream.getvalue()
        self.assertNotIn(self.iban, logs)
        self.assertNotIn(FAKE_NATIONAL_ID, logs)
        self.assertNotIn(FAKE_LEGAL_NAME, logs)
        self.assertNotIn(os.environ[KEY_ENV], logs)
        with self.connection_cursor() as cur:
            cur.execute(
                "SELECT reason, COALESCE(before_state::text,'') || ' ' || "
                "COALESCE(after_state::text,'') FROM audit_log"
            )
            audit_text = '\n'.join(
                f'{reason or ""} {state}' for reason, state in cur.fetchall()
            )
        self.assertNotIn(self.iban, audit_text)
        self.assertNotIn(FAKE_NATIONAL_ID, audit_text)

    def test_details_change_and_approval_are_audited_with_reasons(self):
        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=self.iban,
        )
        admin_approve_payout_details(
            self.admin, self.seller.id, reason=FAKE_ADMIN_REASON
        )
        second_iban = valid_iban('9876543210987654321098')
        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=second_iban,
        )
        profile = SellerProfile.objects.get(user_id=self.seller.id)
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        self.assertEqual(profile.iban_masked, mask_iban(second_iban))
        self.assertIsNone(profile.payout_approved_by_id)
        with self.connection_cursor() as cur:
            cur.execute(
                "SELECT action, reason FROM audit_log WHERE action LIKE 'payout_details.%' ORDER BY id"
            )
            rows = cur.fetchall()
        self.assertEqual(
            [row[0] for row in rows],
            [
                'payout_details.submitted',
                'payout_details.approved',
                'payout_details.changed',
            ],
        )
        self.assertTrue(all((row[1] or '').strip() for row in rows))
        self.assertEqual(rows[1][1], FAKE_ADMIN_REASON)


class PayoutPreconditionsAndT28Tests(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        self.order = self.fund_seller()
        self.initial_available = 1_140_000

    def ledger_count(self, event_type=None):
        qs = LedgerTransaction.objects.all()
        if event_type:
            qs = qs.filter(event_type=event_type)
        return qs.count()

    def audit_actions(self):
        from django.db import connection
        with connection.cursor() as cur:
            cur.execute('SELECT action FROM audit_log ORDER BY id')
            return [row[0] for row in cur.fetchall()]

    def test_t28_payout_without_approved_iban_rejected_with_clear_message(self):
        before_tx = self.ledger_count()
        with self.assertRaises(WalletError) as caught:
            request_payout(self.seller, amount=600_000)
        self.assertIn('تأیید', str(caught.exception))
        self.assertEqual(PayoutRequest.objects.count(), 0)
        self.assertEqual(self.ledger_count(), before_tx)
        self.assertEqual(get_wallet(self.seller.id)['available'], self.initial_available)

        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=self.iban,
        )
        with self.assertRaises(WalletError) as caught:
            request_payout(self.seller, amount=600_000)
        self.assertIn('تأیید', str(caught.exception))
        self.assertEqual(PayoutRequest.objects.count(), 0)
        self.assertEqual(self.ledger_count(), before_tx)
        self.assertEqual(get_wallet(self.seller.id)['available'], self.initial_available)

        admin_approve_payout_details(self.admin, self.seller.id, reason=FAKE_ADMIN_REASON)
        payout = request_payout(self.seller, amount=600_000)
        self.assertEqual(payout.status, STATUS_REQUESTED)

    def test_t21_request_preconditions_minimum_available_and_open_request(self):
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        before_tx = self.ledger_count()
        bad_amounts = ['abc', '0', '-5', '499999', str(self.initial_available + 1)]
        for amount in bad_amounts:
            with self.subTest(amount=amount):
                with self.assertRaises(WalletError):
                    request_payout(self.seller, amount=amount)
                self.assertEqual(PayoutRequest.objects.count(), 0)
                self.assertEqual(self.ledger_count(), before_tx)
                self.assertEqual(
                    get_wallet(self.seller.id)['available'], self.initial_available
                )

        first = request_payout(self.seller, amount=600_000)
        self.assertTrue(first.payout_ref.startswith('PO-'))
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 540_000)
        self.assertEqual(wallet['payout_hold'], 600_000)
        self.assertGreaterEqual(wallet['available'], 0)
        self.assertEqual(self.ledger_count('payout_requested'), 1)

        with self.assertRaises(WalletError) as caught:
            request_payout(self.seller, amount=500_000)
        self.assertIn('درخواست پرداخت باز', str(caught.exception))
        self.assertEqual(PayoutRequest.objects.count(), 1)
        self.assertEqual(self.ledger_count('payout_requested'), 1)
        self.assertEqual(get_wallet(self.seller.id)['available'], 540_000)

        # Exact minimum and exact remaining available are both accepted after
        # the first request is rejected.
        reject_payout(self.admin, first.id, reason='test rejection')
        second = request_payout(self.seller, amount=500_000)
        self.assertNotEqual(second.payout_ref, first.payout_ref)
        mark_payout_paid(self.admin, second.id)
        third = request_payout(self.seller, amount=640_000)
        self.assertEqual(get_wallet(self.seller.id)['available'], 0)
        self.assertEqual(third.amount, 640_000)

    def test_t28_iban_change_blocked_while_request_open_then_needs_reapproval(self):
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        payout = request_payout(self.seller, amount=600_000)
        second_iban = valid_iban('9876543210987654321098')
        with self.assertRaises(WalletError) as caught:
            submit_payout_details(
                self.seller,
                legal_name=FAKE_LEGAL_NAME,
                national_id=FAKE_NATIONAL_ID,
                iban=second_iban,
            )
        self.assertIn('درخواست پرداخت باز', str(caught.exception))
        profile = SellerProfile.objects.get(user_id=self.seller.id)
        self.assertEqual(profile.payout_details_status, DETAILS_APPROVED)
        self.assertEqual(profile.iban_masked, mask_iban(self.iban))

        reject_payout(self.admin, payout.id, reason='wrong bank details')
        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=second_iban,
        )
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        self.assertIsNone(profile.payout_approved_by_id)
        self.assertEqual(profile.iban_masked, mask_iban(second_iban))
        self.assertEqual(
            payout_details_for_actor(self.seller, self.seller.id)['iban'],
            second_iban,
        )
        self.assertIn('payout_details.changed', self.audit_actions())

        with self.assertRaises(WalletError) as caught:
            request_payout(self.seller, amount=600_000)
        self.assertIn('تأیید', str(caught.exception))
        admin_approve_payout_details(self.admin, self.seller.id, reason='new IBAN checked')
        reopened = request_payout(self.seller, amount=600_000)
        self.assertEqual(reopened.status, STATUS_REQUESTED)

    def test_admin_approval_requires_admin_role_and_reason(self):
        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=self.iban,
        )
        with self.assertRaises(WalletError):
            admin_approve_payout_details(
                self.seller, self.seller.id, reason='not an admin'
            )
        with self.assertRaises(WalletError):
            admin_approve_payout_details(self.admin, self.seller.id, reason='   ')
        profile = SellerProfile.objects.get(user_id=self.seller.id)
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        self.assertNotIn('payout_details.approved', self.audit_actions())

        admin_approve_payout_details(
            self.admin, self.seller.id, reason='documents checked in demo'
        )
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, DETAILS_APPROVED)
        self.assertEqual(profile.payout_approved_by_id, self.admin.id)
        self.assertIsNotNone(profile.payout_approved_at)
        self.assertIn('payout_details.approved', self.audit_actions())

        # Approving an already approved profile is a no-op without a new audit row.
        with self.connection_cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM audit_log WHERE action='payout_details.approved'"
            )
            self.assertEqual(cur.fetchone()[0], 1)
        admin_approve_payout_details(self.admin, self.seller.id, reason='repeat')
        with self.connection_cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM audit_log WHERE action='payout_details.approved'"
            )
            self.assertEqual(cur.fetchone()[0], 1)

    def test_payout_request_rejects_unapproved_or_non_seller_accounts(self):
        buyer = make_user(new_phone('0935'), roles=('buyer',))
        with self.assertRaises(WalletError):
            request_payout(buyer, amount=600_000)

        pending_seller = make_user(new_phone('0934'), roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=pending_seller.id,
            store_name='Pending Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='pending_review',
            terms_accepted_at=self.now,
        )
        with self.assertRaises(WalletError):
            request_payout(pending_seller, amount=600_000)

    def test_sequential_double_click_creates_one_request(self):
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        first = request_payout(self.seller, amount=600_000)
        with self.assertRaises(WalletError):
            request_payout(self.seller, amount=600_000)
        self.assertEqual(PayoutRequest.objects.count(), 1)
        self.assertEqual(PayoutRequest.objects.get().id, first.id)
        self.assertEqual(LedgerTransaction.objects.filter(event_type='payout_requested').count(), 1)
        self.assertTrue(ledger_is_balanced())


class AdminProcessingTests(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        self.order = self.fund_seller()
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        self.payout = request_payout(self.seller, amount=600_000)

    def audit_rows(self, action):
        from django.db import connection
        with connection.cursor() as cur:
            cur.execute(
                'SELECT actor_user_id, reason, before_state, after_state '
                'FROM audit_log WHERE action = %s ORDER BY id',
                [action],
            )
            return cur.fetchall()

    def test_admin_queue_shows_seller_amount_approval_and_wallet_totals(self):
        rows = list_payouts_for_admin(self.admin)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.id, self.payout.id)
        self.assertEqual(row.seller_id, self.seller.id)
        self.assertEqual(row.amount, 600_000)
        self.assertEqual(row.status, STATUS_REQUESTED)
        self.assertEqual(row.iban_masked, mask_iban(self.iban))
        profile = SellerProfile.objects.get(user_id=row.seller_id)
        self.assertEqual(profile.payout_details_status, DETAILS_APPROVED)
        self.assertEqual(row.payout_ref, self.payout.payout_ref)
        wallet = get_wallet(row.seller_id)
        self.assertEqual(wallet['available'], 540_000)
        self.assertEqual(wallet['payout_hold'], 600_000)
        self.assertIn(profile, list(pending_details_for_admin(self.admin)))

        for actor in (self.seller, self.buyer):
            with self.assertRaises(WalletError):
                list_payouts_for_admin(actor)
            with self.assertRaises(WalletError):
                pending_details_for_admin(actor)

    def test_t22_mark_paid_records_demo_reference_and_second_click_changes_nothing(self):
        with self.assertRaises(WalletError):
            mark_payout_paid(self.seller, self.payout.id)
        paid = mark_payout_paid(self.admin, self.payout.id)
        self.assertEqual(paid.status, STATUS_PAID)
        self.assertEqual(paid.bank_reference, f'DEMO-{self.payout.id}')
        self.assertIsNotNone(paid.paid_at)
        self.assertEqual(paid.reviewed_by_id, self.admin.id)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 540_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 600_000)
        self.assertTrue(ledger_is_balanced())
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payout_paid', ref_type='payout', ref_id=self.payout.id
            ).count(),
            1,
        )
        paid_tx = LedgerTransaction.objects.get(
            event_type='payout_paid', ref_type='payout', ref_id=self.payout.id
        )
        lines = {
            (e.account, e.seller_id, e.amount)
            for e in LedgerEntry.objects.filter(tx_id=paid_tx.id)
        }
        self.assertEqual(
            lines,
            {('seller_payout_hold', self.seller.id, 600_000), ('gateway_cash', None, -600_000)},
        )
        audit = self.audit_rows('payout.paid')
        self.assertEqual(len(audit), 1)
        self.assertTrue((audit[0][1] or '').strip())
        self.assertEqual(audit[0][0], self.admin.id)

        snapshot = (
            paid.status, paid.bank_reference, paid.paid_at, paid.updated_at,
            wallet,
        )
        again = mark_payout_paid(self.admin, self.payout.id)
        self.assertEqual(
            (again.status, again.bank_reference, again.paid_at, again.updated_at,
             get_wallet(self.seller.id)),
            snapshot,
        )
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payout_paid', ref_type='payout', ref_id=self.payout.id
            ).count(),
            1,
        )
        self.assertEqual(len(self.audit_rows('payout.paid')), 1)
        self.assertTrue(ledger_is_balanced())

    def test_mark_paid_live_mode_needs_bank_reference_and_rejects_wrong_states(self):
        with self.settings(PAYMENT_MODE='live'):
            with self.assertRaises(WalletError):
                mark_payout_paid(self.admin, self.payout.id)
            self.payout.refresh_from_db()
            self.assertEqual(self.payout.status, STATUS_REQUESTED)
            self.assertEqual(
                LedgerTransaction.objects.filter(event_type='payout_paid').count(), 0
            )
            live_paid = mark_payout_paid(
                self.admin, self.payout.id, bank_reference='LIVE-BANK-REF-1'
            )
            self.assertEqual(live_paid.bank_reference, 'LIVE-BANK-REF-1')

        other = request_payout(self.seller, amount=500_000)
        reject_payout(self.admin, other.id, reason='duplicate')
        with self.assertRaises(WalletError):
            mark_payout_paid(self.admin, other.id)
        with self.assertRaises(WalletError):
            mark_payout_paid(self.admin, 99999999)

    def test_reject_payout_requires_reason_and_returns_x_to_available(self):
        with self.assertRaises(WalletError):
            reject_payout(self.seller, self.payout.id, reason='seller cannot reject')
        with self.assertRaises(WalletError):
            reject_payout(self.admin, self.payout.id, reason='   ')
        self.assertEqual(PayoutRequest.objects.get(pk=self.payout.id).status, STATUS_REQUESTED)

        rejected = reject_payout(
            self.admin, self.payout.id, reason='IBAN name mismatch (test)'
        )
        self.assertEqual(rejected.status, STATUS_REJECTED)
        self.assertEqual(rejected.reason, 'IBAN name mismatch (test)')
        self.assertEqual(rejected.reviewed_by_id, self.admin.id)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 1_140_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 0)
        self.assertTrue(wallet_matches_ledger_for(self.seller.id))
        self.assertTrue(ledger_is_balanced())
        tx = LedgerTransaction.objects.get(
            event_type='payout_rejected', ref_type='payout', ref_id=self.payout.id
        )
        lines = {
            (e.account, e.seller_id, e.amount)
            for e in LedgerEntry.objects.filter(tx_id=tx.id)
        }
        self.assertEqual(
            lines,
            {('seller_payout_hold', self.seller.id, 600_000), ('seller_available', self.seller.id, -600_000)},
        )
        audit = self.audit_rows('payout.rejected')
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0][1], 'IBAN name mismatch (test)')
        with self.assertRaises(WalletError):
            reject_payout(self.admin, self.payout.id, reason='again')

    def test_mark_failed_after_paid_returns_money_with_note(self):
        with self.assertRaises(WalletError):
            mark_payout_failed(self.admin, self.payout.id, reason='not paid yet')
        mark_payout_paid(self.admin, self.payout.id, bank_reference='DEMO-REF')
        with self.assertRaises(WalletError):
            mark_payout_failed(self.admin, self.payout.id, reason='   ')
        with self.assertRaises(WalletError):
            mark_payout_failed(self.seller, self.payout.id, reason='not admin')

        failed = mark_payout_failed(
            self.admin, self.payout.id, reason='bank returned transfer (test)'
        )
        self.assertEqual(failed.status, STATUS_FAILED)
        self.assertEqual(failed.reason, 'bank returned transfer (test)')
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 1_140_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 0)
        self.assertTrue(wallet_matches_ledger_for(self.seller.id))
        self.assertTrue(ledger_is_balanced())
        tx = LedgerTransaction.objects.get(
            event_type='payout_returned', ref_type='payout', ref_id=self.payout.id
        )
        lines = {
            (e.account, e.seller_id, e.amount)
            for e in LedgerEntry.objects.filter(tx_id=tx.id)
        }
        self.assertEqual(
            lines,
            {('gateway_cash', None, 600_000), ('seller_available', self.seller.id, -600_000)},
        )
        audit = self.audit_rows('payout.failed')
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0][1], 'bank returned transfer (test)')
        with self.assertRaises(WalletError):
            mark_payout_failed(self.admin, self.payout.id, reason='again')

    def test_every_payout_action_is_in_the_audit_log_with_reason(self):
        reject_payout(self.admin, self.payout.id, reason='first rejected')
        second = request_payout(self.seller, amount=500_000)
        mark_payout_paid(self.admin, second.id)
        third = request_payout(self.seller, amount=500_000)
        mark_payout_paid(self.admin, third.id)
        mark_payout_failed(self.admin, third.id, reason='returned by bank')
        for action in (
            'payout.requested', 'payout.paid', 'payout.rejected', 'payout.failed',
        ):
            rows = self.audit_rows(action)
            self.assertGreaterEqual(len(rows), 1, action)
            self.assertTrue(all((row[1] or '').strip() for row in rows), action)

    def test_admin_adjustment_service_requires_reason_sums_to_zero_and_is_idempotent(self):
        before = get_wallet(self.seller.id)['available']
        with self.assertRaises(LedgerError):
            post_admin_adjustment(
                seller_id=self.seller.id, amount=250_000, reason='   ',
                adjustment_id=9001,
            )
        with self.assertRaises(LedgerError):
            post_admin_adjustment(
                seller_id=self.seller.id, amount=0, reason='no money moved',
                adjustment_id=9002,
            )

        tx = post_admin_adjustment(
            seller_id=self.seller.id,
            amount=250_000,
            reason='goodwill correction (test)',
            adjustment_id=9001,
        )
        lines = {
            (e.account, e.seller_id, e.amount)
            for e in LedgerEntry.objects.filter(tx_id=tx.id)
        }
        self.assertEqual(
            lines,
            {('seller_available', self.seller.id, -250_000), ('platform_adjustments', None, 250_000)},
        )
        self.assertEqual(sum(e.amount for e in LedgerEntry.objects.filter(tx_id=tx.id)), 0)
        self.assertEqual(get_wallet(self.seller.id)['available'], before + 250_000)
        self.assertTrue(wallet_matches_ledger_for(self.seller.id))
        self.assertTrue(ledger_is_balanced())

        again = post_admin_adjustment(
            seller_id=self.seller.id,
            amount=250_000,
            reason='goodwill correction (test)',
            adjustment_id=9001,
        )
        self.assertEqual(again.id, tx.id)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='admin_adjustment', ref_type='adjustment', ref_id=9001
            ).count(),
            1,
        )

        debit = post_admin_adjustment(
            seller_id=self.seller.id,
            amount=-100_000,
            reason='reverse part of correction (test)',
            adjustment_id=9003,
        )
        debit_lines = {
            (e.account, e.seller_id, e.amount)
            for e in LedgerEntry.objects.filter(tx_id=debit.id)
        }
        self.assertEqual(
            debit_lines,
            {('seller_available', self.seller.id, 100_000), ('platform_adjustments', None, -100_000)},
        )
        self.assertEqual(
            get_wallet(self.seller.id)['available'], before + 150_000
        )
        self.assertTrue(wallet_matches_ledger_for(self.seller.id))


def wallet_matches_ledger_for(seller_id):
    from ledger.services import wallet_matches_ledger
    return wallet_matches_ledger(seller_id)


class WalletDerivationMultiTransactionTests(WalletTestCaseBase):
    def test_ac09_seller_with_several_transactions_including_one_refunded(self):
        # Order 1: paid (pending non-zero), then completed (available non-zero).
        order1 = create_paid_order(self.buyer, self.product, quantity=1)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 1_140_000)
        self.assertEqual(wallet['available'], 0)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 0)
        self.assertTrue(wallet_matches_ledger_for(self.seller.id))
        complete_order(order1, seller_id=self.seller.id, buyer_id=self.buyer.id)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['available'], 1_140_000)

        # Order 2: while paid, pending and available are both non-zero.
        order2 = create_paid_order(self.buyer, self.product, quantity=1)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 1_140_000)
        self.assertEqual(wallet['available'], 1_140_000)
        self.assertEqual(wallet['payout_hold'], 0)
        complete_order(order2, seller_id=self.seller.id, buyer_id=self.buyer.id)

        # Order 3: paid then rejected and fully refunded before completion.
        order3 = create_paid_order(self.buyer, self.product, quantity=1)
        refund = reject_and_refund_order(order3, seller_id=self.seller.id)
        self.assertEqual(refund.status, 'success')
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['available'], 2_280_000)
        self.assertEqual(wallet['payout_hold'], 0)

        # The refunded order earned zero commission: only the two completed
        # orders contribute to platform_fees_earned.
        earned_tx = LedgerTransaction.objects.filter(event_type='order_completed')
        self.assertEqual(earned_tx.count(), 2)
        self.assertFalse(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_type='order', ref_id=order3.id
            ).exists()
        )
        from ledger.services import ledger_is_balanced
        self.assertTrue(ledger_is_balanced())
        buckets = wallet['pending'] + wallet['available'] + wallet['payout_hold']
        self.assertEqual(buckets, -seller_entries_total(self.seller.id))
        self.assertTrue(wallet_matches_ledger_for(self.seller.id))

        # Every ledger transaction in this flow sums to zero.
        for tx in LedgerTransaction.objects.all():
            self.assertEqual(
                sum(e.amount for e in LedgerEntry.objects.filter(tx_id=tx.id)),
                0,
                f'transaction {tx.id} ({tx.event_type}) unbalanced',
            )

        # Wallet history is derived from the views and includes the refunded
        # order's event without any editable balance table.
        tx_events = set(
            seller_wallet_transactions(self.seller.id).values_list(
                'event_type', flat=True
            )
        )
        self.assertTrue(
            {'payment_paid', 'order_completed', 'refund_before_completion'} <= tx_events
        )
        self.assertTrue(
            all(
                row.seller_id == self.seller.id
                for row in seller_wallet_transactions(self.seller.id)
            )
        )

        # T-20 extended: completion unlocked available; with a payout hold in
        # place a new paid order makes pending, available and hold all non-zero
        # at the same time, and every bucket still equals the seller's entries.
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        payout = request_payout(self.seller, amount=500_000)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 1_780_000)
        self.assertEqual(wallet['payout_hold'], 500_000)
        self.assertEqual(wallet['pending'], 0)
        self.assertTrue(wallet_matches_ledger_for(self.seller.id))

        order4 = create_paid_order(self.buyer, self.product, quantity=1)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 1_140_000)
        self.assertEqual(wallet['available'], 1_780_000)
        self.assertEqual(wallet['payout_hold'], 500_000)
        self.assertTrue(
            wallet['pending'] > 0
            and wallet['available'] > 0
            and wallet['payout_hold'] > 0
        )
        self.assertEqual(
            wallet['pending'] + wallet['available'] + wallet['payout_hold'],
            -seller_entries_total(self.seller.id),
        )
        self.assertTrue(wallet_matches_ledger_for(self.seller.id))
        self.assertTrue(ledger_is_balanced())

        complete_order(order4, seller_id=self.seller.id, buyer_id=self.buyer.id)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['available'], 2_920_000)
        self.assertEqual(wallet['payout_hold'], 500_000)
        self.assertTrue(wallet_matches_ledger_for(self.seller.id))

        mark_payout_paid(self.admin, payout.id)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 2_920_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 500_000)
        self.assertTrue(ledger_is_balanced())
        buckets = wallet['pending'] + wallet['available'] + wallet['payout_hold']
        self.assertEqual(buckets, -seller_entries_total(self.seller.id))
        for tx in LedgerTransaction.objects.all():
            self.assertEqual(
                sum(e.amount for e in LedgerEntry.objects.filter(tx_id=tx.id)),
                0,
                f'transaction {tx.id} ({tx.event_type}) unbalanced',
            )

    def test_seller_read_helpers_return_only_that_sellers_rows(self):
        order = self.fund_seller()
        other_order = create_paid_order(
            self.buyer, self.other_product, quantity=1
        )
        complete_order(
            other_order, seller_id=self.other_seller.id, buyer_id=self.buyer.id
        )
        approve_payout_details(self.other_seller, self.admin, iban=self.iban)
        other_payout = request_payout(self.other_seller, amount=600_000)
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        own_payout = request_payout(self.seller, amount=600_000)

        self.assertEqual(get_wallet(self.seller.id)['available'], 540_000)
        self.assertEqual(get_wallet(self.other_seller.id)['available'], 540_000)

        own_orders = list(seller_orders(self.seller.id))
        self.assertEqual([o.id for o in own_orders], [order.id])
        self.assertTrue(all(o.seller_id == self.seller.id for o in own_orders))

        own_payouts = list(seller_payout_requests(self.seller.id))
        self.assertEqual([p.id for p in own_payouts], [own_payout.id])
        self.assertNotIn(other_payout.id, [p.id for p in own_payouts])

        own_entries = list(seller_wallet_transactions(self.seller.id))
        self.assertTrue(own_entries)
        self.assertTrue(all(e.seller_id == self.seller.id for e in own_entries))
        other_refs = set(
            seller_wallet_transactions(self.other_seller.id).values_list(
                'ref_type', 'ref_id'
            )
        )
        self.assertFalse(
            {(e.ref_type, e.ref_id) for e in own_entries} & other_refs
        )
        self.assertEqual(
            ledger_seller_wallet(self.seller.id)['payout_hold'], 600_000
        )

    def test_wallet_buckets_are_derived_from_entries_not_editable_balances(self):
        # A rejected payout posts a compensating transaction; balances always
        # match the entries sum and there is no balance column to edit.
        order = self.fund_seller()
        self.assertTrue(Order.objects.filter(pk=order.id).exists())
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        payout = request_payout(self.seller, amount=600_000)
        reject_payout(self.admin, payout.id, reason='derived test')
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 1_140_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(
            -seller_entries_total(self.seller.id),
            wallet['pending'] + wallet['available'] + wallet['payout_hold'],
        )
        with self.connection_cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name IN ('seller_wallet','wallet')"
            )
            self.assertEqual(cur.fetchall(), [])
