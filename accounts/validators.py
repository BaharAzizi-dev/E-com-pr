import re

from django.core.exceptions import ValidationError

from core.persian import normalize_digits

IRANIAN_MOBILE_RE = re.compile(r'^09[0-9]{9}$')


def normalize_phone(phone):
    """Canonical Iranian mobile: Persian/Arabic digits -> ASCII, prefix handling."""
    if phone is None:
        raise ValidationError('Invalid Iranian mobile number')
    s = normalize_digits(phone)
    s = str(s).strip()
    s = s.replace(' ', '').replace('-', '')
    if s.startswith('+98'):
        s = '0' + s[3:]
    elif s.startswith('0098'):
        s = '0' + s[4:]
    elif s.startswith('98') and len(s) == 12:
        s = '0' + s[2:]
    if not IRANIAN_MOBILE_RE.match(s):
        raise ValidationError('Invalid Iranian mobile number')
    return s


def validate_iranian_mobile(phone):
    return normalize_phone(phone)
