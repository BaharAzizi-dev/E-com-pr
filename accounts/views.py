from django import forms
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_protect

from accounts.otp import create_otp
from accounts.validators import validate_iranian_mobile
from django.conf import settings


class PhoneForm(forms.Form):
    phone = forms.CharField(max_length=11)


class OtpForm(forms.Form):
    phone = forms.CharField(max_length=11)
    code = forms.CharField(max_length=6)


def get_client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


class RequestOtpView(View):
    @method_decorator(csrf_protect)
    def post(self, request):
        form = PhoneForm(request.POST)
        if not form.is_valid():
            # identical response
            return render(request, 'accounts/request_otp.html', {'sent': True}, status=200)
        phone = form.cleaned_data['phone']
        try:
            validate_iranian_mobile(phone)
        except Exception:
            return render(request, 'accounts/request_otp.html', {'sent': True}, status=200)
        try:
            create_otp(phone, ip=get_client_ip(request))
        except Exception:
            pass  # rate limited or other - still identical response
        resp = render(request, 'accounts/request_otp.html', {'sent': True}, status=200)
        return resp

    def get(self, request):
        resp = render(request, 'accounts/request_otp.html')
        return resp


class VerifyOtpView(View):
    @method_decorator(csrf_protect)
    def post(self, request):
        form = OtpForm(request.POST)
        if not form.is_valid():
            return render(request, 'accounts/verify_otp.html', {'error': 'کد نامعتبر است'}, status=200)
        phone = form.cleaned_data['phone']
        code = form.cleaned_data['code']
        user = authenticate(request, phone=phone, code=code)
        if user is None:
            return render(request, 'accounts/verify_otp.html', {'error': 'کد نامعتبر است'}, status=200)
        login(request, user)
        return redirect('/')

    def get(self, request):
        phone = request.GET.get('phone', '')
        return render(request, 'accounts/verify_otp.html', {'phone': phone})


@login_required
def logout_view(request):
    logout(request)
    return redirect('/')
