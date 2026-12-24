"""Forms for phone + password authentication and the optional phone check."""
import re

from django import forms
from django.core.exceptions import ValidationError

from accounts.password_validation import validate_password_persian
from accounts.validators import MSG_EMPTY, validate_iranian_mobile
from core.persian import normalize_digits

TELEGRAM_ID_ERROR = (
    'شناسهٔ تلگرام باید نام کاربری معتبر (مثل @dormshop) '
    'یا شناسهٔ عددی ۵ تا ۱۵ رقمی باشد.'
)

MSG_PASSWORD_REQUIRED = 'رمز عبور را وارد کنید.'
MSG_PASSWORD2_REQUIRED = 'تکرار رمز عبور را وارد کنید.'
MSG_PASSWORD_MISMATCH = 'تکرار رمز عبور با رمز عبور مطابقت ندارد.'
MSG_CURRENT_REQUIRED = 'رمز عبور فعلی را وارد کنید.'
MSG_CURRENT_WRONG = 'رمز عبور فعلی نادرست است.'


class PhoneField(forms.CharField):
    """A phone field that normalizes digits and reports Persian field errors."""

    widget = forms.TextInput(
        attrs={
            'type': 'tel',
            'inputmode': 'numeric',
            'autocomplete': 'tel',
            'dir': 'ltr',
            'placeholder': '09123456789',
        }
    )

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('max_length', 20)
        kwargs.setdefault('label', 'شماره موبایل')
        kwargs.setdefault('error_messages', {'required': MSG_EMPTY})
        super().__init__(*args, **kwargs)

    def clean(self, value):
        if value in self.empty_values:
            raise ValidationError(MSG_EMPTY, code='required')
        try:
            return validate_iranian_mobile(value)
        except ValidationError as exc:
            raise ValidationError(exc.messages, code=getattr(exc, 'code', None)) from exc


class PhoneForm(forms.Form):
    phone = PhoneField()


class OtpForm(forms.Form):
    phone = PhoneField()
    code = forms.CharField(
        max_length=6,
        label='کد ۶ رقمی',
        widget=forms.TextInput(
            attrs={
                'inputmode': 'numeric',
                'autocomplete': 'one-time-code',
                'dir': 'ltr',
                'maxlength': 6,
            }
        ),
        error_messages={'required': 'کد ۶ رقمی را وارد کنید.'},
    )


class SignupForm(forms.Form):
    phone = PhoneField()
    password = forms.CharField(
        label='رمز عبور',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        error_messages={'required': MSG_PASSWORD_REQUIRED},
    )
    password2 = forms.CharField(
        label='تکرار رمز عبور',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        error_messages={'required': MSG_PASSWORD2_REQUIRED},
    )

    def clean_password(self):
        password = self.cleaned_data.get('password') or ''
        phone = self.cleaned_data.get('phone')
        errors = validate_password_persian(password, phone=phone)
        if errors:
            raise ValidationError(errors)
        return password

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get('password')
        p2 = cleaned.get('password2')
        if p1 and p2 and p1 != p2:
            self.add_error('password2', MSG_PASSWORD_MISMATCH)
        return cleaned


class LoginForm(forms.Form):
    phone = PhoneField()
    password = forms.CharField(
        label='رمز عبور',
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
        error_messages={'required': MSG_PASSWORD_REQUIRED},
    )


class ChangePasswordForm(forms.Form):
    current_password = forms.CharField(
        label='رمز عبور فعلی',
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
        error_messages={'required': MSG_CURRENT_REQUIRED},
    )
    new_password = forms.CharField(
        label='رمز عبور جدید',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        error_messages={'required': MSG_PASSWORD_REQUIRED},
    )
    new_password2 = forms.CharField(
        label='تکرار رمز عبور جدید',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        error_messages={'required': MSG_PASSWORD2_REQUIRED},
    )

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_current_password(self):
        current = self.cleaned_data.get('current_password') or ''
        if self.user is None or not self.user.check_password(current):
            raise ValidationError(MSG_CURRENT_WRONG)
        return current

    def clean_new_password(self):
        password = self.cleaned_data.get('new_password') or ''
        phone = getattr(self.user, 'phone', None)
        errors = validate_password_persian(password, phone=phone)
        if errors:
            raise ValidationError(errors)
        if self.user is not None and self.user.check_password(password):
            raise ValidationError('رمز عبور جدید نباید با رمز عبور فعلی یکسان باشد.')
        return password

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get('new_password')
        p2 = cleaned.get('new_password2')
        if p1 and p2 and p1 != p2:
            self.add_error('new_password2', MSG_PASSWORD_MISMATCH)
        return cleaned


class SetPasswordForm(forms.Form):
    """Choose a new password after an admin-issued reset link."""

    new_password = forms.CharField(
        label='رمز عبور جدید',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        error_messages={'required': MSG_PASSWORD_REQUIRED},
    )
    new_password2 = forms.CharField(
        label='تکرار رمز عبور جدید',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        error_messages={'required': MSG_PASSWORD2_REQUIRED},
    )

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_new_password(self):
        password = self.cleaned_data.get('new_password') or ''
        phone = getattr(self.user, 'phone', None)
        errors = validate_password_persian(password, phone=phone)
        if errors:
            raise ValidationError(errors)
        return password

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get('new_password')
        p2 = cleaned.get('new_password2')
        if p1 and p2 and p1 != p2:
            self.add_error('new_password2', MSG_PASSWORD_MISMATCH)
        return cleaned


class DisplayNameForm(forms.Form):
    display_name = forms.CharField(
        max_length=255,
        required=False,
        label='نام نمایشی',
        widget=forms.TextInput(attrs={'autocomplete': 'nickname'}),
    )


class TelegramIdForm(forms.Form):
    telegram_id = forms.CharField(
        max_length=64,
        required=False,
        label='شناسهٔ تلگرام (اختیاری)',
        widget=forms.TextInput(attrs={
            'dir': 'ltr',
            'placeholder': '@dormshop',
            'autocomplete': 'off',
        }),
    )

    def clean_telegram_id(self):
        raw = normalize_digits((self.cleaned_data.get('telegram_id') or '').strip())
        if not raw:
            return ''
        candidate = raw.removeprefix('@')
        if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{4,31}', candidate):
            return '@' + candidate
        if re.fullmatch(r'[0-9]{5,15}', raw):
            return raw
        raise ValidationError(TELEGRAM_ID_ERROR)
