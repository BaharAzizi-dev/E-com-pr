"""All in-app notification wording lives here (edit freely; no logic below).

Every text is short, friendly Persian for dorm students, with occasional emoji.
Never include phone numbers, other people's amounts, IBANs, passwords, reset
links or any sensitive data in these strings.
"""

TEXTS = {
    # --- buyer events ---
    'order_created': (
        'سفارش ثبت شد! 🎉 هنوز پولش رو ندادی؛ تا مهلت باقی‌مونده پرداختش کن.'
    ),
    'payment_reminder': (
        'یادت نره! ⏰ مهلت پرداخت سفارشت داره تموم می‌شه؛ هنوز پولش رو ندادی.'
    ),
    'payment_confirmed': (
        'پرداختت تایید شد ✅ سفارش رفت برای فروشنده که آمادش کنه.'
    ),
    'seller_accepted': (
        'فروشنده سفارشت رو قبول کرد 😊 اطلاعات تحویل رو تو صفحهٔ سفارش ببین.'
    ),
    'ready_for_handover': 'سفارشت آمادهٔ تحویله 📦 برو تحویلش بگیر!',
    'order_completed': 'خرید محصول مورد نظرت تکمیل شد. مبارک!',
    'order_rejected': (
        'فروشنده این سفارش رو رد کرد 😔 اگه پرداخت کرده بودی، بازپرداخت انجام می‌شه.'
    ),
    'order_cancelled': (
        'سفارشت لغو شد. اگه پرداخت کرده بودی، بازپرداخت انجام می‌شه.'
    ),
    'refund_pending': 'درخواست بازپرداخت ثبت شد؛ به‌زودی برمی‌گرده ⏳',
    'refund_completed': 'بازپرداختت انجام شد و پول برگشت 💸',
    'refund_failed': (
        'بازپرداخت یه مشکلی خورد؛ مدیر پیگیری می‌کنه و نگران نباش.'
    ),
    # --- seller events ---
    'new_paid_order': 'یه سفارش پرداخت‌شدهٔ جدید داری! 🛍️ زودتر قبولش کن.',
    'sla_warning': (
        '⏰ مهلت قبول سفارش داره تموم می‌شه؛ سریع سفارش رو بررسی کن!'
    ),
    'seller_order_completed': 'سفارش تکمیل شد و پولش رفت کیف پولت 💰',
    'payout_details_approved': (
        'اطلاعات پرداختت تایید شد ✅ حالا می‌تونی درخواست تسویه بدی.'
    ),
    'payout_paid': 'تسویه‌ات انجام شد؛ پول به حسابت رفت 💸',
    'payout_rejected': (
        'درخواست تسویه‌ت رد شد؛ موجودی برمی‌گرده به کیف پولت.'
    ),
    'payout_failed': (
        'تسویه برگشت خورد؛ پول برگشت به کیف پولت و مدیر پیگیری می‌کنه.'
    ),
    'application_approved': (
        'تبریک! درخواست فروشندگیت تایید شد 🎉 حالا می‌تونی فروشگاه بسازی.'
    ),
    'application_rejected': (
        'درخواست فروشندگیت تایید نشد؛ می‌تونی دوباره با توضیحات جدید اقدام کنی.'
    ),
    # --- admin events (no phone, amount, IBAN, authority or other private data) ---
    'admin_seller_application_submitted': (
        'درخواست فروشندگی جدیدی ثبت شد 🧾 برای بررسی به صف درخواست‌ها سر بزن.'
    ),
    'admin_payout_details_submitted': (
        'فروشنده اطلاعات پرداخت جدیدی فرستاد 💳 منتظر تأیید توست.'
    ),
    'admin_payout_requested': (
        'درخواست تسویهٔ جدیدی ثبت شد 💸 برای بررسی به صف پرداخت‌ها سر بزن.'
    ),
    'admin_refund_failed': (
        'یه بازپرداخت ناموفق شد ⚠️ لطفاً از صف بازپرداخت‌ها بررسی‌اش کن.'
    ),
    'admin_unknown_payment': (
        'یه پرداخت ناشناس گزارش شد 🔍 بدون تغییر در سفارش‌ها، لطفاً بررسی کن.'
    ),
}

DEFAULT_TEXTS = {
    'default': 'یه پیام تازه داری 🔔',
}

DEFAULT_LINKS = {
    'payout_details_approved': '/sell/wallet/',
    'application_approved': '/sell/apply/',
    'application_rejected': '/sell/apply/',
    'new_paid_order': '/sell/orders/',
    'sla_warning': '/sell/orders/',
    'seller_order_completed': '/sell/wallet/',
    'payout_paid': '/sell/wallet/',
    'payout_rejected': '/sell/wallet/',
    'payout_failed': '/sell/wallet/',
    'admin_seller_application_submitted': '/manage/seller-applications/',
    'admin_payout_details_submitted': '/manage/payouts/',
    'admin_payout_requested': '/manage/payouts/',
    'admin_refund_failed': '/manage/refunds/',
    'admin_unknown_payment': '/manage/orders/',
}


def message_for(notification_type, fallback=''):
    """Return the current editable wording for a notification type."""
    return TEXTS.get(notification_type) or fallback or DEFAULT_TEXTS['default']
