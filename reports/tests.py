"""Phase 9 admin financial dashboard (AC-10, US-A05, PRD 5.4/5.6).

Builds a multi-seller world (completed, pending paid, refunded, payout hold,
paid payout, rejected payout, bank-returned payout) through the real services
and checks every dashboard figure against the ledger.
"""
from django.test import Client, override_settings
from django.urls import reverse

from core.audit import write_audit
from core.models import AuditLog
from core.persian import format_toman
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import (
    all_seller_wallets,
    ledger_is_balanced,
    platform_ledger_figures,
    seller_wallet,
)
from orders.models import Payment
from refunds.models import Refund
from wallet.services import (
    get_wallet,
    mark_payout_failed,
    mark_payout_paid,
    reject_payout,
    request_payout,
)
from wallet.support import (
    WalletTestCaseBase,
    approve_payout_details,
    create_paid_order,
    reject_and_refund_order,
    valid_iban,
)


@override_settings(PAYMENT_MODE='mock')
class AdminFinancialDashboardTests(WalletTestCaseBase):
    def _build_multi_seller_scenario(self):
        # Completed + paid-pending orders for seller A.
        self.order_a_completed = self.fund_seller()
        self.order_a_pending = create_paid_order(self.buyer, self.product)
        # One refunded order for seller B (gateway fee stays per BR-38).
        refunded = create_paid_order(self.buyer, self.other_product)
        reject_and_refund_order(refunded, seller_id=self.other_seller.id)
        refunded.refresh_from_db()
        self.assertEqual(refunded.payment_status, 'refunded')
        # One completed order for seller B so B can take payouts.
        self.order_b_completed = self.fund_seller(
            seller=self.other_seller, buyer=self.buyer, product=self.other_product
        )
        approve_payout_details(
            self.seller, self.admin, iban=valid_iban('1111111111111111111111')
        )
        approve_payout_details(
            self.other_seller, self.admin, iban=valid_iban('2222222222222222222222')
        )

        # Seller A: open payout hold (requested, not paid).
        self.payout_hold_a = request_payout(self.seller, amount=600_000)

        # Seller B: paid payout, bank-returned payout, rejected payout.
        self.payout_paid_b = request_payout(self.other_seller, amount=600_000)
        mark_payout_paid(self.admin, self.payout_paid_b.id)
        self.payout_returned_b = request_payout(self.other_seller, amount=500_000)
        mark_payout_paid(self.admin, self.payout_returned_b.id)
        mark_payout_failed(
            self.admin, self.payout_returned_b.id, reason='bank returned test transfer'
        )
        self.payout_rejected_b = request_payout(self.other_seller, amount=500_000)
        reject_payout(
            self.admin, self.payout_rejected_b.id, reason='rejected by test admin'
        )

    def test_ac10_dashboard_figures_reconcile_with_ledger_in_multi_seller_scenario(self):
        self._build_multi_seller_scenario()

        completed = [self.order_a_completed, self.order_b_completed]
        expected_volume = sum(o.amount_a for o in completed)
        expected_earned = sum(
            o.commission_c + o.buyer_fee_b for o in completed
        )
        expected_pending = (
            self.order_a_pending.commission_c + self.order_a_pending.buyer_fee_b
        )
        expected_gateway_fees = sum(
            p.gateway_fee for p in Payment.objects.filter(status='paid')
        )
        expected_refunds = sum(
            r.amount for r in Refund.objects.filter(status='success')
        )
        expected_cash = sum(
            LedgerEntry.objects.filter(account='gateway_cash').values_list(
                'amount', flat=True
            )
        )
        self.assertEqual(expected_volume, 2_400_000)
        self.assertEqual(expected_earned, 120_000)
        self.assertEqual(expected_pending, 60_000)
        self.assertEqual(expected_gateway_fees, 48_000)
        self.assertEqual(expected_refunds, 1_200_000)
        self.assertEqual(expected_cash, 2_952_000)

        figures = platform_ledger_figures()
        self.assertEqual(figures['completed_sales_volume'], expected_volume)
        self.assertEqual(figures['completed_sales_count'], 2)
        self.assertEqual(figures['fees_earned'], expected_earned)
        self.assertEqual(figures['fees_pending'], expected_pending)
        self.assertEqual(figures['gateway_fees'], expected_gateway_fees)
        self.assertEqual(
            figures['net_revenue'], expected_earned - expected_gateway_fees
        )
        self.assertEqual(figures['net_revenue'], 72_000)
        self.assertEqual(figures['refunds_total'], expected_refunds)
        self.assertEqual(figures['refunds_count'], 1)
        self.assertEqual(figures['escrow_balance'], expected_cash)
        self.assertEqual(figures['cash_held'], expected_cash)
        self.assertTrue(figures['reconciled'])
        self.assertEqual(
            figures['reconciliation_actual'], figures['reconciliation_expected']
        )

        # Per-seller wallet balances equal both get_wallet and ledger entries.
        wallets = {w['seller_id']: w for w in all_seller_wallets()}
        wallet_a = get_wallet(self.seller.id)
        wallet_b = get_wallet(self.other_seller.id)
        self.assertEqual(wallet_a['pending'], 1_140_000)
        self.assertEqual(wallet_a['available'], 540_000)
        self.assertEqual(wallet_a['payout_hold'], 600_000)
        self.assertEqual(wallet_a['lifetime_paid_out'], 0)
        self.assertEqual(wallet_b['pending'], 0)
        self.assertEqual(wallet_b['available'], 540_000)
        self.assertEqual(wallet_b['payout_hold'], 0)
        self.assertEqual(wallet_b['lifetime_paid_out'], 600_000)
        for seller_id, expected in (
            (self.seller.id, wallet_a),
            (self.other_seller.id, wallet_b),
        ):
            self.assertEqual(wallets[seller_id]['pending'], expected['pending'])
            self.assertEqual(wallets[seller_id]['available'], expected['available'])
            self.assertEqual(wallets[seller_id]['payout_hold'], expected['payout_hold'])
            self.assertEqual(
                wallets[seller_id]['pending']
                + wallets[seller_id]['available']
                + wallets[seller_id]['payout_hold'],
                -sum(
                    LedgerEntry.objects.filter(seller_id=seller_id).values_list(
                        'amount', flat=True
                    )
                ),
            )
            self.assertEqual(
                seller_wallet(seller_id)['available'], expected['available']
            )

        # Every ledger transaction sums to zero and web balances.
        self.assertTrue(ledger_is_balanced())
        for tx in LedgerTransaction.objects.all():
            self.assertEqual(
                sum(
                    LedgerEntry.objects.filter(tx_id=tx.id).values_list(
                        'amount', flat=True
                    )
                ),
                0,
                f'tx {tx.id} ({tx.event_type}) is unbalanced',
            )

        # Dashboard page renders Persian/RTL figures and per-seller balances.
        admin = self.login(self.admin)
        response = admin.get(reverse('admin_reports'))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for value in (
            expected_volume,
            expected_earned,
            expected_pending,
            expected_gateway_fees,
            figures['net_revenue'],
            expected_refunds,
            expected_cash,
            wallet_a['available'],
            wallet_b['available'],
        ):
            self.assertIn(format_toman(value), html)
        for label in (
            'داشبورد مالی',
            'حجم فروش تکمیل‌شده',
            'درآمد خالص',
            'موجودی امانی نزد درگاه',
            'موجودی هر فروشنده',
            'هشدارهای امنیتی',
            'پرداخت‌های نامشخص',
        ):
            self.assertIn(label, html)
        self.assertIn('تراز امانی با دفتر کل تطبیق دارد', html)
        self.assertIn(self.seller.display_name, html)
        self.assertIn(self.other_seller.display_name, html)
        self.assertIn('dir="rtl"', html)

    def test_dashboard_queues_and_security_alerts_are_shown(self):
        self._build_multi_seller_scenario()
        write_audit(
            None,
            'security.alert.refunds',
            target_type='platform',
            target_id=None,
            after_state={
                'alert_key': 'refunds:platform:test',
                'count': 6,
                'threshold': 5,
                'window_hours': 24,
            },
            reason='more than 5 refunds were requested in 24 hours',
        )
        admin = self.login(self.admin)
        html = admin.get(reverse('admin_reports')).content.decode()
        self.assertIn('security.alert.refunds', html)
        self.assertIn('more than 5 refunds were requested in 24 hours', html)
        self.assertIn(reverse('admin_orders') + '#unknown-payments', html)
        self.assertIn(reverse('admin_refund_failed'), html)
        self.assertIn(reverse('admin_payouts'), html)

    def test_dashboard_is_admin_only_get_and_read_only(self):
        buyer = self.login(self.buyer)
        seller = self.login(self.seller)
        admin = self.login(self.admin)
        url = reverse('admin_reports')
        for client in (buyer, seller):
            self.assertEqual(client.get(url).status_code, 404)
        self.assertEqual(admin.post(url).status_code, 405)
        anonymous = Client()
        response = anonymous.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/otp/request/', response['Location'])
        self.assertEqual(
            AuditLog.objects.filter(action='security.role_mismatch').count(), 2
        )
