"""Phase 9 seller reports: AC-10 totals/isolation and PRV-04 display name."""
from django.test import override_settings

from core.persian import format_toman
from ledger.services import wallet_matches_ledger
from wallet.services import get_wallet
from wallet.support import WalletTestCaseBase, create_paid_order


@override_settings(PAYMENT_MODE='mock')
class SellerReportTests(WalletTestCaseBase):
    def test_ac10_seller_report_totals_equal_ledger_and_tampering_ignored(self):
        self.buyer.display_name = 'Buyer Public One'
        self.buyer.save(update_fields=['display_name'])
        completed = self.fund_seller()
        pending = create_paid_order(self.buyer, self.product)
        other_order = create_paid_order(self.buyer, self.other_product)

        self.assertTrue(wallet_matches_ledger(self.seller.id))
        wallet = get_wallet(self.seller.id)
        client = self.login(self.seller)
        # Tampering with seller_id (query, header, POST) is ignored: the view
        # always uses request.user.id.
        response = client.get(
            f'/sell/wallet/?seller_id={self.other_seller.id}',
            HTTP_X_SELLER_ID=str(self.other_seller.id),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for key in ('pending', 'available', 'payout_hold', 'lifetime_paid_out'):
            self.assertIn(format_toman(wallet[key]), html)
        self.assertIn(completed.order_number, html)
        self.assertIn(pending.order_number, html)
        self.assertNotIn(other_order.order_number, html)
        self.assertNotIn(self.other_store.name, html)

    def test_prv04_seller_reports_show_only_buyer_display_name(self):
        self.buyer.display_name = ''
        self.buyer.save(update_fields=['display_name'])
        order = self.fund_seller()
        order.buyer_note = 'room 412 secret delivery note'
        order.save(update_fields=['buyer_note'])

        client = self.login(self.seller)
        wallet_html = client.get('/sell/wallet/').content.decode()
        orders_html = client.get('/sell/orders/').content.decode()

        # Empty display name falls back to a dash, never the buyer's phone.
        self.assertNotIn(self.buyer.phone, wallet_html)
        self.assertNotIn(self.buyer.phone, orders_html)
        self.assertIn('—', wallet_html)
        self.assertIn('—', orders_html)
        self.assertNotIn('room 412', wallet_html)

        self.buyer.display_name = 'Public Nickname'
        self.buyer.save(update_fields=['display_name'])
        wallet_html = client.get('/sell/wallet/').content.decode()
        orders_html = client.get('/sell/orders/').content.decode()
        self.assertIn('Public Nickname', wallet_html)
        self.assertIn('Public Nickname', orders_html)
        self.assertNotIn(self.buyer.phone, wallet_html)
        self.assertNotIn(self.buyer.phone, orders_html)
