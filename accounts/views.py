import logging

from django import forms
from django.contrib.auth import authenticate, login, logout
from django.http import HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_protect

from accounts.mixins import get_client_ip
from accounts.otp import create_otp
from accounts.validators import validate_iranian_mobile
from core.audit import write_audit


class PhoneForm(forms.Form):
    phone = forms.CharField(max_length=20)


class OtpForm(forms.Form):
    phone = forms.CharField(max_length=20)
    code = forms.CharField(max_length=6)


class RequestOtpView(View):
    @method_decorator(csrf_protect)
    def post(self, request):
        form = PhoneForm(request.POST)
        phone = None
        if form.is_valid():
            try:
                phone = validate_iranian_mobile(form.cleaned_data['phone'])
            except Exception:  # noqa: BLE001
                phone = None
        if phone is not None:
            try:
                create_otp(phone, ip=get_client_ip(request))
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).info('otp_request_not_created phone=%s reason=%s', phone[-4:], exc)
        return render(request, 'accounts/request_otp.html', {'sent': True}, status=200)

    def get(self, request):
        return render(request, 'accounts/request_otp.html')


class VerifyOtpView(View):
    @method_decorator(csrf_protect)
    def post(self, request):
        form = OtpForm(request.POST)
        if not form.is_valid():
            return render(request, 'accounts/verify_otp.html', {'error': 'کد نامعتبر است'}, status=200)
        try:
            phone = validate_iranian_mobile(form.cleaned_data['phone'])
        except Exception:  # noqa: BLE001
            return render(request, 'accounts/verify_otp.html', {'error': 'کد نامعتبر است'}, status=200)
        code = form.cleaned_data['code']
        user = authenticate(request, phone=phone, code=code)
        if user is None:
            return render(request, 'accounts/verify_otp.html', {'error': 'کد نامعتبر است'}, status=200)
        login(request, user)
        return redirect('/')

    def get(self, request):
        phone = request.GET.get('phone', '')
        return render(request, 'accounts/verify_otp.html', {'phone': phone})


def logout_view(request):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    user_id = getattr(request.user, 'id', None)
    ip = get_client_ip(request)
    logout(request)
    request.session.flush()
    if user_id is not None:
        try:
            write_audit(user_id, 'logout', target_type='user', target_id=user_id, ip=ip)
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).error('audit_write_failed action=logout error=%s', exc)
    return redirect('/')