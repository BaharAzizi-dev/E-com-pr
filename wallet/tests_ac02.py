"""Explicit AC-02 acceptance tests (PRD AC-02, four lines).

Each test name starts with ``test_ac02_`` and maps to one line of PRD AC-02.
The older Phase 2/8 tests remain unchanged; these reuse the same real service
helpers and add the explicitly named acceptance evidence.
"""
from catalog.models import SellerProfile
from catalog.services import (
    ServiceError,
    apply_for_seller,
    create_store,
)
from core.models import Store
from wallet.services import (
    DETAILS_APPROVED,
    DETAILS_PENDING,
    WalletError,
    admin_approve_payout_details,
    normalize_iban,
    request_payout,
    submit_payout_details,
)
from wallet.support import (
    FAKE_ADMIN_REASON,
    FAKE_LEGAL_NAME,
    FAKE_NATIONAL_ID,
    WalletTestCaseBase,
    approve_payout_details,
    make_user,
    new_phone,
    valid_iban,
)


class Ac02SellerOnboardingAndPayoutTests(WalletTestCaseBase):
    def test_ac02_application_is_pending_review_and_unapproved_seller_cannot_create_store(self):
        buyer = make_user(new_phone('0935'), roles=('buyer',))
        profile = apply_for_seller(
            buyer,
            store_name='AC02 Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            terms_accepted=True,
        )
        self.assertEqual(profile.review_status, 'pending_review')
        with self.assertRaises(ServiceError):
            create_store(
                buyer,
                name='Blocked Store',
                description='',
                category_id=self.category.id,
                delivery_instructions='',
                delivery_contact='',
            )
        self.assertFalse(Store.objects.filter(seller_id=buyer.id).exists())
        # A rejected application is also unapproved.
        SellerProfile.objects.filter(user_id=buyer.id).update(
            review_status='rejected', review_reason='test rejection'
        )
        with self.assertRaises(ServiceError):
            create_store(
                buyer,
                name='Still Blocked',
                description='',
                category_id=self.category.id,
                delivery_instructions='',
                delivery_contact='',
            )
        self.assertFalse(Store.objects.filter(seller_id=buyer.id).exists())

    def test_ac02_payout_without_approved_identity_and_iban_is_rejected_clearly(self):
        self.fund_seller()
        with self.assertRaises(WalletError) as caught:
            request_payout(self.seller, amount=600_000)
        self.assertIn('تأیید', str(caught.exception))
        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=self.iban,
        )
        # Submitted but not yet admin-approved is still rejected.
        with self.assertRaises(WalletError) as caught:
            request_payout(self.seller, amount=600_000)
        self.assertIn('تأیید', str(caught.exception))
        self.assertEqual(
            SellerProfile.objects.get(user_id=self.seller.id).payout_details_status,
            DETAILS_PENDING,
        )
        admin_approve_payout_details(self.admin, self.seller.id, reason=FAKE_ADMIN_REASON)
        payout = request_payout(self.seller, amount=600_000)
        self.assertEqual(payout.status, 'requested')

    def test_ac02_invalid_iban_raises_validation_error(self):
        iban = valid_iban()
        self.assertEqual(normalize_iban(iban), iban)
        invalid_values = [
            'IR' + '1' * 24,             # IR + 24 digits but bad check digits
            'DE' + iban[2:],             # wrong country prefix
            iban[:-1],                    # 23 digits
            iban + '1',                   # 25 digits
            'IR' + '1' * 23,              # not 24 digits
            iban[:-1] + str((int(iban[-1]) + 1) % 10),  # broken check digits
        ]
        for value in invalid_values:
            with self.subTest(value=value):
                with self.assertRaises(WalletError):
                    normalize_iban(value)
        # The service validation path rejects the same input and saves nothing.
        with self.assertRaises(WalletError):
            submit_payout_details(
                self.seller,
                legal_name=FAKE_LEGAL_NAME,
                national_id=FAKE_NATIONAL_ID,
                iban='IR' + '1' * 24,
            )
        profile = SellerProfile.objects.get(user_id=self.seller.id)
        self.assertEqual(profile.payout_details_status, 'none')
        self.assertIsNone(profile.iban_enc)

    def test_ac02_iban_change_while_request_open_rejected_otherwise_reapproval_audited(self):
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        self.fund_seller()
        payout = request_payout(self.seller, amount=600_000)
        other_iban = valid_iban('9876543210987654321098')
        with self.assertRaises(WalletError) as caught:
            submit_payout_details(
                self.seller,
                legal_name=FAKE_LEGAL_NAME,
                national_id=FAKE_NATIONAL_ID,
                iban=other_iban,
            )
        self.assertIn('درخواست پرداخت باز', str(caught.exception))
        profile = SellerProfile.objects.get(user_id=self.seller.id)
        self.assertEqual(profile.payout_details_status, DETAILS_APPROVED)

        # After rejection, change is accepted but returns to pending approval.
        from wallet.services import reject_payout
        reject_payout(self.admin, payout.id, reason='test rejection')
        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=other_iban,
        )
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        with self.connection_cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM audit_log WHERE action='payout_details.changed'"
            )
            self.assertEqual(cur.fetchone()[0], 1)
        with self.assertRaises(WalletError):
            request_payout(self.seller, amount=600_000)
