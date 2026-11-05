import re
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError


IRANIAN_MOBILE_RE = re.compile(r'^09[0-9]{9}$')


def validate_iranian_mobile(phone):
    if not phone or not IRANIAN_MOBILE_RE.match(str(phone).strip()):
        raise ValidationError('Invalid Iranian mobile number')
    return str(phone).strip()
