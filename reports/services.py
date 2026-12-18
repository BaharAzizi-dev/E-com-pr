"""Read-only report queries (F-16, PRD 5.6, AC-10).

Every monetary figure is derived from ledger entries/transactions (PRD 5.4
rule 4); orders, refunds and payout rows are used only for queue counts and
display names, never as an alternative balance store.
"""
from core.alerts import list_security_alerts
from ledger.services import platform_ledger_figures
from orders.models import Payment
from refunds.models import STATUS_FAILED, Refund
from wallet.models import PayoutRequest


def financial_dashboard_data():
    """Return the admin financial dashboard context from the ledger."""
    figures = platform_ledger_figures()
    figures['per_seller'] = _decorate_sellers(figures['wallets'])
    figures['queues'] = {
        'unknown_payments': Payment.objects.filter(status='unknown').count(),
        'refund_failed': Refund.objects.filter(status=STATUS_FAILED).count(),
        'payout_requested': PayoutRequest.objects.filter(
            status='requested'
        ).count(),
    }
    figures['security_alerts'] = list_security_alerts()
    return figures


def _decorate_sellers(wallets):
    from catalog.models import SellerProfile
    from core.models import Store

    profiles = {
        p.user_id: p
        for p in SellerProfile.objects.select_related('user').all()
    }
    stores = {}
    for store in Store.objects.order_by('id'):
        stores.setdefault(store.seller_id, store.name)
    rows = []
    for wallet in wallets:
        profile = profiles.get(wallet['seller_id'])
        user = profile.user if profile else None
        rows.append(
            {
                **wallet,
                'seller_name': (
                    (user.display_name if user else '') or f"#{wallet['seller_id']}"
                ),
                'store_name': stores.get(wallet['seller_id'], ''),
            }
        )
    return rows
