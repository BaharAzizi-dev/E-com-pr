"""SEC-11 deterministic alerts and their boundaries (Phase 8 STEP 0b item 10).

The thresholds/windows are named design constants in ``core.alerts``; these
tests pin the strict ``>`` boundary for each alert and check that alert rows
hold no personal data and appear on the admin dashboard list.
"""
from django.test import override_settings
from django.utils import timezone

from cart.models import Cart
from cart.services import add_to_cart, cart_summary
from core.alerts import (
    ACTION_FAILED_PAYMENTS,
    ACTION_PAYOUT_DETAILS_CHANGES,
    ACTION_REFUNDS,
    FAILED_PAYMENT_ALERT_THRESHOLD,
    FAILED_PAYMENT_WINDOW_HOURS,
    PAYOUT_DETAILS_CHANGE_ALERT_THRESHOLD,
    PAYOUT_DETAILS_CHANGE_WINDOW_HOURS,
    REFUND_ALERT_THRESHOLD,
    REFUND_WINDOW_HOURS,
    evaluate_security_alerts,
)
from core.models import AuditLog
from orders.checkout import CALLBACK_PATH, checkout
from payments import mock_service
from payments.verify import handle_callback
from wallet.services import submit_payout_details
from wallet.support import (
    FAKE_LEGAL_NAME,
    FAKE_NATIONAL_ID,
    WalletTestCaseBase,
    create_paid_order,
    reject_and_refund_order,
    valid_iban,
)


@override_settings(PAYMENT_MODE='mock')
class SecurityAlertBoundaryTests(WalletTestCaseBase):
    def _alert_count(self, action):
        return AuditLog.objects.filter(action=action).count()

    def _change_payout_details(self, index):
        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=valid_iban(f'{100000 + index:022d}'),
        )

    def _fail_one_payment(self):
        Cart.objects.filter(user_id=self.buyer.id).delete()
        add_to_cart(self.buyer.id, self.product.id, quantity=1)
        summary = cart_summary(self.buyer.id)
        result = checkout(
            self.buyer.id,
            idempotency_key=f'alert-fail-{timezone.now().timestamp()}-{self.product.id}',
            callback_url=CALLBACK_PATH,
            displayed_subtotal=summary['subtotal_p'],
            displayed_amount=summary['amount_a'],
        )
        mock_service.pay(result.payment.authority, 'S2')
        handle_callback(authority=result.payment.authority)

    def test_constants_are_documented_design_values(self):
        self.assertEqual(PAYOUT_DETAILS_CHANGE_ALERT_THRESHOLD, 3)
        self.assertEqual(PAYOUT_DETAILS_CHANGE_WINDOW_HOURS, 24)
        self.assertEqual(FAILED_PAYMENT_ALERT_THRESHOLD, 3)
        self.assertEqual(FAILED_PAYMENT_WINDOW_HOURS, 24)
        self.assertEqual(REFUND_ALERT_THRESHOLD, 5)
        self.assertEqual(REFUND_WINDOW_HOURS, 24)

    def test_payout_details_alert_boundary_and_dedupe(self):
        # First submission is only 'submitted'; each later call changes it.
        self._change_payout_details(0)
        for index in range(1, PAYOUT_DETAILS_CHANGE_ALERT_THRESHOLD + 1):
            self._change_payout_details(index)
        self.assertEqual(self._alert_count(ACTION_PAYOUT_DETAILS_CHANGES), 0)

        self._change_payout_details(PAYOUT_DETAILS_CHANGE_ALERT_THRESHOLD + 1)
        self.assertEqual(self._alert_count(ACTION_PAYOUT_DETAILS_CHANGES), 1)
        row = AuditLog.objects.filter(action=ACTION_PAYOUT_DETAILS_CHANGES).get()
        self.assertEqual(row.actor_user_id, None)
        self.assertEqual(row.target_type, 'seller')
        self.assertEqual(row.target_id, self.seller.id)
        self.assertEqual(row.after_state['count'], 4)
        self.assertEqual(row.after_state['threshold'], 3)
        # No personal data or financial details in the alert row.
        blob = f'{row.reason} {row.after_state}'
        self.assertNotIn(self.seller.phone, blob)
        self.assertNotIn(FAKE_NATIONAL_ID, blob)
        self.assertNotIn('IR', blob)

        # Re-evaluating in the same window does not duplicate the alert.
        evaluate_security_alerts()
        self.assertEqual(self._alert_count(ACTION_PAYOUT_DETAILS_CHANGES), 1)

    def test_failed_payments_alert_boundary(self):
        for _ in range(FAILED_PAYMENT_ALERT_THRESHOLD):
            self._fail_one_payment()
        self.assertEqual(self._alert_count(ACTION_FAILED_PAYMENTS), 0)

        self._fail_one_payment()
        self.assertEqual(self._alert_count(ACTION_FAILED_PAYMENTS), 1)
        row = AuditLog.objects.filter(action=ACTION_FAILED_PAYMENTS).get()
        self.assertEqual(row.target_type, 'buyer')
        self.assertEqual(row.target_id, self.buyer.id)
        self.assertEqual(row.after_state['count'], 4)
        self.assertEqual(row.after_state['threshold'], 3)
        self.assertNotIn(self.buyer.phone, f'{row.reason} {row.after_state}')

    def test_refunds_alert_boundary(self):
        for _ in range(REFUND_ALERT_THRESHOLD):
            order = create_paid_order(self.buyer, self.product)
            reject_and_refund_order(order, seller_id=self.seller.id)
        self.assertEqual(self._alert_count(ACTION_REFUNDS), 0)

        order = create_paid_order(self.buyer, self.product)
        reject_and_refund_order(order, seller_id=self.seller.id)
        self.assertEqual(self._alert_count(ACTION_REFUNDS), 1)
        row = AuditLog.objects.filter(action=ACTION_REFUNDS).get()
        self.assertEqual(row.target_type, 'platform')
        self.assertEqual(row.after_state['count'], 6)
        self.assertEqual(row.after_state['threshold'], 5)

    def test_alerts_are_listed_on_admin_dashboard_only(self):
        self._change_payout_details(0)
        for index in range(1, PAYOUT_DETAILS_CHANGE_ALERT_THRESHOLD + 2):
            self._change_payout_details(index)

        admin = self.login(self.admin)
        response = admin.get('/manage/orders/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('هشدارهای امنیتی', html)
        self.assertIn(ACTION_PAYOUT_DETAILS_CHANGES, html)

        buyer = self.login(self.buyer)
        self.assertEqual(buyer.get('/manage/orders/').status_code, 404)
        seller = self.login(self.seller)
        self.assertEqual(seller.get('/manage/orders/').status_code, 404)
