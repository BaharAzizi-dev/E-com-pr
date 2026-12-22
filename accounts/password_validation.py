"""Password strength rules with Persian error messages (phone + password auth).

The built-in Django validators enforce minimum length, common-password and
all-numeric rules.  ``PhonePasswordValidator`` adds the project rule that the
password must not equal the user's phone number.  ``validate_password_persian``
maps every error code to a clear Persian sentence for display next to the
password field.
"""
from types import SimpleNamespace

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from accounts.validators import normalize_phone

MSG_TOO_SHORT = 'رمز عبور باید حداقل ۸ نویسه باشد.'
MSG_TOO_COMMON = 'این رمز عبور بسیار رایج است؛ رمز قوی‌تری انتخاب کنید.'
MSG_ENTIRELY_NUMERIC = 'رمز عبور نباید فقط از عدد تشکیل شود.'
MSG_SAME_AS_PHONE = 'رمز عبور نباید با شماره موبایل یکسان باشد.'
MSG_GENERIC = 'رمز عبور انتخاب‌شده قوی نیست؛ رمز دیگری انتخاب کنید.'

PERSIAN_BY_CODE = {
    'password_too_short': MSG_TOO_SHORT,
    'password_too_common': MSG_TOO_COMMON,
    'password_entirely_numeric': MSG_ENTIRELY_NUMERIC,
    'password_same_as_phone': MSG_SAME_AS_PHONE,
}


class PhonePasswordValidator:
    """Reject a password equal to the account phone (raw or canonical)."""

    def validate(self, password, user=None):
        phone = getattr(user, 'phone', None)
        if not phone:
            return
        candidates = {str(phone)}
        try:
            candidates.add(normalize_phone(phone))
        except ValidationError:
            pass
        if str(password) in candidates:
            raise ValidationError(MSG_SAME_AS_PHONE, code='password_same_as_phone')

    def get_help_text(self):
        return MSG_SAME_AS_PHONE


def validate_password_persian(password, phone=None):
    """Validate a candidate password and return a list of Persian messages."""
    user = SimpleNamespace(phone=phone) if phone else None
    if phone and str(password) == str(phone):
        return [MSG_SAME_AS_PHONE]
    try:
        validate_password(password, user=user)
    except ValidationError as exc:
        messages = []
        for error in exc.error_list:
            code = getattr(error, 'code', None)
            message = PERSIAN_BY_CODE.get(code)
            if not message:
                text = str(error.message)
                if 'too short' in text.lower():
                    message = MSG_TOO_SHORT
                elif 'common' in text.lower():
                    message = MSG_TOO_COMMON
                elif 'numeric' in text.lower():
                    message = MSG_ENTIRELY_NUMERIC
                elif 'phone' in text.lower() or 'similar' in text.lower():
                    message = MSG_SAME_AS_PHONE
                else:
                    message = MSG_GENERIC
            if message not in messages:
                messages.append(message)
        return messages or [MSG_GENERIC]
    return []
