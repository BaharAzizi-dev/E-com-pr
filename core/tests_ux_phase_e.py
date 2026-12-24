"""Phase E tests: order progress/guidance/countdowns, colored labels, seller
sales history (own orders only, filter, pagination) and honest mock wording."""
import os
import uuid
from datetime import timedelta

from django.test import Client, override_settings
from django.utils import timezone

from cart.services import add_to_cart, cart_summary
from core.persian import format_toman, to_jalali
from orders.checkout import CALLBACK_PATH, checkout
from orders.models import Order, OrderItem
from orders.services import transition_order
from wallet.support import (
    WalletTestCaseBase,
    create_paid_order,
    reject_and_refund_order,
)


def _step_is_current(html, label):
    marker = 'class="progress-step is-current" aria-current="step"'
    start = html.find(marker)
    if start == -1:
        return False
    snippet = html[start:start + 260]
    return f'<span class="step-label">{label}</span>' in snippet


@override_settings(PAYMENT_MODE='mock')
class OrderProgressTests(WalletTestCaseBase):
    def test_buyer_detail_progress_guidance_countdown_and_colored_list(self):
        order = create_paid_order(self.buyer, self.product)
        client = self.login(self.buyer)
        listing = client.get('/orders/').content.decode()
        self.assertIn(
            'class="status-badge status-awaiting_seller">در انتظار فروشنده</span>',
            listing,
        )
        detail = client.get(f'/orders/{order.id}/').content.decode()
        for label in ('پرداخت', 'در انتظار فروشنده', 'پذیرفته‌شده',
                      'آمادهٔ تحویل', 'تکمیل‌شده'):
            self.assertIn(f'<span class="step-label">{label}</span>', detail)
        self.assertEqual(detail.count('class="progress-step is-current" aria-current="step"'), 1)
        self.assertTrue(_step_is_current(detail, 'در انتظار فروشنده'))
        self.assertIn('حالا چه کار کنم؟', detail)
        self.assertIn('در انتظار پذیرش فروشنده', detail)
        self.assertIn('data-countdown', detail)
        self.assertIn('data-deadline=', detail)
        self.assertIn('مهلت پذیرش فروشنده', detail)

        order = transition_order(order, 'accepted', actor_type='seller',
                                 actor_user_id=self.seller.id)
        detail = client.get(f'/orders/{order.id}/').content.decode()
        self.assertTrue(_step_is_current(detail, 'پذیرفته‌شده'))
        self.assertIn('فروشنده سفارش را پذیرفته است', detail)

        order = transition_order(order, 'ready_for_handover', actor_type='seller',
                                 actor_user_id=self.seller.id)
        detail = client.get(f'/orders/{order.id}/').content.decode()
        self.assertTrue(_step_is_current(detail, 'آمادهٔ تحویل'))
        self.assertIn('سفارش را دریافت کردم', detail)

        order = transition_order(order, 'completed', actor_type='buyer',
                                 actor_user_id=self.buyer.id)
        detail = client.get(f'/orders/{order.id}/').content.decode()
        self.assertTrue(_step_is_current(detail, 'تکمیل‌شده'))
        self.assertIn('نیازی به اقدام دیگری نیست', detail)
        self.assertIn('status-badge status-completed', detail)

    def test_pending_payment_shows_payment_expiry_countdown(self):
        add_to_cart(self.buyer.id, self.product.id, quantity=1)
        summary = cart_summary(self.buyer.id)
        result = checkout(
            self.buyer.id,
            idempotency_key=f'phase-e-{uuid.uuid4().hex}',
            callback_url=CALLBACK_PATH,
            displayed_subtotal=summary['subtotal_p'],
            displayed_amount=summary['amount_a'],
        )
        order = result.order
        detail = self.login(self.buyer).get(f'/orders/{order.id}/').content.decode()
        self.assertTrue(_step_is_current(detail, 'پرداخت'))
        self.assertIn('مهلت پرداخت', detail)
        self.assertIn(f'data-deadline="{order.expires_at.isoformat()[:10]}', detail)
        self.assertIn('حالا چه کار کنم؟', detail)

    def test_cancelled_rejected_and_refund_states_are_explicit(self):
        buyer_client = self.login(self.buyer)
        order = create_paid_order(self.buyer, self.product)
        response = buyer_client.post(f'/orders/{order.id}/cancel/', {'reason': 'fake cancel'})
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        detail = buyer_client.get(f'/orders/{order.id}/').content.decode()
        self.assertIn('order-status-alert status-cancelled', detail)
        self.assertIn('این سفارش لغو شد', detail)
        self.assertIn('status-badge status-cancelled', detail)

        old_mode = os.environ.get('MOCK_REFUND_MODE')
        os.environ['MOCK_REFUND_MODE'] = 'fail'
        try:
            rejected = create_paid_order(self.buyer, self.product)
            reject_and_refund_order(rejected, seller_id=self.seller.id)
        finally:
            if old_mode is None:
                os.environ.pop('MOCK_REFUND_MODE', None)
            else:
                os.environ['MOCK_REFUND_MODE'] = old_mode
        rejected.refresh_from_db()
        self.assertEqual(rejected.order_status, 'rejected')
        self.assertEqual(rejected.payment_status, 'refund_failed')
        detail = buyer_client.get(f'/orders/{rejected.id}/').content.decode()
        self.assertIn('order-status-alert status-rejected', detail)
        self.assertIn('بازپرداخت ناموفق', detail)
        self.assertIn('بازپرداخت انجام نشد', detail)
        self.assertIn('status-badge payment-refund_failed', detail)

    def test_seller_order_cards_have_progress_guidance_and_countdown(self):
        order = create_paid_order(self.buyer, self.product)
        html = self.login(self.seller).get('/sell/orders/').content.decode()
        self.assertIn(order.order_number, html)
        self.assertIn('class="order-progress"', html)
        self.assertTrue(_step_is_current(html, 'در انتظار فروشنده'))
        self.assertIn('حالا چه کار کنم؟', html)
        self.assertIn('data-countdown', html)
        self.assertIn('data-deadline=', html)
        self.assertIn('status-badge status-awaiting_seller', html)


@override_settings(PAYMENT_MODE='mock')
class SellerSalesHistoryTests(WalletTestCaseBase):
    def test_sales_history_own_orders_fields_jalali_and_isolation(self):
        self.buyer.display_name = 'Buyer Public Nick'
        self.buyer.telegram_id = '@buyer_private_tg'
        self.buyer.save(update_fields=['display_name', 'telegram_id'])
        completed = self.fund_seller(quantity=2)
        awaiting = create_paid_order(self.buyer, self.product)
        awaiting.buyer_note = 'room 999 secret note'
        awaiting.save(update_fields=['buyer_note'])
        other_order = create_paid_order(self.buyer, self.other_product)

        client = self.login(self.seller)
        response = client.get(
            f'/sell/sales/?seller_id={self.other_seller.id}',
            HTTP_X_SELLER_ID=str(self.other_seller.id),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(completed.order_number, html)
        self.assertIn(awaiting.order_number, html)
        self.assertNotIn(other_order.order_number, html)
        self.assertNotIn(self.other_store.name, html)
        self.assertNotIn(self.other_product.name, html)
        self.assertIn(self.product.name, html)
        self.assertIn(f'{self.product.name} × 2', html)
        self.assertIn('Buyer Public Nick', html)
        self.assertIn(format_toman(completed.subtotal_p), html)
        self.assertIn(format_toman(completed.commission_c), html)
        self.assertIn(format_toman(completed.seller_net_s), html)
        self.assertIn(to_jalali(completed.created_at), html)
        self.assertIn('status-badge status-completed', html)
        self.assertIn('status-badge status-awaiting_seller', html)
        for secret in (self.buyer.phone, '@buyer_private_tg',
                       'room 999 secret note', self.other_seller.phone):
            self.assertNotIn(secret, html, msg=f'{secret} leaked')

        filtered = client.get('/sell/sales/?status=completed').content.decode()
        self.assertIn(completed.order_number, filtered)
        self.assertNotIn(awaiting.order_number, filtered)
        self.assertIn('value="completed" selected', filtered)
        filtered2 = client.get('/sell/sales/?status=awaiting_seller').content.decode()
        self.assertIn(awaiting.order_number, filtered2)
        self.assertNotIn(completed.order_number, filtered2)
        # Invalid filter value is ignored, not trusted.
        bogus = client.get('/sell/sales/?status=not-a-status').content.decode()
        self.assertIn(completed.order_number, bogus)
        self.assertIn(awaiting.order_number, bogus)

        # Other seller sees only their own order, never this seller's.
        other_html = self.login(self.other_seller).get('/sell/sales/').content.decode()
        self.assertIn(other_order.order_number, other_html)
        self.assertNotIn(completed.order_number, other_html)
        self.assertNotIn(self.product.name, other_html)
        # Buyers and anonymous users cannot reach it.
        self.assertEqual(self.login(self.buyer).get('/sell/sales/').status_code, 404)
        self.assertEqual(Client().get('/sell/sales/').status_code, 302)
        # Seller panel, wallet and account menu point at the new page.
        panel = client.get('/sell/').content.decode()
        self.assertIn('href="/sell/sales/"', panel)
        wallet = client.get('/sell/wallet/').content.decode()
        self.assertIn('href="/sell/sales/"', wallet)
        self.assertIn('id="sales-history"', wallet)
        account_menu = client.get('/').content.decode()
        self.assertIn('href="/sell/sales/"', account_menu)

    def test_sales_history_pagination_preserves_filter(self):
        buyer = self.buyer
        created = []
        for _ in range(21):
            token = uuid.uuid4().hex
            order = Order.objects.create(
                order_number=f'SALES-{token}',
                buyer_id=buyer.id,
                store_id=self.store.id,
                seller_id=self.seller.id,
                order_status='completed',
                payment_status='paid',
                settlement_status='credited',
                subtotal_p=100000,
                buyer_fee_bps=0,
                buyer_fee_b=0,
                amount_a=100000,
                commission_bps=500,
                commission_c=5000,
                seller_net_s=95000,
                idempotency_key=f'sales-{token}',
                expires_at=timezone.now() + timedelta(minutes=15),
                completed_at=timezone.now(),
            )
            OrderItem.objects.create(
                order_id=order.id,
                product_id=self.product.id,
                product_name=self.product.name,
                unit_price=100000,
                quantity=1,
                line_total=100000,
            )
            created.append(order)
        client = self.login(self.seller)
        page1 = client.get('/sell/sales/?status=completed').content.decode()
        self.assertEqual(page1.count('class="status-badge status-completed"'), 20)
        self.assertIn('صفحهٔ 1 از 2', page1)
        self.assertNotIn(created[0].order_number, page1)
        page2 = client.get('/sell/sales/?status=completed&page=2').content.decode()
        self.assertIn(created[0].order_number, page2)
        self.assertEqual(page2.count('class="status-badge status-completed"'), 1)
        self.assertIn('status=completed', page2)
        self.assertIn('page=1', page2)

    def test_honest_mock_wording_on_rules_home_and_checkout(self):
        rules = self.login(self.buyer).get('/rules/').content.decode()
        self.assertIn('درگاه آزمایشی (Mock)', rules)
        self.assertIn('هیچ پول واقعی جابه‌جا نمی‌شود', rules)
        self.assertIn('رمز عبور به‌صورت هش‌شده', rules)
        self.assertNotIn('هنوز فعال نیستند', rules)
        self.assertNotIn('رمز یک‌بارمصرف', rules)
        home = Client().get('/').content.decode()
        self.assertIn('پرداخت آزمایشی', home)
        self.assertIn('بدون پول واقعی', home)
        self.assertNotIn('پرداخت امن آنلاین', home)
        add_to_cart(self.buyer.id, self.product.id, quantity=1)
        checkout_html = self.login(self.buyer).get('/checkout/').content.decode()
        self.assertIn('پرداخت آزمایشی', checkout_html)
        self.assertIn('درگاه آزمایشی (Mock)', checkout_html)
        self.assertIn('پول واقعی جابه‌جا نمی‌شود', checkout_html)
