import re

from django.core.exceptions import ValidationError

from core.persian import normalize_digits

IRANIAN_MOBILE_RE = re.compile(r'^09[0-9]{9}$')

MSG_EMPTY = 'شماره موبایل را وارد کنید.'
MSG_PREFIX = 'شماره موبایل باید با ۰۹ شروع شود؛ فقط شماره موبایل ایرانی پذیرفته می‌شود.'
MSG_LENGTH = 'شماره موبایل باید ۱۱ رقم باشد (مثل ۰۹۱۲۳۴۵۶۷۸۹).'
MSG_INVALID = 'شماره موبایل معتبر نیست.'


def normalize_phone(phone):
    """Canonical Iranian mobile: Persian/Arabic digits -> ASCII, prefix handling.

    Raises ``ValidationError`` with a specific Persian message for an empty
    value, a non-Iranian number, a wrong length and other invalid input.
    """
    raw = '' if phone is None else str(phone)
    s = normalize_digits(raw).strip()
    s = s.replace(' ', '').replace('-', '').replace('\u200c', '')
    if not s:
        raise ValidationError(MSG_EMPTY)
    if s.startswith('+98'):
        s = '0' + s[3:]
    elif s.startswith('0098'):
        s = '0' + s[4:]
    elif s.startswith('98') and len(s) == 12:
        s = '0' + s[2:]
    if not s.isdigit():
        raise ValidationError(MSG_INVALID)
    if not s.startswith('09'):
        raise ValidationError(MSG_PREFIX)
    if len(s) != 11:
        raise ValidationError(MSG_LENGTH)
    if not IRANIAN_MOBILE_RE.match(s):
        raise ValidationError(MSG_INVALID)
    return s


def validate_iranian_mobile(phone):
    return normalize_phone(phone)
