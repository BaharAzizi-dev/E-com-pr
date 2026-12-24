"""Seller wallet, payout details and payout processing (F-15, PRD 5.4/5.5).

Money moves only through the ledger posting functions in the SAME database
transaction as the payout state change. Wallet balances are always read from
``v_seller_wallet`` (never an editable balance table), and every seller-side
read helper requires an explicit ``seller_id`` filter (SEC-12, BR-34).
"""
import logging
import re
import uuid

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accounts.mixins import has_role
from catalog.models import SellerProfile
from core.alerts import notify_security_alerts
from core.audit import write_audit
from core.notifications import notify_admins
from core.persian import normalize_digits
from core.settings_reader import get_system_setting
from ledger.services import (
    post_payout_paid,
    post_payout_rejected,
    post_payout_requested,
    post_payout_returned,
)
from ledger.services import seller_wallet as ledger_seller_wallet
from orders.models import Order
from wallet.crypto import CryptoError, decrypt_text, encrypt_text
from wallet.models import PayoutRequest, WalletTransaction

logger = logging.getLogger(__name__)


class WalletError(Exception):
    """A wallet/payout request the seller or admin cannot complete."""


STATUS_REQUESTED = 'requested'
STATUS_PAID = 'paid'
STATUS_REJECTED = 'rejected'
STATUS_FAILED = 'failed'

DETAILS_NONE = 'none'
DETAILS_PENDING = 'pending'
DETAILS_APPROVED = 'approved'

PAYOUT_STATUS_LABELS = {
    STATUS_REQUESTED: 'در انتظار بررسی',
    STATUS_PAID: 'پرداخت‌شده',
    STATUS_REJECTED: 'ردشده',
    STATUS_FAILED: 'برگشت‌خورده از بانک',
}
DETAILS_STATUS_LABELS = {
    DETAILS_NONE: 'ثبت نشده',
    DETAILS_PENDING: 'در انتظار تأیید مدیر',
    DETAILS_APPROVED: 'تأییدشده',
}


def _require_seller_id(seller_id):
    """SEC-12 / BR-34: seller data-access helpers refuse a missing seller_id."""
    if seller_id is None or str(seller_id).strip() == '':
        raise ValueError('seller_id is required for every seller data query')
    return int(seller_id)


def _require_admin(admin_user):
    uid = getattr(admin_user, 'id', admin_user)
    if uid is None or not has_role(uid, 'admin'):
        raise WalletError('فقط مدیر می‌تواند این عملیات را انجام دهد.')


# ---------------------------------------------------------------------------
# IBAN / national ID validation and masking (F-15, AC-02, PRV-03)
# ---------------------------------------------------------------------------

def normalize_iban(raw):
    cleaned = normalize_digits(str(raw or '')).strip().replace(' ', '').replace('-', '').upper()
    if not re.fullmatch(r'IR\d{24}', cleaned):
        raise WalletError('شماره شبا باید با IR شروع شود و دقیقاً ۲۴ رقم داشته باشد.')
    rearranged = cleaned[4:] + cleaned[:4]
    numeric = ''.join(
        str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged
    )
    if int(numeric) % 97 != 1:
        raise WalletError('رقم‌های کنترلی شماره شبا معتبر نیست (ISO 13616).')
    return cleaned


def validate_iban(raw):
    """Return the normalized IBAN or raise WalletError (AC-02)."""
    return normalize_iban(raw)


def normalize_national_id(raw):
    cleaned = normalize_digits(str(raw or '')).strip().replace('-', '').replace(' ', '')
    if not re.fullmatch(r'\d{10}', cleaned):
        raise WalletError('شماره ملی باید ۱۰ رقم باشد.')
    return cleaned


def mask_iban(iban):
    value = str(iban or '')
    if len(value) <= 8:
        return '*' * len(value)
    return value[:4] + '*' * (len(value) - 8) + value[-4:]


def mask_national_id(national_id):
    value = str(national_id or '')
    if len(value) <= 5:
        return '*' * len(value)
    return value[:3] + '*' * (len(value) - 5) + value[-2:]


def _masked_national_id(profile):
    if not profile or not profile.national_id_enc:
        return ''
    try:
        return mask_national_id(decrypt_text(profile.national_id_enc))
    except CryptoError:
        return '**********'


# ---------------------------------------------------------------------------
# Payout details: first-time form, admin approval, re-approval on change
# ---------------------------------------------------------------------------

def submit_payout_details(seller_user, *, legal_name, national_id, iban, ip=None):
    """Save encrypted identity/IBAN details as pending admin approval (F-15).

    Changes are blocked while a payout request is open and always require
    fresh admin approval (T-28, AC-02, SEC-10). Only masked values are placed
    in the Audit Log; plaintext is never logged.
    """
    uid = getattr(seller_user, 'id', seller_user)
    legal_name = (legal_name or '').strip()
    if not legal_name:
        raise WalletError('نام و نام خانوادگی قانونی الزامی است.')
    if len(legal_name) > 200:
        raise WalletError('نام قانونی بیش از حد طولانی است.')
    national_id_clean = normalize_national_id(national_id)
    iban_clean = normalize_iban(iban)

    with transaction.atomic():
        profile = (
            SellerProfile.objects.select_for_update()
            .filter(user_id=uid)
            .first()
        )
        if profile is None or not has_role(uid, 'seller') or profile.review_status != 'approved':
            raise WalletError('حساب فروشندگی باید تأیید شده باشد.')
        if PayoutRequest.objects.filter(seller_id=uid, status=STATUS_REQUESTED).exists():
            raise WalletError(
                'تا زمانی که یک درخواست پرداخت باز دارید، تغییر اطلاعات هویتی و شبا مجاز نیست.'
            )

        before_status = profile.payout_details_status
        same = False
        if profile.national_id_enc and profile.iban_enc:
            try:
                same = (
                    decrypt_text(profile.national_id_enc) == national_id_clean
                    and decrypt_text(profile.iban_enc) == iban_clean
                    and (profile.payout_legal_name or '') == legal_name
                )
            except CryptoError:
                same = False
        if same and before_status in (DETAILS_PENDING, DETAILS_APPROVED):
            return profile

        before = {
            'payout_details_status': before_status,
            'legal_name': profile.payout_legal_name,
            'iban_masked': profile.iban_masked,
        }
        iban_masked = mask_iban(iban_clean)
        try:
            national_id_enc = encrypt_text(national_id_clean)
            iban_enc = encrypt_text(iban_clean)
        except CryptoError as exc:
            raise WalletError(str(exc)) from exc
        profile.payout_legal_name = legal_name
        profile.national_id_enc = national_id_enc
        profile.iban_enc = iban_enc
        profile.iban_masked = iban_masked
        profile.payout_details_status = DETAILS_PENDING
        profile.payout_approved_by_id = None
        profile.payout_approved_at = None
        profile.save(update_fields=[
            'payout_legal_name', 'national_id_enc', 'iban_enc', 'iban_masked',
            'payout_details_status', 'payout_approved_by_id', 'payout_approved_at',
        ])
        changed = before_status != DETAILS_NONE
        write_audit(
            uid,
            'payout_details.changed' if changed else 'payout_details.submitted',
            target_type='seller_profile',
            target_id=uid,
            before_state=before,
            after_state={
                'payout_details_status': DETAILS_PENDING,
                'iban_masked': iban_masked,
            },
            reason='seller changed payout details' if changed else 'seller submitted payout details',
            ip=ip,
            requires_reason=True,
        )
        if changed:
            notify_security_alerts()
        notify_admins(
            'admin_payout_details_submitted',
            f'payout_details:{uid}:submitted:{int(timezone.now().timestamp() * 1_000_000)}',
            ref_type='seller_profile', ref_id=uid,
        )
    return profile


def admin_approve_payout_details(admin_user, seller_id, *, reason, ip=None):
    """Admin approves the seller's identity and IBAN before the first payout."""
    _require_admin(admin_user)
    seller_id = _require_seller_id(seller_id)
    reason = (reason or '').strip()
    if not reason:
        raise WalletError('وارد کردن دلیل تأیید اطلاعات پرداخت الزامی است.')
    with transaction.atomic():
        profile = (
            SellerProfile.objects.select_for_update()
            .filter(user_id=seller_id)
            .first()
        )
        if profile is None:
            raise WalletError('فروشنده یافت نشد.')
        if profile.payout_details_status == DETAILS_APPROVED:
            return profile
        if profile.payout_details_status != DETAILS_PENDING:
            raise WalletError('اطلاعات پرداخت برای تأیید ثبت نشده است.')
        now = timezone.now()
        profile.payout_details_status = DETAILS_APPROVED
        profile.payout_approved_by_id = getattr(admin_user, 'id', admin_user)
        profile.payout_approved_at = now
        profile.save(update_fields=[
            'payout_details_status', 'payout_approved_by_id', 'payout_approved_at',
        ])
        write_audit(
            getattr(admin_user, 'id', admin_user),
            'payout_details.approved',
            target_type='seller_profile',
            target_id=seller_id,
            before_state={'payout_details_status': DETAILS_PENDING},
            after_state={'payout_details_status': DETAILS_APPROVED},
            reason=reason,
            ip=ip,
            requires_reason=True,
        )
        try:
            with connection.cursor() as cur:
                cur.execute(
                    'INSERT INTO notification (user_id, type, ref_type, ref_id, created_at) '
                    'VALUES (%s, %s, %s, %s, %s)',
                    [seller_id, 'payout_details_approved', 'seller_profile', seller_id, now],
                )
        except Exception:
            logger.debug('payout_details notification insert failed', exc_info=True)
    return profile


def payout_details_for_actor(actor_user, seller_id):
    """Decrypted details visible only to the owning seller or an admin (PRV-03)."""
    seller_id = _require_seller_id(seller_id)
    actor_id = getattr(actor_user, 'id', actor_user)
    if actor_id is None:
        raise PermissionDenied('authentication required')
    if str(actor_id) != str(seller_id) and not has_role(actor_id, 'admin'):
        raise PermissionDenied('payout details are visible only to the owner and admins')
    profile = SellerProfile.objects.filter(user_id=seller_id).first()
    if profile is None or not profile.national_id_enc or not profile.iban_enc:
        raise WalletError('اطلاعات پرداخت ثبت نشده است.')
    return {
        'legal_name': profile.payout_legal_name or '',
        'national_id': decrypt_text(profile.national_id_enc),
        'iban': decrypt_text(profile.iban_enc),
        'iban_masked': profile.iban_masked or '',
        'status': profile.payout_details_status,
    }


def get_payout_details_masked(seller_id):
    """Masked-only details summary for the seller/admin UI."""
    seller_id = _require_seller_id(seller_id)
    profile = SellerProfile.objects.filter(user_id=seller_id).first()
    if profile is None:
        return {
            'status': DETAILS_NONE, 'legal_name': '', 'iban_masked': '',
            'national_id_masked': '', 'approved_at': None,
        }
    return {
        'status': profile.payout_details_status,
        'legal_name': profile.payout_legal_name or '',
        'iban_masked': profile.iban_masked or '',
        'national_id_masked': _masked_national_id(profile),
        'approved_at': profile.payout_approved_at,
    }


# ---------------------------------------------------------------------------
# Seller-side reads (always filtered by the mandatory seller_id)
# ---------------------------------------------------------------------------

def get_wallet(seller_id):
    """Balances for one seller, all derived from ledger entries (PRD 5.5)."""
    sid = _require_seller_id(seller_id)
    return ledger_seller_wallet(sid)


def seller_payout_requests(seller_id):
    sid = _require_seller_id(seller_id)
    return PayoutRequest.objects.filter(seller_id=sid).order_by('-created_at', '-id')


def seller_wallet_transactions(seller_id):
    sid = _require_seller_id(seller_id)
    return WalletTransaction.objects.filter(seller_id=sid).order_by('-id')


def seller_orders(seller_id):
    """Seller's own orders with their snapshotted commission and net."""
    sid = _require_seller_id(seller_id)
    return Order.objects.filter(seller_id=sid).select_related('store', 'buyer').order_by('-created_at', '-id')


def open_payout_request(seller_id):
    sid = _require_seller_id(seller_id)
    return PayoutRequest.objects.filter(seller_id=sid, status=STATUS_REQUESTED).first()


# ---------------------------------------------------------------------------
# Payout request (T-21, AC-09)
# ---------------------------------------------------------------------------

def _new_payout_ref():
    return f'PO-{uuid.uuid4().hex[:12].upper()}'


def _parse_amount(value):
    raw = normalize_digits(str(value if value is not None else '')).strip()
    if not raw.isdigit():
        raise WalletError('مبلغ درخواست پرداخت باید یک عدد صحیح مثبت باشد.')
    amount = int(raw)
    if amount <= 0:
        raise WalletError('مبلغ درخواست پرداخت باید بیشتر از صفر باشد.')
    return amount


def request_payout(seller_user, *, amount, ip=None):
    """Create one payout request and move X available -> payout hold atomically.

    Preconditions: approved seller, approved payout details, amount at least
    ``min_payout_amount``, amount <= available, no other open request. The
    seller profile row lock serialises two simultaneous clicks and the DB
    ``one_open_payout_per_seller`` partial unique index backs it up.
    """
    uid = getattr(seller_user, 'id', seller_user)
    amount_int = _parse_amount(amount)
    with transaction.atomic():
        profile = (
            SellerProfile.objects.select_for_update()
            .filter(user_id=uid)
            .first()
        )
        if (
            profile is None
            or not has_role(uid, 'seller')
            or profile.review_status != 'approved'
        ):
            raise WalletError('حساب فروشنده باید تأیید شده باشد.')
        if profile.payout_details_status != DETAILS_APPROVED:
            raise WalletError(
                'برای درخواست پرداخت، اطلاعات هویتی و شماره شبا باید ابتدا به تأیید مدیر برسد.'
            )
        minimum = int(get_system_setting('min_payout_amount', 500000) or 0)
        if amount_int < minimum:
            raise WalletError(f'حداقل مبلغ درخواست پرداخت {minimum:,} ریال است.')
        if PayoutRequest.objects.filter(seller_id=uid, status=STATUS_REQUESTED).exists():
            raise WalletError('شما از قبل یک درخواست پرداخت باز دارید.')
        wallet = ledger_seller_wallet(uid)
        if amount_int > wallet['available']:
            raise WalletError('مبلغ درخواست از موجودی قابل برداشت بیشتر است.')
        payout = PayoutRequest.objects.create(
            seller_id=uid,
            payout_ref=_new_payout_ref(),
            amount=amount_int,
            status=STATUS_REQUESTED,
            iban_masked=profile.iban_masked or '',
        )
        try:
            post_payout_requested(payout=payout)
        except IntegrityError as exc:
            raise WalletError('یک درخواست پرداخت باز برای این فروشنده وجود دارد.') from exc
        write_audit(
            uid,
            'payout.requested',
            target_type='payout',
            target_id=payout.id,
            before_state={'available': int(wallet['available'])},
            after_state={
                'status': STATUS_REQUESTED,
                'amount': amount_int,
                'payout_ref': payout.payout_ref,
            },
            reason='seller requested a payout',
            ip=ip,
        )
        notify_admins(
            'admin_payout_requested',
            f'payout:{payout.id}:requested',
            ref_type='payout', ref_id=payout.id,
        )
    return payout


# ---------------------------------------------------------------------------
# Admin payout processing (T-22, AC-09)
# ---------------------------------------------------------------------------

def list_payouts_for_admin(admin_user):
    _require_admin(admin_user)
    return list(
        PayoutRequest.objects.all().order_by('-created_at', '-id')
    )


def pending_details_for_admin(admin_user):
    _require_admin(admin_user)
    return list(
        SellerProfile.objects.select_related('user')
        .filter(payout_details_status__in=(DETAILS_PENDING, DETAILS_APPROVED))
        .order_by('user_id')
    )


def reject_payout(admin_user, payout_id, *, reason, ip=None):
    """Reject an open payout with a mandatory reason; X returns to available."""
    _require_admin(admin_user)
    reason = (reason or '').strip()
    if not reason:
        raise WalletError('وارد کردن دلیل رد درخواست پرداخت الزامی است.')
    with transaction.atomic():
        payout = (
            PayoutRequest.objects.select_for_update()
            .filter(pk=payout_id)
            .first()
        )
        if payout is None:
            raise WalletError('درخواست پرداخت یافت نشد.')
        if payout.status != STATUS_REQUESTED:
            raise WalletError('فقط درخواست پرداخت باز قابل رد شدن است.')
        now = timezone.now()
        payout.status = STATUS_REJECTED
        payout.reason = reason
        payout.reviewed_by_id = getattr(admin_user, 'id', admin_user)
        payout.reviewed_at = now
        payout.updated_at = now
        payout.save(update_fields=[
            'status', 'reason', 'reviewed_by_id', 'reviewed_at', 'updated_at',
        ])
        post_payout_rejected(payout=payout)
        write_audit(
            getattr(admin_user, 'id', admin_user),
            'payout.rejected',
            target_type='payout',
            target_id=payout.id,
            before_state={'status': STATUS_REQUESTED, 'amount': payout.amount},
            after_state={'status': STATUS_REJECTED},
            reason=reason,
            ip=ip,
            requires_reason=True,
        )
        from core.notifications import notify

        notify(
            payout.seller_id, 'payout_rejected', f'payout:{payout.id}:rejected',
            ref_type='payout', ref_id=payout.id, link='/sell/wallet/',
        )
    return payout


def mark_payout_paid(admin_user, payout_id, *, bank_reference=None, reason=None, ip=None):
    """Record the bank transfer and mark an open payout paid (row-locked).

    In Demo Mode an empty reference generates ``DEMO-<id>``; in live mode a
    bank reference is required. A second click on an already ``paid`` payout
    returns it unchanged: no second ledger set and no second audit row (T-22).
    """
    _require_admin(admin_user)
    with transaction.atomic():
        payout = (
            PayoutRequest.objects.select_for_update()
            .filter(pk=payout_id)
            .first()
        )
        if payout is None:
            raise WalletError('درخواست پرداخت یافت نشد.')
        if payout.status == STATUS_PAID:
            return payout
        if payout.status != STATUS_REQUESTED:
            raise WalletError('فقط درخواست پرداخت باز قابل ثبت به‌عنوان پرداخت‌شده است.')
        ref = (bank_reference or '').strip()
        is_mock = str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() == 'mock'
        if not ref:
            if is_mock:
                ref = f'DEMO-{payout.id}'
            else:
                raise WalletError('ثبت شماره پیگیری بانکی در حالت واقعی الزامی است.')
        if not is_mock and ref.upper().startswith('DEMO-'):
            raise WalletError(
                'در حالت واقعی، شماره پیگیری شبیه‌سازی‌شده DEMO پذیرفته نیست؛ '
                'شماره پیگیری واقعی بانکی را وارد کنید.'
            )
        now = timezone.now()
        admin_id = getattr(admin_user, 'id', admin_user)
        payout.status = STATUS_PAID
        payout.bank_reference = ref
        payout.paid_at = now
        payout.reviewed_by_id = admin_id
        payout.reviewed_at = now
        payout.updated_at = now
        payout.save(update_fields=[
            'status', 'bank_reference', 'paid_at', 'reviewed_by_id',
            'reviewed_at', 'updated_at',
        ])
        post_payout_paid(payout=payout)
        write_audit(
            admin_id,
            'payout.paid',
            target_type='payout',
            target_id=payout.id,
            before_state={'status': STATUS_REQUESTED, 'amount': payout.amount},
            after_state={
                'status': STATUS_PAID,
                'bank_reference': ref,
                'amount': payout.amount,
            },
            reason=(reason or '').strip() or f'bank transfer recorded: {ref}',
            ip=ip,
        )
        from core.notifications import notify

        notify(
            payout.seller_id, 'payout_paid', f'payout:{payout.id}:paid',
            ref_type='payout', ref_id=payout.id, link='/sell/wallet/',
        )
    return payout


def mark_payout_failed(admin_user, payout_id, *, reason, ip=None):
    """Bank return after paid: payout failed with a reason; X returns to available."""
    _require_admin(admin_user)
    reason = (reason or '').strip()
    if not reason:
        raise WalletError('وارد کردن دلیل برگشت پرداخت از بانک الزامی است.')
    with transaction.atomic():
        payout = (
            PayoutRequest.objects.select_for_update()
            .filter(pk=payout_id)
            .first()
        )
        if payout is None:
            raise WalletError('درخواست پرداخت یافت نشد.')
        if payout.status != STATUS_PAID:
            raise WalletError('فقط پرداخت ثبت‌شده و پرداخت‌شده قابل برگشت از بانک است.')
        now = timezone.now()
        admin_id = getattr(admin_user, 'id', admin_user)
        payout.status = STATUS_FAILED
        payout.reason = reason
        payout.reviewed_by_id = admin_id
        payout.reviewed_at = now
        payout.updated_at = now
        payout.save(update_fields=[
            'status', 'reason', 'reviewed_by_id', 'reviewed_at', 'updated_at',
        ])
        post_payout_returned(payout=payout)
        write_audit(
            admin_id,
            'payout.failed',
            target_type='payout',
            target_id=payout.id,
            before_state={'status': STATUS_PAID, 'amount': payout.amount},
            after_state={'status': STATUS_FAILED, 'note': reason},
            reason=reason,
            ip=ip,
            requires_reason=True,
        )
        from core.notifications import notify

        notify(
            payout.seller_id, 'payout_failed', f'payout:{payout.id}:failed',
            ref_type='payout', ref_id=payout.id, link='/sell/wallet/',
        )
    return payout
