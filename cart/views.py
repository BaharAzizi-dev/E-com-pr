from django.contrib import messages
from django.http import HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_protect

from accounts.permissions import role_required
from cart.services import (
    CartError,
    StoreConflict,
    add_to_cart,
    cart_summary,
    remove_from_cart,
)
from core import form_tokens


@role_required('buyer', 'seller')
def cart_detail(request):
    return render(request, 'cart/cart.html', cart_summary(request.user.id))


@role_required('buyer', 'seller')
@csrf_protect
def cart_add(request):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    submitted_token = request.POST.get('once_token', '')
    if form_tokens.is_replayed(request, submitted_token):
        return redirect('cart_detail')
    try:
        quantity = request.POST.get('qty', '1')
        product_id = int(request.POST.get('product_id', ''))
        add_to_cart(request.user.id, product_id, quantity=quantity)
    except StoreConflict as conflict:
        context = cart_summary(request.user.id)
        context['conflict'] = conflict
        return render(request, 'cart/cart.html', context)
    except (CartError, TypeError, ValueError) as exc:
        messages.error(request, str(exc))
        return redirect('cart_detail')
    form_tokens.remember(request, submitted_token)
    return redirect('cart_detail')


@role_required('buyer', 'seller')
@csrf_protect
def cart_replace(request):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    try:
        quantity = request.POST.get('qty', '1')
        product_id = int(request.POST.get('product_id', ''))
        add_to_cart(request.user.id, product_id, quantity=quantity, replace=True)
    except (CartError, TypeError, ValueError) as exc:
        messages.error(request, str(exc))
    return redirect('cart_detail')


@role_required('buyer', 'seller')
@csrf_protect
def cart_remove(request):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    try:
        product_id = int(request.POST.get('product_id', ''))
        remove_from_cart(request.user.id, product_id)
    except (TypeError, ValueError):
        messages.error(request, 'محصول نامعتبر است.')
    return redirect('cart_detail')
